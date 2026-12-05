-- Wind under-delivery against the carbon forecast and the carbon actual, on
-- Q28's half-hours (settlement dates 22 August 2025 to 16 August 2026).
-- Publication copy of the query run by hand on 24 November 2026. Comments and the
-- row labels it emits are reworded for publication; no logic is changed.
-- Output: q28_wind_under_delivery_cut.csv, without its status row (section 1
-- line 1).
-- EXPLORATORY: chosen on 23 November 2026; association only; a further look
-- at a window already seen.
--
-- One read-only SELECT against gridskew_prod, schema dbt_dev. The runner
-- supplies the read-only transaction.
--
-- Population: Q28's rules, rebuilt as q28_reverse_exploratory.sql rebuilds them. The
-- append-only inputs (carbon outturn, INDO, NDF, registry extract) are cut at
-- Q28's read (2026-10-26 11:21:39 UTC). int_shortfall_by_unit_period holds
-- only its current values, so the shortfall is as held at this read, not at
-- Q28's; section 1 counts what has moved. FUELHH wind is not cut: it was first
-- captured after Q28's read, and its first publication does not change.
--
-- Measures, per half-hour, over the cohort's determinable unit-periods:
-- wind_positive (sum of the positive part of unexplained_shortfall_mwh over
-- WIND units), wind_net (the plain sum), gas_positive and gas_net (the same
-- over CCGT and OCGT units, the seed's gas_turbine group).
--
-- Planned output: the sum of expected_mwh over the same unit-periods, for
-- wind and for gas. Metered output is roughly planned output minus the
-- shortfall, so holding metered wind fixed cancels the thing measured; the
-- slopes that hold planned output fixed (as a second regressor, and in
-- fifths and twentieths) are the ones that can show an effect on the carbon
-- actual. The headline is the second-regressor slope within (UTC block x
-- month) cells; the twentieths are its check that needs no straight line.
--
-- Intervals: Q28's day-block bootstrap, 1,000 draws, seed 20261025, the picks
-- copied unchanged from q28_reverse_exploratory.sql; fifths of each measure are
-- recomputed in each draw with Q28's tie key; 90 percent percentile intervals;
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

-- int_carbon_outturn__latest as at Q28's read: the latest capture holding an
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
        actual,
        forecast_final,
        actual - forecast_final as error_api_final
    from carbon_outturn_at_read
    where forecast_final is not null
),

-- int_demand_error_by_period as at Q28's read. Q28 needs only whether the
-- error exists; it is null without a forecast, so the join is inner. The
-- first INDO issue is also the demand behind the yardstick in section 6.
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
        first_outturn_at_read.demand_mw as first_outturn_demand_mw,
        first_outturn_at_read.demand_mw - last_forecast_at_read.demand_mw as demand_error_final_mw
    from first_outturn_at_read
    inner join last_forecast_at_read
        on first_outturn_at_read.start_time = last_forecast_at_read.start_time
),

-- Metered wind level: the first FUELHH WIND publication of the half-hour, as
-- int_wind_error_by_period takes it (read from staging so no WINDFOR join runs).
first_wind_outturn as (
    select distinct on (start_time)
        start_time,
        generation_mw
    from "gridskew_prod"."dbt_dev"."stg_elexon__fuelhh"
    where fuel_type = 'WIND'
        and start_time >= timestamptz '2025-08-21 00:00:00+00'
        and start_time < timestamptz '2026-08-18 00:00:00+00'
    order by start_time asc, publish_time asc
),

-- int_elexon__bm_unit_cohort as at Q28's read: the units with a published
-- fuel type in the latest registry extract stored by then, one row per unit.
registry_extract_at_read as (
    select
        extract_id,
        retrieved_at
    from "gridskew_prod"."dbt_dev"."stg_elexon__bm_units_extracts"
    where retrieved_at <= timestamptz '2026-10-26 11:21:39+00'
    order by retrieved_at desc, extract_id desc
    limit 1
),

-- Not materialized, so the shortfall join is planned against the registry
-- read directly, as in the earlier cuts.
cohort_at_read as not materialized (
    select
        registry.national_grid_bm_unit,
        max(registry.fuel_type) as fuel_type,
        count(distinct registry.fuel_type) as fuel_types
    from "gridskew_prod"."dbt_dev"."stg_elexon__bm_units" as registry
    inner join registry_extract_at_read
        on registry.extract_id = registry_extract_at_read.extract_id
    where registry.fuel_type is not null
    group by registry.national_grid_bm_unit
),

-- Every cohort unit-period of the window. A measured unit-period is
-- determinable with a shortfall; only those feed the measures, the planned
-- output and the counts, so the values kept for them are null elsewhere
-- (the positive part too: greatest() alone would turn a null into 0). A
-- unit-period with an expected value but no shortfall (no usable metered
-- value) is left out of both and counted apart.
cohort_unit_periods as (
    select
        shortfall.period_start_utc as period_start,
        coalesce(shortfall.metered_run_code, 'none') as metered_run_code,
        measured.shortfall_mwh,
        case when measured.shortfall_mwh is not null then greatest(measured.shortfall_mwh, 0) end
            as positive_mwh,
        measured.expected_mwh,
        case when measured.shortfall_mwh is null then shortfall.expected_mwh end
            as expected_not_measured_mwh,
        cohort_at_read.fuel_type = 'WIND' as is_wind,
        cohort_at_read.fuel_type in ('CCGT', 'OCGT') as is_gas,
        shortfall.last_captured_at > timestamptz '2026-10-26 11:21:39+00' as captured_after_read,
        (cohort_at_read.fuel_type = 'WIND' and shortfall.fuel_group is distinct from 'wind')
            or (
                cohort_at_read.fuel_type in ('CCGT', 'OCGT')
                and shortfall.fuel_group is distinct from 'gas_turbine'
            ) as stored_fuel_group_differs
    from "gridskew_prod"."dbt_dev"."int_shortfall_by_unit_period" as shortfall
    inner join cohort_at_read
        on shortfall.national_grid_bm_unit = cohort_at_read.national_grid_bm_unit
    cross join lateral (
        select
            case
                when shortfall.determinability = 'determinable'
                    then shortfall.unexplained_shortfall_mwh
            end as shortfall_mwh,
            case
                when shortfall.determinability = 'determinable'
                    and shortfall.unexplained_shortfall_mwh is not null
                    then shortfall.expected_mwh
            end as expected_mwh
    ) as measured
    where shortfall.settlement_date between date '2025-08-22' and date '2026-08-16'
),

-- One scan of the shortfall table: per half-hour and settlement run, so the
-- runs held can be counted without a second read. count(shortfall_mwh)
-- counts measured unit-periods only.
cohort_shortfall_by_run as (
    select
        period_start,
        metered_run_code,
        sum(positive_mwh) as positive_shortfall_mwh,
        sum(positive_mwh) filter (where is_wind) as wind_positive_mwh,
        sum(shortfall_mwh) filter (where is_wind) as wind_net_mwh,
        sum(positive_mwh) filter (where is_gas) as gas_positive_mwh,
        sum(shortfall_mwh) filter (where is_gas) as gas_net_mwh,
        sum(expected_mwh) filter (where is_wind) as wind_planned_mwh,
        sum(expected_mwh) filter (where is_gas) as gas_planned_mwh,
        count(shortfall_mwh) as unit_periods,
        count(shortfall_mwh) filter (where is_wind) as wind_unit_periods,
        count(shortfall_mwh) filter (where is_gas) as gas_unit_periods,
        count(expected_not_measured_mwh) filter (where is_wind) as wind_unit_periods_not_measured,
        count(expected_not_measured_mwh) filter (where is_gas) as gas_unit_periods_not_measured,
        sum(expected_not_measured_mwh) filter (where is_wind) as wind_expected_not_measured_mwh,
        sum(expected_not_measured_mwh) filter (where is_gas) as gas_expected_not_measured_mwh,
        count(shortfall_mwh) filter (where captured_after_read) as unit_periods_captured_after_read,
        count(shortfall_mwh) filter (where captured_after_read and is_wind)
            as wind_unit_periods_captured_after_read,
        count(shortfall_mwh) filter (where captured_after_read and is_gas)
            as gas_unit_periods_captured_after_read,
        count(shortfall_mwh) filter (where stored_fuel_group_differs)
            as unit_periods_stored_fuel_group_differs
    from cohort_unit_periods
    group by period_start, metered_run_code
),

