-- Q28 reverse cut within time-of-day blocks and months: the least-squares
-- slope of the signed carbon forecast error on unit under-delivery, on Q28's
-- half-hours, within each UTC block, within each settlement month, and
-- within (block x month) cells.
-- Publication copy of the query run by hand on 6 November 2026. Comments and the
-- row labels it emits are reworded for publication; no logic is changed.
-- Output: q28_reverse_strata_exploratory.csv, which names
-- q28_reverse_exploratory.sql by its earlier file name, q28_reverse_cut.sql.
-- EXPLORATORY: strata chosen on 6 November 2026, to be published whatever it
-- shows; association only; a further look at a window already seen.
--
-- One read-only SELECT against gridskew_prod, schema dbt_dev. The runner
-- supplies the read-only transaction.
--
-- Population: Q28's, rebuilt exactly as q28_reverse_exploratory.sql rebuilds it
-- (copied unchanged, through the population CTE), as it stood at Q28's read
-- (2026-10-26 11:21:39 UTC). Section 1 repeats that script's checks.
--
-- Strata: Q29's. UTC block: the hour of the half-hour's UTC start, in four
-- six-hour blocks. Month: the settlement date's calendar month, labelled with
-- its days where the window covers it only in part.
--
-- Intervals: Q28's day-block bootstrap, 1,000 draws, seed 20261025, the
-- picks copied unchanged from q28_reverse_exploratory.sql; every statistic is
-- recomputed on each draw's resampled half-hours; 90% percentile intervals;
-- fewer than 900 usable draws: unavailable.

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
-- pick 0); here it orders only the rebuilt Q28 quintiles in section 1.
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

-- Q29's month labels, over the same window: a month the window covers only
-- in part is labelled with its days.
months as (
    select
        date_trunc('month', settlement_date)::date as month_start,
        min(settlement_date) as first_day,
        max(settlement_date) as last_day
    from window_days
    group by 1
),

month_labels as (
    select
        month_start,
        case
            when first_day > month_start
                or last_day < (month_start + interval '1 month' - interval '1 day')::date
                then to_char(month_start, 'YYYY-MM') || ' (partial: '
                    || extract(day from first_day) || ' to ' || extract(day from last_day) || ')'
            else to_char(month_start, 'YYYY-MM')
        end as month_label
    from months
),

utc_blocks as (
    select utc_block
    from (values ('00:00-05:59'), ('06:00-11:59'), ('12:00-17:59'), ('18:00-23:59')) as blocks (utc_block)
),

