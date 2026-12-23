-- Warning: a half-hour with no carbon actual in any capture, two days or more
-- before the newest capture. The half-hour either has no stored row (the
-- source returned none) or is stored only with a null actual. A half-hour
-- with an actual in at least one capture is not listed, and a stored actual
-- of zero counts as an actual. Each daily run asks for the half-hours up to
-- one day before it, so a half-hour two days old has been asked for at least
-- once. The daily and Monday runs keep asking, and a half-hour leaves the
-- list when the source supplies its actual.

{{ config(severity='warn') }}

with captures as (
    select
        period_start,
        retrieved_at,
        actual
    from {{ ref('stg_carbon_intensity__outturn') }}
),

checked_range as (
    select
        min(period_start) as first_period_start,
        max(retrieved_at) - interval '2 days' as last_period_start
    from captures
),

expected_periods as (
    select
        generate_series(
            first_period_start, last_period_start, interval '30 minutes'
        ) as period_start
    from checked_range
),

periods_with_an_actual as (
    select distinct period_start
    from captures
    where actual is not null
)

select expected_periods.period_start
from expected_periods
left join periods_with_an_actual
    on expected_periods.period_start = periods_with_an_actual.period_start
where periods_with_an_actual.period_start is null
