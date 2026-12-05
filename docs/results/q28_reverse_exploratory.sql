-- Q28 reverse cut: the signed carbon forecast error by fifths of unit
-- under-delivery, on Q28's half-hours.
-- Publication copy of the query run by hand on 1 November 2026. Comments and the
-- row labels it emits are reworded for publication; no logic is changed.
-- Output: q28_reverse_exploratory.csv, which keeps section 1's checks as one
-- summary line.
-- EXPLORATORY: chosen on 1 November 2026 after Q28's read; association only.
--
-- One read-only SELECT against gridskew_prod, schema dbt_dev. The runner
-- supplies the read-only transaction.
--
-- Population: Q28's, rebuilt as it stood at Q28's read (2026-10-26 11:21:39
-- UTC). The append-only inputs (carbon outturn, INDO, NDF, registry extract)
-- are cut at that instant through their staging views, with the logic of
-- int_carbon_outturn__latest, int_demand_error_by_period and
-- int_elexon__bm_unit_cohort unchanged. int_shortfall_by_unit_period holds
-- only its current state, so section 1 checks the population against Q28's
-- saved output instead.
--
-- Fifths: ntile(5) of the per-half-hour cohort under-delivery (sum of the
-- positive part of unexplained_shortfall_mwh), ties ordered by Q28's tie key
-- (md5 of seed, draw, pick and epoch), then period start, then pick.
--
-- Intervals: Q28's day-block bootstrap, 1,000 draws, seed 20261025 (Q28's
-- own, so every draw resamples the same days as Q28's draw of that number),
-- fifths recomputed in each draw; 90% percentile intervals; fewer than 900
-- usable draws: unavailable.

with window_days as (
    select date '2025-08-22' + day_offset as settlement_date
    from generate_series(0, date '2026-08-16' - date '2025-08-22') as offsets (day_offset)
),

window_half_hours as (
    select
        window_days.settlement_date,
        (window_days.settlement_date::timestamp at time zone 'Europe/London')
            + (periods.settlement_period - 1) * interval '30 minutes' as period_start
    from window_days
    cross join lateral generate_series(
        1,
        (
            extract(
                epoch from (
                    ((window_days.settlement_date + 1)::timestamp at time zone 'Europe/London')
                    - (window_days.settlement_date::timestamp at time zone 'Europe/London')
                )
            ) / 1800
        )::integer
    ) as periods (settlement_period)
),

-- int_carbon_outturn__latest as at the read: the latest capture holding an
-- observed value; Q28 then keeps it only when it holds the stored forecast.
carbon_outturn_at_read as (
    select distinct on (period_start)
        period_start,
        actual,
        forecast_final
    from "gridskew_prod"."dbt_dev"."stg_carbon_intensity__outturn"
    where actual is not null
        and retrieved_at <= timestamptz '2026-10-26 11:21:39+00'
        and period_start >= timestamptz '2025-08-21 00:00:00+00'
        and period_start < timestamptz '2026-08-18 00:00:00+00'
    order by period_start asc, retrieved_at desc
),

carbon_errors as (
    select
        period_start,
        actual - forecast_final as error_api_final
    from carbon_outturn_at_read
    where forecast_final is not null
),

-- int_demand_error_by_period as at the read. Q28 needs only whether the
-- error exists; it is null without a forecast, so the join is inner.
first_outturn_at_read as (
    select distinct on (start_time)
        start_time,
        demand_mw
    from "gridskew_prod"."dbt_dev"."stg_elexon__indo"
    where retrieved_at <= timestamptz '2026-10-26 11:21:39+00'
        and start_time >= timestamptz '2025-08-21 00:00:00+00'
        and start_time < timestamptz '2026-08-18 00:00:00+00'
    order by start_time asc, publish_time asc
),

last_forecast_at_read as (
    select distinct on (start_time)
        start_time,
        demand_mw
    from "gridskew_prod"."dbt_dev"."stg_elexon__ndf"
    where boundary = 'N'
        and publish_time < start_time
        and retrieved_at <= timestamptz '2026-10-26 11:21:39+00'
        and start_time >= timestamptz '2025-08-21 00:00:00+00'
        and start_time < timestamptz '2026-08-18 00:00:00+00'
    order by start_time asc, publish_time desc
),