-- A half-hour with no measured wind (or gas) unit-period has sums over no
-- units: 0 MWh short and 0 MWh planned. Section 1 counts such half-hours. A
-- half-hour with no measured unit-period of any fuel has no
-- positive_shortfall_mwh and is not in the population.
cohort_shortfall as (
    select
        period_start,
        sum(positive_shortfall_mwh) as positive_shortfall_mwh,
        coalesce(sum(wind_positive_mwh), 0) as wind_positive_mwh,
        coalesce(sum(wind_net_mwh), 0) as wind_net_mwh,
        coalesce(sum(gas_positive_mwh), 0) as gas_positive_mwh,
        coalesce(sum(gas_net_mwh), 0) as gas_net_mwh,
        coalesce(sum(wind_planned_mwh), 0) as wind_planned_mwh,
        coalesce(sum(gas_planned_mwh), 0) as gas_planned_mwh,
        sum(wind_unit_periods) as wind_unit_periods,
        sum(gas_unit_periods) as gas_unit_periods,
        sum(wind_unit_periods_not_measured) as wind_unit_periods_not_measured,
        sum(gas_unit_periods_not_measured) as gas_unit_periods_not_measured,
        coalesce(sum(wind_expected_not_measured_mwh), 0) as wind_expected_not_measured_mwh,
        coalesce(sum(gas_expected_not_measured_mwh), 0) as gas_expected_not_measured_mwh,
        sum(unit_periods_captured_after_read) as unit_periods_captured_after_read,
        sum(wind_unit_periods_captured_after_read) as wind_unit_periods_captured_after_read,
        sum(gas_unit_periods_captured_after_read) as gas_unit_periods_captured_after_read,
        sum(unit_periods_stored_fuel_group_differs) as unit_periods_stored_fuel_group_differs
    from cohort_shortfall_by_run
    group by period_start
),