-- Each population half-hour with its settlement month (Q29's join) and its
-- UTC block (Q29's case), and under-delivery as mean power in GW.
population_strata as (
    select
        population.settlement_date,
        population.day_number,
        population.error_api_final,
        population.positive_shortfall_mwh,
        population.positive_shortfall_mwh * 0.002 as under_delivery_gw,
        month_labels.month_label,
        case
            when extract(hour from population.period_start at time zone 'UTC') < 6 then '00:00-05:59'
            when extract(hour from population.period_start at time zone 'UTC') < 12 then '06:00-11:59'
            when extract(hour from population.period_start at time zone 'UTC') < 18 then '12:00-17:59'
            else '18:00-23:59'
        end as utc_block
    from population
    inner join month_labels
        on date_trunc('month', population.settlement_date)::date = month_labels.month_start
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
-- Nothing here is ranked, so the samples carry no tie key.
samples as (
    select
        0 as draw,
        utc_block,
        month_label,
        error_api_final,
        under_delivery_gw
    from population_strata

    union all

    select
        picks.draw,
        population_strata.utc_block,
        population_strata.month_label,
        population_strata.error_api_final,
        population_strata.under_delivery_gw
    from picks
    inner join population_strata
        on picks.day_number = population_strata.day_number
),

-- One pass over the draws: the least-squares sums per draw and cell, added
-- up below into blocks, months and the whole sample.
cell_draw_sums as (
    select
        draw,
        utc_block,
        month_label,
        count(*) as half_hours,
        sum(under_delivery_gw) as sum_x,
        sum(error_api_final) as sum_y,
        sum(under_delivery_gw * error_api_final) as sum_xy,
        sum(under_delivery_gw * under_delivery_gw) as sum_xx
    from samples
    group by draw, utc_block, month_label
),

-- Least squares of the signed error on under-delivery in GW, exact in
-- numeric: (n Sxy - Sx Sy) / (n Sxx - Sx^2).
block_draw_stats as (
    select
        draw,
        utc_block,
        (
            sum(half_hours) * sum(sum_xy) - sum(sum_x) * sum(sum_y)
        ) / nullif(
            sum(half_hours) * sum(sum_xx) - sum(sum_x) * sum(sum_x), 0
        ) as slope_per_gw
    from cell_draw_sums
    group by draw, utc_block
),

month_draw_stats as (
    select
        draw,
        month_label,
        (
            sum(half_hours) * sum(sum_xy) - sum(sum_x) * sum(sum_y)
        ) / nullif(
            sum(half_hours) * sum(sum_xx) - sum(sum_x) * sum(sum_x), 0
        ) as slope_per_gw
    from cell_draw_sums
    group by draw, month_label
),

-- Within-cell slope: each cell's own means taken off both the error and the
-- under-delivery, then least squares through the pooled deviations:
-- sum over cells of (Sxy - Sx Sy / n) / sum over cells of (Sxx - Sx^2 / n).
-- Beside it, the pooled slope on the same rows, as q28_reverse_exploratory.sql
-- computes it.
pooled_draw_stats as (
    select
        draw,
        count(*) as cells,
        sum(half_hours) as half_hours,
        sum(sum_xy - sum_x * sum_y / half_hours)
            / nullif(sum(sum_xx - sum_x * sum_x / half_hours), 0) as within_cell_slope_per_gw,
        (
            sum(half_hours) * sum(sum_xy) - sum(sum_x) * sum(sum_y)
        ) / nullif(
            sum(half_hours) * sum(sum_xx) - sum(sum_x) * sum(sum_x), 0
        ) as pooled_slope_per_gw
    from cell_draw_sums
    group by draw
),

block_intervals as (
    select
        utc_block,
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by slope_per_gw) as interval_high
    from block_draw_stats
    where draw > 0
        and slope_per_gw is not null
    group by utc_block
),

month_intervals as (
    select
        month_label,
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by slope_per_gw) as interval_high
    from month_draw_stats
    where draw > 0
        and slope_per_gw is not null
    group by month_label
),

within_cell_interval as (
    select
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by within_cell_slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by within_cell_slope_per_gw) as interval_high
    from pooled_draw_stats
    where draw > 0
        and within_cell_slope_per_gw is not null
),

pooled_interval as (
    select
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by pooled_slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by pooled_slope_per_gw) as interval_high
    from pooled_draw_stats
    where draw > 0
        and pooled_slope_per_gw is not null
),

-- How much of the pooled slope survives within the cells: the per-draw
-- difference between the two slopes, on the same resampled days. A
-- difference, not a ratio, so a draw with a pooled slope near zero cannot
-- blow it up.
within_minus_pooled_interval as (
    select
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by within_cell_slope_per_gw - pooled_slope_per_gw) as interval_low,
        percentile_cont(0.95) within group (order by within_cell_slope_per_gw - pooled_slope_per_gw) as interval_high
    from pooled_draw_stats
    where draw > 0
        and within_cell_slope_per_gw is not null
        and pooled_slope_per_gw is not null
),

block_observed as (
    select
        utc_block,
        count(*) as half_hours,
        count(distinct settlement_date) as days,
        min(positive_shortfall_mwh) as under_delivery_from_mwh,
        max(positive_shortfall_mwh) as under_delivery_to_mwh,
        avg(error_api_final) as mean_signed_error
    from population_strata
    group by utc_block
),

month_observed as (
    select
        month_label,
        count(*) as half_hours,
        count(distinct settlement_date) as days,
        min(settlement_date) as first_date,
        max(settlement_date) as last_date,
        min(positive_shortfall_mwh) as under_delivery_from_mwh,
        max(positive_shortfall_mwh) as under_delivery_to_mwh,
        avg(error_api_final) as mean_signed_error
    from population_strata
    group by month_label
),

-- The within-cell slope again in double precision, by PostgreSQL's
-- regr_slope on the cell-demeaned values: a check on the numeric formula.
population_demeaned as (
    select
        error_api_final - avg(error_api_final) over cell as error_deviation,
        under_delivery_gw - avg(under_delivery_gw) over cell as under_delivery_deviation
    from population_strata
    window cell as (partition by utc_block, month_label)
),