demand_errors as (
    select
        first_outturn_at_read.start_time as period_start,
        first_outturn_at_read.demand_mw - last_forecast_at_read.demand_mw as demand_error_final_mw
    from first_outturn_at_read
    inner join last_forecast_at_read
        on first_outturn_at_read.start_time = last_forecast_at_read.start_time
),

-- int_elexon__bm_unit_cohort as at the read: the units with a published fuel
-- type in the latest registry extract stored by then. Its unique test makes
-- one row per unit, so distinct gives the same set.
registry_extract_at_read as (
    select
        extract_id,
        retrieved_at
    from "gridskew_prod"."dbt_dev"."stg_elexon__bm_units_extracts"
    where retrieved_at <= timestamptz '2026-10-26 11:21:39+00'
    order by retrieved_at desc, extract_id desc
    limit 1
),

-- Not materialized, so the shortfall join can use per-unit index scans as
-- Q28's plan did.
cohort_at_read as not materialized (
    select distinct registry.national_grid_bm_unit
    from "gridskew_prod"."dbt_dev"."stg_elexon__bm_units" as registry
    inner join registry_extract_at_read
        on registry.extract_id = registry_extract_at_read.extract_id
    where registry.fuel_type is not null
),

cohort_shortfall as (
    select
        shortfall.period_start_utc as period_start,
        sum(greatest(shortfall.unexplained_shortfall_mwh, 0)) as positive_shortfall_mwh,
        count(*) filter (
            where shortfall.last_captured_at > timestamptz '2026-10-26 11:21:39+00'
        ) as unit_periods_captured_after_read
    from "gridskew_prod"."dbt_dev"."int_shortfall_by_unit_period" as shortfall
    inner join cohort_at_read
        on shortfall.national_grid_bm_unit = cohort_at_read.national_grid_bm_unit
    where shortfall.determinability = 'determinable'
        and shortfall.unexplained_shortfall_mwh is not null
        and shortfall.settlement_date between date '2025-08-22' and date '2026-08-16'
    group by shortfall.period_start_utc
),

window_inputs as (
    select
        window_half_hours.settlement_date,
        window_half_hours.period_start,
        carbon_errors.error_api_final,
        cohort_shortfall.positive_shortfall_mwh,
        cohort_shortfall.unit_periods_captured_after_read,
        carbon_errors.error_api_final is not null
            and demand_errors.demand_error_final_mw is not null
            and cohort_shortfall.positive_shortfall_mwh is not null as has_all_three
    from window_half_hours
    left join carbon_errors
        on window_half_hours.period_start = carbon_errors.period_start
    left join demand_errors
        on window_half_hours.period_start = demand_errors.period_start
    left join cohort_shortfall
        on window_half_hours.period_start = cohort_shortfall.period_start
),

matched_days as (
    select
        settlement_date,
        row_number() over (order by settlement_date) as day_number
    from window_inputs
    where has_all_three
    group by settlement_date
    having count(*) >= 46
),

-- observed_tie_order is Q28's tie key for the observed sample (draw 0,
-- pick 0); each bootstrap draw makes its own in samples.
population as (
    select
        window_inputs.settlement_date,
        window_inputs.period_start,
        window_inputs.error_api_final,
        window_inputs.positive_shortfall_mwh,
        window_inputs.unit_periods_captured_after_read,
        matched_days.day_number,
        ('x' || substr(md5('20261025:' || 0 || ':' || 0 || ':'
            || extract(epoch from window_inputs.period_start)::bigint), 1, 8))::bit(32)::bigint
            as observed_tie_order
    from window_inputs
    inner join matched_days
        on window_inputs.settlement_date = matched_days.settlement_date
    where window_inputs.has_all_three
),

picks as (
    select
        draws.draw,
        picked.pick,
        1 + mod(
            ('x' || substr(md5('20261025:' || draws.draw || ':' || picked.pick), 1, 8))::bit(32)::bigint,
            day_count.days
        ) as day_number
    from (select count(*) as days from matched_days) as day_count
    cross join generate_series(1, 1000) as draws (draw)
    cross join generate_series(1, day_count.days) as picked (pick)
),