window_inputs as (
    select
        window_half_hours.settlement_date,
        window_half_hours.period_start,
        carbon_errors.actual,
        carbon_errors.forecast_final,
        carbon_errors.error_api_final,
        demand_errors.first_outturn_demand_mw,
        first_wind_outturn.generation_mw as wind_outturn_mw,
        cohort_shortfall.positive_shortfall_mwh,
        cohort_shortfall.wind_positive_mwh,
        cohort_shortfall.wind_net_mwh,
        cohort_shortfall.gas_positive_mwh,
        cohort_shortfall.gas_net_mwh,
        cohort_shortfall.wind_planned_mwh,
        cohort_shortfall.gas_planned_mwh,
        cohort_shortfall.wind_unit_periods,
        cohort_shortfall.gas_unit_periods,
        cohort_shortfall.wind_unit_periods_not_measured,
        cohort_shortfall.gas_unit_periods_not_measured,
        cohort_shortfall.wind_expected_not_measured_mwh,
        cohort_shortfall.gas_expected_not_measured_mwh,
        cohort_shortfall.unit_periods_captured_after_read,
        cohort_shortfall.wind_unit_periods_captured_after_read,
        cohort_shortfall.gas_unit_periods_captured_after_read,
        cohort_shortfall.unit_periods_stored_fuel_group_differs,
        carbon_errors.error_api_final is not null
            and demand_errors.demand_error_final_mw is not null
            and cohort_shortfall.positive_shortfall_mwh is not null as has_all_three
    from window_half_hours
    left join carbon_errors
        on window_half_hours.period_start = carbon_errors.period_start
    left join demand_errors
        on window_half_hours.period_start = demand_errors.period_start
    left join first_wind_outturn
        on window_half_hours.period_start = first_wind_outturn.start_time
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
-- pick 0); here it orders the rebuilt Q28 quintiles and the tie count in
-- section 1.
population as (
    select
        window_inputs.settlement_date,
        window_inputs.period_start,
        window_inputs.actual,
        window_inputs.forecast_final,
        window_inputs.error_api_final,
        window_inputs.first_outturn_demand_mw,
        window_inputs.wind_outturn_mw,
        window_inputs.positive_shortfall_mwh,
        window_inputs.wind_positive_mwh,
        window_inputs.wind_net_mwh,
        window_inputs.gas_positive_mwh,
        window_inputs.gas_net_mwh,
        window_inputs.wind_planned_mwh,
        window_inputs.gas_planned_mwh,
        window_inputs.wind_unit_periods,
        window_inputs.gas_unit_periods,
        window_inputs.wind_unit_periods_not_measured,
        window_inputs.gas_unit_periods_not_measured,
        window_inputs.wind_expected_not_measured_mwh,
        window_inputs.gas_expected_not_measured_mwh,
        window_inputs.unit_periods_captured_after_read,
        window_inputs.wind_unit_periods_captured_after_read,
        window_inputs.gas_unit_periods_captured_after_read,
        window_inputs.unit_periods_stored_fuel_group_differs,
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

-- Each population half-hour with its settlement month (Q29's join), its UTC
-- block (Q29's case), each measure and each fuel's planned output as mean
-- power over the half-hour in GW (MWh x 2 / 1000), and three fifths set once
-- on the observed population, fifth 1 the least, ties by period start as in
-- the wind-level counts on the results page: of metered wind level
-- (over the half-hours that hold one, ranked apart from those that do not),
-- of planned wind output and of planned gas output; and twentieths of each
-- planned output, set the same way.
population_strata as (
    select
        population.settlement_date,
        population.period_start,
        population.day_number,
        population.actual,
        population.forecast_final,
        population.error_api_final,
        population.wind_positive_mwh * 0.002 as wind_positive_gw,
        population.wind_net_mwh * 0.002 as wind_net_gw,
        population.gas_positive_mwh * 0.002 as gas_positive_gw,
        population.gas_net_mwh * 0.002 as gas_net_gw,
        population.wind_planned_mwh * 0.002 as wind_planned_gw,
        population.gas_planned_mwh * 0.002 as gas_planned_gw,
        population.wind_outturn_mw,
        case
            when population.wind_outturn_mw is not null
                then ntile(5) over (
                    partition by population.wind_outturn_mw is not null
                    order by population.wind_outturn_mw, population.period_start
                )
        end as wind_level_fifth,
        ntile(5) over (
            order by population.wind_planned_mwh, population.period_start
        ) as wind_planned_fifth,
        ntile(5) over (
            order by population.gas_planned_mwh, population.period_start
        ) as gas_planned_fifth,
        ntile(20) over (
            order by population.wind_planned_mwh, population.period_start
        ) as wind_planned_twentieth,
        ntile(20) over (
            order by population.gas_planned_mwh, population.period_start
        ) as gas_planned_twentieth,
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

-- The slopes need only sums, and a draw resamples whole days, so the sums are
-- taken once per day and stratum on the population and added up over each
-- draw's days. A half-hour belongs to one stratum of each stratification: its
-- (UTC block x month) cell, its fifth of metered wind, and its fifth and
-- twentieth of each fuel's planned output (plan_fuel says whose; band is
-- the fifth's or twentieth's number). A half-hour with no wind level has no
-- metered-wind stratum. The signed miss is actual minus forecast, so its
-- sums are differences of these.
day_stratum_sums as (
    select
        population_strata.day_number,
        strata.stratification,
        strata.plan_fuel,
        strata.stratum,
        strata.band,
        count(*) as half_hours,
        sum(actual) as sum_actual,
        sum(forecast_final) as sum_forecast,
        sum(wind_planned_gw) as sum_wind_planned,
        sum(wind_planned_gw * wind_planned_gw) as sum_wind_planned_squared,
        sum(wind_planned_gw * actual) as sum_wind_planned_actual,
        sum(wind_planned_gw * forecast_final) as sum_wind_planned_forecast,
        sum(gas_planned_gw) as sum_gas_planned,
        sum(gas_planned_gw * gas_planned_gw) as sum_gas_planned_squared,
        sum(gas_planned_gw * actual) as sum_gas_planned_actual,
        sum(gas_planned_gw * forecast_final) as sum_gas_planned_forecast,
        sum(wind_positive_gw) as sum_wind_positive,
        sum(wind_positive_gw * wind_positive_gw) as sum_wind_positive_squared,
        sum(wind_positive_gw * actual) as sum_wind_positive_actual,
        sum(wind_positive_gw * forecast_final) as sum_wind_positive_forecast,
        sum(wind_positive_gw * wind_planned_gw) as sum_wind_positive_planned,
        sum(wind_net_gw) as sum_wind_net,
        sum(wind_net_gw * wind_net_gw) as sum_wind_net_squared,
        sum(wind_net_gw * actual) as sum_wind_net_actual,
        sum(wind_net_gw * forecast_final) as sum_wind_net_forecast,
        sum(wind_net_gw * wind_planned_gw) as sum_wind_net_planned,
        sum(gas_positive_gw) as sum_gas_positive,
        sum(gas_positive_gw * gas_positive_gw) as sum_gas_positive_squared,
        sum(gas_positive_gw * actual) as sum_gas_positive_actual,
        sum(gas_positive_gw * forecast_final) as sum_gas_positive_forecast,
        sum(gas_positive_gw * gas_planned_gw) as sum_gas_positive_planned,
        sum(gas_net_gw) as sum_gas_net,
        sum(gas_net_gw * gas_net_gw) as sum_gas_net_squared,
        sum(gas_net_gw * actual) as sum_gas_net_actual,
        sum(gas_net_gw * forecast_final) as sum_gas_net_forecast,
        sum(gas_net_gw * gas_planned_gw) as sum_gas_net_planned
    from population_strata
    cross join lateral (
        values
            ('block_month', null, utc_block || ' x ' || month_label, null::integer),
            ('metered_wind_fifth', null, wind_level_fifth::text, wind_level_fifth),
            ('planned_fifth', 'wind', wind_planned_fifth::text, wind_planned_fifth),
            ('planned_fifth', 'gas', gas_planned_fifth::text, gas_planned_fifth),
            ('planned_twentieth', 'wind', wind_planned_twentieth::text, wind_planned_twentieth),
            ('planned_twentieth', 'gas', gas_planned_twentieth::text, gas_planned_twentieth)
    ) as strata (stratification, plan_fuel, stratum, band)
    where strata.stratum is not null
    group by
        population_strata.day_number,
        strata.stratification,
        strata.plan_fuel,
        strata.stratum,
        strata.band
),

-- Draw 0 is the population itself: every matched day once. Draws 1 to 1,000
-- take the picked days, a day as often as it was picked.
draw_days as (
    select
        0 as draw,
        day_number
    from matched_days

    union all

    select
        draw,
        day_number
    from picks
),

stratum_draw_sums as (
    select
        draw_days.draw,
        day_stratum_sums.stratification,
        day_stratum_sums.plan_fuel,
        day_stratum_sums.stratum,
        day_stratum_sums.band,
        sum(half_hours) as half_hours,
        sum(sum_actual) as sum_actual,
        sum(sum_forecast) as sum_forecast,
        sum(sum_wind_planned) as sum_wind_planned,
        sum(sum_wind_planned_squared) as sum_wind_planned_squared,
        sum(sum_wind_planned_actual) as sum_wind_planned_actual,
        sum(sum_wind_planned_forecast) as sum_wind_planned_forecast,
        sum(sum_gas_planned) as sum_gas_planned,
        sum(sum_gas_planned_squared) as sum_gas_planned_squared,
        sum(sum_gas_planned_actual) as sum_gas_planned_actual,
        sum(sum_gas_planned_forecast) as sum_gas_planned_forecast,
        sum(sum_wind_positive) as sum_wind_positive,
        sum(sum_wind_positive_squared) as sum_wind_positive_squared,
        sum(sum_wind_positive_actual) as sum_wind_positive_actual,
        sum(sum_wind_positive_forecast) as sum_wind_positive_forecast,
        sum(sum_wind_positive_planned) as sum_wind_positive_planned,
        sum(sum_wind_net) as sum_wind_net,
        sum(sum_wind_net_squared) as sum_wind_net_squared,
        sum(sum_wind_net_actual) as sum_wind_net_actual,
        sum(sum_wind_net_forecast) as sum_wind_net_forecast,
        sum(sum_wind_net_planned) as sum_wind_net_planned,
        sum(sum_gas_positive) as sum_gas_positive,
        sum(sum_gas_positive_squared) as sum_gas_positive_squared,
        sum(sum_gas_positive_actual) as sum_gas_positive_actual,
        sum(sum_gas_positive_forecast) as sum_gas_positive_forecast,
        sum(sum_gas_positive_planned) as sum_gas_positive_planned,
        sum(sum_gas_net) as sum_gas_net,
        sum(sum_gas_net_squared) as sum_gas_net_squared,
        sum(sum_gas_net_actual) as sum_gas_net_actual,
        sum(sum_gas_net_forecast) as sum_gas_net_forecast,
        sum(sum_gas_net_planned) as sum_gas_net_planned
    from draw_days
    inner join day_stratum_sums
        on draw_days.day_number = day_stratum_sums.day_number
    group by
        draw_days.draw,
        day_stratum_sums.stratification,
        day_stratum_sums.plan_fuel,
        day_stratum_sums.stratum,
        day_stratum_sums.band
),

-- One row per draw, stratum, measure and outcome. x is the measure, y the
-- outcome, p the planned output of the measure's own fuel: n, Sx, Sxx, Sy,
-- Sxy, Sp, Spp, Sxp, Spy. A measure takes the planned-output strata of its
-- own fuel only.
stratum_terms as (
    select
        stratum_draw_sums.draw,
        stratum_draw_sums.stratification,
        stratum_draw_sums.stratum,
        stratum_draw_sums.band,
        measure_sums.measure,
        outcome_sums.outcome,
        stratum_draw_sums.half_hours,
        measure_sums.sum_x,
        measure_sums.sum_xx,
        outcome_sums.sum_y,
        outcome_sums.sum_xy,
        measure_sums.sum_p,
        measure_sums.sum_pp,
        measure_sums.sum_xp,
        outcome_sums.sum_py
    from stratum_draw_sums
    cross join lateral (
        values
            (
                'wind_positive', 'wind',
                sum_wind_positive, sum_wind_positive_squared,
                sum_wind_positive_actual, sum_wind_positive_forecast,
                sum_wind_planned, sum_wind_planned_squared, sum_wind_positive_planned,
                sum_wind_planned_actual, sum_wind_planned_forecast
            ),
            (
                'wind_net', 'wind',
                sum_wind_net, sum_wind_net_squared,
                sum_wind_net_actual, sum_wind_net_forecast,
                sum_wind_planned, sum_wind_planned_squared, sum_wind_net_planned,
                sum_wind_planned_actual, sum_wind_planned_forecast
            ),
            (
                'gas_positive', 'gas',
                sum_gas_positive, sum_gas_positive_squared,
                sum_gas_positive_actual, sum_gas_positive_forecast,
                sum_gas_planned, sum_gas_planned_squared, sum_gas_positive_planned,
                sum_gas_planned_actual, sum_gas_planned_forecast
            ),
            (
                'gas_net', 'gas',
                sum_gas_net, sum_gas_net_squared,
                sum_gas_net_actual, sum_gas_net_forecast,
                sum_gas_planned, sum_gas_planned_squared, sum_gas_net_planned,
                sum_gas_planned_actual, sum_gas_planned_forecast
            )
    ) as measure_sums (
        measure, fuel,
        sum_x, sum_xx, sum_x_actual, sum_x_forecast,
        sum_p, sum_pp, sum_xp, sum_p_actual, sum_p_forecast
    )
    cross join lateral (
        values
            (
                'actual', stratum_draw_sums.sum_actual,
                measure_sums.sum_x_actual, measure_sums.sum_p_actual
            ),
            (
                'forecast', stratum_draw_sums.sum_forecast,
                measure_sums.sum_x_forecast, measure_sums.sum_p_forecast
            ),
            (
                'signed_miss',
                stratum_draw_sums.sum_actual - stratum_draw_sums.sum_forecast,
                measure_sums.sum_x_actual - measure_sums.sum_x_forecast,
                measure_sums.sum_p_actual - measure_sums.sum_p_forecast
            )
    ) as outcome_sums (outcome, sum_y, sum_xy, sum_py)
    where stratum_draw_sums.plan_fuel is null
        or stratum_draw_sums.plan_fuel = measure_sums.fuel
),

-- Inside one stratum: the least-squares slope of y on x, exact in numeric,
-- (n Sxy - Sx Sy) / (n Sxx - Sx^2); and the sums of squares and products
-- with the stratum's own means taken off (Sxy - Sx Sy / n, and so on).
stratum_slopes as (
    select
        draw,
        stratification,
        band,
        measure,
        outcome,
        half_hours,
        sum_x,
        sum_xx,
        sum_y,
        sum_xy,
        sum_p,
        sum_pp,
        sum_xp,
        sum_py,
        (half_hours * sum_xy - sum_x * sum_y)
            / nullif(half_hours * sum_xx - sum_x * sum_x, 0) as slope_per_gw,
        sum_xx - sum_x * sum_x / half_hours as own_xx,
        sum_xy - sum_x * sum_y / half_hours as own_xy,
        sum_pp - sum_p * sum_p / half_hours as own_pp,
        sum_xp - sum_x * sum_p / half_hours as own_xp,
        sum_py - sum_p * sum_y / half_hours as own_py
    from stratum_terms
),

stratification_draw_sums as (
    select
        draw,
        stratification,
        measure,
        outcome,
        count(*) as strata,
        count(slope_per_gw) as strata_with_slope,
        sum(half_hours) as half_hours,
        sum(half_hours * slope_per_gw) as sum_weighted_slope,
        sum(sum_x) as sum_x,
        sum(sum_xx) as sum_xx,
        sum(sum_y) as sum_y,
        sum(sum_xy) as sum_xy,
        sum(sum_p) as sum_p,
        sum(sum_pp) as sum_pp,
        sum(sum_xp) as sum_xp,
        sum(sum_py) as sum_py,
        sum(own_xx) as within_xx,
        sum(own_xy) as within_xy,
        sum(own_pp) as within_pp,
        sum(own_xp) as within_xp,
        sum(own_py) as within_py
    from stratum_slopes
    group by draw, stratification, measure, outcome
),

-- Across the strata of one stratification, per draw:
-- pooled slope, (n Sxy - Sx Sy) / (n Sxx - Sx^2);
-- within slope, each stratum's own means removed, as q28_reverse_strata_exploratory.sql:
-- sum of (Sxy - Sx Sy / n) / sum of (Sxx - Sx^2 / n);
-- size-weighted slope, the strata's slopes averaged by their half-hours (no
-- value if a stratum has no slope);
-- partial slope of y on x with planned output p as a second regressor,
-- (Cxy Cpp - Cpy Cxp) / (Cxx Cpp - Cxp^2), where C is n S.. - S. S. for the
-- pooled form and the sum of the strata's own-means-removed terms for the
-- within form. A draw whose denominator is 0 has no value.
stratification_draw_slopes as (
    select
        stratification_draw_sums.draw,
        stratification_draw_sums.stratification,
        stratification_draw_sums.measure,
        stratification_draw_sums.outcome,
        stratification_draw_sums.strata,
        stratification_draw_sums.half_hours,
        pooled.pooled_xy / nullif(pooled.pooled_xx, 0) as pooled_slope_per_gw,
        stratification_draw_sums.within_xy
            / nullif(stratification_draw_sums.within_xx, 0) as within_slope_per_gw,
        case
            when stratification_draw_sums.strata_with_slope = stratification_draw_sums.strata
                then stratification_draw_sums.sum_weighted_slope / stratification_draw_sums.half_hours
        end as size_weighted_slope_per_gw,
        (pooled.pooled_xy * pooled.pooled_pp - pooled.pooled_py * pooled.pooled_xp)
            / nullif(
                pooled.pooled_xx * pooled.pooled_pp - pooled.pooled_xp * pooled.pooled_xp, 0
            ) as pooled_partial_slope_per_gw,
        (
            stratification_draw_sums.within_xy * stratification_draw_sums.within_pp
            - stratification_draw_sums.within_py * stratification_draw_sums.within_xp
        ) / nullif(
            stratification_draw_sums.within_xx * stratification_draw_sums.within_pp
            - stratification_draw_sums.within_xp * stratification_draw_sums.within_xp,
            0
        ) as within_partial_slope_per_gw
    from stratification_draw_sums
    cross join lateral (
        select
            half_hours * sum_xx - sum_x * sum_x as pooled_xx,
            half_hours * sum_xy - sum_x * sum_y as pooled_xy,
            half_hours * sum_pp - sum_p * sum_p as pooled_pp,
            half_hours * sum_xp - sum_x * sum_p as pooled_xp,
            half_hours * sum_py - sum_p * sum_y as pooled_py
    ) as pooled
),

-- The sample rows, for the fifths of each measure only: draw 0 is the
-- population itself; draws 1 to 1,000 resample it by day.
samples as (
    select
        0 as draw,
        0 as pick,
        period_start,
        actual,
        forecast_final,
        wind_positive_gw,
        wind_net_gw,
        gas_positive_gw,
        gas_net_gw
    from population_strata

    union all

    select
        picks.draw,
        picks.pick,
        population_strata.period_start,
        population_strata.actual,
        population_strata.forecast_final,
        population_strata.wind_positive_gw,
        population_strata.wind_net_gw,
        population_strata.gas_positive_gw,
        population_strata.gas_net_gw
    from picks
    inner join population_strata
        on picks.day_number = population_strata.day_number
),

-- Fifths of each measure, recomputed in every draw. tie_order
-- is Q28's tie key (md5 of seed, draw, pick and epoch); for draw 0 and pick 0
-- it equals observed_tie_order.
sample_tie_orders as (
    select
        draw,
        pick,
        period_start,
        actual,
        forecast_final,
        wind_positive_gw,
        wind_net_gw,
        gas_positive_gw,
        gas_net_gw,
        ('x' || substr(md5('20261025:' || draw || ':' || pick || ':'
            || extract(epoch from period_start)::bigint), 1, 8))::bit(32)::bigint as tie_order
    from samples
),

sample_fifths as (
    select
        draw,
        actual,
        forecast_final,
        wind_positive_gw,
        wind_net_gw,
        gas_positive_gw,
        gas_net_gw,
        ntile(5) over (
            partition by draw
            order by wind_positive_gw, tie_order, period_start, pick
        ) as wind_positive_fifth,
        ntile(5) over (
            partition by draw
            order by wind_net_gw, tie_order, period_start, pick
        ) as wind_net_fifth,
        ntile(5) over (
            partition by draw
            order by gas_positive_gw, tie_order, period_start, pick
        ) as gas_positive_fifth,
        ntile(5) over (
            partition by draw
            order by gas_net_gw, tie_order, period_start, pick
        ) as gas_net_fifth
    from sample_tie_orders
),

-- One pass over the ranked sample rows: at most 625 combinations of the four
-- fifths per draw. Each measure's own fifths are summed from them below.
fifth_combination_sums as (
    select
        draw,
        wind_positive_fifth,
        wind_net_fifth,
        gas_positive_fifth,
        gas_net_fifth,
        count(*) as half_hours,
        sum(actual) as sum_actual,
        sum(forecast_final) as sum_forecast,
        sum(abs(actual - forecast_final)) as sum_abs_miss,
        count(*) filter (where actual - forecast_final > 0) as half_hours_dirtier,
        count(*) filter (where actual - forecast_final = 0) as half_hours_equal,
        min(wind_positive_gw) as min_wind_positive_gw,
        max(wind_positive_gw) as max_wind_positive_gw,
        min(wind_net_gw) as min_wind_net_gw,
        max(wind_net_gw) as max_wind_net_gw,
        min(gas_positive_gw) as min_gas_positive_gw,
        max(gas_positive_gw) as max_gas_positive_gw,
        min(gas_net_gw) as min_gas_net_gw,
        max(gas_net_gw) as max_gas_net_gw
    from sample_fifths
    group by draw, wind_positive_fifth, wind_net_fifth, gas_positive_fifth, gas_net_fifth
),

fifth_sums as (
    select
        fifth_combination_sums.draw,
        measure_fifths.measure,
        measure_fifths.fifth,
        sum(fifth_combination_sums.half_hours) as half_hours,
        sum(fifth_combination_sums.sum_actual) as sum_actual,
        sum(fifth_combination_sums.sum_forecast) as sum_forecast,
        sum(fifth_combination_sums.sum_abs_miss) as sum_abs_miss,
        sum(fifth_combination_sums.half_hours_dirtier) as half_hours_dirtier,
        sum(fifth_combination_sums.half_hours_equal) as half_hours_equal,
        min(measure_fifths.min_gw) as min_gw,
        max(measure_fifths.max_gw) as max_gw
    from fifth_combination_sums
    cross join lateral (
        values
            ('wind_positive', wind_positive_fifth, min_wind_positive_gw, max_wind_positive_gw),
            ('wind_net', wind_net_fifth, min_wind_net_gw, max_wind_net_gw),
            ('gas_positive', gas_positive_fifth, min_gas_positive_gw, max_gas_positive_gw),
            ('gas_net', gas_net_fifth, min_gas_net_gw, max_gas_net_gw)
    ) as measure_fifths (measure, fifth, min_gw, max_gw)
    group by fifth_combination_sums.draw, measure_fifths.measure, measure_fifths.fifth
),

fifth_means as (
    select
        fifth_sums.draw,
        fifth_sums.measure,
        outcome_sums.outcome,
        fifth_sums.fifth,
        fifth_sums.half_hours,
        outcome_sums.sum_y / fifth_sums.half_hours as mean_value
    from fifth_sums
    cross join lateral (
        values
            ('actual', fifth_sums.sum_actual),
            ('forecast', fifth_sums.sum_forecast),
            ('signed_miss', fifth_sums.sum_actual - fifth_sums.sum_forecast)
    ) as outcome_sums (outcome, sum_y)
),

-- Which slope of which stratification is which statistic.
slope_statistics as (
    select stratification, slope_kind, statistic
    from (
        values
            ('block_month', 'pooled', 'pooled_slope'),
            ('block_month', 'within', 'within_block_month_slope'),
            ('block_month', 'within_minus_pooled', 'within_block_month_minus_pooled'),
            ('block_month', 'pooled_partial', 'pooled_partial_slope'),
            ('block_month', 'within_partial', 'within_block_month_partial_slope'),
            ('metered_wind_fifth', 'size_weighted', 'wind_level_size_weighted_slope'),
            ('metered_wind_fifth', 'within', 'within_wind_level_slope'),
            ('metered_wind_fifth', 'pooled', 'pooled_slope_wind_level_rows'),
            ('metered_wind_fifth', 'within_minus_pooled', 'within_wind_level_minus_pooled'),
            ('planned_fifth', 'size_weighted', 'planned_size_weighted_slope'),
            ('planned_fifth', 'within', 'within_planned_slope'),
            ('planned_twentieth', 'within', 'within_planned_twentieth_slope')
    ) as listed (stratification, slope_kind, statistic)
),

fifth_slope_statistics as (
    select stratification, statistic
    from (
        values
            ('metered_wind_fifth', 'wind_level_fifth_slope'),
            ('planned_fifth', 'planned_fifth_slope')
    ) as listed (stratification, statistic)
),

-- Every statistic of every draw, one per row. fifth 0 stands for "no fifth".
draw_statistics as (
    select
        draw,
        'fifth_mean' as statistic,
        measure,
        outcome,
        fifth,
        half_hours,
        mean_value as value
    from fifth_means

    union all

    select
        draw,
        'top_minus_bottom',
        measure,
        outcome,
        0,
        sum(half_hours),
        max(mean_value) filter (where fifth = 5) - max(mean_value) filter (where fifth = 1)
    from fifth_means
    group by draw, measure, outcome

    union all

    select
        stratification_draw_slopes.draw,
        slope_statistics.statistic,
        stratification_draw_slopes.measure,
        stratification_draw_slopes.outcome,
        0,
        stratification_draw_slopes.half_hours,
        case slope_statistics.slope_kind
            when 'pooled' then stratification_draw_slopes.pooled_slope_per_gw
            when 'within' then stratification_draw_slopes.within_slope_per_gw
            when 'within_minus_pooled'
                then stratification_draw_slopes.within_slope_per_gw
                    - stratification_draw_slopes.pooled_slope_per_gw
            when 'size_weighted' then stratification_draw_slopes.size_weighted_slope_per_gw
            when 'pooled_partial' then stratification_draw_slopes.pooled_partial_slope_per_gw
            when 'within_partial' then stratification_draw_slopes.within_partial_slope_per_gw
        end
    from stratification_draw_slopes
    inner join slope_statistics
        on stratification_draw_slopes.stratification = slope_statistics.stratification

    union all

    select
        stratum_slopes.draw,
        fifth_slope_statistics.statistic,
        stratum_slopes.measure,
        stratum_slopes.outcome,
        stratum_slopes.band,
        stratum_slopes.half_hours,
        stratum_slopes.slope_per_gw
    from stratum_slopes
    inner join fifth_slope_statistics
        on stratum_slopes.stratification = fifth_slope_statistics.stratification
),

statistic_intervals as (
    select
        statistic,
        measure,
        outcome,
        fifth,
        count(*) as usable_draws,
        percentile_cont(0.05) within group (order by value) as interval_low,
        percentile_cont(0.95) within group (order by value) as interval_high
    from draw_statistics
    where draw > 0
        and value is not null
    group by statistic, measure, outcome, fifth
),

statistics as (
    select
        observed.statistic,
        observed.measure,
        observed.outcome,
        observed.fifth,
        observed.half_hours,
        observed.value,
        case when statistic_intervals.usable_draws >= 900 then statistic_intervals.interval_low::numeric end
            as interval_low,
        case when statistic_intervals.usable_draws >= 900 then statistic_intervals.interval_high::numeric end
            as interval_high,
        coalesce(statistic_intervals.usable_draws, 0) as usable_draws,
        case
            when statistic_intervals.usable_draws >= 900 then 'interval available'
            else 'interval unavailable'
        end as result
    from draw_statistics as observed
    left join statistic_intervals
        on observed.statistic = statistic_intervals.statistic
        and observed.measure = statistic_intervals.measure
        and observed.outcome = statistic_intervals.outcome
        and observed.fifth = statistic_intervals.fifth
    where observed.draw = 0
),
measures as (
    select measure, measure_order, measure_text
    from (
        values
            ('wind_positive', 1, 'wind under-delivery (positive part, summed over wind units)'),
            ('wind_net', 2, 'net wind shortfall (over-delivery offsets)'),
            ('gas_positive', 3, 'gas under-delivery (positive part, summed over CCGT and OCGT units)'),
            ('gas_net', 4, 'net gas shortfall (over-delivery offsets)')
    ) as listed (measure, measure_order, measure_text)
),

outcomes as (
    select outcome, outcome_order, outcome_text
    from (
        values
            ('actual', 1, 'carbon actual'),
            ('forecast', 2, 'stored carbon forecast'),
            ('signed_miss', 3, 'signed carbon miss (actual minus stored forecast; positive: dirtier)')
    ) as listed (outcome, outcome_order, outcome_text)
),

-- Where each statistic goes in the output, how its row is worded, what
-- section 7 counts it as, and the label its result column carries. Section 5
-- lines 1 to 5 hold metered wind fixed; lines 11, 12 and 15 are the same
-- three figures with planned output held fixed instead, and line 13 is line
-- 12 on twentieths.
statistic_lines as (
    select statistic, section, line, reading_kind, item_text, label
    from (
        values
            (
                'fifth_mean', 2, 1, 'fifth mean',
                'mean of the outcome in one fifth of the measure, gCO2/kWh (fifth 1: least; range: the fifth''s smallest and largest value, MWh)',
                'pooled; high wind drives both columns; not an impact'
            ),
            (
                'top_minus_bottom', 3, 1, 'top-minus-bottom difference',
                'mean of the outcome in the measure''s top fifth minus its bottom fifth, gCO2/kWh',
                'pooled; high wind drives both columns; not an impact'
            ),
            (
                'pooled_slope', 3, 2, 'slope',
                'least-squares slope of the outcome on the measure, gCO2/kWh per GW (GW = MWh per half-hour x 2 / 1000)',
                'pooled; nothing held fixed; not an impact'
            ),
            (
                'pooled_partial_slope', 3, 4, 'partial slope',
                'slope of the outcome on the measure with the fuel''s planned output as a second regressor, gCO2/kWh per GW',
                'planned output held fixed as a second regressor'
            ),
            (
                'within_block_month_slope', 4, 1, 'slope',
                'slope within (UTC block x month) cells, each cell''s own means removed, gCO2/kWh per GW',
                'time of day and month held fixed; planned output not held'
            ),
            (
                'within_block_month_minus_pooled', 4, 2, 'slope difference',
                'within-cell slope minus the pooled slope (section 3 line 2), per draw on the same resampled days, gCO2/kWh per GW',
                'time of day and month held fixed; planned output not held'
            ),
            (
                'within_block_month_partial_slope', 4, 4, 'partial slope',
                'slope within (UTC block x month) cells with the fuel''s planned output as a second regressor, each cell''s own means removed, gCO2/kWh per GW',
                'time of day, month and planned output held fixed'
            ),
            (
                'wind_level_size_weighted_slope', 5, 1, 'slope',
                'the five slopes inside the fifths of metered wind level, averaged by their half-hours, gCO2/kWh per GW',
                'metered wind held fixed: for the miss only; by construction cannot show an effect on the actual'
            ),
            (
                'within_wind_level_slope', 5, 2, 'slope',
                'slope within fifths of metered wind level, each fifth''s own means removed, gCO2/kWh per GW',
                'metered wind held fixed: for the miss only; by construction cannot show an effect on the actual'
            ),
            (
                'pooled_slope_wind_level_rows', 5, 3, 'slope repeated',
                'pooled slope on the half-hours holding a wind level (section 3 line 2 again when all do), gCO2/kWh per GW',
                'pooled; nothing held fixed; not an impact'
            ),
            (
                'within_wind_level_minus_pooled', 5, 4, 'slope difference',
                'within-wind-level slope (line 2) minus the pooled slope (line 3), per draw on the same resampled days, gCO2/kWh per GW',
                'metered wind held fixed: for the miss only; by construction cannot show an effect on the actual'
            ),
            (
                'wind_level_fifth_slope', 5, 5, 'slope',
                'slope inside one fifth of metered wind level (fifth 1: calmest), gCO2/kWh per GW',
                'metered wind held fixed: for the miss only; by construction cannot show an effect on the actual'
            ),
            (
                'planned_size_weighted_slope', 5, 11, 'slope',
                'the five slopes inside the fifths of the fuel''s planned output, averaged by their half-hours, gCO2/kWh per GW',
                'planned output held fixed in fifths'
            ),
            (
                'within_planned_slope', 5, 12, 'slope',
                'slope within fifths of the fuel''s planned output, each fifth''s own means removed, gCO2/kWh per GW',
                'planned output held fixed in fifths'
            ),
            (
                'within_planned_twentieth_slope', 5, 13, 'slope',
                'slope within twentieths of the fuel''s planned output, each twentieth''s own means removed, gCO2/kWh per GW',
                'planned output held fixed in twentieths'
            ),
            (
                'planned_fifth_slope', 5, 15, 'slope',
                'slope inside one fifth of the fuel''s planned output (fifth 1: least planned), gCO2/kWh per GW',
                'planned output held fixed in fifths'
            )
    ) as listed (statistic, section, line, reading_kind, item_text, label)
),

observed_fifth_sums as (
    select
        measure,
        fifth,
        half_hours,
        sum_abs_miss,
        half_hours_dirtier,
        half_hours_equal,
        min_gw,
        max_gw
    from fifth_sums
    where draw = 0
),

-- Sections 2 to 5: one row per statistic read. Section 2 shows the fifths of
-- wind under-delivery only. The headline rows, fixed before the read, are
-- section 4 line 4 for wind under-delivery, for the actual and the miss.
reading_rows as (
    select
        statistic_lines.section,
        statistic_lines.line,
        measures.measure_order,
        outcomes.outcome_order,
        statistic_lines.item_text || '; measure: ' || measures.measure_text
            || '; outcome: ' || outcomes.outcome_text as item,
        statistics.measure,
        statistics.outcome,
        nullif(statistics.fifth, 0) as fifth,
        statistics.half_hours::bigint as half_hours,
        round(observed_fifth_sums.min_gw * 500, 6) as range_from,
        round(observed_fifth_sums.max_gw * 500, 6) as range_to,
        round(statistics.value, 6) as value,
        round(statistics.interval_low, 6) as interval_low,
        round(statistics.interval_high, 6) as interval_high,
        statistics.usable_draws,
        case when statistics.outcome = 'signed_miss'
            then round(observed_fifth_sums.half_hours_dirtier / observed_fifth_sums.half_hours, 6)
        end as share_dirtier,
        case when statistics.outcome = 'signed_miss'
            then round(observed_fifth_sums.half_hours_equal / observed_fifth_sums.half_hours, 6)
        end as share_equal,
        case when statistics.outcome = 'signed_miss'
            then round(observed_fifth_sums.sum_abs_miss / observed_fifth_sums.half_hours, 6)
        end as mean_abs_error,
        case
            when statistics.statistic = 'within_block_month_partial_slope'
                and statistics.measure = 'wind_positive'
                and statistics.outcome in ('actual', 'signed_miss')
                then ''
            else ''
        end || statistic_lines.label || '; ' || statistics.result as result,
        statistic_lines.reading_kind
    from statistics
    inner join statistic_lines
        on statistics.statistic = statistic_lines.statistic
    inner join measures
        on statistics.measure = measures.measure
    inner join outcomes
        on statistics.outcome = outcomes.outcome
    left join observed_fifth_sums
        on statistics.statistic = 'fifth_mean'
        and statistics.measure = observed_fifth_sums.measure
        and statistics.fifth = observed_fifth_sums.fifth
    where statistics.statistic <> 'fifth_mean'
        or statistics.measure = 'wind_positive'
),

population_summary as (
    select
        count(*) as half_hours,
        count(distinct settlement_date) as days,
        min(settlement_date) as first_date,
        max(settlement_date) as last_date,
        min(wind_positive_mwh) as wind_positive_from_mwh,
        max(wind_positive_mwh) as wind_positive_to_mwh,
        avg(actual) as mean_actual,
        avg(forecast_final) as mean_forecast,
        avg(error_api_final) as mean_signed_error,
        avg(abs(error_api_final)) as mean_abs_error,
        avg(case when error_api_final > 0 then 1.0 else 0.0 end) as share_dirtier,
        avg(case when error_api_final = 0 then 1.0 else 0.0 end) as share_equal,
        avg(first_outturn_demand_mw) / 1000 as mean_demand_gw,
        regr_slope(error_api_final::double precision, (positive_shortfall_mwh * 0.002)::double precision)
            as all_fuels_float_slope_per_gw,
        sum(unit_periods_captured_after_read) as unit_periods_captured_after_read,
        sum(wind_unit_periods_captured_after_read) as wind_unit_periods_captured_after_read,
        sum(gas_unit_periods_captured_after_read) as gas_unit_periods_captured_after_read,
        count(*) filter (where unit_periods_captured_after_read > 0) as half_hours_captured_after_read,
        count(*) filter (where wind_unit_periods_captured_after_read > 0) as wind_half_hours_captured_after_read,
        count(*) filter (where gas_unit_periods_captured_after_read > 0) as gas_half_hours_captured_after_read,
        count(*) filter (where wind_unit_periods = 0) as half_hours_without_wind_unit_periods,
        count(*) filter (where gas_unit_periods = 0) as half_hours_without_gas_unit_periods,
        count(*) filter (where wind_positive_mwh = 0) as half_hours_wind_positive_zero,
        count(*) filter (where gas_positive_mwh = 0) as half_hours_gas_positive_zero,
        sum(unit_periods_stored_fuel_group_differs) as unit_periods_stored_fuel_group_differs,
        count(*) filter (where actual <= 0) as half_hours_actual_not_positive,
        count(wind_outturn_mw) as half_hours_with_wind_level,
        avg(wind_outturn_mw) as mean_wind_outturn_mw,
        avg(wind_planned_mwh) * 2 as mean_wind_planned_mw,
        avg(wind_planned_mwh - wind_net_mwh) * 2 as mean_wind_cohort_metered_mw,
        sum(wind_unit_periods_not_measured) as wind_unit_periods_not_measured,
        sum(gas_unit_periods_not_measured) as gas_unit_periods_not_measured,
        sum(wind_expected_not_measured_mwh) as wind_expected_not_measured_mwh,
        sum(gas_expected_not_measured_mwh) as gas_expected_not_measured_mwh,
        sum(wind_planned_mwh) as wind_planned_mwh,
        sum(gas_planned_mwh) as gas_planned_mwh
    from population
),

cohort_summary as (
    select
        count(*) as units,
        count(*) filter (where fuel_type = 'WIND') as wind_units,
        count(*) filter (where fuel_type in ('CCGT', 'OCGT')) as gas_units,
        count(*) filter (where fuel_types > 1) as units_with_several_fuel_types
    from cohort_at_read
),

run_counts as (
    select
        cohort_shortfall_by_run.metered_run_code,
        sum(cohort_shortfall_by_run.unit_periods) as unit_periods,
        sum(cohort_shortfall_by_run.wind_unit_periods) as wind_unit_periods,
        sum(cohort_shortfall_by_run.gas_unit_periods) as gas_unit_periods
    from cohort_shortfall_by_run
    inner join population
        on cohort_shortfall_by_run.period_start = population.period_start
    group by cohort_shortfall_by_run.metered_run_code
    having sum(cohort_shortfall_by_run.unit_periods) > 0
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

wind_level_observed as (
    select
        wind_level_fifth,
        count(*) as half_hours,
        min(wind_outturn_mw) as wind_from_mw,
        max(wind_outturn_mw) as wind_to_mw
    from population_strata
    where wind_level_fifth is not null
    group by wind_level_fifth
),

planned_observed as (
    select
        bands.bands,
        bands.fuel,
        bands.band,
        count(*) as half_hours,
        min(bands.planned_gw) * 1000 as planned_from_mw,
        max(bands.planned_gw) * 1000 as planned_to_mw
    from population_strata
    cross join lateral (
        values
            (5, 'wind', wind_planned_fifth, wind_planned_gw),
            (5, 'gas', gas_planned_fifth, gas_planned_gw),
            (20, 'wind', wind_planned_twentieth, wind_planned_gw),
            (20, 'gas', gas_planned_twentieth, gas_planned_gw)
    ) as bands (bands, fuel, band, planned_gw)
    group by bands.bands, bands.fuel, bands.band
),

-- The observed fifths of wind under-delivery on the population rows only,
-- in draw 0's order, to count ties at the bottom fifth's edge.
observed_wind_fifths as (
    select
        wind_positive_mwh,
        ntile(5) over (
            order by wind_positive_mwh, observed_tie_order, period_start
        ) as fifth
    from population
),

bottom_fifth_boundary_ties as (
    select
        count(*) as half_hours,
        count(*) filter (where fifth = 1) as in_bottom,
        max(wind_positive_mwh) as boundary_mwh
    from observed_wind_fifths
    where wind_positive_mwh = (
        select max(wind_positive_mwh) from observed_wind_fifths where fifth = 1
    )
),

-- Three slopes again in double precision by PostgreSQL's regr_slope, for the
-- signed miss on wind under-delivery: a check on the numeric formulas.
population_demeaned as (
    select
        error_api_final,
        wind_positive_gw,
        wind_level_fifth,
        error_api_final - avg(error_api_final) over cell as cell_error_deviation,
        wind_positive_gw - avg(wind_positive_gw) over cell as cell_measure_deviation,
        error_api_final - avg(error_api_final) over wind_level as wind_level_error_deviation,
        wind_positive_gw - avg(wind_positive_gw) over wind_level as wind_level_measure_deviation
    from population_strata
    window
        cell as (partition by utc_block, month_label),
        wind_level as (partition by wind_level_fifth)
),

float_slope_checks as (
    select
        regr_slope(error_api_final::double precision, wind_positive_gw::double precision)
            as pooled_slope_per_gw,
        regr_slope(cell_error_deviation::double precision, cell_measure_deviation::double precision)
            as within_cell_slope_per_gw,
        regr_slope(
            wind_level_error_deviation::double precision, wind_level_measure_deviation::double precision
        ) filter (where wind_level_fifth is not null) as within_wind_level_slope_per_gw
    from population_demeaned
),

-- Section 1 in a narrow shape; scope says which units a count covers.
check_rows as (
    select
        1 as line,
        'label: EXPLORATORY, association only, not pre-registered; a further look at a window already seen (chosen on 23 November 2026)' as item,
        null::text as scope,
        null::integer as fifth,
        null::bigint as half_hours,
        null::bigint as days,
        null::date as first_date,
        null::date as last_date,
        null::numeric as range_from,
        null::numeric as range_to,
        null::numeric as value,
        'carbon, demand and registry cut at Q28''s read, 2026-10-26 11:21:39 UTC; shortfall and wind level as held at this read; seed 20261025' as result

    union all

    select 2, 'population: matched days and half-hours (the earlier under-delivery result saved: 17278 half-hours, 360 days, 2025-08-22 to 2026-08-16)',
        null, null, half_hours, days, first_date, last_date, null, null, null,
        case
            when half_hours = 17278 and days = 360
                and first_date = date '2025-08-22' and last_date = date '2026-08-16'
                then 'matches the earlier under-delivery result'
            else 'DIFFERS from the earlier under-delivery result'
        end
    from population_summary

    union all

    select 3, 'registry extract used for the cohort (the earlier under-delivery result''s read used the one stored 2026-10-26 00:00:01 UTC; value: cohort units)',
        'all fuels', null, null, null, null, null, null, null, cohort_summary.units,
        'retrieved_at ' || to_char(
            registry_extract_at_read.retrieved_at at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'
        ) || ' UTC'
    from registry_extract_at_read
    cross join cohort_summary

    union all

    select 4, 'cohort units by fuel in that extract (wind: WIND; gas: CCGT and OCGT)',
        scopes.scope, null, null, null, null, null, null, null, scopes.units, null
    from cohort_summary
    cross join lateral (
        values ('wind', cohort_summary.wind_units), ('gas', cohort_summary.gas_units)
    ) as scopes (scope, units)

    union all

    select 5, 'cohort units holding more than one fuel type in that extract (expected 0; such a unit takes the last by name)',
        'all fuels', null, null, null, null, null, null, null, units_with_several_fuel_types,
        case when units_with_several_fuel_types = 0 then 'none' else 'CHECK' end
    from cohort_summary

    union all

    select 6, 'population unit-periods whose shortfall row was captured after the earlier under-delivery result''s read, so may differ from it (half_hours: population half-hours holding one)',
        scopes.scope, null, scopes.half_hours, null, null, null, null, null, scopes.unit_periods,
        case when scopes.unit_periods = 0 then 'none' else 'some rows recomputed since the earlier under-delivery result''s read' end
    from population_summary
    cross join lateral (
        values
            ('all fuels', half_hours_captured_after_read, unit_periods_captured_after_read),
            ('wind', wind_half_hours_captured_after_read, wind_unit_periods_captured_after_read),
            ('gas', gas_half_hours_captured_after_read, gas_unit_periods_captured_after_read)
    ) as scopes (scope, half_hours, unit_periods)

    union all

    select 7, 'population unit-periods by the metered settlement run held at this read (result: run code)',
        scopes.scope, null, null, null, null, null, null, null, scopes.unit_periods,
        run_counts.metered_run_code
    from run_counts
    cross join lateral (
        values
            ('all fuels', run_counts.unit_periods),
            ('wind', run_counts.wind_unit_periods),
            ('gas', run_counts.gas_unit_periods)
    ) as scopes (scope, unit_periods)

    union all

    select 8, 'the earlier under-delivery result quintile of abs(error_api_final) rebuilt: mean positive shortfall over all fuels, MWh',
        'all fuels', rebuilt.quintile, rebuilt.half_hours, null, null, null, null, null,
        round(rebuilt.mean_positive_shortfall_mwh, 6),
        case
            when rebuilt.half_hours = saved.half_hours
                and round(rebuilt.mean_positive_shortfall_mwh, 6) = saved.mean_positive_shortfall_mwh
                then 'matches the earlier under-delivery result (' || saved.mean_positive_shortfall_mwh || ')'
            else 'DIFFERS from the earlier under-delivery result (' || saved.mean_positive_shortfall_mwh || ')'
        end
    from q28_quintiles_rebuilt as rebuilt
    left join q28_saved_quintiles as saved
        on rebuilt.quintile = saved.quintile

    union all

    select 9, 'the earlier slope by under-delivery, rebuilt: signed miss on under-delivery over all fuels, regr_slope in double precision, gCO2/kWh per GW',
        'all fuels', null, half_hours, null, null, null, null, null,
        round(all_fuels_float_slope_per_gw::numeric, 6),
        case
            when round(all_fuels_float_slope_per_gw::numeric, 6) = 2.790316
                then 'matches the earlier slope by under-delivery (2.790316)'
            else 'DIFFERS from the earlier slope by under-delivery (2.790316)'
        end
    from population_summary

    union all

    select 10, 'population half-hours with no determinable unit-period of the fuel (kept, with 0 MWh)',
        scopes.scope, null, scopes.half_hours, null, null, null, null, null, null, null
    from population_summary
    cross join lateral (
        values
            ('wind', half_hours_without_wind_unit_periods),
            ('gas', half_hours_without_gas_unit_periods)
    ) as scopes (scope, half_hours)

    union all

    select 11, 'population half-hours whose under-delivery (positive part) is exactly 0 MWh',
        scopes.scope, null, scopes.half_hours, null, null, null, null, null, null, null
    from population_summary
    cross join lateral (
        values
            ('wind', half_hours_wind_positive_zero),
            ('gas', half_hours_gas_positive_zero)
    ) as scopes (scope, half_hours)

    union all

    select 12, 'population wind and gas unit-periods whose stored fuel group differs from the extract''s fuel type (expected 0)',
        'wind and gas', null, null, null, null, null, null, null, unit_periods_stored_fuel_group_differs,
        case when unit_periods_stored_fuel_group_differs = 0 then 'none' else 'CHECK' end
    from population_summary

    union all

    select 13, 'population half-hours with a carbon actual of 0 or less (kept, as the earlier under-delivery result kept them)',
        null, null, half_hours_actual_not_positive, null, null, null, null, null, null, null
    from population_summary

    union all

    select 14, 'population half-hours holding a metered wind level (first FUELHH WIND publication)',
        null, null, half_hours_with_wind_level, null, null, null, null, null, null,
        'without one, left out of section 5: ' || (half_hours - half_hours_with_wind_level)
    from population_summary

    union all

    select 15, 'fifth of metered wind level (fifth 1: calmest; range: MW)',
        null, wind_level_fifth, half_hours, null, null, null, wind_from_mw, wind_to_mw, null, null
    from wind_level_observed

    union all

    select 16, 'half-hours sharing the bottom fifth''s largest wind under-delivery (value: that MWh)',
        'wind', null, half_hours, null, null, null, null, null, round(boundary_mwh, 6),
        'in the bottom fifth: ' || in_bottom
    from bottom_fifth_boundary_ties

    union all

    select 17, '(UTC block x month) cells holding half-hours',
        null, null, half_hours::bigint, null, null, null, null, null, strata, null
    from stratification_draw_slopes
    where draw = 0
        and stratification = 'block_month'
        and measure = 'wind_positive'
        and outcome = 'signed_miss'

    union all

    select 18, 'fifth of the fuel''s planned output (fifth 1: least planned; range: mean power over the half-hour, MW)',
        fuel, band, half_hours, null, null, null,
        round(planned_from_mw, 6), round(planned_to_mw, 6), null, null
    from planned_observed
    where bands = 5

    union all

    select 21, 'twentieth of the fuel''s planned output (the fifth column holds its number, 1: least planned; range: mean power over the half-hour, MW)',
        fuel, band, half_hours, null, null, null,
        round(planned_from_mw, 6), round(planned_to_mw, 6), null, null
    from planned_observed
    where bands = 20

    union all

    select 19, 'population unit-periods of the fuel with an expected value but no shortfall, left out of the measures and of planned output (value: their expected MWh as a share of planned output)',
        scopes.scope, null, scopes.unit_periods, null, null, null, null, null,
        round(scopes.expected_mwh / nullif(scopes.planned_mwh, 0), 6),
        'expected MWh left out: ' || round(scopes.expected_mwh, 6)
    from population_summary
    cross join lateral (
        values
            (
                'wind', wind_unit_periods_not_measured::bigint,
                wind_expected_not_measured_mwh, wind_planned_mwh
            ),
            (
                'gas', gas_unit_periods_not_measured::bigint,
                gas_expected_not_measured_mwh, gas_planned_mwh
            )
    ) as scopes (scope, unit_periods, expected_mwh, planned_mwh)

    union all

    select 20, 'mean wind over the population half-hours, MW (result: which series)',
        'wind', null, series.half_hours, null, null, null, null, null,
        round(series.mean_mw, 6), series.series
    from population_summary
    cross join lateral (
        values
            ('planned output of the cohort''s measured wind unit-periods', half_hours, mean_wind_planned_mw),
            ('metered output of the same unit-periods (planned minus net shortfall)', half_hours, mean_wind_cohort_metered_mw),
            ('metered wind level, first FUELHH WIND publication', half_hours_with_wind_level, mean_wind_outturn_mw)
    ) as series (series, half_hours, mean_mw)
),

all_population_rows as (
    select
        outcomes.outcome_order,
        'all population half-hours, for reference: mean of the outcome, gCO2/kWh (range: wind under-delivery, MWh); outcome: '
            || outcomes.outcome_text as item,
        outcomes.outcome,
        population_summary.half_hours,
        round(population_summary.wind_positive_from_mwh, 6) as range_from,
        round(population_summary.wind_positive_to_mwh, 6) as range_to,
        round(
            case outcomes.outcome
                when 'actual' then population_summary.mean_actual
                when 'forecast' then population_summary.mean_forecast
                else population_summary.mean_signed_error
            end,
            6
        ) as value,
        case when outcomes.outcome = 'signed_miss' then round(population_summary.share_dirtier, 6) end
            as share_dirtier,
        case when outcomes.outcome = 'signed_miss' then round(population_summary.share_equal, 6) end
            as share_equal,
        case when outcomes.outcome = 'signed_miss' then round(population_summary.mean_abs_error, 6) end
            as mean_abs_error
    from population_summary
    cross join outcomes
    where population_summary.half_hours > 0
),

float_check_rows as (
    select
        checks.section,
        checks.line,
        checks.item,
        round(checks.float_slope_per_gw::numeric, 6) as value
    from float_slope_checks
    cross join lateral (
        values
            (
                3, 3,
                'slope check for section 3 line 2 (wind under-delivery, signed miss): regr_slope in double precision, gCO2/kWh per GW',
                float_slope_checks.pooled_slope_per_gw
            ),
            (
                4, 3,
                'slope check for section 4 line 1 (wind under-delivery, signed miss): regr_slope on the cell-demeaned population, gCO2/kWh per GW',
                float_slope_checks.within_cell_slope_per_gw
            ),
            (
                5, 6,
                'slope check for section 5 line 2 (wind under-delivery, signed miss): regr_slope on the population demeaned by wind-level fifth, gCO2/kWh per GW',
                float_slope_checks.within_wind_level_slope_per_gw
            )
    ) as checks (section, line, item, float_slope_per_gw)
),

-- Section 6: a yardstick computed from the population's mean demand (the
-- first INDO issue of each half-hour), not a result.
yardstick_rows as (
    select
        1 as line,
        'mean national demand over the population half-hours (first INDO issue), GW' as item,
        half_hours,
        round(mean_demand_gw, 6) as value,
        'yardstick input, not a result' as result
    from population_summary

    union all

    select
        2,
        'gCO2/kWh added at that mean demand if 1 GW of zero-carbon generation were replaced by CCGT at 394 gCO2/kWh (394 x 1 GW / mean demand GW)',
        half_hours,
        round(394 / nullif(mean_demand_gw, 0), 6),
        'yardstick, not a result'
    from population_summary
),

-- Section 7: how many figures sections 2 to 5 hold, by kind, and how many
-- carry a 90 percent range. None is corrected for reading many.
reading_counts as (
    select
        reading_kind,
        count(*) as figures,
        count(interval_low) as figures_with_range
    from reading_rows
    group by reading_kind
),

all_rows as (
    select
        1 as section,
        line,
        0 as measure_order,
        0 as outcome_order,
        item,
        scope as measure,
        null::text as outcome,
        fifth,
        half_hours,
        days,
        first_date,
        last_date,
        range_from,
        range_to,
        value,
        null::numeric as interval_low,
        null::numeric as interval_high,
        null::bigint as usable_draws,
        null::numeric as share_dirtier,
        null::numeric as share_equal,
        null::numeric as mean_abs_error,
        result
    from check_rows

    union all

    select
        section, line, measure_order, outcome_order, item, measure, outcome, fifth, half_hours,
        null, null, null, range_from, range_to, value, interval_low, interval_high, usable_draws,
        share_dirtier, share_equal, mean_abs_error, result
    from reading_rows

    union all

    select
        2, 2, 0, outcome_order, item, null, outcome, null, half_hours,
        null, null, null, range_from, range_to, value, null, null, null,
        share_dirtier, share_equal, mean_abs_error,
        'pooled; high wind drives both columns; not an impact'
    from all_population_rows

    union all

    select
        section, line, 0, 0, item, 'wind_positive', 'signed_miss', null, null,
        null, null, null, null, null, value, null, null, null,
        null, null, null, null
    from float_check_rows

    union all

    select
        6, line, 0, 0, item, null, null, null, half_hours,
        null, null, null, null, null, value, null, null, null,
        null, null, null, result
    from yardstick_rows

    union all

    select
        7, 1, 0, 0,
        'figures read in sections 2 to 5, none corrected for reading many (value: figures of this kind; usable_draws column: those carrying a 90 percent range; result: kind)',
        null, null, null, null,
        null, null, null, null, null, figures, null, null, figures_with_range,
        null, null, null, reading_kind
    from reading_counts

    union all

    select
        7, 2, 0, 0,
        'all figures read in sections 2 to 5 (value: figures; usable_draws column: those carrying a 90 percent range)',
        null, null, null, null,
        null, null, null, null, null, sum(figures), null, null, sum(figures_with_range)::bigint,
        null, null, null, 'all kinds'
    from reading_counts
)

select
    section,
    line,
    item,
    measure,
    outcome,
    fifth,
    half_hours,
    days,
    first_date,
    last_date,
    range_from,
    range_to,
    value,
    interval_low,
    interval_high,
    usable_draws,
    share_dirtier,
    share_equal,
    mean_abs_error,
    result
from all_rows
order by section, line, measure_order, outcome_order, fifth, measure, result