within_cell_float_check as (
    select
        regr_slope(error_deviation::double precision, under_delivery_deviation::double precision)
            as float_slope_per_gw
    from population_demeaned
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

check_rows as (
    select
        1 as section,
        1 as line,
        'label: EXPLORATORY, association only, not pre-registered; a further look at a window already seen (strata chosen on 6 November 2026, published whatever it shows)' as item,
        null::integer as fifth,
        null::text as stratum,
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
        null::numeric as mean_signed_error,
        null::bigint as cells,
        'inputs cut at Q28''s read, 2026-10-26 11:21:39 UTC; seed 20261025' as result

    union all

    select 1, 2, 'population: Q28''s matched days and half-hours (Q28 saved: 17278 half-hours, 360 days, 2025-08-22 to 2026-08-16)',
        null, null, half_hours, days, first_date, last_date, null, null, null, null, null, null, null, null,
        case
            when half_hours = 17278 and days = 360
                and first_date = date '2025-08-22' and last_date = date '2026-08-16'
                then 'matches Q28'
            else 'DIFFERS from Q28'
        end
    from population_summary

    union all

    select 1, 3, 'registry extract used for the cohort (Q28''s read used the one stored 2026-10-26 00:00:01 UTC; value: cohort units)',
        null, null, null, null, null, null, null, null,
        (select count(*) from cohort_at_read), null, null, null, null, null,
        'retrieved_at ' || to_char(
            registry_extract_at_read.retrieved_at at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'
        ) || ' UTC'
    from registry_extract_at_read

    union all

    select 1, 4, 'population cohort unit-periods whose shortfall row was captured after Q28''s read (half_hours: population half-hours holding one)',
        null, null, half_hours_captured_after_read, null, null, null, null, null,
        unit_periods_captured_after_read, null, null, null, null, null,
        case when unit_periods_captured_after_read = 0 then 'none' else 'some rows recomputed since the read' end
    from population_summary

    union all

    select 1, 5, 'Q28 quintile of abs(error_api_final) rebuilt: mean positive shortfall, MWh',
        rebuilt.quintile, null, rebuilt.half_hours, null, null, null, null, null,
        round(rebuilt.mean_positive_shortfall_mwh, 6), null, null, null, null, null,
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

    select 1, 6, 'slope check: regr_slope in double precision on the population, g/kWh per GW',
        null, null, null, null, null, null, null, null, round(float_slope_per_gw::numeric, 6),
        null, null, null, null, null, null
    from population_summary
),

block_rows as (
    select
        2 as section,
        1 as line,
        'UTC block of the half-hour''s start: least-squares slope of the signed carbon error on under-delivery, gCO2/kWh per GW (mean_signed_error: actual minus stored forecast, gCO2/kWh; positive: dirtier)' as item,
        null::integer as fifth,
        utc_blocks.utc_block as stratum,
        block_observed.half_hours,
        block_observed.days,
        null::date as first_date,
        null::date as last_date,
        round(block_observed.under_delivery_from_mwh, 6) as under_delivery_from_mwh,
        round(block_observed.under_delivery_to_mwh, 6) as under_delivery_to_mwh,
        round(block_draw_stats.slope_per_gw, 6) as value,
        case when block_intervals.usable_draws >= 900 then round(block_intervals.interval_low::numeric, 6) end
            as interval_low,
        case when block_intervals.usable_draws >= 900 then round(block_intervals.interval_high::numeric, 6) end
            as interval_high,
        block_intervals.usable_draws,
        round(block_observed.mean_signed_error, 6) as mean_signed_error,
        null::bigint as cells,
        case when block_intervals.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
            as result
    from utc_blocks
    left join block_observed
        on block_observed.utc_block = utc_blocks.utc_block
    left join block_draw_stats
        on block_draw_stats.draw = 0
        and block_draw_stats.utc_block = utc_blocks.utc_block
    left join block_intervals
        on block_intervals.utc_block = utc_blocks.utc_block
),

month_rows as (
    select
        3 as section,
        1 as line,
        'settlement month (Q29''s labels): least-squares slope of the signed carbon error on under-delivery, gCO2/kWh per GW (mean_signed_error: actual minus stored forecast, gCO2/kWh; positive: dirtier)' as item,
        null::integer as fifth,
        month_labels.month_label as stratum,
        month_observed.half_hours,
        month_observed.days,
        month_observed.first_date,
        month_observed.last_date,
        round(month_observed.under_delivery_from_mwh, 6) as under_delivery_from_mwh,
        round(month_observed.under_delivery_to_mwh, 6) as under_delivery_to_mwh,
        round(month_draw_stats.slope_per_gw, 6) as value,
        case when month_intervals.usable_draws >= 900 then round(month_intervals.interval_low::numeric, 6) end
            as interval_low,
        case when month_intervals.usable_draws >= 900 then round(month_intervals.interval_high::numeric, 6) end
            as interval_high,
        month_intervals.usable_draws,
        round(month_observed.mean_signed_error, 6) as mean_signed_error,
        null::bigint as cells,
        case when month_intervals.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
            as result
    from month_labels
    left join month_observed
        on month_observed.month_label = month_labels.month_label
    left join month_draw_stats
        on month_draw_stats.draw = 0
        and month_draw_stats.month_label = month_labels.month_label
    left join month_intervals
        on month_intervals.month_label = month_labels.month_label
),

-- One row each even when the population is empty.
pooled_rows as (
    select
        4 as section,
        1 as line,
        'within-cell slope: each (UTC block x month) cell''s own means removed from the error and the under-delivery, gCO2/kWh per GW (cells: cells holding half-hours)' as item,
        null::integer as fifth,
        null::text as stratum,
        population_summary.half_hours,
        population_summary.days,
        population_summary.first_date,
        population_summary.last_date,
        null::numeric as under_delivery_from_mwh,
        null::numeric as under_delivery_to_mwh,
        round(observed.within_cell_slope_per_gw, 6) as value,
        case when within_cell_interval.usable_draws >= 900 then round(within_cell_interval.interval_low::numeric, 6) end
            as interval_low,
        case when within_cell_interval.usable_draws >= 900 then round(within_cell_interval.interval_high::numeric, 6) end
            as interval_high,
        within_cell_interval.usable_draws,
        round(population_summary.mean_signed_error, 6) as mean_signed_error,
        observed.cells,
        case when within_cell_interval.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
            as result
    from population_summary
    cross join within_cell_interval
    left join pooled_draw_stats as observed
        on observed.draw = 0

    union all

    select 4, 2, 'pooled slope on the same rows, no strata (as q28_reverse_exploratory.sql section 3 line 2), gCO2/kWh per GW (GW = MWh per half-hour x 2 / 1000)',
        null, null, population_summary.half_hours, population_summary.days,
        population_summary.first_date, population_summary.last_date, null, null,
        round(observed.pooled_slope_per_gw, 6),
        case when pooled_interval.usable_draws >= 900 then round(pooled_interval.interval_low::numeric, 6) end,
        case when pooled_interval.usable_draws >= 900 then round(pooled_interval.interval_high::numeric, 6) end,
        pooled_interval.usable_draws,
        round(population_summary.mean_signed_error, 6),
        observed.cells,
        case when pooled_interval.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
    from population_summary
    cross join pooled_interval
    left join pooled_draw_stats as observed
        on observed.draw = 0

    union all

    select 4, 3, 'within-cell slope check: regr_slope in double precision on the cell-demeaned population, g/kWh per GW',
        null, null, null, null, null, null, null, null,
        round(float_slope_per_gw::numeric, 6), null, null, null, null, null, null
    from within_cell_float_check

    union all

    select 4, 4, 'within-cell slope minus pooled slope, per draw on the same resampled days, gCO2/kWh per GW (negative: less slope within the cells)',
        null, null, population_summary.half_hours, population_summary.days,
        population_summary.first_date, population_summary.last_date, null, null,
        round(observed.within_cell_slope_per_gw - observed.pooled_slope_per_gw, 6),
        case when within_minus_pooled_interval.usable_draws >= 900
            then round(within_minus_pooled_interval.interval_low::numeric, 6) end,
        case when within_minus_pooled_interval.usable_draws >= 900
            then round(within_minus_pooled_interval.interval_high::numeric, 6) end,
        within_minus_pooled_interval.usable_draws,
        null, observed.cells,
        case when within_minus_pooled_interval.usable_draws >= 900 then 'interval available' else 'interval unavailable' end
    from population_summary
    cross join within_minus_pooled_interval
    left join pooled_draw_stats as observed
        on observed.draw = 0
),

all_rows as (
    select * from check_rows
    union all
    select * from block_rows
    union all
    select * from month_rows
    union all
    select * from pooled_rows
)

select
    section,
    line,
    item,
    fifth,
    stratum,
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
    mean_signed_error,
    cells,
    result
from all_rows
order by section, line, fifth, stratum