-- Draw 0 is the population itself; draws 1 to 1,000 resample it by day.
samples as (
    select
        0 as draw,
        0 as pick,
        period_start,
        error_api_final,
        positive_shortfall_mwh,
        observed_tie_order as tie_order
    from population

    union all

    select
        picks.draw,
        picks.pick,
        population.period_start,
        population.error_api_final,
        population.positive_shortfall_mwh,
        ('x' || substr(md5('20261025:' || picks.draw || ':' || picks.pick || ':'
            || extract(epoch from population.period_start)::bigint), 1, 8))::bit(32)::bigint
    from picks
    inner join population
        on picks.day_number = population.day_number
),

sample_fifths as (
    select
        draw,
        error_api_final,
        positive_shortfall_mwh,
        positive_shortfall_mwh * 0.002 as under_delivery_gw,
        ntile(5) over (
            partition by draw
            order by positive_shortfall_mwh, tie_order, period_start, pick
        ) as fifth
    from samples
),

-- One pass over the draws. The slope's sums are kept per fifth and added up
-- per draw below, so the 17 million sample rows are read once.
fifth_draw_stats as (
    select
        draw,
        fifth,
        count(*) as half_hours,
        min(positive_shortfall_mwh) as under_delivery_from_mwh,
        max(positive_shortfall_mwh) as under_delivery_to_mwh,
        avg(error_api_final) as mean_signed_error,
        avg(abs(error_api_final)) as mean_abs_error,
        avg(case when error_api_final > 0 then 1.0 else 0.0 end) as share_dirtier,
        avg(case when error_api_final = 0 then 1.0 else 0.0 end) as share_equal,
        sum(under_delivery_gw) as sum_x,
        sum(error_api_final) as sum_y,
        sum(under_delivery_gw * error_api_final) as sum_xy,
        sum(under_delivery_gw * under_delivery_gw) as sum_xx
    from sample_fifths
    group by draw, fifth
),

-- Least squares of the signed error on under-delivery in GW, exact in
-- numeric: (n Sxy - Sx Sy) / (n Sxx - Sx^2).
draw_stats as (
    select
        draw,
        (
            sum(half_hours) * sum(sum_xy) - sum(sum_x) * sum(sum_y)
        ) / nullif(
            sum(half_hours) * sum(sum_xx) - sum(sum_x) * sum(sum_x), 0
        ) as slope_per_gw,
        max(mean_signed_error) filter (where fifth = 5)
            - max(mean_signed_error) filter (where fifth = 1) as top_minus_bottom
    from fifth_draw_stats
    group by draw
),

fifth_intervals as (
    select
        fifth,
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by mean_signed_error) as interval_low,
        percentile_cont(0.95) within group (order by mean_signed_error) as interval_high
    from fifth_draw_stats
    where draw > 0
        and mean_signed_error is not null
    group by fifth
),

difference_interval as (
    select
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by top_minus_bottom) as interval_low,
        percentile_cont(0.95) within group (order by top_minus_bottom) as interval_high
    from draw_stats
    where draw > 0
        and top_minus_bottom is not null
),

slope_interval as (
    select
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by slope_per_gw) as interval_high
    from draw_stats
    where draw > 0
        and slope_per_gw is not null
),

population_summary as (
    select
        count(*) as half_hours,
        count(distinct settlement_date) as days,
        min(settlement_date) as first_date,
        max(settlement_date) as last_date,
        min(positive_shortfall_mwh) as under_delivery_from_mwh,
        max(positive_shortfall_mwh) as under_delivery_to_mwh,
        avg(error_api_final) as mean_signed_error,
        avg(abs(error_api_final)) as mean_abs_error,
        avg(case when error_api_final > 0 then 1.0 else 0.0 end) as share_dirtier,
        avg(case when error_api_final = 0 then 1.0 else 0.0 end) as share_equal,
        regr_slope(error_api_final::double precision, (positive_shortfall_mwh * 0.002)::double precision)
            as float_slope_per_gw,
        sum(unit_periods_captured_after_read) as unit_periods_captured_after_read,
        count(*) filter (where unit_periods_captured_after_read > 0) as half_hours_captured_after_read
    from population
),

-- Q28's own quintiles of abs(error_api_final), rebuilt on this population,
-- set against Q28's saved output (docs/results/q8_q28_history.csv,
-- section 4): equal means show the population and its shortfall are Q28's.
q28_quintiles_rebuilt as (
    select
        quintile,
        count(*) as half_hours,
        avg(positive_shortfall_mwh) as mean_positive_shortfall_mwh
    from (
        select
            positive_shortfall_mwh,
            ntile(5) over (
                order by abs(error_api_final), observed_tie_order, period_start
            ) as quintile
        from population
    ) as ranked
    group by quintile
),

q28_saved_quintiles as (
    select quintile, half_hours, mean_positive_shortfall_mwh
    from (
        values
            (1, 3456, 761.776637),
            (2, 3456, 765.656933),
            (3, 3456, 769.059791),
            (4, 3455, 784.955801),
            (5, 3455, 800.953575)
    ) as saved (quintile, half_hours, mean_positive_shortfall_mwh)
),

-- The observed fifths again, on the 17,278 population rows only, so the
-- bootstrap's sample rows are still read once. Same order as draw 0.
observed_fifths as (
    select
        positive_shortfall_mwh,
        ntile(5) over (
            order by positive_shortfall_mwh, observed_tie_order, period_start
        ) as fifth
    from population
),

bottom_fifth_boundary_ties as (
    select
        count(*) as half_hours,
        count(*) filter (where fifth = 1) as in_bottom,
        max(positive_shortfall_mwh) as boundary_mwh
    from observed_fifths
    where positive_shortfall_mwh = (
        select max(positive_shortfall_mwh) from observed_fifths where fifth = 1
    )
),

check_rows as (
    select
        1 as section,
        1 as line,
        'label: EXPLORATORY, association only, not pre-registered (chosen on 1 November 2026, after Q28''s read)' as item,
        null::integer as fifth,
        null::bigint as half_hours,
        null::bigint as days,
        null::date as first_date,
        null::date as last_date,
        null::numeric as under_delivery_from_mwh,
        null::numeric as under_delivery_to_mwh,
        null::numeric as value,
        null::numeric as interval_low,
        null::numeric as interval_high,
        null::bigint as usable_draws,
        null::numeric as share_dirtier,
        null::numeric as share_equal,
        null::numeric as mean_abs_error,
        'inputs cut at Q28''s read, 2026-10-26 11:21:39 UTC; seed 20261025' as result

    union all

    select 1, 2, 'population: Q28''s matched days and half-hours (Q28 saved: 17278 half-hours, 360 days, 2025-08-22 to 2026-08-16)',
        null, half_hours, days, first_date, last_date, null, null, null, null, null, null, null, null, null,
        case
            when half_hours = 17278 and days = 360
                and first_date = date '2025-08-22' and last_date = date '2026-08-16'
                then 'matches Q28'
            else 'DIFFERS from Q28'
        end
    from population_summary

    union all

    select 1, 3, 'registry extract used for the cohort (Q28''s read used the one stored 2026-10-26 00:00:01 UTC; value: cohort units)',
        null, null, null, null, null, null, null,
        (select count(*) from cohort_at_read), null, null, null, null, null, null,
        'retrieved_at ' || to_char(
            registry_extract_at_read.retrieved_at at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'
        ) || ' UTC'
    from registry_extract_at_read

    union all

    select 1, 4, 'population cohort unit-periods whose shortfall row was captured after Q28''s read (half_hours: population half-hours holding one)',
        null, half_hours_captured_after_read, null, null, null, null, null,
        unit_periods_captured_after_read, null, null, null, null, null, null,
        case when unit_periods_captured_after_read = 0 then 'none' else 'some rows recomputed since the read' end
    from population_summary

    union all

    select 1, 5, 'Q28 quintile of abs(error_api_final) rebuilt: mean positive shortfall, MWh',
        rebuilt.quintile, rebuilt.half_hours, null, null, null, null, null,
        round(rebuilt.mean_positive_shortfall_mwh, 6), null, null, null, null, null, null,
        case
            when rebuilt.half_hours = saved.half_hours
                and round(rebuilt.mean_positive_shortfall_mwh, 6) = saved.mean_positive_shortfall_mwh
                then 'matches Q28 (' || saved.mean_positive_shortfall_mwh || ')'
            else 'DIFFERS from Q28 (' || saved.mean_positive_shortfall_mwh || ')'
        end
    from q28_quintiles_rebuilt as rebuilt
    left join q28_saved_quintiles as saved
        on rebuilt.quintile = saved.quintile

    union all

    select 1, 6, 'half-hours sharing the bottom fifth''s largest under-delivery (value: that MWh)',
        null, half_hours, null, null, null, null, null, round(boundary_mwh, 6), null, null, null, null, null, null,
        'in the bottom fifth: ' || in_bottom
    from bottom_fifth_boundary_ties

    union all

    select 1, 7, 'slope check: regr_slope in double precision on the population, g/kWh per GW',
        null, null, null, null, null, null, null, round(float_slope_per_gw::numeric, 6),
        null, null, null, null, null, null, null
    from population_summary
),

fifth_rows as (
    select
        2 as section,
        1 as line,
        'fifth of under-delivery: mean signed carbon error, gCO2/kWh (actual minus stored forecast; positive: dirtier)' as item,
        listed.fifth,
        observed.half_hours,
        null::bigint as days,
        null::date as first_date,
        null::date as last_date,
        round(observed.under_delivery_from_mwh, 6) as under_delivery_from_mwh,
        round(observed.under_delivery_to_mwh, 6) as under_delivery_to_mwh,
        round(observed.mean_signed_error, 6) as value,
        case when fifth_intervals.usable_draws >= 900 then round(fifth_intervals.interval_low::numeric, 6) end
            as interval_low,
        case when fifth_intervals.usable_draws >= 900 then round(fifth_intervals.interval_high::numeric, 6) end
            as interval_high,
        fifth_intervals.usable_draws,
        round(observed.share_dirtier, 6) as share_dirtier,
        round(observed.share_equal, 6) as share_equal,
        round(observed.mean_abs_error, 6) as mean_abs_error,
        case when fifth_intervals.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
            as result
    from generate_series(1, 5) as listed (fifth)
    left join fifth_draw_stats as observed
        on observed.draw = 0
        and observed.fifth = listed.fifth
    left join fifth_intervals
        on fifth_intervals.fifth = listed.fifth

    union all

    select 2, 2, 'all population half-hours (for reference; Q29 read the whole window: mean -0.615 on 17280)',
        null, half_hours, null, null, null,
        round(under_delivery_from_mwh, 6), round(under_delivery_to_mwh, 6),
        round(mean_signed_error, 6), null, null, null,
        round(share_dirtier, 6), round(share_equal, 6), round(mean_abs_error, 6), null
    from population_summary
),

beside_rows as (
    select
        3 as section,
        1 as line,
        'difference in mean signed carbon error, top fifth minus bottom fifth, gCO2/kWh' as item,
        null::integer as fifth,
        null::bigint as half_hours,
        null::bigint as days,
        null::date as first_date,
        null::date as last_date,
        null::numeric as under_delivery_from_mwh,
        null::numeric as under_delivery_to_mwh,
        round(observed.top_minus_bottom, 6) as value,
        case when difference_interval.usable_draws >= 900 then round(difference_interval.interval_low::numeric, 6) end
            as interval_low,
        case when difference_interval.usable_draws >= 900 then round(difference_interval.interval_high::numeric, 6) end
            as interval_high,
        difference_interval.usable_draws,
        null::numeric as share_dirtier,
        null::numeric as share_equal,
        null::numeric as mean_abs_error,
        case when difference_interval.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
            as result
    from draw_stats as observed
    cross join difference_interval
    where observed.draw = 0

    union all

    select 3, 2, 'least-squares slope of the signed carbon error on under-delivery, gCO2/kWh per GW (GW = MWh per half-hour x 2 / 1000)',
        null, population_summary.half_hours, null, null, null, null, null,
        round(observed.slope_per_gw, 6),
        case when slope_interval.usable_draws >= 900 then round(slope_interval.interval_low::numeric, 6) end,
        case when slope_interval.usable_draws >= 900 then round(slope_interval.interval_high::numeric, 6) end,
        slope_interval.usable_draws, null, null, null,
        case when slope_interval.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
    from draw_stats as observed
    cross join slope_interval
    cross join population_summary
    where observed.draw = 0
),

all_rows as (
    select * from check_rows
    union all
    select * from fifth_rows
    union all
    select * from beside_rows
)

select
    section,
    line,
    item,
    fifth,
    half_hours,
    days,
    first_date,
    last_date,
    under_delivery_from_mwh,
    under_delivery_to_mwh,
    value,
    interval_low,
    interval_high,
    usable_draws,
    share_dirtier,
    share_equal,
    mean_abs_error,
    result
from all_rows
order by section, line, fifth
