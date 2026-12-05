"""Draw the results charts from the saved outputs.

Reads each read's saved output from a folder, under the file names below,
and writes into the output folder:

- each saved output as CSV, its attribution as the first line and its other
  comment lines and rows unchanged (LF line endings);
- for each chart, a chart CSV of exactly the values it draws, picked,
  joined or summed from the saved outputs, with the same attribution line
  (Q29 reads its saved output directly);
- for each chart, a PNG and a Vega-Lite spec that reads its CSV by URL
  (``results/<name>.csv``), never inlined.

A saved output may already carry its attribution line, so the written
folder (``docs/results``) is itself a valid input; a different attribution,
or no header, is refused, as is a saved output that lacks a row a chart
reads. Nothing is queried. Fuel groups and measures are shown under readable
names; the CSVs keep the saved codes. A rerun on the same input writes
identical files.

The page that shows the specs sets their font and the colours of text,
axes and gridlines. Each spec sets its data colours, and each colour has
one meaning on every chart, but for the Q23 charts' fuel-group colours: the
page registers them for its colour mode as a scheme the specs name.

    python scripts/results_charts.py <folder of saved outputs> <output folder>
"""

import csv
import io
import json
import statistics
import sys
import textwrap
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import altair
import matplotlib

matplotlib.use("Agg")

from matplotlib import pyplot  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

BMRS_ATTRIBUTION = (
    "Contains BMRS data © Elexon Limited copyright and database right 2026."
)
CARBON_ATTRIBUTION = (
    "Carbon intensity data: NESO Carbon Intensity API, CC BY 4.0, "
    "modified: aggregated by GridSkew."
)
BMRS_AND_CARBON_ATTRIBUTION = f"{BMRS_ATTRIBUTION} {CARBON_ATTRIBUTION}"
# NESO Open Data Licence v1.0 attribution, for the one output built partly
# from NESO's historic generation mix.
ALIGNMENT_ATTRIBUTION = (
    f"{BMRS_AND_CARBON_ATTRIBUTION} Historic generation mix: Supported by "
    "National Energy SO Open Data."
)
# Open Government Licence v3.0 attribution, for DESNZ's monthly figures, and
# for the comparison built from them and BMRS data.
OGL_ATTRIBUTION = (
    "Contains public sector information licensed under the Open Government "
    "Licence v3.0."
)
BMRS_AND_OGL_ATTRIBUTION = f"{BMRS_ATTRIBUTION} {OGL_ATTRIBUTION}"
# How every attribution line starts, whatever its year or wording.
ATTRIBUTION_OPENINGS = (
    "# Contains BMRS data",
    "# Carbon intensity data",
    "# Contains public sector information",
)

Q2_RESULT = "q2_settlement_run_changes.csv"
Q2_BY_PREFIX_RESULT = "q2_changes_by_unit_prefix.csv"
Q2_GAS_UNITS_RESULT = "q2_gas_units_revisions.csv"
Q3_RESULT = "q3_metered_vs_notified.csv"
Q3_COVERAGE_RESULT = "q3_coverage.csv"
Q12_RESULT = "q12_instructed_vs_residual.csv"
Q22_RESULT = "q22_first_against_latest_run.csv"
Q5_RESULT = "q5_shortfall_with_known_outage.csv"
Q6_RESULT = "q6_publication_lag.csv"
Q23_RESULT = "q23_pn_accuracy_proxy.csv"
Q24_RESULT = "q24_system_action_share.csv"
Q25_RESULT = "q25_instruction_fragmentation.csv"
# Read 27 November 2026: wind turned down by month, and what is turned up
# and down in the same half-hours.
Q37_RESULT = "q37_wind_turn_down_and_turn_up.csv"
# Read 28 November 2026: the ten nuclear units' metered output against their
# registry capacity, and the gap below it by outage notice.
Q38_RESULT = "q38_nuclear_output_and_outage_notices.csv"
# DESNZ's monthly nuclear electricity supplied (Energy Trends table 5.4),
# copied from its published workbook, and the comparison of the nuclear
# output with it, month by month.
DESNZ_NUCLEAR_RESULT = "desnz_nuclear_supplied_by_month.csv"
Q38_DESNZ_COMPARISON = "context_q38_desnz_monthly_nuclear"
Q25_CORRECTED_RESULT = "q25_instruction_fragmentation_corrected.csv"
Q8_Q28_RESULT = "q8_q28_history.csv"
Q28_REVERSE_RESULT = "q28_reverse_exploratory.csv"
Q28_REVERSE_STRATA_RESULT = "q28_reverse_strata_exploratory.csv"
# Wind under-delivery set against the carbon actual, the stored forecast and
# the miss, per GW, with planned output allowed for in several ways.
WIND_CUT_RESULT = "q28_wind_under_delivery_cut.csv"
# Context counts read on 1 November 2026: denominators for scale, each row
# labelled as context only, a denominator.
CONTEXT_CARBON_RESULT = "context_carbon_intensity.csv"
CONTEXT_DEMAND_RESULT = "context_demand.csv"
CONTEXT_PLAN_RESULT = "context_plan_per_unit_half_hour.csv"
CONTEXT_CAPACITY_RESULT = "context_plan_pct_capacity.csv"
# Read 31 October 2026: how many of Q6's notices start on the hour or
# half-hour, counts only.
CONTEXT_Q6_ALIGNMENT_RESULT = "context_q6_start_alignment.csv"
# Read 7 November 2026 on the REMIT rows captured by Q6's read: Q6's lag
# quartiles by outage class.
CONTEXT_Q6_QUARTILES_RESULT = "context_q6_lag_quartiles.csv"
# Read 7 November 2026 on the data of Q25's read: Q25's acceptances by
# whether the unit's registered name or ID marks it as a battery, counts only.
CONTEXT_Q25_BATTERY_RESULT = "context_q25_battery_named_units.csv"
# Copied from the recorded cadlFlag checks of 15 and 25 October 2026.
CONTEXT_Q25_CADL_RESULT = "context_q25_cadl_check.csv"
# Read 7 November 2026, counts and dates only, each with its read time as a
# second comment line: the settlement run behind each date of Q23 and Q28,
# and how late Q30's first wind outturns were published.
CONTEXT_Q23_RUNS_RESULT = "context_q23_runs_by_month.csv"
CONTEXT_Q28_RUNS_RESULT = "context_q28_runs_held.csv"
CONTEXT_Q30_LATENESS_RESULT = "context_q30_outturn_lateness.csv"
# Computed 7 November 2026 from stored data and NESO's historic generation
# mix: how the carbon API's values line up with Elexon's half-hours, counts
# and correlations only.
CONTEXT_CARBON_ALIGNMENT_RESULT = "context_carbon_label_alignment.csv"
# Read 7 November 2026, after Q28 and Q30 were read, counts of half-hours
# only, each with its basis as a second comment line: Q28's carbon miss and
# under-delivery by fifth of metered wind, and the sign of Q30's wind miss
# by month.
CONTEXT_Q28_WIND_LEVEL_RESULT = "context_q28_wind_level.csv"
CONTEXT_Q30_WIND_MISS_SIGN_RESULT = "context_q30_wind_miss_sign.csv"
# Read 7 November 2026 on the data as held at each read, each with its basis
# as a second comment line: Q5's under-delivery by whether the unit drew
# power while expected at zero or below; when Q6's notices were first
# published against their written start; the supplier and virtual lead party
# units in Q3's, Q5's and Q23's half-hours; the registry's change since Q23's
# read; zero readings on the one-week run; Q23's measure on the one-week and
# later runs.
CONTEXT_Q5_DRAWING_POWER_RESULT = "context_q5_drawing_power.csv"
CONTEXT_Q6_TIMING_RESULT = "context_q6_publication_timing.csv"
CONTEXT_UNIT_TYPES_RESULT = "context_cohort_unit_types.csv"
CONTEXT_COHORT_CHANGE_RESULT = "context_cohort_change.csv"
CONTEXT_ZERO_READINGS_RESULT = "context_ii_zero_readings.csv"
CONTEXT_Q23_ONE_WEEK_RESULT = "context_q23_one_week_and_later_runs.csv"
Q29_RESULT = "q29_final_forecast_error_by_month_and_block.csv"
Q30_RESULT = "q30_wind_vs_carbon_error.csv"
# Read 22 November 2026 on GridSkew's own archive of every carbon forecast:
# Q1's verdict, its splits, the figures beside the verdict and its population
# counts, then Q10.
Q1_VERDICT_RESULT = "q1_forecast_drift_verdict.csv"
Q1_SPLITS_RESULT = "q1_forecast_drift_splits.csv"
Q1_BESIDE_RESULT = "q1_forecast_drift_beside.csv"
CONTEXT_Q1_POPULATION_RESULT = "context_q1_population.csv"
Q10_RESULT = "q10_forecast_accuracy_by_lead_time.csv"
SPEC_DATA_FOLDER = "results"

# The fuel groups of the registry seed (dbt/seeds), as the charts show them;
# an empty fuel group is a row for all of them.
FUEL_GROUP_NAMES = {
    "": "All fuel groups",
    "bioenergy": "Bioenergy",
    "coal": "Coal",
    "gas_turbine": "Gas",
    "hydro": "Hydro",
    "interconnector": "Interconnector",
    "nuclear": "Nuclear",
    "oil": "Oil",
    "other": "Other",
    "pumped_storage": "Pumped storage",
    "unclassified": "Unclassified",
    "wind": "Wind",
}
# Coal units had closed; interconnectors are links whose metered figure is
# an allocation, never instructed. The page says which chart leaves out
# which.
CLOSED_UNITS = {"coal"}
CLOSED_UNITS_AND_LINKS = {"coal", "interconnector"}

# Q2: Elexon's BM unit ID prefixes, as unit types.
SUPPLIER_UNITS = "Suppliers' customer accounts"
TRANSMISSION_AND_EMBEDDED_UNITS = "Transmission-connected and embedded units"
OTHER_UNIT_TYPES = "Other unit types"
UNIT_TYPE_BY_PREFIX = {
    "2": SUPPLIER_UNITS,
    "T": TRANSMISSION_AND_EMBEDDED_UNITS,
    "E": TRANSMISSION_AND_EMBEDDED_UNITS,
}
UNIT_TYPE_LABELS = {
    SUPPLIER_UNITS: "Suppliers' customer accounts",
    TRANSMISSION_AND_EMBEDDED_UNITS: "Transmission-connected|and embedded units",
    OTHER_UNIT_TYPES: "Other unit types",
}

# Q5: a half-hour under both kinds of notice counts as unplanned.
Q5_PLANNED_CLASSES = ["planned"]
Q5_UNPLANNED_CLASSES = ["unplanned", "both"]
Q5_NO_NOTICE_CLASSES = ["none"]
Q5_SEGMENTS = {
    "planned_mwh": "Planned outage",
    "unplanned_mwh": "Unplanned outage",
    "no_notice_mwh": "No notice",
}

# Q23: the whole months of the window; August 2025 starts on the 22nd and
# September 2026 is on early meter data.
Q23_WHOLE_MONTHS = [
    "2025-09-01",
    "2025-10-01",
    "2025-11-01",
    "2025-12-01",
    "2026-01-01",
    "2026-02-01",
    "2026-03-01",
    "2026-04-01",
    "2026-05-01",
    "2026-06-01",
    "2026-07-01",
    "2026-08-01",
]
Q23_PROVISIONAL_MONTH = "2026-09-01"
Q23_CHART_MONTHS = [*Q23_WHOLE_MONTHS, Q23_PROVISIONAL_MONTH]
# The month-by-month line runs dashed from the last whole month into the
# provisional one.
Q23_DASHED_FROM_MONTH = Q23_WHOLE_MONTHS[-1]
# A 90th percentile across fewer units than this is too thin to draw.
Q23_UNITS_FOR_A_PERCENTILE = 20
Q23_EMPHASISED_GROUP = "wind"
# Fixed scales, % of capacity; a value past one is refused, not clipped.
Q23_TYPICAL_AXIS_TOP = 12
Q23_MONTHLY_AXIS_TOP = 10
Q23_MONTHLY_HEIGHT_PIXELS = 300
# Line-end names keep this far apart, in % of capacity (15 px on the 300 px
# plot), and this far above zero.
Q23_END_NAME_GAP = Decimal("0.5")
Q23_END_NAME_FLOOR = Decimal("0.2")
Q23_KEY_TYPICAL = "Median of 12 monthly medians"
Q23_KEY_ONE_IN_TEN = "90th percentile"
# The band marks the provisional month on the month-by-month chart, and
# ends the time axis just past its last month; the axis starts at the first
# month, padded in pixels.
Q23_BAND_FROM = "2026-08-17"
Q23_BAND_TO = "2026-09-12"
Q23_TIME_PADDING_PIXELS = 14
MONTH_NAMES = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]

# One colour per fuel group, the same on both Q23 charts, as light and dark
# steps of the validated categorical palette. The page registers the steps
# for its colour mode as this scheme; the PNGs use the light ones.
FUEL_GROUP_SCHEME = "gridskew-fuel-groups"
FUEL_GROUP_COLOURS = {
    "wind": ("#eb6834", "#d95926"),
    "other": ("#1baf7a", "#199e70"),
    "bioenergy": ("#6250d6", "#9085e9"),
    "nuclear": ("#eda100", "#c98500"),
    "hydro": ("#2a78d6", "#3987e5"),
    "gas_turbine": ("#e87ba4", "#d55181"),
    "pumped_storage": ("#008300", "#008300"),
    # Links, not a fuel: a plum, at least the validator's normal-vision floor
    # from every fuel colour, the greys and Q29's pair, and clear of every
    # fuel colour under each simulated colour-vision deficiency.
    "interconnector": ("#902070", "#9040a0"),
}

# Q3's key.
Q3_KEY_SPREAD = "Interquartile range (middle 50%)"
Q3_KEY_MEDIAN = "Median"
# The fuel groups whose units send power one way, so a metered total below
# the planned total means less energy than planned. Pumped storage, the
# other group (mostly batteries) and interconnectors also take power in,
# and Q3's totals add sizes whatever their direction; coal has no plan.
ONE_WAY_GROUPS = {"wind", "gas_turbine", "nuclear", "bioenergy", "hydro"}
# Room beside a bar's end for its label, either side of zero.
Q3_ENERGY_LABEL_ROOM_PIXELS = 64

Q12_PARTS = {"instructed_mwh": "Instructed by NESO", "rest_mwh": "Not instructed"}
Q24_PARTS = {"flagged_pct": "Flagged", "not_flagged_pct": "Not flagged"}
Q24_AXIS_TITLE = "Share of the energy instructions moved, %"
# The bands of flagged wind turn-down in a half-hour, as the saved output
# names them and as the chart shows them, least first.
Q37_BAND_NAMES = {
    "0 none": "None as a system action",
    "1 under 100 MW": "Under 100 MW",
    "2 100 MW to under 500 MW": "100 MW to under 500 MW",
    "3 500 MW to under 1 GW": "500 MW to under 1 GW",
    "4 1 GW to under 2 GW": "1 GW to under 2 GW",
    "5 2 GW or more": "2 GW or more",
}
Q37_PARTS = {"gas_mw": "Gas", "other_mw": "Everything else"}
Q37_AXIS_TITLE = "Average power turned up, MW"
# Each month's capacity as 100%: the nuclear output, then the gap below
# capacity by the outage notice in force, as the saved output names the
# notice classes.
Q38_PARTS = {
    "output_pct": "Output",
    "planned_gap_pct": "Gap with a planned notice",
    "unplanned_gap_pct": "Gap with an unplanned notice",
    "no_notice_gap_pct": "Gap with no notice",
}
Q38_GAP_PARTS = {
    "planned": "planned_gap_pct",
    "unplanned": "unplanned_gap_pct",
    "none": "no_notice_gap_pct",
}
Q38_AXIS_TITLE = "Share of capacity, %"
# The output takes nuclear's colour and the gap the split greys, planned
# strongest; the page registers the four for its colour mode as this scheme.
Q38_SCHEME = "gridskew-nuclear-output-and-gap"
# The comparison's rows are context, labelled as the saved context files
# label theirs, with this kind in place of theirs.
CONTEXT_LABEL_KIND = "context only: denominator, "
Q38_COMPARISON_KIND = "context only: comparison, "

Q25_KEY_JOINED = "Joined with follow-ons (Elexon's test)"
Q25_KEY_ON_ITS_OWN = "Each instruction on its own"
Q25_JOINED_MEASURE = "2 continuous acceptance duration, BSC (acceptances)"
Q25_OWN_SPAN_MEASURE = "1 dispatch granularity (acceptances)"

Q28_QUINTILE_ITEM = "quintile of abs(error_api_final): mean positive shortfall, MWh"
Q28_RANGE_PREFIX = "abs(error_api_final) "
# The rule: supported at a ratio of 1.25 or more, so 125 on the index.
# Only the largest fifth's index has an interval.
Q28_RANGE_KEY = "90% range (largest fifth)"
# Room either side of the dots for the labels above them.
Q28_SCALE_PADDING_PIXELS = 30

# The wind shortfall chart: wind's under-delivery summed over wind units,
# and each outcome's change per extra GW. Every row allows for how much wind
# was planned. The first way also holds month and time of day fixed; the
# carbon actual is shown on four other ways too, so the chart shows how far
# the figure depends on the way chosen.
WIND_CUT_MEASURE = "wind_positive"
WIND_CUT_OUTCOMES = {
    "actual": "Carbon actual",
    "forecast": "Stored forecast",
    "signed_miss": "Miss",
}
WIND_CUT_SAME_CELL = "Month and time held as well"
WIND_CUT_OTHER_WAY = "Another way for the plan"
# Each row drawn: its outcome, the section and line of the wind output that
# holds it, its key entry and the second line of its label.
WIND_CUT_ROWS = [
    ("actual", "4", "4", WIND_CUT_SAME_CELL, "month, time, plan held"),
    ("actual", "5", "13", WIND_CUT_OTHER_WAY, "twenty bands of plan"),
    ("actual", "3", "4", WIND_CUT_OTHER_WAY, "plan as second variable"),
    ("actual", "5", "12", WIND_CUT_OTHER_WAY, "five bands, own means"),
    ("actual", "5", "11", WIND_CUT_OTHER_WAY, "five bands of plan"),
    ("forecast", "4", "4", WIND_CUT_SAME_CELL, "month, time, plan held"),
    ("signed_miss", "4", "4", WIND_CUT_SAME_CELL, "month, time, plan held"),
]
WIND_CUT_RANGE_KEY = "90% range"
WIND_CUT_DOMAIN = [-8, 16]
WIND_CUT_TITLE = (
    "A bigger wind shortfall tended to go with a dirtier grid; by how much "
    "depends on the method"
)
WIND_CUT_READING = (
    "Each dot is the change in grams of CO2 per kWh that went with one more "
    "gigawatt of wind under-delivery; the line is its 90% range. Every row "
    "allows for how much wind was planned; filled dots also hold month and "
    "time of day fixed. The miss is the actual minus the forecast. "
    "{half_hours} half-hours, {dates}. A pattern, not proof of cause."
)

# Q28 reverse cut: the same half-hours sorted by under-delivery.
Q28_REVERSE_FIFTH_ITEM = (
    "fifth of under-delivery: mean signed carbon error, gCO2/kWh (actual minus "
    "stored forecast; positive: dirtier)"
)
Q28_REVERSE_MISS_KEY = "Mean carbon miss"
Q28_REVERSE_RANGE_KEY = "90% range"
# A fixed scale, so a phone keeps room for the points; a value past it is
# refused, not clipped.
Q28_REVERSE_DOMAIN = [-5, 3]
# Under-delivery in a half-hour, MWh, as mean power over it, GW.
GIGAWATTS_PER_MWH_PER_HALF_HOUR = Decimal(2) / Decimal(1000)

Q29_BLOCKS = {
    "UTC block 00:00-05:59": "Night|00:00–05:59",
    "UTC block 06:00-11:59": "Morning|06:00–11:59",
    "UTC block 12:00-17:59": "Afternoon|12:00–17:59",
    "UTC block 18:00-23:59": "Evening|18:00–23:59",
}
# Q1: each split of the saved output with its cells in the order drawn, as
# the chart names them. The bands are the API's, on the first forecast.
Q1_CELLS = {
    "time of day (UTC start)": {
        "00:00-05:59": "00:00–05:59",
        "06:00-11:59": "06:00–11:59",
        "12:00-17:59": "12:00–17:59",
        "18:00-23:59": "18:00–23:59",
    },
    "first-forecast band": {
        "very low": "Very low band",
        "low": "Low band",
        "moderate": "Moderate band",
        "high": "High band",
        "very high": "Very high band",
        "unclassified": "No band",
    },
}
DIRTIER = "Dirtier than forecast"
CLEANER = "Cleaner than forecast"
PART_MONTH = "Part month (fewer days)"

# Q30: each rank correlation with the rows that hold it and its interval.
Q30_CORRELATIONS = [
    {
        "label": "Size of misses|turned-down wind added back",
        "measure": "Size of the two misses, with turned-down wind added back",
        "section": "2",
        "value": (
            "rho_abs (primary): abs(wind error, outturn with cohort curtailment "
            "add-back) with abs(error_api_final)"
        ),
        "low": "rho_abs (primary): bootstrap 90% interval, low",
        "high": "rho_abs (primary): bootstrap 90% interval, high",
    },
    {
        "label": "Direction|turned-down wind added back",
        "measure": ("Direction of the two misses, with turned-down wind added back"),
        "section": "3",
        "value": (
            "rho_signed (secondary): wind error, outturn with cohort curtailment "
            "add-back, with error_api_final; expected direction negative"
        ),
        "low": "rho_signed (secondary): bootstrap 90% interval, low",
        "high": "rho_signed (secondary): bootstrap 90% interval, high",
    },
    {
        "label": "Size of misses|delivered wind",
        "measure": "Size of the two misses, delivered wind only",
        "section": "4",
        "value": (
            "rho_abs (sensitivity): abs(wind error, delivered outturn) "
            "with abs(error_api_final)"
        ),
        "low": "rho_abs (sensitivity): bootstrap 90% interval, low",
        "high": "rho_abs (sensitivity): bootstrap 90% interval, high",
    },
    {
        "label": "Direction|delivered wind",
        "measure": "Direction of the two misses, delivered wind only",
        "section": "4",
        "value": (
            "rho_signed (sensitivity): wind error, delivered outturn, "
            "with error_api_final"
        ),
        "low": "rho_signed (sensitivity): bootstrap 90% interval, low",
        "high": "rho_signed (sensitivity): bootstrap 90% interval, high",
    },
]

Q2_TITLE = "Where the {gigawatt_hours} GWh of revisions for {week} came from"
# Q2's saved outputs hold no dates; its week is the registered rule's
# population ("Settlement dates 10 to 16 August 2026" in
# docs/research-questions.md), which a test holds this to.
Q2_WEEK = "10–16 Aug 2026"
Q2_AXIS_TITLE = "Share of the energy revised, %"
Q3_TITLE = "Most fuel groups' typical half-hour falls below plan, with wide spreads"
Q3_ENERGY_TITLE = "Each fuel group's metered energy against the energy it planned"
Q12_TITLE = (
    "Instructions are most of the gap for gas, hydro, pumped storage and the "
    "other group, under half for wind and bioenergy"
)
Q5_TITLE = "All units: {share}% of under-delivery came with a published outage"
Q23_TYPICAL_TITLE = (
    "With no NESO instruction, wind farms stray furthest from their plans"
)
Q23_MONTHLY_TITLE = "Wind stayed furthest from plan in every whole month"
Q24_TITLE = (
    "NESO flags almost all the energy its instructions move at wind farms as "
    "system actions"
)
Q37_TITLE = (
    "On average, the more wind NESO turns down in a half-hour, the more gas it "
    "turns up in it"
)
Q38_TITLE = (
    "Nuclear output and the gap below registered capacity (Elexon's register), by month"
)
Q25_TITLE = (
    "The other group (mostly batteries) and pumped storage get far more short "
    "instructions than power stations"
)
Q28_TITLE = "Bigger carbon misses came with slightly more under-delivery"
Q28_REVERSE_TITLE = (
    "Carbon misses moved from cleaner to dirtier than forecast as "
    "under-delivery grew (time of day and month not held fixed)"
)
Q29_TIME_TITLE = "Afternoons came out dirtier than forecast, evenings cleaner"
Q29_MONTH_TITLE = (
    "Winter months came out cleaner than forecast, April to July slightly dirtier"
)
Q30_TITLE = (
    "The sizes of wind and carbon forecast misses barely move together; their "
    "directions are weakly linked"
)
Q1_TITLE = (
    "How far the carbon forecast moved between its first and final version, by "
    "time of day and by first-forecast band"
)
# In two lines, so the title fits under the plot on a phone.
Q1_AXIS_TITLE = ["Median change, first to final", "forecast, g CO2/kWh"]

# "How to read this", under each chart's title.
Q2_READING = (
    "Each bar is one type of unit's share of the energy revised between the "
    "three-week and two-month runs."
)
Q3_READING = (
    "Each row is a fuel group: the dot is its median gap between plan and "
    "meter, the bar its interquartile range (the middle 50% of half-hours)."
)
Q3_ENERGY_READING = (
    "Each bar is a fuel group's metered energy over the whole period, as a "
    "percentage above or below the energy its units planned. Every half-hour "
    "counts, with or without a NESO instruction; power a unit draws is added "
    "in as positive, in metered and planned energy alike. Pumped storage, the "
    "other group and interconnectors, which also take power in, and coal, which "
    "has no plan, are left out."
)
Q12_READING = (
    "Each bar adds the sizes of the two parts of a fuel group's gap between "
    "plan and meter: the part NESO instructed and the rest; the figure is the "
    "instructed share."
)
Q5_READING = (
    "Each bar is a fuel group's under-delivery, split by whether an outage "
    "notice was live when the half-hour began; the figure is the share with "
    "a notice."
)
Q23_TYPICAL_READING = (
    "Each bar is the median of a fuel group's 12 monthly medians; the pale "
    "line, the median of its 12 monthly 90th percentiles (1 unit in 10 misses "
    "by more)."
)
Q23_MONTHLY_READING = (
    "Each line is a fuel group's median gap from plan, month by month, in "
    "half-hours with no instruction; the dashed end is September 2026, on "
    "early meter data."
)
Q24_READING = (
    "Each bar is one fuel group's instructed energy as 100%, split into the "
    "share NESO flagged as system actions and the rest. Under each name "
    "is that energy in TWh, settlement months {months}."
)
Q37_READING = (
    "Each bar is the average power NESO turned up in the half-hours where it "
    "turned down that much wind as a system action, split into gas and "
    "everything else. Under each name is the number of half-hours, "
    "settlement months {months}."
)
Q38_READING = (
    "Each bar is one month of the ten nuclear units, with their capacity in "
    "Elexon's registry as 100%: the share metered as output, then the gap "
    "below capacity, split by the outage notice in force for the unit in each "
    "half-hour. Settlement months {months}."
)
Q25_READING = (
    "Each row is a fuel group. The dot is the share of its instructions "
    "under 10 minutes once follow-on instructions are joined, Elexon's test; "
    "the ring counts each on its own. Each step on the scale is ten times "
    "the last."
)
Q28_READING = (
    "Each row is a fifth of the half-hours, smallest carbon misses first; the "
    "dot is their mean under-delivery, with the smallest fifth set to 100."
)
Q28_REVERSE_READING = (
    "Each row is a fifth of the half-hours, {dates}, least under-delivery "
    "first, with its range as mean power over the half-hour. The dot is the "
    "mean carbon miss, the line its 90% range."
)
Q1_READING = (
    "Each bar is the median of final minus first forecast over the half-hours "
    "in its row: first by the UTC time the half-hour starts, then by the band "
    "the API gave its first forecast. {half_hours} "
    "half-hours, {dates}."
)
Q1_LEFT_OUT = "Rows with no half-hours are left out: {cells}."
Q29_TIME_READING = "Each bar is the mean miss in a six-hour block of the day."
Q29_MONTH_READING = "Each point is one month's mean miss."
Q29_DEMAND_TITLE = "For scale: mean national demand each month"
Q29_DEMAND_HEIGHT_PIXELS = 140
Q29_DEMAND_READING = (
    "Each bar is one month's mean national demand (NESO's initial outturn), "
    "for scale only."
)

# A scale for each chart's figures, from the context counts.
Q3_SCALE = (
    "For scale, a wind unit's median plan is {median} MWh a half-hour (mean {mean})."
)
# Wind's planned energy is given whole: Q3 sums it over slightly fewer
# half-hours, and to one decimal the two figures differ.
Q12_SCALE = (
    "For scale, wind planned about {wind} TWh over these dates and gas {gas} TWh."
)
Q5_SCALE = (
    "For scale, wind's under-delivery is about {share}% of the energy it planned."
)
Q29_SCALE = "For scale, the mean carbon intensity was {intensity} g/kWh."
Q23_SCALE = (
    "For scale, the median wind unit planned {low} to {high}% of its capacity, "
    "depending on the month."
)
Q30_READING = (
    "Each row compares the two misses one way: the dot is the rank "
    "correlation, the line its 90% range. Zero means no steady link."
)

# Each chart's key: every mark it draws, as the key draws it.
KEY_FIELD = "key"
# Layers drawn without a key entry: the axes' titles, or a word drawn on
# the band, explain them.
UNKEYED_LAYERS = {"zero line", "connector", "provisional band"}
BAR_SYMBOL = "M-1,-0.45H1V0.45H-1Z"
TICK_SYMBOL = "M-0.18,-1H0.18V1H-0.18Z"
LINE_SYMBOL = "M-1,0H1"
BAND_FILL = "rgba(140, 149, 159, 0.2)"
NO_FILL = "transparent"
# A pale line's entry in a key: thinner and lighter than a bar's.
THIN_BAR_SYMBOL = "M-1,-0.2H1V0.2H-1Z"
PALE_KEY_COLOUR = "#c9ced4"
FIGURE_WIDTH_INCHES = 8
INCHES_PER_ROW = 0.5
FIGURE_MARGIN_INCHES = 1.6
DPI = 100
PAD_INCHES = 0.2
TITLE_LINE_CHARACTERS = 70
AXIS_LABEL_CHARACTERS = 75
# Room past the longest stacked bar for its end label, as a multiple of its
# length.
BAR_LABEL_ROOM = 1.3
MINIMUM_FIGURE_HEIGHT_INCHES = 3.2
LEGEND_ROW_INCHES = 0.22

# The page wraps each chart's title, and how to read it, to fill the chart
# box at its width: each line as full as it goes at the widest of these box
# widths the box reaches. A box is 341 px inside its border on a 375 px
# phone and at most 734 px; its text runs inside 28 px of padding. Average
# character widths, measured 5.9 px for a 13.5 px semibold title and 5.5 px
# for a 12.5 px reading line, with a margin.
BOX_WIDTHS_PIXELS = [340, 400, 480, 560, 640, 720]
BOX_PADDING_PIXELS = 28
TITLE_CHARACTER_PIXELS = 6.5
READING_CHARACTER_PIXELS = 5.7
BOX_WIDTH = "containerSize()[0] + 0 * width"
ROW_STEP_PIXELS = 34
TWO_LINE_ROW_STEP_PIXELS = 44
LINE_CHART_HEIGHT_PIXELS = 220
BAR_CORNER_RADIUS = 3
LABEL_GAP_PIXELS = 4
# Room beside a negative bar for its value label, on charts whose values
# fall either side of zero.
SIGNED_SCALE_PADDING_PIXELS = 56
SHARE_TICKS = [0, 25, 50, 75, 100]
LOG_SHARE_TICKS = [0.01, 0.1, 1, 10, 100]

# One meaning per colour, on every chart: colour means fuel group (its marks
# take FUEL_GROUP_COLOURS); greys mean the split inside a bar. Charts not
# about fuel groups draw their result in a neutral, so no fuel colour means
# anything else there; mid grey is a comparison mark or a line a verdict
# needed. Crimson and deep teal are dirtier and cleaner than forecast: no red
# or teal is a fuel colour, and the pair passes the palette validator on both
# page surfaces.
#
# The split greys, strongest against the page first, light and dark: the
# instructed, flagged or planned part takes the strong grey, unplanned the
# mid, the rest the soft. In dark mode the strong grey is the lightest, so it
# still stands out most. Every grey, the soft one too, reaches 3:1 against
# the page; neighbouring greys differ by at least 1.8:1, and a 2 px gap in
# the page's own colour separates the parts. The light strong grey stays
# lighter than the page's text, so a bar part does not read as text. The
# page registers each set for its colour mode as a scheme the specs name.
SPLIT_GREYS = {
    "strong": ("#232a33", "#dfe6ef"),
    "mid": ("#4d545d", "#a6adb6"),
    "soft": ("#7a818a", "#5b626b"),
}
SPLIT_TWO_SCHEME = "gridskew-split-two"
SPLIT_THREE_SCHEME = "gridskew-split-three"
SPLIT_TWO = ["strong", "soft"]
SPLIT_THREE = ["strong", "mid", "soft"]
SPLIT_GAP_PIXELS = 2
# A label on the strong grey takes the page's own colour, from the page's
# chart theme, so it reads in either mode; the PNGs use white.
INSIDE_LABEL_STYLE = "inside-label"
NEUTRAL_MARK_COLOUR = "#6e7781"
COMPARISON_COLOUR = "#8c959f"
DIRTIER_COLOUR = "#c21725"
CLEANER_COLOUR = "#036c92"
INSIDE_LABEL_COLOUR = "#ffffff"
GRID_COLOUR = "#e6e8eb"
# A fuel-group chart's key shows its mark types in neutrals; the marks wear
# the groups' colours.
KEY_MARK_COLOUR = COMPARISON_COLOUR
# How strongly a fuel group's spread shows beside its median.
SPREAD_OPACITY = 0.45
# A fuel-group colour chip beside each name on a chart whose colour encodes
# something else: its offset left of the plot, and the room it needs.
CHIP_OFFSET_PIXELS = -10
CHIP_LABEL_PADDING_PIXELS = 20
CHIP_SIZE = 90


def split_leading_comments(text):
    """The lines starting "# " above a saved output's header, and the text
    from its header on."""
    comments = []
    rest = text
    while rest.startswith("# "):
        line, newline, rest = rest.partition("\n")
        comments.append(line + newline)
    return comments, rest


def comments_below_attribution(comments, attribution_line, name):
    """The comment lines kept below the attribution: all of them but the
    attribution itself when it is already the first. Any other attribution
    is refused."""
    kept = []
    for position, comment in enumerate(comments):
        if not comment.startswith(ATTRIBUTION_OPENINGS):
            kept.append(comment)
            continue
        if position != 0 or comment != attribution_line:
            raise ValueError(f"{name}: unexpected attribution line {comment!r}")
    return kept


def copy_saved_output(results, output, name, attribution):
    """Write the saved output with its attribution as the first line and its
    other comment lines and rows unchanged below it; return its rows. A
    written output read back, attribution and all, is copied unchanged. Text
    mode reads Windows line endings as LF."""
    with (results / name).open(encoding="utf-8") as saved:
        saved_text = saved.read()
    comments, rows_text = split_leading_comments(saved_text)
    if not rows_text:
        raise ValueError(f"{name}: no header below its comment lines")
    header = rows_text.partition("\n")[0]
    if not header.strip() or header.lstrip("﻿").startswith("#"):
        raise ValueError(f"{name}: no header below its comment lines")
    attribution_line = f"# {attribution}\n"
    kept = comments_below_attribution(comments, attribution_line, name)
    copied = attribution_line + "".join(kept) + rows_text
    (output / name).write_bytes(copied.encode("utf-8"))
    return list(csv.DictReader(io.StringIO(rows_text)))


def matching_rows(rows, column, value):
    """The rows whose column holds the value. None is an error, so a renamed
    label in a saved output cannot draw an empty chart."""
    selected = []
    for row in rows:
        if row[column] == value:
            selected.append(row)
    if not selected:
        raise ValueError(f"The saved output has no row with {column} {value!r}")
    return selected


def row_for(rows, section, item):
    for row in matching_rows(rows, "section", section):
        if row["item"] == item:
            return row
    raise ValueError(f"The saved output has no row for section {section}, {item!r}")


def fixed(value, places):
    """The value at a fixed number of decimal places, halves rounded up."""
    step = Decimal(1).scaleb(-places)
    return str(value.quantize(step, rounding=ROUND_HALF_UP))


def day_label(day):
    """'2025-08-22' as '22 Aug 2025'."""
    year, month, date = day.split("-")
    return f"{int(date)} {MONTH_NAMES[int(month) - 1]} {year}"


def span(first, last):
    if first == last:
        return first
    return f"{first} – {last}"


def output_date_range(rows):
    """The days a saved output covers, from its earliest first date to its
    latest last date, to stand beside a figure in energy units."""
    firsts = []
    lasts = []
    for row in rows:
        if row.get("first_date"):
            firsts.append(row["first_date"])
        if row.get("last_date"):
            lasts.append(row["last_date"])
    if not firsts or not lasts:
        raise ValueError("The saved output holds no dates for its range")
    return span(day_label(min(firsts)), day_label(max(lasts)))


def output_month_range(rows):
    """The settlement months a saved output covers, first to last."""
    months = []
    for row in rows:
        if row.get("settlement_month"):
            months.append(row["settlement_month"])
    if not months:
        raise ValueError("The saved output holds no months for its range")
    return span(month_name(min(months)), month_name(max(months)))


def percentage(part, whole):
    return Decimal(100) * part / whole


def total_of(values):
    total = Decimal(0)
    for value in values:
        total += value
    return total


def fuel_group_name(fuel_group):
    return FUEL_GROUP_NAMES[fuel_group]


def write_chart_csv(output, name, attribution, columns, rows):
    """The values one chart draws, with the attribution as the first line;
    returns the file name."""
    csv_name = f"{name}.csv"
    with (output / csv_name).open("w", newline="", encoding="utf-8") as target:
        target.write(f"# {attribution}\n")
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            values = []
            for column in columns:
                values.append(row[column])
            writer.writerow(values)
    return csv_name


# PNG drawing


def new_figure(row_count):
    height = max(
        MINIMUM_FIGURE_HEIGHT_INCHES, FIGURE_MARGIN_INCHES + INCHES_PER_ROW * row_count
    )
    figure, axes = pyplot.subplots(figsize=(FIGURE_WIDTH_INCHES, height))
    quiet_frame(axes)
    return figure, axes


def quiet_frame(axes):
    """Only the axes that carry values, over a light grid behind the marks."""
    axes.spines["top"].set_visible(False)
    axes.spines["right"].set_visible(False)
    axes.set_axisbelow(True)
    axes.grid(axis="x", color=GRID_COLOUR, linewidth=0.8)


def png_title(axes, title, subtitle_lines):
    lines = []
    for line in [title, *subtitle_lines]:
        lines.extend(textwrap.wrap(line, TITLE_LINE_CHARACTERS, break_on_hyphens=False))
    axes.set_title("\n".join(lines), fontsize=10, loc="left")


def png_label(label):
    return label.replace("|", "\n")


def wrapped_axis_label(text):
    """An axis label in lines that fit the figure: the saved image is cut at
    the figure's edge, so a longer line loses its end."""
    return "\n".join(textwrap.wrap(text, AXIS_LABEL_CHARACTERS, break_on_hyphens=False))


def x_label(axes, text):
    axes.set_xlabel(wrapped_axis_label(text))


def y_label(axes, text):
    axes.set_ylabel(wrapped_axis_label(text))


def row_labels(axes, labels):
    """One row per label, the first at the top."""
    lines = []
    for label in labels:
        lines.append(png_label(label))
    axes.set_yticks(range(len(labels)), lines)
    axes.set_ylim(len(labels) - 0.5, -0.5)


def save_figure(figure, path, handles=None):
    """Any legend goes below the plot, in space kept free for it; the image
    is cropped to what is drawn, so a long title is never cut."""
    if not handles:
        figure.tight_layout()
    else:
        figure.legend(
            handles=handles,
            loc="lower center",
            ncol=len(handles),
            fontsize=8,
            frameon=False,
        )
        legend_inches = LEGEND_ROW_INCHES * 2
        figure.tight_layout(rect=(0, legend_inches / figure.get_figheight(), 1, 1))
    figure.savefig(path, dpi=DPI, bbox_inches="tight", pad_inches=PAD_INCHES)
    pyplot.close(figure)


def bar_label(axes, position, value, text, colour="#3d444d"):
    axes.annotate(
        text,
        (value, position),
        xytext=(LABEL_GAP_PIXELS, 0),
        textcoords="offset points",
        va="center",
        fontsize=8,
        color=colour,
    )


def stacked_bars(axes, rows, parts, colours, scale):
    """Horizontal bars, one per row, with each part stacked in order."""
    lefts = [0.0] * len(rows)
    for (field, name), colour in zip(parts.items(), colours, strict=True):
        widths = []
        for row in rows:
            widths.append(float(row[field]) / scale)
        axes.barh(
            range(len(rows)),
            widths,
            left=lefts,
            height=0.6,
            color=colour,
            edgecolor="white",
            linewidth=1,
            label=name,
        )
        next_lefts = []
        for left, width in zip(lefts, widths, strict=True):
            next_lefts.append(left + width)
        lefts = next_lefts
    return lefts


def legend_handles(axes):
    handles, _labels = axes.get_legend_handles_labels()
    return handles


# Vega-Lite specs


def csv_data(csv_name, number_fields):
    """The chart's CSV by URL, with the fields it reads as numbers parsed."""
    parse = {}
    for field in number_fields:
        parse[field] = "number"
    return altair.UrlData(
        url=f"{SPEC_DATA_FOLDER}/{csv_name}",
        format=altair.CsvDataFormat(type="csv", parse=parse),
    )


def lines_for_box(text, character_pixels, box_pixels):
    """The text in lines as full as a chart box this wide holds."""
    characters = int((box_pixels - BOX_PADDING_PIXELS) / character_pixels)
    return textwrap.wrap(text, characters, break_on_hyphens=False)


def wrapped_to_box(text, character_pixels):
    """A Vega expression: the text wrapped to fill the chart box at its
    width. The box is measured again whenever the plot width changes, that
    is whenever the page is resized."""
    choices = []
    for box_pixels in BOX_WIDTHS_PIXELS:
        lines = lines_for_box(text, character_pixels, box_pixels)
        choices.append(json.dumps(lines, ensure_ascii=False))
    expression = choices[-1]
    narrower = list(zip(BOX_WIDTHS_PIXELS[1:], choices[:-1], strict=True))
    for box_pixels, lines in reversed(narrower):
        expression = f"{BOX_WIDTH} < {box_pixels} ? {lines} : ({expression})"
    return expression


def caption(title, reading):
    """The chart's title above the plot, with how to read the chart under
    it, as one line that write_spec wraps to the box."""
    return altair.TitleParams(
        text=altair.ExprRef(expr=wrapped_to_box(title, TITLE_CHARACTER_PIXELS)),
        subtitle=[reading],
        anchor="start",
    )


def reading_wrapped_to_box(spec):
    """The spec with how to read the chart wrapped to the box like the
    title. Vega-Lite's schema takes only fixed text for a subtitle, so
    Altair cannot write this; Vega-Lite passes the signal through to Vega."""
    title = spec["title"]
    reading = " ".join(title["subtitle"])
    title["subtitle"] = {"signal": wrapped_to_box(reading, READING_CHARACTER_PIXELS)}
    return spec


def page_layout(title, reading, height):
    """As wide as the page allows, at a height in pixels."""
    return {
        "width": "container",
        "height": height,
        "autosize": altair.AutoSizeParams(type="fit-x", contains="padding"),
        "title": caption(title, reading),
        "description": title,
    }


def key_mark(stroke, fill, shape):
    """How one mark looks in a chart's key: its line colour, its fill and
    its symbol (a shape name or an SVG path)."""
    return {"stroke": stroke, "fill": fill, "shape": shape}


def key_legend():
    return altair.Legend(
        title=None,
        orient="bottom",
        direction="vertical",
        symbolSize=110,
        symbolStrokeWidth=2,
        symbolOpacity=1,
        labelLimit=0,
    )


def key_scale(keys, look):
    looks = []
    for mark in keys.values():
        looks.append(mark[look])
    return altair.Scale(domain=list(keys), range=looks)


def key_stroke(keys):
    """A line's colour from the chart's key."""
    return altair.Stroke(
        f"{KEY_FIELD}:N", scale=key_scale(keys, "stroke"), legend=key_legend()
    )


def key_fill(keys):
    """A filled mark's colour (a bar, tick or band) from the chart's key."""
    return altair.Fill(
        f"{KEY_FIELD}:N", scale=key_scale(keys, "fill"), legend=key_legend()
    )


def key_shape(keys):
    return altair.Shape(
        f"{KEY_FIELD}:N", scale=key_scale(keys, "shape"), legend=key_legend()
    )


def keyed(chart, label):
    """The layer's rows named by their entry in the chart's key."""
    return chart.transform_calculate(**{KEY_FIELD: json.dumps(label)})


def keyed_points(keys):
    """A point layer's outline, fill and symbol, all from the chart's key."""
    return {
        "stroke": key_stroke(keys),
        "fill": key_fill(keys),
        "shape": key_shape(keys),
    }


def key_only(keys):
    """The chart's key with no mark of its own showing, for a chart whose
    marks wear the fuel groups' colours (on the colour channel): the key
    draws each mark type in neutrals."""
    return (
        keyed(drawn_once().mark_point(opacity=0), next(iter(keys)))
        .encode(**keyed_points(keys))
        .properties(name="key")
    )


def display_name(field, names):
    """A Vega expression that shows each value of the field under its
    name; a value without one is shown as it is."""
    expression = f"datum.{field}"
    for value, name in reversed(list(names.items())):
        expression = (
            f"datum.{field} == {json.dumps(value)} ? {json.dumps(name)} : {expression}"
        )
    return expression


def row_axis(field, order=None, label_expr="split(datum.label, '|')", chips=False):
    """Rows in the given order, else the CSV's; a label holding '|' is shown
    on two lines. With chips, the labels stand clear of a colour chip."""
    axis = altair.Axis(labelExpr=label_expr)
    if chips:
        axis = altair.Axis(labelExpr=label_expr, labelPadding=CHIP_LABEL_PADDING_PIXELS)
    return altair.Y(
        f"{field}:N",
        sort=order,
        title=None,
        axis=axis,
        scale=altair.Scale(paddingInner=0.3),
    )


def fuel_group_chips(rows_axis):
    """A chip of each fuel group's colour beside its name, for a chart whose
    colour encodes something else."""
    return (
        altair.Chart()
        .mark_point(shape="square", filled=True, opacity=1, size=CHIP_SIZE)
        .encode(
            x=altair.value(CHIP_OFFSET_PIXELS),
            y=rows_axis,
            fill=fuel_group_colour(altair.Fill),
        )
    )


def column_of(rows, column):
    values = []
    for row in rows:
        values.append(row[column])
    return values


def axis_title(lines):
    return altair.Axis(title=lines)


def drawn_once():
    """A layer for a reference mark: the rows counted down to one, so a line,
    band or note is drawn once, not once per row."""
    return altair.Chart().transform_aggregate(rows="count()")


def zero_line():
    return (
        drawn_once()
        .mark_rule(color=COMPARISON_COLOUR)
        .encode(x=altair.datum(0))
        .properties(name="zero line")
    )


def fill_by_name(name_field, names, scheme, columns):
    """Each part in its split grey, from the scheme the page registers for
    its colour mode; Altair knows only Vega's own scheme names, so the name
    goes to Vega as an expression."""
    return altair.Color(
        f"{name_field}:N",
        sort=list(names),
        scale=altair.Scale(
            domain=list(names), scheme=altair.ExprRef(expr=json.dumps(scheme))
        ),
        legend=altair.Legend(title=None, orient="bottom", columns=columns),
    )


def split_greys_light(steps):
    """The light steps of the split greys named, for the PNGs."""
    colours = []
    for step in steps:
        light, _dark = SPLIT_GREYS[step]
        colours.append(light)
    return colours


def text_beside_bar_end(value_field):
    """Text beside a bar's end: right of a positive bar, left of a negative
    one."""
    negative = f"datum.{value_field} < 0"
    return altair.Chart().mark_text(
        align=altair.ExprRef(expr=f"{negative} ? 'right' : 'left'"),
        dx=altair.ExprRef(
            expr=f"{negative} ? -{LABEL_GAP_PIXELS} : {LABEL_GAP_PIXELS}"
        ),
    )


def value_labels(position, value_field, value_format):
    """Each bar's value beside its end."""
    return text_beside_bar_end(value_field).encode(
        text=altair.Text(f"{value_field}:Q", format=value_format), **position
    )


def written_labels(position, value_field, text_field):
    """Each bar's value beside its end, as the chart's CSV writes it."""
    return text_beside_bar_end(value_field).encode(text=f"{text_field}:N", **position)


def label_above(x, y, text_field):
    return (
        altair.Chart()
        .mark_text(baseline="bottom", dy=-7)
        .encode(x=x, y=y, text=f"{text_field}:N")
    )


def stacked_parts(rows_axis, parts, scheme, x_title, tooltip, scale):
    """Bars stacked from the part columns, each part at its value divided by
    the scale, on the given rows; a gap in the page's colour (the page's bar
    stroke) between parts."""
    stack_order = f"indexof({json.dumps(list(parts))}, datum.part)"
    return (
        altair.Chart()
        .transform_fold(list(parts), as_=["part", "amount"])
        .transform_calculate(
            part_name=display_name("part", parts),
            stack_order=stack_order,
            scaled=f"datum.amount / {scale}",
        )
        .mark_bar(strokeWidth=SPLIT_GAP_PIXELS)
        .encode(
            x=altair.X("scaled:Q", stack="zero", axis=axis_title(x_title)),
            y=rows_axis,
            # One column: beside the chips' room it fits a phone.
            color=fill_by_name("part_name", parts.values(), scheme, 1),
            order=altair.Order("stack_order:Q"),
            tooltip=tooltip,
        )
    )


def write_spec(chart, path):
    spec = reading_wrapped_to_box(chart.to_dict())
    text = json.dumps(spec, sort_keys=True, indent=2) + "\n"
    path.write_bytes(text.encode("utf-8"))


# Q2: where the revised energy came from


def moved_energy_by_unit_type(rows):
    matching_rows(rows, "unit_prefix", "2")
    moved = {SUPPLIER_UNITS: Decimal(0)}
    moved[TRANSMISSION_AND_EMBEDDED_UNITS] = Decimal(0)
    moved[OTHER_UNIT_TYPES] = Decimal(0)
    for row in rows:
        unit_type = UNIT_TYPE_BY_PREFIX.get(row["unit_prefix"], OTHER_UNIT_TYPES)
        moved[unit_type] += Decimal(row["moved_mwh"])
    total = total_of(moved.values())
    chart_rows = []
    for unit_type, moved_mwh in moved.items():
        chart_rows.append(
            {
                "unit_type": unit_type,
                "label": UNIT_TYPE_LABELS[unit_type],
                "moved_mwh": fixed(moved_mwh, 3),
                "share_of_moved_pct": fixed(percentage(moved_mwh, total), 6),
            }
        )
    return chart_rows, total


def write_q2_chart(rows, output):
    name = "q2_moved_energy_by_unit_type"
    chart_rows, total = moved_energy_by_unit_type(rows)
    title = Q2_TITLE.format(gigawatt_hours=fixed(total / 1000, 0), week=Q2_WEEK)
    columns = ["unit_type", "label", "moved_mwh", "share_of_moved_pct"]
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = new_figure(len(chart_rows))
    labels = []
    for position, row in enumerate(chart_rows):
        share = float(row["share_of_moved_pct"])
        axes.barh(position, share, height=0.6, color=NEUTRAL_MARK_COLOUR)
        bar_label(axes, position, share, f"{share:.0f}%")
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.set_xlim(0, 100)
    axes.set_xticks(SHARE_TICKS)
    x_label(axes, Q2_AXIS_TITLE)
    png_title(
        axes,
        title,
        ["Between the three-week and two-month settlement runs"],
    )
    save_figure(figure, output / f"{name}.png")

    data = csv_data(csv_name, ["moved_mwh", "share_of_moved_pct"])
    position = {
        "x": altair.X(
            "share_of_moved_pct:Q",
            scale=altair.Scale(domain=[0, 100]),
            axis=altair.Axis(values=SHARE_TICKS, title=[Q2_AXIS_TITLE]),
        ),
        "y": row_axis("label"),
    }
    tooltip = [
        altair.Tooltip("unit_type:N", title="Unit type"),
        altair.Tooltip("moved_mwh:Q", title="Revised, MWh", format=",.0f"),
        altair.Tooltip("share_of_moved_pct:Q", title="Share, %", format=".1f"),
    ]
    # One series: the title and axis name it, so it needs no key.
    bars = (
        altair.Chart()
        .mark_bar(cornerRadiusEnd=BAR_CORNER_RADIUS, fill=NEUTRAL_MARK_COLOUR)
        .encode(tooltip=tooltip, **position)
    )
    shares = (
        altair.Chart()
        .mark_text(align="left", dx=LABEL_GAP_PIXELS)
        .encode(text="share_label:N", **position)
    )
    chart = (
        altair.layer(bars, shares, data=data)
        .transform_calculate(
            share_label="format(datum.share_of_moved_pct, '.0f') + '%'"
        )
        .properties(
            **page_layout(title, Q2_READING, len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS)
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q3: which way each fuel group misses its plan


def context_plan(plan_rows, fuel_group):
    """A fuel group's planned energy over Q3's dates, from the context count."""
    return matching_rows(plan_rows, "fuel_group", fuel_group)[0]


def planned_twh(plan_rows, fuel_group, places):
    """A fuel group's planned energy over Q3's dates, TWh, at the places given."""
    mwh = Decimal(context_plan(plan_rows, fuel_group)["q3_abs_pn_mwh"])
    return fixed(mwh / Decimal(1_000_000), places)


def gap_from_plan_rows(q3_rows, plan_rows):
    """Q3's quartiles per fuel group, in the saved order, with its mean plan
    per unit per half-hour for scale; closed units are left out."""
    chart_rows = []
    for row in q3_rows:
        fuel_group = row["fuel_group"]
        if fuel_group in CLOSED_UNITS:
            continue
        mean_plan = context_plan(plan_rows, fuel_group)["q3_mean_plan_mwh"]
        chart_rows.append(
            {
                "fuel_group": fuel_group,
                "unit_periods": row["unit_periods"],
                "q1_deviation_mwh": row["q1_deviation_mwh"],
                "median_deviation_mwh": row["median_deviation_mwh"],
                "q3_deviation_mwh": row["q3_deviation_mwh"],
                "mean_plan_mwh": mean_plan,
            }
        )
    return chart_rows


def draw_gap_from_plan(rows, dates, path):
    figure, axes = new_figure(len(rows))
    for position, row in enumerate(rows):
        lower = float(row["q1_deviation_mwh"])
        upper = float(row["q3_deviation_mwh"])
        colour = light_colour(row["fuel_group"])
        axes.plot(
            [lower, upper],
            [position, position],
            color=colour,
            alpha=SPREAD_OPACITY,
            linewidth=6,
        )
        axes.plot(float(row["median_deviation_mwh"]), position, "o", color=colour)
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    labels = []
    for row in rows:
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    x_label(
        axes,
        "Plan minus meter, MWh per unit per half-hour "
        "(left: produced more than planned; right: produced less)",
    )
    png_title(
        axes,
        Q3_TITLE,
        [f"Bar: interquartile range of all units' half-hours; dot: median, {dates}."],
    )
    handles = [
        Line2D(
            [],
            [],
            color=KEY_MARK_COLOUR,
            alpha=SPREAD_OPACITY,
            linewidth=6,
            label=Q3_KEY_SPREAD,
        ),
        Line2D(
            [], [], color=KEY_MARK_COLOUR, marker="o", linestyle="", label=Q3_KEY_MEDIAN
        ),
    ]
    save_figure(figure, path, handles)


def write_q3_chart(q3_rows, plan_rows, output):
    name = "q3_gap_from_plan_by_fuel_group"
    chart_rows = gap_from_plan_rows(q3_rows, plan_rows)
    wind_plan = context_plan(plan_rows, "wind")
    scale = Q3_SCALE.format(
        median=fixed(Decimal(wind_plan["q3_median_plan_mwh"]), 1),
        mean=fixed(Decimal(wind_plan["q3_mean_plan_mwh"]), 1),
    )
    reading = f"{Q3_READING} {scale}"
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    draw_gap_from_plan(chart_rows, output_date_range(q3_rows), output / f"{name}.png")

    measures = [
        "q1_deviation_mwh",
        "median_deviation_mwh",
        "q3_deviation_mwh",
        "mean_plan_mwh",
    ]
    data = csv_data(csv_name, measures)
    fuel_group = row_axis("fuel_group_name")
    x_axis = axis_title(
        [
            "Plan minus meter, megawatt-hours (MWh)",
            "per unit per half-hour,",
            output_date_range(q3_rows),
            "left: produced more than planned · right: less",
        ]
    )
    keys = {
        Q3_KEY_SPREAD: key_mark(PALE_KEY_COLOUR, PALE_KEY_COLOUR, BAR_SYMBOL),
        Q3_KEY_MEDIAN: key_mark(KEY_MARK_COLOUR, KEY_MARK_COLOUR, "circle"),
    }
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("unit_periods:Q", title="Half-hours, all units", format=","),
        altair.Tooltip(
            "q1_deviation_mwh:Q", title="25th percentile, MWh", format=".1f"
        ),
        altair.Tooltip("median_deviation_mwh:Q", title="Median, MWh", format=".1f"),
        altair.Tooltip(
            "q3_deviation_mwh:Q", title="75th percentile, MWh", format=".1f"
        ),
        altair.Tooltip(
            "mean_plan_mwh:Q",
            title="Mean plan per unit per half-hour, MWh (for scale)",
            format=".1f",
        ),
    ]
    spread = keyed(
        altair.Chart().mark_rule(
            strokeWidth=8, strokeCap="round", opacity=SPREAD_OPACITY
        ),
        Q3_KEY_SPREAD,
    ).encode(
        x=altair.X("q1_deviation_mwh:Q", axis=x_axis),
        x2="q3_deviation_mwh:Q",
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    middle = keyed(
        altair.Chart().mark_point(filled=True, size=80, opacity=1), Q3_KEY_MEDIAN
    ).encode(
        x="median_deviation_mwh:Q",
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    chart = (
        altair.layer(zero_line(), spread, middle, key_only(keys), data=data)
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .properties(**page_layout(Q3_TITLE, reading, len(chart_rows) * ROW_STEP_PIXELS))
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q3, for scale: each group's metered energy against its planned energy


def against_plan_label(share):
    """'15% below' or '19% above': the whole percentage, halves rounded away
    from zero, with its direction in words. A gap that rounds to nothing
    keeps its direction, as 'under 1%'."""
    if share == 0:
        return "level with plan"
    direction = "below"
    if share > 0:
        direction = "above"
    size = fixed(abs(share), 0)
    if size == "0":
        return f"under 1% {direction}"
    return f"{size}% {direction}"


def energy_against_plan_rows(q3_rows):
    """Per one-way fuel group, in the saved order, its metered and planned
    energy over Q3's half-hours and the first as a percentage above or below
    the second. A group with no planned energy is refused."""
    chart_rows = []
    for row in q3_rows:
        fuel_group = row["fuel_group"]
        if fuel_group not in ONE_WAY_GROUPS:
            continue
        metered = Decimal(row["abs_metered_mwh"])
        planned = Decimal(row["abs_pn_mwh"])
        if planned <= 0:
            raise ValueError(
                f"The saved output holds no planned energy for {fuel_group}"
            )
        share = percentage(metered - planned, planned)
        chart_rows.append(
            {
                "fuel_group": fuel_group,
                "unit_periods": row["unit_periods"],
                "metered_mwh": row["abs_metered_mwh"],
                "planned_mwh": row["abs_pn_mwh"],
                "against_plan_pct": fixed(share, 4),
                "label": against_plan_label(share),
            }
        )
    if not chart_rows:
        raise ValueError("The saved output has no row for a one-way fuel group")
    return chart_rows


def draw_energy_against_plan(rows, dates, path):
    figure, axes = new_figure(len(rows))
    labels = []
    for position, row in enumerate(rows):
        share = float(row["against_plan_pct"])
        axes.barh(position, share, height=0.6, color=light_colour(row["fuel_group"]))
        signed_bar_label(axes, position, share, row["label"])
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    axes.margins(x=0.25)
    x_label(
        axes,
        "Metered energy against planned energy, %, power a unit draws added in as "
        "positive (left: below plan; right: above)",
    )
    png_title(
        axes, Q3_ENERGY_TITLE, [f"All half-hours of each group's units, {dates}."]
    )
    save_figure(figure, path)


def write_q3_energy_chart(q3_rows, output):
    name = "q3_energy_against_plan_by_fuel_group"
    chart_rows = energy_against_plan_rows(q3_rows)
    dates = output_date_range(q3_rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    draw_energy_against_plan(chart_rows, dates, output / f"{name}.png")

    data = csv_data(csv_name, ["metered_mwh", "planned_mwh", "against_plan_pct"])
    names_in_order = []
    for row in chart_rows:
        names_in_order.append(fuel_group_name(row["fuel_group"]))
    position = {
        "x": altair.X(
            "against_plan_pct:Q",
            scale=altair.Scale(padding=Q3_ENERGY_LABEL_ROOM_PIXELS),
            axis=axis_title(
                [
                    "Metered energy against planned energy, %,",
                    "power a unit draws added in as positive,",
                    dates,
                    "left: below plan · right: above plan",
                ]
            ),
        ),
        "y": row_axis("fuel_group_name", names_in_order),
    }
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("label:N", title="Metered against planned"),
        altair.Tooltip(
            "metered_twh:Q",
            title="Metered, TWh (power drawn added in as positive)",
            format=".2f",
        ),
        altair.Tooltip(
            "planned_twh:Q",
            title="Planned, TWh (power drawn added in as positive)",
            format=".2f",
        ),
        altair.Tooltip("unit_periods:Q", title="Half-hours, all units", format=","),
    ]
    # Each bar wears its group's colour and stands on its group's row, so
    # the row names are the key.
    bars = (
        altair.Chart()
        .mark_bar(cornerRadiusEnd=BAR_CORNER_RADIUS)
        .encode(color=fuel_group_colour(altair.Color), tooltip=tooltip, **position)
    )
    chart = (
        altair.layer(
            zero_line(),
            bars,
            written_labels(position, "against_plan_pct", "label"),
            data=data,
        )
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES),
            metered_twh="datum.metered_mwh / 1000000",
            planned_twh="datum.planned_mwh / 1000000",
        )
        .properties(
            **page_layout(
                Q3_ENERGY_TITLE, Q3_ENERGY_READING, len(chart_rows) * ROW_STEP_PIXELS
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q12: how much of the gap NESO instructed


def instructed_share_rows(rows):
    """Per fuel group, largest gap first, the two parts and the instructed
    share; closed units and links are left out."""
    chart_rows = []
    for row in rows:
        if row["fuel_group"] in CLOSED_UNITS_AND_LINKS:
            continue
        chart_rows.append(
            {
                "fuel_group": row["fuel_group"],
                "unit_periods": row["unit_periods"],
                "instructed_mwh": row["abs_instructed_deviation_mwh"],
                "rest_mwh": row["abs_unexplained_shortfall_mwh"],
                "parts_mwh": str(
                    Decimal(row["abs_instructed_deviation_mwh"])
                    + Decimal(row["abs_unexplained_shortfall_mwh"])
                ),
                "instructed_share_pct": fixed(
                    Decimal(100) * Decimal(row["instructed_share_of_abs_deviation"]), 4
                ),
            }
        )
    return sorted(chart_rows, key=largest_parts_first)


def largest_parts_first(row):
    return (-Decimal(row["parts_mwh"]), row["fuel_group"])


def write_q12_chart(rows, q3_rows, plan_rows, output):
    """Q12's output holds no dates; it reads Q3's half-hours, so its range is
    Q3's, and so are the planned energies set beside it for scale."""
    name = "q12_instructed_share_by_fuel_group"
    chart_rows = instructed_share_rows(rows)
    dates = output_date_range(q3_rows)
    scale = Q12_SCALE.format(
        wind=planned_twh(plan_rows, "wind", 0),
        gas=planned_twh(plan_rows, "gas_turbine", 1),
    )
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = new_figure(len(chart_rows))
    ends = stacked_bars(
        axes, chart_rows, Q12_PARTS, split_greys_light(SPLIT_TWO), 1_000_000
    )
    for position, row in enumerate(chart_rows):
        share = float(row["instructed_share_pct"])
        bar_label(axes, position, ends[position], f"{share:.0f}% instructed")
    labels = []
    for row in chart_rows:
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    axes.set_xlim(0, max(ends) * BAR_LABEL_ROOM)
    x_label(axes, "Size of each part of the gap between plan and meter, TWh")
    png_title(axes, Q12_TITLE, [f"Instructed share at each bar's end; {dates}"])
    save_figure(figure, output / f"{name}.png", legend_handles(axes))

    data = csv_data(
        csv_name, ["instructed_mwh", "rest_mwh", "parts_mwh", "instructed_share_pct"]
    )
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("part_name:N", title="Part"),
        altair.Tooltip("scaled:Q", title="TWh", format=".2f"),
        altair.Tooltip(
            "instructed_share_pct:Q", title="Instructed share, %", format=".0f"
        ),
    ]
    rows_axis = row_axis("fuel_group_name", chips=True)
    bars = stacked_parts(
        rows_axis,
        Q12_PARTS,
        SPLIT_TWO_SCHEME,
        ["Size of each part of the gap,", "terawatt-hours (TWh),", dates],
        tooltip,
        1_000_000,
    )
    shares = (
        altair.Chart()
        .transform_calculate(
            parts_twh="datum.parts_mwh / 1000000",
            share_label=("format(datum.instructed_share_pct, '.0f') + '% instructed'"),
        )
        .mark_text(align="left", dx=LABEL_GAP_PIXELS)
        .encode(x="parts_twh:Q", y=rows_axis, text="share_label:N")
    )
    chart = (
        altair.layer(bars, shares, fuel_group_chips(rows_axis), data=data)
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .properties(
            **page_layout(
                Q12_TITLE, f"{Q12_READING} {scale}", len(chart_rows) * ROW_STEP_PIXELS
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q5: under-delivery by whether an outage was published


def summed_mwh(by_class, outage_classes):
    total = Decimal(0)
    for outage_class in outage_classes:
        row = by_class.get(outage_class)
        if row is not None:
            total += Decimal(row["positive_shortfall_mwh"])
    return total


def notice_rows(rows):
    """Per fuel group, largest first, under-delivery by notice and the share
    with one; closed units and links are left out."""
    by_group = {}
    for row in matching_rows(rows, "section", "2"):
        fuel_group = row["fuel_group"]
        if fuel_group in CLOSED_UNITS_AND_LINKS:
            continue
        if fuel_group not in by_group:
            by_group[fuel_group] = {}
        by_group[fuel_group][row["item"]] = row
    chart_rows = []
    for fuel_group, by_class in by_group.items():
        planned = summed_mwh(by_class, Q5_PLANNED_CLASSES)
        unplanned = summed_mwh(by_class, Q5_UNPLANNED_CLASSES)
        no_notice = summed_mwh(by_class, Q5_NO_NOTICE_CLASSES)
        total = planned + unplanned + no_notice
        chart_rows.append(
            {
                "fuel_group": fuel_group,
                "planned_mwh": str(planned),
                "unplanned_mwh": str(unplanned),
                "no_notice_mwh": str(no_notice),
                "total_mwh": str(total),
                "with_notice_pct": fixed(percentage(planned + unplanned, total), 4),
            }
        )
    return sorted(chart_rows, key=largest_total_first)


def largest_total_first(row):
    return (-Decimal(row["total_mwh"]), row["fuel_group"])


def share_with_a_notice(rows):
    """For all units together, the share of under-delivery with a notice."""
    overall = {}
    for row in matching_rows(rows, "section", "1"):
        overall[row["item"]] = row
    with_notice = summed_mwh(overall, Q5_PLANNED_CLASSES + Q5_UNPLANNED_CLASSES)
    total = Decimal(row_for(rows, "1", "total")["positive_shortfall_mwh"])
    return percentage(with_notice, total)


def wind_share_of_plan(chart_rows, plan_rows):
    """Wind's under-delivery as a whole-number % of the energy it planned over
    Q3's dates (a day shorter than Q5's), for scale."""
    wind = matching_rows(chart_rows, "fuel_group", "wind")[0]
    planned = Decimal(context_plan(plan_rows, "wind")["q3_abs_pn_mwh"])
    return fixed(percentage(Decimal(wind["total_mwh"]), planned), 0)


def write_q5_chart(rows, plan_rows, output):
    name = "q5_under_delivery_by_outage_notice"
    chart_rows = notice_rows(rows)
    reading = f"{Q5_READING} {Q5_SCALE.format(share=wind_share_of_plan(chart_rows, plan_rows))}"
    title = Q5_TITLE.format(share=fixed(share_with_a_notice(rows), 0))
    dates = output_date_range(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    colours = split_greys_light(SPLIT_THREE)

    figure, axes = new_figure(len(chart_rows))
    ends = stacked_bars(axes, chart_rows, Q5_SEGMENTS, colours, 1_000_000)
    for position, row in enumerate(chart_rows):
        share = float(row["with_notice_pct"])
        bar_label(axes, position, ends[position], f"{share:.0f}% with notice")
    labels = []
    for row in chart_rows:
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    axes.set_xlim(0, max(ends) * BAR_LABEL_ROOM)
    x_label(axes, "Under-delivery, TWh")
    png_title(
        axes, title, [f"Share with a published outage at each bar's end; {dates}"]
    )
    save_figure(figure, output / f"{name}.png", legend_handles(axes))

    data = csv_data(csv_name, [*Q5_SEGMENTS, "total_mwh", "with_notice_pct"])
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("part_name:N", title="Outage notice"),
        altair.Tooltip("scaled:Q", title="TWh", format=".2f"),
        altair.Tooltip("with_notice_pct:Q", title="With a notice, %", format=".0f"),
    ]
    rows_axis = row_axis("fuel_group_name", chips=True)
    bars = stacked_parts(
        rows_axis,
        Q5_SEGMENTS,
        SPLIT_THREE_SCHEME,
        ["Under-delivery, terawatt-hours (TWh),", dates],
        tooltip,
        1_000_000,
    )
    shares = (
        altair.Chart()
        .transform_calculate(
            total_twh="datum.total_mwh / 1000000",
            share_label=("format(datum.with_notice_pct, '.0f') + '% with notice'"),
        )
        .mark_text(align="left", dx=LABEL_GAP_PIXELS)
        .encode(x="total_twh:Q", y=rows_axis, text="share_label:N")
    )
    chart = (
        altair.layer(bars, shares, fuel_group_chips(rows_axis), data=data)
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .properties(**page_layout(title, reading, len(chart_rows) * ROW_STEP_PIXELS))
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q23: how far units miss their plans when not instructed


def monthly_gaps(rows):
    """Per fuel group, its rows by month; closed units are left out, and a
    group without a colour is refused."""
    by_group = {}
    for row in matching_rows(rows, "section", "1"):
        fuel_group = row["fuel_group"]
        if fuel_group in CLOSED_UNITS:
            continue
        if fuel_group not in FUEL_GROUP_COLOURS:
            raise ValueError(f"Fuel group {fuel_group!r} has no colour")
        if fuel_group not in by_group:
            by_group[fuel_group] = {}
        by_group[fuel_group][row["settlement_month"]] = row
    return by_group


def chart_month_rows(by_month, months):
    """The group's rows for the months, in order; a missing month is refused,
    so no line is drawn across a gap."""
    rows = []
    for month in months:
        if month not in by_month:
            raise ValueError(f"The saved output has no row for month {month}")
        rows.append(by_month[month])
    return rows


def column_values(rows, column):
    values = []
    for row in rows:
        values.append(Decimal(row[column]))
    return values


def fewest_units(rows):
    return min(column_values(rows, "units"))


def typical_percentile(rows):
    """The median of the monthly 90th percentiles, for groups thick enough for
    one."""
    if fewest_units(rows) < Q23_UNITS_FOR_A_PERCENTILE:
        return ""
    return fixed(statistics.median(column_values(rows, "p90_absolute_pct")), 4)


def one_decimal_label(value, suffix=""):
    if value == "":
        return ""
    return fixed(Decimal(value), 1) + suffix


def groups_in_colour_order(by_group):
    groups = []
    for fuel_group in FUEL_GROUP_COLOURS:
        if fuel_group in by_group:
            groups.append(fuel_group)
    return groups


def refused_past(value, top):
    if Decimal(value) > top:
        raise ValueError(f"{value} lies past the chart's scale, which ends at {top}")


def typical_gap_rows(rows):
    """Per fuel group, largest first: the median of its 12 whole months'
    median gaps and of their 90th percentiles, with their labels."""
    chart_rows = []
    for fuel_group, by_month in monthly_gaps(rows).items():
        whole = chart_month_rows(by_month, Q23_WHOLE_MONTHS)
        typical = fixed(
            statistics.median(column_values(whole, "median_absolute_pct")), 4
        )
        one_in_ten = typical_percentile(whole)
        for value in (typical, one_in_ten):
            if value:
                refused_past(value, Q23_TYPICAL_AXIS_TOP)
        chart_rows.append(
            {
                "fuel_group": fuel_group,
                "fewest_units": str(fewest_units(whole)),
                "typical_pct": typical,
                "typical_label": one_decimal_label(typical, "%"),
                "one_in_ten_pct": one_in_ten,
                "one_in_ten_label": one_decimal_label(one_in_ten, "%"),
            }
        )
    return sorted(chart_rows, key=largest_typical_gap_first)


def largest_typical_gap_first(row):
    return (-Decimal(row["typical_pct"]), row["fuel_group"])


def end_name_heights(end_values):
    """Where each line's name sits at its end, top first: at the line's end,
    moved only as far as keeps END_NAME_GAP between names and every name
    above the floor."""
    ordered = sorted(end_values.items(), key=largest_end_first)
    heights = []
    for position, (_fuel_group, value) in enumerate(ordered):
        height = value
        if position > 0:
            height = min(value, heights[-1] - Q23_END_NAME_GAP)
        heights.append(height)
    for position in range(len(heights) - 1, -1, -1):
        lowest = Q23_END_NAME_FLOOR
        if position < len(heights) - 1:
            lowest = heights[position + 1] + Q23_END_NAME_GAP
        heights[position] = max(heights[position], lowest)
    placed = {}
    for (fuel_group, _value), height in zip(ordered, heights, strict=True):
        placed[fuel_group] = fixed(height, 3)
    return placed


def largest_end_first(item):
    fuel_group, value = item
    return (-value, fuel_group)


def month_name(month):
    year, number, _day = month.split("-")
    return f"{MONTH_NAMES[int(number) - 1]} {year}"


def monthly_gap_rows(rows):
    """Per fuel group, in colour order, its median gap in each chart month,
    the provisional month marked, and where its line's name sits."""
    by_group = monthly_gaps(rows)
    groups = groups_in_colour_order(by_group)
    end_values = {}
    for fuel_group in groups:
        end_row = chart_month_rows(by_group[fuel_group], [Q23_PROVISIONAL_MONTH])[0]
        end_values[fuel_group] = Decimal(end_row["median_absolute_pct"])
    end_heights = end_name_heights(end_values)
    chart_rows = []
    for fuel_group in groups:
        month_rows = chart_month_rows(by_group[fuel_group], Q23_CHART_MONTHS)
        for month, row in zip(Q23_CHART_MONTHS, month_rows, strict=True):
            refused_past(row["median_absolute_pct"], Q23_MONTHLY_AXIS_TOP)
            provisional = month == Q23_PROVISIONAL_MONTH
            end_name = ""
            if provisional:
                end_name = end_heights[fuel_group]
            chart_rows.append(
                {
                    "fuel_group": fuel_group,
                    "month": month,
                    "month_name": month_name(month),
                    "gap_pct": row["median_absolute_pct"],
                    "gap_label": one_decimal_label(row["median_absolute_pct"]),
                    "units": row["units"],
                    "provisional": yes_or_no(provisional),
                    "dashed": yes_or_no(month >= Q23_DASHED_FROM_MONTH),
                    "end_name_pct": end_name,
                }
            )
    return chart_rows


def yes_or_no(flag):
    if flag:
        return "yes"
    return "no"


def wind_and_the_rest(rows, value_field):
    """The emphasised group's values and every other group's, checked to stay
    under the title's figure for them."""
    emphasised = []
    others = []
    for row in rows:
        if row["fuel_group"] == Q23_EMPHASISED_GROUP:
            emphasised.append(Decimal(row[value_field]))
        else:
            others.append(Decimal(row[value_field]))
    if not emphasised:
        raise ValueError(f"The saved output has no {Q23_EMPHASISED_GROUP} rows")
    return emphasised, others


def typical_title(chart_rows):
    """The title, once the data show wind furthest from plan."""
    wind, others = wind_and_the_rest(chart_rows, "typical_pct")
    for value in others:
        if value >= wind[0]:
            raise ValueError(f"A median gap of {value} breaks the title's claim")
    return Q23_TYPICAL_TITLE


def monthly_title(chart_rows):
    """The title, once the data show wind furthest from plan in every whole
    month."""
    whole_months = []
    for row in chart_rows:
        if row["provisional"] == "no":
            whole_months.append(row)
    by_month = {}
    for row in whole_months:
        by_month.setdefault(row["month"], []).append(row)
    for month, rows in by_month.items():
        wind, others = wind_and_the_rest(rows, "gap_pct")
        for value in others:
            if value >= wind[0]:
                raise ValueError(
                    f"A gap of {value} in {month} breaks the title's claim"
                )
    return Q23_MONTHLY_TITLE


def light_colour(fuel_group):
    light, _dark = FUEL_GROUP_COLOURS[fuel_group]
    return light


def fuel_group_colour(channel):
    """A mark's colour by fuel group, from the scheme the page registers for
    its colour mode; no legend, as the chart names each group beside it."""
    names = []
    for fuel_group in FUEL_GROUP_COLOURS:
        names.append(fuel_group_name(fuel_group))
    # Altair knows only Vega's own scheme names, so the name goes to Vega as
    # an expression.
    scheme = altair.ExprRef(expr=json.dumps(FUEL_GROUP_SCHEME))
    return channel(
        "fuel_group_name:N",
        scale=altair.Scale(domain=names, scheme=scheme),
        legend=None,
    )


def whole_month_span():
    """Q23's whole months, first to last, as 'Sep 2025 – Aug 2026'."""
    return span(month_name(Q23_WHOLE_MONTHS[0]), month_name(Q23_WHOLE_MONTHS[-1]))


def wind_planned_scale(capacity_rows):
    """For scale, the lowest and highest month of the median wind unit's
    planned output over Q23's whole months, % of capacity, from the context
    count; a whole month the count lacks is refused."""
    planned = []
    for month in Q23_WHOLE_MONTHS:
        share = planned_share(capacity_rows, Q23_EMPHASISED_GROUP, month)
        planned.append(Decimal(share))
    return Q23_SCALE.format(low=fixed(min(planned), 0), high=fixed(max(planned), 0))


def draw_typical_gaps(rows, title, path):
    figure, axes = new_figure(len(rows))
    for position, row in enumerate(rows):
        colour = light_colour(row["fuel_group"])
        typical = float(row["typical_pct"])
        if row["one_in_ten_pct"]:
            one_in_ten = float(row["one_in_ten_pct"])
            axes.barh(
                position,
                one_in_ten - typical,
                left=typical,
                height=0.15,
                color=colour,
                alpha=0.4,
            )
            bar_label(axes, position, one_in_ten, row["one_in_ten_label"])
        axes.barh(position, typical, height=0.5, color=colour)
        axes.annotate(
            row["typical_label"],
            (typical, position - 0.3),
            xytext=(LABEL_GAP_PIXELS, 0),
            textcoords="offset points",
            va="bottom",
            fontsize=8,
            color="#3d444d",
        )
    labels = []
    for row in rows:
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    axes.set_xlim(0, Q23_TYPICAL_AXIS_TOP)
    x_label(axes, f"Gap between plan and meter, % of capacity, {whole_month_span()}")
    png_title(axes, title, [Q23_TYPICAL_READING])
    handles = [
        Line2D([], [], color=COMPARISON_COLOUR, linewidth=8, label=Q23_KEY_TYPICAL),
        Line2D(
            [],
            [],
            color=COMPARISON_COLOUR,
            alpha=0.4,
            linewidth=3,
            label=Q23_KEY_ONE_IN_TEN,
        ),
    ]
    save_figure(figure, path, handles)


def write_q23_typical_chart(rows, capacity_rows, output):
    name = "q23_typical_gap_by_fuel_group"
    chart_rows = typical_gap_rows(rows)
    title = typical_title(chart_rows)
    reading = f"{Q23_TYPICAL_READING} {wind_planned_scale(capacity_rows)}"
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    draw_typical_gaps(chart_rows, title, output / f"{name}.png")

    data = csv_data(csv_name, ["typical_pct", "one_in_ten_pct"])
    # Largest gap first, as the CSV; the first layer holds only the groups
    # with a pale line, so the order is given.
    names_in_order = []
    for row in chart_rows:
        names_in_order.append(fuel_group_name(row["fuel_group"]))
    fuel_group = row_axis("fuel_group_name", names_in_order)
    gap_axis = altair.X(
        "typical_pct:Q",
        scale=altair.Scale(domain=[0, Q23_TYPICAL_AXIS_TOP], nice=False),
        axis=axis_title(
            [
                "Gap between plan and meter, % of capacity,",
                whole_month_span(),
                "further right: further from plan",
            ]
        ),
    )
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("typical_label:N", title="Median gap"),
        altair.Tooltip("one_in_ten_label:N", title="90th percentile"),
        altair.Tooltip("fewest_units:N", title="Units, fewest in a month"),
    ]
    keys = {
        Q23_KEY_TYPICAL: key_mark(COMPARISON_COLOUR, COMPARISON_COLOUR, BAR_SYMBOL),
        Q23_KEY_ONE_IN_TEN: key_mark(PALE_KEY_COLOUR, PALE_KEY_COLOUR, THIN_BAR_SYMBOL),
    }
    has_pale_line = "isValid(datum.one_in_ten_pct)"
    pale_line = keyed(
        altair.Chart()
        .transform_filter(has_pale_line)
        .mark_bar(height=6, opacity=0.4, cornerRadiusEnd=3),
        Q23_KEY_ONE_IN_TEN,
    ).encode(
        x=gap_axis,
        x2="one_in_ten_pct:Q",
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    bars = keyed(
        altair.Chart().mark_bar(height=16, cornerRadiusEnd=4), Q23_KEY_TYPICAL
    ).encode(
        x=gap_axis,
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    # The bar's value sits above a pale line that runs on from its end.
    typical_labels = (
        altair.Chart()
        .mark_text(
            align="left",
            dx=LABEL_GAP_PIXELS,
            baseline=altair.ExprRef(expr=f"{has_pale_line} ? 'bottom' : 'middle'"),
            dy=altair.ExprRef(expr=f"{has_pale_line} ? -5 : 0"),
        )
        .encode(x="typical_pct:Q", y=fuel_group, text="typical_label:N")
    )
    one_in_ten_labels = (
        altair.Chart()
        .transform_filter(has_pale_line)
        .mark_text(align="left", dx=LABEL_GAP_PIXELS)
        .encode(x="one_in_ten_pct:Q", y=fuel_group, text="one_in_ten_label:N")
    )
    key = key_only(keys)
    chart = (
        altair.layer(
            pale_line,
            bars,
            typical_labels,
            one_in_ten_labels,
            key,
            data=data,
        )
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .properties(**page_layout(title, reading, len(chart_rows) * ROW_STEP_PIXELS))
    )
    write_spec(chart, output / f"{name}.vl.json")


def draw_monthly_gaps(rows, title, path):
    figure, axes = pyplot.subplots(figsize=(FIGURE_WIDTH_INCHES, 4.5))
    quiet_frame(axes)
    axes.grid(axis="y", color=GRID_COLOUR, linewidth=0.8)
    last = len(Q23_CHART_MONTHS) - 1
    axes.axvspan(last - 0.5, last + 0.4, color=COMPARISON_COLOUR, alpha=0.15)
    axes.annotate(
        "provisional",
        (last - 0.5, Q23_MONTHLY_AXIS_TOP),
        xytext=(-2, -2),
        textcoords="offset points",
        ha="right",
        va="top",
        fontsize=8,
        fontstyle="italic",
        color="#3d444d",
    )
    by_group = {}
    for row in rows:
        by_group.setdefault(row["fuel_group"], []).append(row)
    for fuel_group, group_rows in by_group.items():
        colour = light_colour(fuel_group)
        width = 2.5 if fuel_group == Q23_EMPHASISED_GROUP else 1.5
        values = []
        for row in group_rows:
            values.append(float(row["gap_pct"]))
        axes.plot(range(last), values[:last], color=colour, linewidth=width)
        axes.plot(
            [last - 1, last],
            values[last - 1 :],
            color=colour,
            linewidth=width,
            linestyle=(0, (3, 2)),
        )
        axes.plot(
            last, values[last], "o", markerfacecolor="white", markeredgecolor=colour
        )
        for position, row in enumerate(group_rows):
            if not row["end_name_pct"]:
                continue
            end_name = float(row["end_name_pct"])
            axes.plot(
                [position + 0.1, position + 0.3],
                [values[position], end_name],
                color=colour,
            )
            axes.annotate(
                fuel_group_name(fuel_group),
                (position + 0.3, end_name),
                xytext=(LABEL_GAP_PIXELS, 0),
                textcoords="offset points",
                va="center",
                fontsize=8,
                fontweight="bold" if fuel_group == Q23_EMPHASISED_GROUP else "normal",
                color="#3d444d",
            )
    month_labels = []
    for month in Q23_CHART_MONTHS:
        month_labels.append(month_name(month).replace(" ", "\n"))
    axes.set_xticks(range(len(Q23_CHART_MONTHS)), month_labels, fontsize=7)
    axes.set_xlim(-0.5, last + 2)
    axes.set_ylim(0, Q23_MONTHLY_AXIS_TOP)
    y_label(axes, "Median gap, % of capacity")
    png_title(axes, title, [Q23_MONTHLY_READING])
    save_figure(figure, path)


def utc_date(day):
    year, month, date = day.split("-")
    return altair.DateTime(year=int(year), month=int(month), date=int(date), utc=True)


def with_planned_output(chart_rows, capacity_rows):
    """Each group-month with the median unit's planned output as a % of
    capacity, from the context count, for scale; a month the count lacks is
    refused."""
    for row in chart_rows:
        planned = planned_share(capacity_rows, row["fuel_group"], row["month"])
        row["planned_label"] = one_decimal_label(planned)
    return chart_rows


def planned_share(capacity_rows, fuel_group, month):
    """The median unit's planned output for the group and month, % of
    capacity, from the context count; a month the count lacks is refused."""
    planned = None
    for capacity_row in matching_rows(capacity_rows, "fuel_group", fuel_group):
        if capacity_row["settlement_month"] == month:
            planned = capacity_row["median_unit_planned_pct_of_capacity"]
    if planned is None:
        raise ValueError(
            f"The context count has no planned output for {fuel_group} in {month}"
        )
    return planned


def write_q23_monthly_chart(rows, capacity_rows, output):
    name = "q23_monthly_gap_by_fuel_group"
    chart_rows = with_planned_output(monthly_gap_rows(rows), capacity_rows)
    title = monthly_title(chart_rows)
    reading = f"{Q23_MONTHLY_READING} {wind_planned_scale(capacity_rows)}"
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    draw_monthly_gaps(chart_rows, title, output / f"{name}.png")

    data = altair.UrlData(
        url=f"{SPEC_DATA_FOLDER}/{csv_name}",
        format=altair.CsvDataFormat(
            type="csv",
            parse={
                "month": "utc:'%Y-%m-%d'",
                "gap_pct": "number",
                "end_name_pct": "number",
            },
        ),
    )
    month_ticks = []
    for month in Q23_CHART_MONTHS:
        month_ticks.append(utc_date(month))
    # The year under September and January.
    month_label = (
        "indexof(['01', '09'], utcFormat(datum.value, '%m')) >= 0"
        " ? [utcFormat(datum.value, '%b'), utcFormat(datum.value, '%Y')]"
        " : utcFormat(datum.value, '%b')"
    )
    # The scale and axis are set once, on the whole months' lines.
    month_axis = altair.X(
        "month:T",
        scale=altair.Scale(type="utc", nice=False, padding=Q23_TIME_PADDING_PIXELS),
        axis=altair.Axis(
            values=month_ticks,
            labelExpr=month_label,
            labelOverlap="parity",
            title=None,
            grid=False,
        ),
    )
    month = altair.X("month:T")
    gap = altair.Y(
        "gap_pct:Q",
        scale=altair.Scale(domain=[0, Q23_MONTHLY_AXIS_TOP], nice=False),
        axis=altair.Axis(
            values=list(range(0, Q23_MONTHLY_AXIS_TOP + 1, 2)),
            title=["Median gap, % of capacity", "higher: further from plan"],
        ),
    )
    end_name = altair.Y("end_name_pct:Q")
    colour = fuel_group_colour(altair.Stroke)
    emphasised = f"datum.fuel_group == {json.dumps(Q23_EMPHASISED_GROUP)}"
    line_width = altair.condition(emphasised, altair.value(3), altair.value(2))
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("month_name:N", title="Month"),
        altair.Tooltip("gap_label:N", title="Median gap, %"),
        altair.Tooltip("units:N", title="Units"),
        altair.Tooltip(
            "planned_label:N", title="Median unit's plan, % of capacity (for scale)"
        ),
    ]
    is_whole_month = "datum.provisional == 'no'"
    is_provisional = "datum.provisional == 'yes'"
    band_start = utc_date(Q23_BAND_FROM)
    band = (
        drawn_once()
        .mark_rect(fill=BAND_FILL)
        .encode(
            x=altair.XDatum(band_start, type="temporal"),
            x2=altair.X2Datum(utc_date(Q23_BAND_TO)),
            y=altair.value(0),
            y2=altair.value("height"),
        )
        .properties(name="provisional band")
    )
    band_word = (
        drawn_once()
        .mark_text(align="right", baseline="top", dx=-2, dy=4, fontStyle="italic")
        .encode(
            x=altair.XDatum(band_start, type="temporal"),
            y=altair.value(0),
            text=altair.value("provisional"),
        )
    )
    whole_months = (
        altair.Chart()
        .transform_filter(is_whole_month)
        .mark_line(strokeCap="round", strokeJoin="round")
        .encode(
            x=month_axis, y=gap, stroke=colour, strokeWidth=line_width, tooltip=tooltip
        )
    )
    dashed_end = (
        altair.Chart()
        .transform_filter("datum.dashed == 'yes'")
        .mark_line(strokeDash=[4, 3])
        .encode(x=month, y=gap, stroke=colour, strokeWidth=line_width)
    )
    to_its_name = (
        altair.Chart()
        .transform_filter(is_provisional)
        .mark_rule(xOffset=7, x2Offset=15, strokeWidth=1.5)
        .encode(
            x=month,
            y=gap,
            x2=altair.X2("month"),
            y2=altair.Y2("end_name_pct"),
            stroke=colour,
        )
        .properties(name="connector")
    )
    hollow_end = (
        altair.Chart()
        .transform_filter(is_provisional)
        .mark_point(filled=False, size=60, strokeWidth=2, opacity=1)
        .encode(x=month, y=gap, stroke=colour, tooltip=tooltip)
    )
    names = (
        altair.Chart()
        .transform_filter(is_provisional)
        .mark_text(
            align="left",
            xOffset=18,
            fontWeight=altair.ExprRef(expr=f"{emphasised} ? 600 : 400"),
        )
        .encode(x=month, y=end_name, text="fuel_group_name:N")
    )
    # Every month's value on hover, over the line drawn for it.
    hover = (
        altair.Chart()
        .mark_point(opacity=0, size=260, filled=True)
        .encode(x=month, y=gap, stroke=colour, tooltip=tooltip)
    )
    chart = (
        altair.layer(
            band,
            band_word,
            whole_months,
            dashed_end,
            to_its_name,
            hollow_end,
            names,
            hover,
            data=data,
        )
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .properties(**page_layout(title, reading, Q23_MONTHLY_HEIGHT_PIXELS))
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q24: the share NESO flags as system actions


def flagged_share_rows(rows):
    chart_rows = []
    for row in matching_rows(rows, "section", "2"):
        flagged = Decimal(row["so_flagged_volume_pct"])
        chart_rows.append(
            {
                "fuel_group": row["fuel_group"],
                "acceptance_volume_mwh": row["acceptance_volume_mwh"],
                "flagged_pct": str(flagged),
                "not_flagged_pct": str(Decimal(100) - flagged),
            }
        )
    return sorted(chart_rows, key=most_flagged_first)


def most_flagged_first(row):
    return (-Decimal(row["flagged_pct"]), row["fuel_group"])


def energy_line(row):
    """The energy NESO's instructions moved for the group, in TWh to one
    place."""
    terawatt_hours = Decimal(row["acceptance_volume_mwh"]) / Decimal(1_000_000)
    return f"{fixed(terawatt_hours, 1)} TWh"


def names_with_energy(chart_rows):
    """A Vega expression that shows each fuel group's name over its energy in
    TWh, from the chart's rows."""
    expression = "datum.label"
    for row in reversed(chart_rows):
        name = fuel_group_name(row["fuel_group"])
        lines = json.dumps([name, energy_line(row)])
        expression = f"datum.label == {json.dumps(name)} ? {lines} : {expression}"
    return expression


def write_q24_chart(rows, output):
    name = "q24_flagged_share_by_fuel_group"
    chart_rows = flagged_share_rows(rows)
    # The output holds settlement months, not days.
    months = output_month_range(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = new_figure(len(chart_rows))
    stacked_bars(axes, chart_rows, Q24_PARTS, split_greys_light(SPLIT_TWO), 1)
    labels = []
    for position, row in enumerate(chart_rows):
        flagged = float(row["flagged_pct"])
        axes.annotate(
            f"{flagged:.0f}%",
            (flagged, position),
            xytext=(-LABEL_GAP_PIXELS, 0),
            textcoords="offset points",
            ha="right",
            va="center",
            fontsize=8,
            color=INSIDE_LABEL_COLOUR,
        )
        labels.append(f"{fuel_group_name(row['fuel_group'])}|{energy_line(row)}")
    row_labels(axes, labels)
    axes.set_xlim(0, 100)
    axes.set_xticks(SHARE_TICKS)
    x_label(axes, Q24_AXIS_TITLE)
    png_title(axes, Q24_TITLE, [f"Energy under each name, settlement months {months}"])
    save_figure(figure, output / f"{name}.png", legend_handles(axes))

    data = csv_data(
        csv_name, ["acceptance_volume_mwh", "flagged_pct", "not_flagged_pct"]
    )
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("part_name:N", title="Part"),
        altair.Tooltip("scaled:Q", title="Share, %", format=".1f"),
        altair.Tooltip("volume_twh:Q", title="Energy moved, TWh", format=".1f"),
    ]
    rows_axis = row_axis(
        "fuel_group_name", label_expr=names_with_energy(chart_rows), chips=True
    )
    bars = stacked_parts(
        rows_axis,
        Q24_PARTS,
        SPLIT_TWO_SCHEME,
        [Q24_AXIS_TITLE],
        tooltip,
        1,
    ).encode(
        x=altair.X(
            "scaled:Q",
            stack="zero",
            scale=altair.Scale(domain=[0, 100]),
            axis=altair.Axis(values=SHARE_TICKS, title=[Q24_AXIS_TITLE]),
        )
    )
    shares = (
        altair.Chart()
        .transform_calculate(share_label="format(datum.flagged_pct, '.0f') + '%'")
        .mark_text(align="right", dx=-LABEL_GAP_PIXELS, style=INSIDE_LABEL_STYLE)
        .encode(x="flagged_pct:Q", y=rows_axis, text="share_label:N")
    )
    chart = (
        altair.layer(bars, shares, fuel_group_chips(rows_axis), data=data)
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES)
        )
        .transform_calculate(volume_twh="datum.acceptance_volume_mwh / 1000000")
        .properties(
            **page_layout(
                Q24_TITLE,
                Q24_READING.format(months=months),
                len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS,
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q37: what is turned up where wind is turned down


def turn_up_by_band_rows(rows):
    """One row per band of flagged wind turn-down: the average power turned
    up in its half-hours, gas and everything else, in MW."""
    half_hours = {}
    gas_mwh = {}
    all_mwh = {}
    for band in Q37_BAND_NAMES:
        gas_mwh[band] = Decimal(0)
        all_mwh[band] = Decimal(0)
    for row in matching_rows(rows, "section", "3"):
        band = row["wind_turn_down_band"]
        if band not in Q37_BAND_NAMES:
            continue
        half_hours[band] = Decimal(row["half_hours"])
        turned_up = Decimal(row["turned_up_mwh"])
        all_mwh[band] += turned_up
        if row["fuel_group"] == "gas_turbine":
            gas_mwh[band] += turned_up
    chart_rows = []
    for band in Q37_BAND_NAMES:
        if band not in half_hours:
            raise ValueError(f"The saved output has no row for band {band!r}")
        # A half-hour's MWh times two is its average MW.
        gas_mw = 2 * gas_mwh[band] / half_hours[band]
        all_mw = 2 * all_mwh[band] / half_hours[band]
        chart_rows.append(
            {
                "wind_turn_down_band": band,
                "half_hours": str(half_hours[band]),
                "gas_mw": fixed(gas_mw, 1),
                "other_mw": fixed(all_mw - gas_mw, 1),
            }
        )
    return chart_rows


def band_label(row):
    """The band's name over its number of half-hours."""
    name = Q37_BAND_NAMES[row["wind_turn_down_band"]]
    return f"{name}|{int(row['half_hours']):,} half-hours"


def write_q37_chart(rows, output):
    name = "q37_turn_up_by_wind_turn_down_band"
    chart_rows = turn_up_by_band_rows(rows)
    for row in chart_rows:
        row["label"] = band_label(row)
    # The output holds settlement months, not days.
    months = output_month_range(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = new_figure(len(chart_rows))
    stacked_bars(axes, chart_rows, Q37_PARTS, split_greys_light(SPLIT_TWO), 1)
    row_labels(axes, column_of(chart_rows, "label"))
    x_label(axes, Q37_AXIS_TITLE)
    png_title(axes, Q37_TITLE, [f"Settlement months {months}"])
    save_figure(figure, output / f"{name}.png", legend_handles(axes))

    data = csv_data(csv_name, ["half_hours", "gas_mw", "other_mw"])
    tooltip = [
        altair.Tooltip("band_name:N", title="Wind turned down"),
        altair.Tooltip("half_hours:Q", title="Half-hours", format=","),
        altair.Tooltip("part_name:N", title="Part"),
        altair.Tooltip("scaled:Q", title="Average turned up, MW", format=",.0f"),
    ]
    rows_axis = row_axis("label", column_of(chart_rows, "label"))
    bars = stacked_parts(
        rows_axis, Q37_PARTS, SPLIT_TWO_SCHEME, [Q37_AXIS_TITLE], tooltip, 1
    )
    chart = (
        altair.layer(bars, data=data)
        .transform_calculate(
            band_name=display_name("wind_turn_down_band", Q37_BAND_NAMES)
        )
        .properties(
            **page_layout(
                Q37_TITLE,
                Q37_READING.format(months=months),
                len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS,
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q38: nuclear output against capacity, and the gap by outage notice


def month_after(month):
    """'2025-12-01' as '2026-01-01'."""
    year, number, _day = month.split("-")
    if number == "12":
        return f"{int(year) + 1}-01-01"
    return f"{year}-{int(number) + 1:02d}-01"


def months_without_a_gap(month_rows):
    """The months of the rows, first to last; a month missing between them
    is refused, so the chart cannot skip one."""
    months = []
    for row in month_rows:
        month = row["settlement_month"]
        if months and month != month_after(months[-1]):
            raise ValueError(
                f"The saved output has no month between {months[-1]} and {month}"
            )
        months.append(month)
    return months


def gap_by_month_and_notice(rows, months):
    """Each month's gap below capacity per notice class, in MWh, generating
    and not generating together. A class the chart has no part for, a month
    the output totals do not hold or a class missing from a month is
    refused."""
    gaps = {}
    for month in months:
        gaps[month] = {}
    for row in matching_rows(rows, "section", "3"):
        month = row["settlement_month"]
        notice_class = row["notice_class"]
        if notice_class not in Q38_GAP_PARTS:
            raise ValueError(
                f"The saved output has a notice class with no part: {notice_class!r}"
            )
        if month not in gaps:
            raise ValueError(
                f"The saved output has a gap for a month it does not total: {month}"
            )
        by_class = gaps[month]
        by_class[notice_class] = by_class.get(notice_class, Decimal(0)) + Decimal(
            row["gap_mwh"]
        )
    for month, by_class in gaps.items():
        for notice_class in Q38_GAP_PARTS:
            if notice_class not in by_class:
                raise ValueError(
                    f"The saved output has no {notice_class!r} gap for {month}"
                )
    return gaps


def output_and_gap_rows(rows):
    """One row per settlement month: the output and each part of the gap as
    a percentage of the month's capacity."""
    month_rows = matching_rows(rows, "section", "1")
    months = months_without_a_gap(month_rows)
    gaps = gap_by_month_and_notice(rows, months)
    chart_rows = []
    for row in month_rows:
        month = row["settlement_month"]
        capacity = Decimal(row["capacity_mwh"])
        chart_row = {
            "settlement_month": month,
            "label": month_name(month),
            "capacity_mwh": row["capacity_mwh"],
            "output_pct": fixed(percentage(Decimal(row["output_mwh"]), capacity), 2),
        }
        for notice_class, column in Q38_GAP_PARTS.items():
            gap = gaps[month][notice_class]
            chart_row[column] = fixed(percentage(gap, capacity), 2)
        chart_rows.append(chart_row)
    return chart_rows


def write_q38_chart(rows, output):
    name = "q38_output_and_gap_by_month"
    chart_rows = output_and_gap_rows(rows)
    months = output_month_range(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)
    nuclear_light = light_colour("nuclear")

    figure, axes = new_figure(len(chart_rows))
    colours = [nuclear_light, *split_greys_light(SPLIT_THREE)]
    stacked_bars(axes, chart_rows, Q38_PARTS, colours, 1)
    row_labels(axes, column_of(chart_rows, "label"))
    axes.set_xlim(0, 100)
    axes.set_xticks(SHARE_TICKS)
    x_label(axes, Q38_AXIS_TITLE)
    png_title(axes, Q38_TITLE, [f"Settlement months {months}"])
    save_figure(figure, output / f"{name}.png", legend_handles(axes))

    data = csv_data(csv_name, list(Q38_PARTS))
    tooltip = [
        altair.Tooltip("label:N", title="Month"),
        altair.Tooltip("part_name:N", title="Part"),
        altair.Tooltip("scaled:Q", title="Share of capacity, %", format=".1f"),
    ]
    rows_axis = row_axis("label", column_of(chart_rows, "label"))
    bars = stacked_parts(
        rows_axis, Q38_PARTS, Q38_SCHEME, [Q38_AXIS_TITLE], tooltip, 1
    ).encode(
        x=altair.X(
            "scaled:Q",
            stack="zero",
            scale=altair.Scale(domain=[0, 100]),
            axis=altair.Axis(values=SHARE_TICKS, title=[Q38_AXIS_TITLE]),
        )
    )
    chart = altair.layer(bars, data=data).properties(
        **page_layout(
            Q38_TITLE,
            Q38_READING.format(months=months),
            len(chart_rows) * ROW_STEP_PIXELS,
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


def comparison_label(context_rows):
    """The label the saved context files give their rows, with the
    comparison's kind in place of theirs."""
    label = context_rows[0]["label"]
    if not label.startswith(CONTEXT_LABEL_KIND):
        raise ValueError(f"Unexpected context label {label!r}")
    return Q38_COMPARISON_KIND + label.removeprefix(CONTEXT_LABEL_KIND)


def desnz_comparison_rows(rows, desnz_rows, label):
    """Per month DESNZ gives, the nuclear output in TWh beside DESNZ's figure
    and how far above it the output is, in %; then the same over those
    months together. A DESNZ month the output does not hold is refused."""
    output_by_month = {}
    for row in matching_rows(rows, "section", "1"):
        output_by_month[row["settlement_month"][:7]] = Decimal(row["output_mwh"])
    comparison = []
    output_total = Decimal(0)
    desnz_total = Decimal(0)
    for desnz in desnz_rows:
        month = desnz["month"]
        if month not in output_by_month:
            raise ValueError(f"The saved output has no month {month} to compare")
        output_twh = output_by_month[month] / Decimal(1_000_000)
        desnz_twh = Decimal(desnz["nuclear_twh"])
        output_total += output_twh
        desnz_total += desnz_twh
        comparison.append(
            {
                "section": "1",
                "month": month,
                "output_twh": str(output_twh),
                "desnz_twh": desnz["nuclear_twh"],
                "output_above_desnz_pct": fixed(
                    percentage(output_twh - desnz_twh, desnz_twh), 2
                ),
                "desnz_provisional": desnz["provisional"],
                "label": label,
            }
        )
    comparison.append(
        {
            "section": "2",
            "month": "",
            "output_twh": str(output_total),
            "desnz_twh": str(desnz_total),
            "output_above_desnz_pct": fixed(
                percentage(output_total - desnz_total, desnz_total), 2
            ),
            "desnz_provisional": "",
            "label": label,
        }
    )
    return comparison


def write_q38_desnz_comparison(rows, desnz_rows, context_rows, output):
    comparison = desnz_comparison_rows(rows, desnz_rows, comparison_label(context_rows))
    columns = list(comparison[0])
    write_chart_csv(
        output, Q38_DESNZ_COMPARISON, BMRS_AND_OGL_ATTRIBUTION, columns, comparison
    )


# Q25: how many instructions are short


def short_share(row):
    return percentage(Decimal(row["under_10_minutes"]), Decimal(row["n"]))


def measure_rows(rows, measure):
    by_fuel_group = {}
    for row in matching_rows(rows, "section", "2"):
        if row["measure"] == measure:
            by_fuel_group[row["fuel_group"]] = row
    if not by_fuel_group:
        raise ValueError(f"The saved output has no section 2 row for {measure!r}")
    return by_fuel_group


def short_instruction_rows(corrected_rows, first_read_rows):
    """Per fuel group, most short first: the share of instructions under 10
    minutes joined with their follow-ons and on their own, from the
    corrected output, and the joined share as first read."""
    joined = measure_rows(corrected_rows, Q25_JOINED_MEASURE)
    own_span = measure_rows(corrected_rows, Q25_OWN_SPAN_MEASURE)
    first_read = measure_rows(first_read_rows, Q25_JOINED_MEASURE)
    chart_rows = []
    for fuel_group, joined_row in joined.items():
        chart_rows.append(
            {
                "fuel_group": fuel_group,
                "instructions": joined_row["n"],
                "short_joined_pct": fixed(short_share(joined_row), 6),
                "short_on_its_own_pct": fixed(short_share(own_span[fuel_group]), 6),
                "short_joined_as_first_read_pct": fixed(
                    short_share(first_read[fuel_group]), 6
                ),
            }
        )
    return sorted(chart_rows, key=most_short_first)


def most_short_first(row):
    return (-Decimal(row["short_joined_pct"]), row["fuel_group"])


def write_q25_chart(corrected_rows, first_read_rows, output):
    name = "q25_short_instructions_by_fuel_group"
    chart_rows = short_instruction_rows(corrected_rows, first_read_rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = new_figure(len(chart_rows))
    labels = []
    for position, row in enumerate(chart_rows):
        joined = float(row["short_joined_pct"])
        own = float(row["short_on_its_own_pct"])
        colour = light_colour(row["fuel_group"])
        axes.plot(
            [joined, own], [position, position], color=COMPARISON_COLOUR, linewidth=1.5
        )
        axes.plot(
            own,
            position,
            "o",
            markerfacecolor="none",
            markeredgecolor=colour,
        )
        axes.plot(joined, position, "o", color=colour)
        axes.annotate(
            f"{joined:.2g}%",
            (joined, position),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            color="#3d444d",
        )
        labels.append(fuel_group_name(row["fuel_group"]))
    row_labels(axes, labels)
    axes.set_xscale("log")
    axes.set_xlim(LOG_SHARE_TICKS[0], LOG_SHARE_TICKS[-1])
    axes.set_xticks(LOG_SHARE_TICKS, ["0.01%", "0.1%", "1%", "10%", "100%"])
    x_label(axes, "Instructions under 10 minutes, % (log scale)")
    png_title(
        axes,
        Q25_TITLE,
        [
            "Dot: joined with follow-on instructions, Elexon's test; ring: the "
            "instruction on its own; 22 August 2025 to 30 September 2026"
        ],
    )
    save_figure(figure, output / f"{name}.png")

    data = csv_data(
        csv_name,
        [
            "instructions",
            "short_joined_pct",
            "short_on_its_own_pct",
            "short_joined_as_first_read_pct",
        ],
    )
    fuel_group = row_axis("fuel_group_name")
    tooltip = [
        altair.Tooltip("fuel_group_name:N", title="Fuel group"),
        altair.Tooltip("instructions:Q", title="Instructions", format=","),
        altair.Tooltip("short_joined_pct:Q", title="Short, joined, %", format=".2r"),
        altair.Tooltip(
            "short_on_its_own_pct:Q", title="Short on its own, %", format=".2r"
        ),
    ]
    log_axis = altair.X(
        "short_joined_pct:Q",
        scale=altair.Scale(
            type="log", domain=[LOG_SHARE_TICKS[0], LOG_SHARE_TICKS[-1]]
        ),
        axis=altair.Axis(
            values=LOG_SHARE_TICKS,
            labelExpr="format(datum.value, '~r') + '%'",
            title=["Instructions under 10 minutes, % (log scale)"],
        ),
    )
    keys = {
        Q25_KEY_JOINED: key_mark(KEY_MARK_COLOUR, KEY_MARK_COLOUR, "circle"),
        Q25_KEY_ON_ITS_OWN: key_mark(KEY_MARK_COLOUR, NO_FILL, "circle"),
    }
    link = (
        altair.Chart()
        .mark_rule(color=COMPARISON_COLOUR, strokeWidth=1.5)
        .encode(x=log_axis, x2="short_on_its_own_pct:Q", y=fuel_group)
        .properties(name="connector")
    )
    on_its_own = keyed(
        altair.Chart().mark_point(filled=False, size=70, strokeWidth=2, opacity=1),
        Q25_KEY_ON_ITS_OWN,
    ).encode(
        x="short_on_its_own_pct:Q",
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    joined = keyed(
        altair.Chart().mark_point(filled=True, size=80, opacity=1), Q25_KEY_JOINED
    ).encode(
        x="short_joined_pct:Q",
        y=fuel_group,
        color=fuel_group_colour(altair.Color),
        tooltip=tooltip,
    )
    joined_label = label_above("short_joined_pct:Q", fuel_group, "joined_label")
    chart = (
        altair.layer(link, on_its_own, joined, joined_label, key_only(keys), data=data)
        .transform_calculate(
            fuel_group_name=display_name("fuel_group", FUEL_GROUP_NAMES),
            joined_label="format(datum.short_joined_pct, '.2r') + '%'",
        )
        .properties(
            **page_layout(
                Q25_TITLE, Q25_READING, len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q28: shortfall by size of the carbon miss


def miss_range(result):
    """The fifth's range of misses from the saved text, as (lower, upper)."""
    lower, upper = result.removeprefix(Q28_RANGE_PREFIX).split(" to ")
    return lower, upper


def fifth_label(quintile, quintile_count, result):
    """The fifth's range of misses; the last fifth's top edge is left off."""
    lower, upper = miss_range(result)
    if quintile == 1:
        return f"Smallest misses|{lower}–{upper} g"
    if quintile == quintile_count:
        return f"Largest misses|{lower} g and up"
    return f"{lower}–{upper} g"


def shortfall_index_rows(rows):
    """Per fifth of half-hours by the size of the carbon miss, the mean
    shortfall indexed to the smallest-miss fifth, with the ratio's interval
    on the largest-miss fifth."""
    fifths = matching_rows(rows, "item", Q28_QUINTILE_ITEM)
    base = Decimal(matching_rows(fifths, "quintile", "1")[0]["value"])
    low = Decimal(
        row_for(rows, "3", "bootstrap 90% interval for the ratio, low")["value"]
    )
    high = Decimal(
        row_for(rows, "3", "bootstrap 90% interval for the ratio, high")["value"]
    )
    chart_rows = []
    for row in fifths:
        quintile = int(row["quintile"])
        largest = quintile == len(fifths)
        index_low = ""
        index_high = ""
        if largest:
            index_low = fixed(Decimal(100) * low, 4)
            index_high = fixed(Decimal(100) * high, 4)
        label = fifth_label(quintile, len(fifths), row["result"])
        chart_rows.append(
            {
                "quintile": row["quintile"],
                "label": label,
                "misses": label.replace("|", ", "),
                "half_hours": row["half_hours"],
                "mean_shortfall_mwh": row["value"],
                "index": fixed(Decimal(100) * Decimal(row["value"]) / base, 4),
                "index_low": index_low,
                "index_high": index_high,
            }
        )
    return chart_rows


def draw_shortfall_index(rows, path):
    figure, axes = new_figure(len(rows))
    labels = []
    for position, row in enumerate(rows):
        index = float(row["index"])
        if row["index_low"]:
            axes.plot(
                [float(row["index_low"]), float(row["index_high"])],
                [position, position],
                color=NEUTRAL_MARK_COLOUR,
                linewidth=1.5,
            )
        axes.plot(index, position, "o", color=NEUTRAL_MARK_COLOUR)
        axes.annotate(
            f"{index:.1f}",
            (index, position),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            color="#3d444d",
        )
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.margins(x=0.15)
    x_label(axes, "Under-delivery not instructed, smallest-miss fifth = 100")
    png_title(
        axes,
        Q28_TITLE,
        [
            "Fifths of half-hours by the size of the stored carbon forecast's miss; "
            "the largest fifth with its 90% range"
        ],
    )
    save_figure(figure, path)


def write_q28_chart(rows, output):
    name = "q28_shortfall_index_by_miss_fifth"
    chart_rows = shortfall_index_rows(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(
        output, name, BMRS_AND_CARBON_ATTRIBUTION, columns, chart_rows
    )
    draw_shortfall_index(chart_rows, output / f"{name}.png")

    data = csv_data(
        csv_name, ["mean_shortfall_mwh", "index", "index_low", "index_high"]
    )
    fifth = row_axis("label", column_of(chart_rows, "label"))
    height = len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS
    index_scale = altair.Scale(zero=False, padding=Q28_SCALE_PADDING_PIXELS)
    index_axis = altair.X(
        "index:Q",
        scale=index_scale,
        axis=axis_title(
            [
                "Under-delivery not instructed,",
                "smallest-miss fifth = 100",
                "further right: more under-delivery",
            ]
        ),
    )
    keys = {
        "Mean under-delivery (index)": key_mark(
            NEUTRAL_MARK_COLOUR, NEUTRAL_MARK_COLOUR, "circle"
        ),
        Q28_RANGE_KEY: key_mark(NEUTRAL_MARK_COLOUR, NO_FILL, LINE_SYMBOL),
    }
    tooltip = [
        altair.Tooltip("misses:N", title="Carbon miss"),
        altair.Tooltip("half_hours:Q", title="Half-hours", format=","),
        altair.Tooltip(
            "mean_shortfall_mwh:Q",
            title="Mean under-delivery, MWh",
            format=",.0f",
        ),
        altair.Tooltip("index:Q", title="Index", format=".1f"),
        altair.Tooltip("index_low:Q", title="90% range from", format=".1f"),
        altair.Tooltip("index_high:Q", title="90% range to", format=".1f"),
    ]
    interval = keyed(
        altair.Chart()
        .transform_filter("isValid(datum.index_low)")
        .mark_rule(strokeWidth=2),
        Q28_RANGE_KEY,
    ).encode(
        x=altair.X("index_low:Q", scale=index_scale),
        x2="index_high:Q",
        y=fifth,
        stroke=key_stroke(keys),
    )
    dots = keyed(
        altair.Chart().mark_point(filled=False, size=80, strokeWidth=2, opacity=1),
        "Mean under-delivery (index)",
    ).encode(x=index_axis, y=fifth, tooltip=tooltip, **keyed_points(keys))
    dot_labels = label_above("index:Q", fifth, "index_label")
    chart = (
        altair.layer(interval, dots, dot_labels, data=data)
        .transform_calculate(index_label="format(datum.index, '.1f')")
        .properties(**page_layout(Q28_TITLE, Q28_READING, height))
    )
    write_spec(chart, output / f"{name}.vl.json")


# The wind shortfall chart


def wind_cut_row(rows, section, line, outcome):
    """The one row of the wind output for wind's under-delivery at a section
    and line, for one outcome."""
    found = []
    for row in rows:
        place = (row["section"], row["line"], row["measure"], row["outcome"])
        if place == (section, line, WIND_CUT_MEASURE, outcome):
            found.append(row)
    if len(found) != 1:
        raise ValueError(
            f"The wind output has {len(found)} rows for section {section}, line "
            f"{line}, {outcome}"
        )
    return found[0]


def wind_cut_population(rows):
    """The row that holds the half-hours and dates the wind output covers."""
    for row in matching_rows(rows, "section", "1"):
        if row["line"] == "2":
            return row
    raise ValueError("The wind output has no population row")


def wind_shortfall_rows(rows):
    """Each row the chart draws: an outcome's change per extra GW of wind
    under-delivery one way, with its 90% range. A figure outside the chart's
    fixed scale is refused, as is an output whose first row does not bear
    the title out."""
    chart_rows = []
    for outcome, section, line, way, short_way in WIND_CUT_ROWS:
        row = wind_cut_row(rows, section, line, outcome)
        chart_rows.append(
            {
                "outcome": outcome,
                "way": way,
                "label": f"{WIND_CUT_OUTCOMES[outcome]}|{short_way}",
                "value": row["value"],
                "value_label": signed_one_decimal(row["value"]),
                "interval_low": row["interval_low"],
                "interval_high": row["interval_high"],
            }
        )
    lowest, highest = WIND_CUT_DOMAIN
    for row in chart_rows:
        for value in (row["interval_low"], row["interval_high"]):
            if not lowest <= Decimal(value) <= highest:
                raise ValueError(f"{row['label']}: {value} runs past the scale")
    if Decimal(chart_rows[0]["interval_low"]) <= 0:
        raise ValueError(
            "The wind output's first range reaches zero, so the chart's title "
            "would not hold"
        )
    return chart_rows


def draw_wind_shortfall(rows, subtitle, path):
    figure, axes = new_figure(len(rows))
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    labels = []
    for position, row in enumerate(rows):
        value = float(row["value"])
        axes.plot(
            [float(row["interval_low"]), float(row["interval_high"])],
            [position, position],
            color=NEUTRAL_MARK_COLOUR,
            linewidth=1.5,
        )
        face = NEUTRAL_MARK_COLOUR
        if row["way"] == WIND_CUT_OTHER_WAY:
            face = "white"
        axes.plot(
            value,
            position,
            "o",
            markeredgecolor=NEUTRAL_MARK_COLOUR,
            markerfacecolor=face,
        )
        axes.annotate(
            row["value_label"],
            (value, position),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            color="#3d444d",
        )
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.set_xlim(*WIND_CUT_DOMAIN)
    x_label(
        axes,
        "Change in g CO2 per kWh with each extra GW of wind under-delivery "
        "(right: dirtier)",
    )
    png_title(axes, WIND_CUT_TITLE, [subtitle])
    handles = [
        Line2D(
            [],
            [],
            color=NEUTRAL_MARK_COLOUR,
            marker="o",
            linestyle="",
            label=WIND_CUT_SAME_CELL,
        ),
        Line2D(
            [],
            [],
            markeredgecolor=NEUTRAL_MARK_COLOUR,
            markerfacecolor="white",
            marker="o",
            linestyle="",
            label=WIND_CUT_OTHER_WAY,
        ),
    ]
    save_figure(figure, path, handles)


def write_wind_shortfall_chart(rows, output):
    name = "q28_wind_shortfall_per_gw"
    chart_rows = wind_shortfall_rows(rows)
    population = wind_cut_population(rows)
    dates = output_date_range([population])
    half_hours = f"{int(population['half_hours']):,}"
    reading = WIND_CUT_READING.format(half_hours=half_hours, dates=dates)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(
        output, name, BMRS_AND_CARBON_ATTRIBUTION, columns, chart_rows
    )
    draw_wind_shortfall(
        chart_rows,
        f"With 90% ranges; {half_hours} half-hours, {dates}",
        output / f"{name}.png",
    )

    data = csv_data(csv_name, ["value", "interval_low", "interval_high"])
    outcome = row_axis("label", column_of(chart_rows, "label"))
    scale = altair.Scale(domain=WIND_CUT_DOMAIN, nice=False)
    change_axis = altair.X(
        "value:Q",
        scale=scale,
        axis=axis_title(
            [
                "Grams of CO2 per kWh, per extra",
                "GW of wind under-delivery",
                "further right: dirtier",
            ]
        ),
    )
    keys = {
        WIND_CUT_SAME_CELL: key_mark(
            NEUTRAL_MARK_COLOUR, NEUTRAL_MARK_COLOUR, "circle"
        ),
        WIND_CUT_OTHER_WAY: key_mark(NEUTRAL_MARK_COLOUR, NO_FILL, "circle"),
        WIND_CUT_RANGE_KEY: key_mark(NEUTRAL_MARK_COLOUR, NO_FILL, LINE_SYMBOL),
    }
    tooltip = [
        altair.Tooltip("row_name:N", title="Row"),
        altair.Tooltip("value:Q", title="g/kWh per GW", format="+.2f"),
        altair.Tooltip("interval_low:Q", title="90% range from", format="+.2f"),
        altair.Tooltip("interval_high:Q", title="90% range to", format="+.2f"),
    ]
    zero = (
        drawn_once()
        .mark_rule(color=COMPARISON_COLOUR)
        .encode(x=altair.XDatum(0, scale=scale))
        .properties(name="zero line")
    )
    interval = keyed(
        altair.Chart().mark_rule(strokeWidth=2), WIND_CUT_RANGE_KEY
    ).encode(
        x=altair.X("interval_low:Q", scale=scale),
        x2="interval_high:Q",
        y=outcome,
        stroke=key_stroke(keys),
    )
    dot_layers = []
    for way in (WIND_CUT_SAME_CELL, WIND_CUT_OTHER_WAY):
        dot_layers.append(
            keyed(
                altair.Chart()
                .transform_filter(f"datum.way == {json.dumps(way)}")
                .mark_point(size=80, strokeWidth=2, opacity=1),
                way,
            ).encode(x=change_axis, y=outcome, tooltip=tooltip, **keyed_points(keys))
        )
    dot_labels = label_above("value:Q", outcome, "value_label")
    chart = (
        altair.layer(zero, interval, *dot_layers, dot_labels, data=data)
        .transform_calculate(row_name="replace(datum.label, '|', ', ')")
        .properties(
            **page_layout(
                WIND_CUT_TITLE, reading, len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q28 reverse cut: the carbon miss by fifth of under-delivery


def gigawatts(mwh_per_half_hour):
    """Under-delivery in a half-hour as mean power over it, GW, to one
    decimal."""
    return fixed(Decimal(mwh_per_half_hour) * GIGAWATTS_PER_MWH_PER_HALF_HOUR, 1)


def signed_one_decimal(value):
    """A signed value to one decimal, with a true minus sign; a value that
    rounds to zero is shown as 0.0, with no sign."""
    rounded = Decimal(fixed(Decimal(value), 1))
    if rounded == 0:
        return "0.0"
    if rounded > 0:
        return f"+{rounded}"
    return f"−{-rounded}"


def under_delivery_label(fifth, fifth_count, row):
    """The fifth's under-delivery range in GW; the first and last fifths
    also say which end they are."""
    gigawatt_range = (
        f"{gigawatts(row['under_delivery_from_mwh'])}–"
        f"{gigawatts(row['under_delivery_to_mwh'])} GW"
    )
    if fifth == 1:
        return f"Least under-delivery|{gigawatt_range}"
    if fifth == fifth_count:
        return f"Most under-delivery|{gigawatt_range}"
    return gigawatt_range


def carbon_miss_by_fifth_rows(rows):
    """Per fifth of half-hours by under-delivery, the mean signed carbon miss
    with its 90% interval."""
    fifths = matching_rows(rows, "item", Q28_REVERSE_FIFTH_ITEM)
    chart_rows = []
    for row in fifths:
        label = under_delivery_label(int(row["fifth"]), len(fifths), row)
        chart_rows.append(
            {
                "fifth": row["fifth"],
                "label": label,
                "under_delivery": label.replace("|", ", "),
                "half_hours": row["half_hours"],
                "mean_error": row["value"],
                "mean_label": signed_one_decimal(row["value"]),
                "interval_low": row["interval_low"],
                "interval_high": row["interval_high"],
            }
        )
    return chart_rows


def refused_outside_the_scale(chart_rows):
    """The scale is fixed, so every interval must sit inside it."""
    low, high = Q28_REVERSE_DOMAIN
    for row in chart_rows:
        if Decimal(row["interval_low"]) < low or Decimal(row["interval_high"]) > high:
            raise ValueError(
                f"Fifth {row['fifth']} runs past the scale {low} to {high}"
            )


def draw_carbon_miss_by_fifth(rows, dates, path):
    figure, axes = new_figure(len(rows))
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    labels = []
    for position, row in enumerate(rows):
        mean_error = float(row["mean_error"])
        axes.plot(
            [float(row["interval_low"]), float(row["interval_high"])],
            [position, position],
            color=NEUTRAL_MARK_COLOUR,
            linewidth=1.5,
        )
        axes.plot(mean_error, position, "o", color=NEUTRAL_MARK_COLOUR)
        bar_label(axes, position, float(row["interval_high"]), row["mean_label"])
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.set_xlim(*Q28_REVERSE_DOMAIN)
    x_label(
        axes,
        "Mean carbon miss, gCO2/kWh (cleaner than forecast ← → dirtier than forecast)",
    )
    png_title(
        axes,
        Q28_REVERSE_TITLE,
        [f"Fifths of half-hours by under-delivery, {dates}; with 90% ranges"],
    )
    save_figure(figure, path)


def write_q28_reverse_chart(rows, output):
    name = "q28_reverse_carbon_miss_by_under_delivery_fifth"
    chart_rows = carbon_miss_by_fifth_rows(rows)
    refused_outside_the_scale(chart_rows)
    dates = output_date_range(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(
        output, name, BMRS_AND_CARBON_ATTRIBUTION, columns, chart_rows
    )
    draw_carbon_miss_by_fifth(chart_rows, dates, output / f"{name}.png")

    data = csv_data(csv_name, ["mean_error", "interval_low", "interval_high"])
    fifth = row_axis("label", column_of(chart_rows, "label"))
    height = len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS
    miss_scale = altair.Scale(domain=Q28_REVERSE_DOMAIN, nice=False)
    miss_axis = altair.X(
        "mean_error:Q",
        scale=miss_scale,
        axis=axis_title(
            [
                "Mean carbon miss, g CO2/kWh",
                "cleaner than forecast ←",
                "→ dirtier than forecast",
            ]
        ),
    )
    keys = {
        Q28_REVERSE_MISS_KEY: key_mark(
            NEUTRAL_MARK_COLOUR, NEUTRAL_MARK_COLOUR, "circle"
        ),
        Q28_REVERSE_RANGE_KEY: key_mark(NEUTRAL_MARK_COLOUR, NO_FILL, LINE_SYMBOL),
    }
    tooltip = [
        altair.Tooltip("under_delivery:N", title="Under-delivery"),
        altair.Tooltip("half_hours:Q", title="Half-hours", format=","),
        altair.Tooltip("mean_label:N", title="Mean carbon miss, g/kWh"),
        altair.Tooltip("interval_low:Q", title="90% range from", format="+.1f"),
        altair.Tooltip("interval_high:Q", title="90% range to", format="+.1f"),
    ]
    interval = keyed(
        altair.Chart().mark_rule(strokeWidth=2),
        Q28_REVERSE_RANGE_KEY,
    ).encode(
        x=altair.X("interval_low:Q", scale=miss_scale),
        x2="interval_high:Q",
        y=fifth,
        stroke=key_stroke(keys),
    )
    dots = keyed(
        altair.Chart().mark_point(filled=False, size=80, strokeWidth=2, opacity=1),
        Q28_REVERSE_MISS_KEY,
    ).encode(x=miss_axis, y=fifth, tooltip=tooltip, **keyed_points(keys))
    dot_labels = (
        altair.Chart()
        .mark_text(align="left", baseline="middle", dx=LABEL_GAP_PIXELS)
        .encode(
            x=altair.X("interval_high:Q", scale=miss_scale),
            y=fifth,
            text="mean_label:N",
        )
    )
    reading = Q28_REVERSE_READING.format(dates=dates)
    chart = altair.layer(zero_line(), interval, dots, dot_labels, data=data).properties(
        **page_layout(Q28_REVERSE_TITLE, reading, height)
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q29: the stored forecast's miss by time of day and by month


def q29_direction():
    return f"datum.mean_error > 0 ? {json.dumps(DIRTIER)} : {json.dumps(CLEANER)}"


def direction_keys(symbol):
    return {
        DIRTIER: key_mark(DIRTIER_COLOUR, DIRTIER_COLOUR, symbol),
        CLEANER: key_mark(CLEANER_COLOUR, CLEANER_COLOUR, symbol),
    }


def sign_colour(value):
    if value > 0:
        return DIRTIER_COLOUR
    return CLEANER_COLOUR


def signed_bar_label(axes, position, value, text):
    """The value beside the bar's end: right of a positive bar, left of a
    negative one."""
    if value > 0:
        bar_label(axes, position, value, text)
        return
    axes.annotate(
        text,
        (value, position),
        xytext=(-LABEL_GAP_PIXELS, 0),
        textcoords="offset points",
        ha="right",
        va="center",
        fontsize=8,
        color="#3d444d",
    )


def mean_intensity(carbon_rows):
    """The mean carbon intensity over Q29's half-hours, g/kWh, from the
    context count."""
    return row_for(carbon_rows, "1", "all half-hours")["mean_actual_g_per_kwh"]


def q29_scale(carbon_rows):
    return Q29_SCALE.format(intensity=fixed(Decimal(mean_intensity(carbon_rows)), 0))


def write_q29_time_chart(rows, carbon_rows, output):
    name = "q29_error_by_time_of_day"
    scale = q29_scale(carbon_rows)
    blocks = matching_rows(rows, "section", "3")
    (overall,) = matching_rows(rows, "section", "1")

    figure, axes = new_figure(len(blocks))
    labels = []
    for position, row in enumerate(blocks):
        error = float(row["mean_error"])
        axes.barh(position, error, height=0.6, color=sign_colour(error))
        signed_bar_label(axes, position, error, f"{error:+.1f}")
        labels.append(Q29_BLOCKS[row["item"]])
    row_labels(axes, labels)
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    axes.margins(x=0.2)
    x_label(axes, "Mean miss, gCO2/kWh (left: cleaner than forecast; right: dirtier)")
    png_title(
        axes,
        Q29_TIME_TITLE,
        [
            f"Six-hour blocks, UTC; mean size of the miss "
            f"{float(overall['mean_absolute_error']):.1f} g/kWh over "
            f"{int(overall['half_hours']):,} half-hours"
        ],
    )
    save_figure(figure, output / f"{name}.png")

    data = csv_data(Q29_RESULT, ["section", "mean_error", "mean_absolute_error"])
    position = {
        "x": altair.X(
            "mean_error:Q",
            scale=altair.Scale(padding=SIGNED_SCALE_PADDING_PIXELS),
            axis=axis_title(
                [
                    "Mean miss, grams of CO2 per kWh",
                    "left: cleaner than forecast · right: dirtier",
                ]
            ),
        ),
        "y": row_axis("block"),
    }
    keys = direction_keys(BAR_SYMBOL)
    tooltip = [
        altair.Tooltip("block_name:N", title="Time of day, UTC"),
        altair.Tooltip("half_hours:N", title="Half-hours"),
        altair.Tooltip("mean_error:Q", title="Mean miss, g/kWh", format="+.1f"),
        altair.Tooltip(
            "mean_absolute_error:Q",
            title="Mean size of the miss, g/kWh",
            format=".1f",
        ),
    ]
    bars = (
        altair.Chart()
        .mark_bar(cornerRadiusEnd=BAR_CORNER_RADIUS)
        .encode(fill=key_fill(keys), tooltip=tooltip, **position)
    )
    chart = (
        altair.layer(
            zero_line(), bars, value_labels(position, "mean_error", "+.1f"), data=data
        )
        .transform_filter(altair.FieldEqualPredicate(field="section", equal=3))
        .transform_calculate(
            block=display_name("item", Q29_BLOCKS),
            **{KEY_FIELD: q29_direction()},
        )
        .transform_calculate(block_name="replace(datum.block, '|', ', ')")
        .properties(
            **page_layout(
                Q29_TIME_TITLE,
                f"{Q29_TIME_READING} {scale}",
                len(blocks) * TWO_LINE_ROW_STEP_PIXELS,
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


def month_of(item):
    return item.removeprefix("settlement month ")[:7]


def is_part_month(item):
    return "partial" in item


MONTH_LABEL = (
    "['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', "
    "'Nov', 'Dec'][toNumber(slice(datum.label, 5, 7)) - 1] + ' ' + "
    "slice(datum.label, 2, 4)"
)


def write_q29_month_chart(rows, carbon_rows, output):
    name = "q29_error_by_month"
    reading = f"{Q29_MONTH_READING} {q29_scale(carbon_rows)}"
    months = matching_rows(rows, "section", "2")

    figure, axes = pyplot.subplots(figsize=(FIGURE_WIDTH_INCHES, 4))
    quiet_frame(axes)
    axes.grid(axis="y", color=GRID_COLOUR, linewidth=0.8)
    positions = list(range(len(months)))
    errors = []
    for row in months:
        errors.append(float(row["mean_error"]))
    axes.axhline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    axes.plot(positions, errors, color=COMPARISON_COLOUR, linewidth=1.5)
    month_labels = []
    for position, row in enumerate(months):
        colour = sign_colour(errors[position])
        face = colour
        if is_part_month(row["item"]):
            face = "white"
        axes.plot(
            position,
            errors[position],
            "o",
            markerfacecolor=face,
            markeredgecolor=colour,
        )
        month_labels.append(month_of(row["item"]))
    axes.set_xticks(positions, month_labels, rotation=90)
    y_label(axes, "Mean miss, gCO2/kWh")
    png_title(
        axes,
        Q29_MONTH_TITLE,
        ["Positive: dirtier than forecast. Hollow: part months"],
    )
    save_figure(figure, output / f"{name}.png")

    data = csv_data(Q29_RESULT, ["section", "mean_error", "mean_absolute_error"])
    month = altair.X(
        "month:O",
        title=None,
        axis=altair.Axis(labelExpr=MONTH_LABEL, labelAngle=0, labelOverlap="parity"),
    )
    error = altair.Y(
        "mean_error:Q",
        axis=axis_title(
            ["Mean miss, grams of CO2 per kWh", "above zero: dirtier than forecast"]
        ),
    )
    keys = direction_keys("circle")
    keys[PART_MONTH] = key_mark(COMPARISON_COLOUR, NO_FILL, "circle")
    tooltip = [
        altair.Tooltip("month:N", title="Month"),
        altair.Tooltip("half_hours:N", title="Half-hours"),
        altair.Tooltip("mean_error:Q", title="Mean miss, g/kWh", format="+.1f"),
        altair.Tooltip(
            "mean_absolute_error:Q",
            title="Mean size of the miss, g/kWh",
            format=".1f",
        ),
    ]
    zero = (
        drawn_once()
        .mark_rule(color=COMPARISON_COLOUR)
        .encode(y=altair.datum(0))
        .properties(name="zero line")
    )
    line = (
        altair.Chart()
        .mark_line(color=COMPARISON_COLOUR, strokeWidth=2)
        .encode(x=month, y=error)
        .properties(name="connector")
    )
    points = (
        altair.Chart()
        .mark_point(filled=False, size=70, strokeWidth=2, opacity=1)
        .encode(x=month, y=error, tooltip=tooltip, **keyed_points(keys))
    )
    part_month = "indexof(datum.item, 'partial') >= 0"
    chart = (
        altair.layer(zero, line, points, data=data)
        .transform_filter(altair.FieldEqualPredicate(field="section", equal=2))
        .transform_calculate(
            month="slice(datum.item, 17, 24)",
            **{
                KEY_FIELD: (
                    f"{part_month} ? {json.dumps(PART_MONTH)} : ({q29_direction()})"
                )
            },
        )
        .properties(**page_layout(Q29_MONTH_TITLE, reading, LINE_CHART_HEIGHT_PIXELS))
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q29 context: mean national demand by month, for scale only


def demand_by_month_rows(demand_rows):
    """Per settlement month, the mean national demand in GW, one decimal,
    from the context count; part months are marked."""
    chart_rows = []
    for row in matching_rows(demand_rows, "section", "2"):
        chart_rows.append(
            {
                "month": month_of(row["item"]),
                "item": row["item"],
                "half_hours": row["half_hours_with_demand"],
                "mean_demand_gw": fixed(
                    Decimal(row["mean_demand_mw"]) / Decimal(1000), 1
                ),
                "part_month": yes_or_no(is_part_month(row["item"])),
            }
        )
    return chart_rows


def write_q29_demand_chart(demand_rows, output):
    name = "q29_context_demand_by_month"
    chart_rows = demand_by_month_rows(demand_rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, BMRS_ATTRIBUTION, columns, chart_rows)

    figure, axes = pyplot.subplots(figsize=(FIGURE_WIDTH_INCHES, 2.6))
    quiet_frame(axes)
    axes.grid(axis="y", color=GRID_COLOUR, linewidth=0.8)
    positions = list(range(len(chart_rows)))
    demands = []
    month_labels = []
    for row in chart_rows:
        demands.append(float(row["mean_demand_gw"]))
        month_labels.append(row["month"])
    axes.bar(positions, demands, width=0.6, color=NEUTRAL_MARK_COLOUR)
    axes.set_xticks(positions, month_labels, rotation=90)
    y_label(axes, "Mean demand, GW")
    png_title(axes, Q29_DEMAND_TITLE, [Q29_DEMAND_READING])
    save_figure(figure, output / f"{name}.png")

    data = csv_data(csv_name, ["mean_demand_gw"])
    month = altair.X(
        "month:O",
        title=None,
        axis=altair.Axis(labelExpr=MONTH_LABEL, labelAngle=0, labelOverlap="parity"),
    )
    demand = altair.Y(
        "mean_demand_gw:Q",
        axis=axis_title(["Mean national demand, GW", "for scale only"]),
    )
    tooltip = [
        altair.Tooltip("item:N", title="Month"),
        altair.Tooltip("half_hours:N", title="Half-hours"),
        altair.Tooltip("mean_demand_gw:Q", title="Mean demand, GW", format=".1f"),
    ]
    bars = (
        altair.Chart()
        .mark_bar(color=NEUTRAL_MARK_COLOUR, cornerRadiusEnd=BAR_CORNER_RADIUS)
        .encode(x=month, y=demand, tooltip=tooltip)
    )
    chart = altair.layer(bars, data=data).properties(
        **page_layout(Q29_DEMAND_TITLE, Q29_DEMAND_READING, Q29_DEMAND_HEIGHT_PIXELS)
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q30: the four rank correlations


def correlation_rows(rows):
    chart_rows = []
    for correlation in Q30_CORRELATIONS:
        section = correlation["section"]
        chart_rows.append(
            {
                "label": correlation["label"],
                "measure": correlation["measure"],
                "rho": row_for(rows, section, correlation["value"])["value"],
                "low": row_for(rows, section, correlation["low"])["value"],
                "high": row_for(rows, section, correlation["high"])["value"],
            }
        )
    return chart_rows


def draw_correlations(rows, path):
    figure, axes = new_figure(len(rows))
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    labels = []
    for position, row in enumerate(rows):
        rho = float(row["rho"])
        axes.plot(
            [float(row["low"]), float(row["high"])],
            [position, position],
            color=NEUTRAL_MARK_COLOUR,
            linewidth=1.5,
        )
        axes.plot(rho, position, "o", color=NEUTRAL_MARK_COLOUR)
        axes.annotate(
            f"{rho:+.2f}",
            (rho, position),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            color="#3d444d",
        )
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.set_xlim(-0.3, 0.3)
    x_label(axes, "Rank correlation with the stored carbon forecast's miss")
    png_title(
        axes,
        Q30_TITLE,
        ["With 90% ranges; zero means no steady link"],
    )
    save_figure(figure, path)


def write_q30_chart(rows, output):
    name = "q30_rank_correlations"
    chart_rows = correlation_rows(rows)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(
        output, name, BMRS_AND_CARBON_ATTRIBUTION, columns, chart_rows
    )
    draw_correlations(chart_rows, output / f"{name}.png")

    data = csv_data(csv_name, ["rho", "low", "high"])
    measure = row_axis("label", column_of(chart_rows, "label"))
    rho_scale = altair.Scale(domain=[-0.3, 0.3], nice=False)
    rho_axis = altair.X(
        "rho:Q",
        scale=rho_scale,
        axis=axis_title(["Rank correlation with", "the carbon forecast's miss"]),
    )
    tooltip = [
        altair.Tooltip("measure:N", title="Measure"),
        altair.Tooltip("rho:Q", title="Rank correlation", format="+.2f"),
        altair.Tooltip("low:Q", title="90% range from", format="+.2f"),
        altair.Tooltip("high:Q", title="90% range to", format="+.2f"),
    ]
    keys = {
        "Rank correlation": key_mark(
            NEUTRAL_MARK_COLOUR, NEUTRAL_MARK_COLOUR, "circle"
        ),
        "90% range": key_mark(NEUTRAL_MARK_COLOUR, NO_FILL, LINE_SYMBOL),
    }
    zero = (
        drawn_once()
        .mark_rule(color=COMPARISON_COLOUR)
        .encode(x=altair.XDatum(0, scale=rho_scale))
        .properties(name="zero line")
    )
    interval = keyed(altair.Chart().mark_rule(strokeWidth=2), "90% range").encode(
        x=altair.X("low:Q", scale=rho_scale),
        x2="high:Q",
        y=measure,
        stroke=key_stroke(keys),
    )
    dots = keyed(
        altair.Chart().mark_point(filled=False, size=80, strokeWidth=2, opacity=1),
        "Rank correlation",
    ).encode(x=rho_axis, y=measure, tooltip=tooltip, **keyed_points(keys))
    dot_labels = label_above("rho:Q", measure, "rho_label")
    chart = (
        altair.layer(zero, interval, dots, dot_labels, data=data)
        .transform_calculate(rho_label="format(datum.rho, '+.2f')")
        .properties(
            **page_layout(
                Q30_TITLE, Q30_READING, len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS
            )
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


# Q1: the median change from first to final forecast, by time of day and band


def split_cell(rows, split, cell):
    for row in matching_rows(rows, "split", split):
        if row["cell"] == cell:
            return row
    raise ValueError(f"The saved output has no row for {split}, {cell!r}")


def signed_trimmed(value):
    """A signed value with a true minus sign and no trailing zeros; zero has
    no sign."""
    number = Decimal(value)
    if number == 0:
        return "0"
    size = abs(number)
    if size == size.to_integral_value():
        size = size.to_integral_value()
    if number > 0:
        return f"+{size}"
    return f"−{size}"


def half_hours_counted(count):
    if count == 1:
        return "1 half-hour"
    return f"{count:,} half-hours"


def median_drift_rows(splits):
    """Per cell of each split that holds half-hours, the median drift and the
    share of non-zero drifts that are positive; and the names of the cells
    left out for holding none."""
    chart_rows = []
    left_out = []
    for split, names in Q1_CELLS.items():
        for cell, name in names.items():
            row = split_cell(splits, split, cell)
            half_hours = int(row["half_hours"])
            if half_hours == 0:
                left_out.append(name.lower())
                continue
            chart_rows.append(
                {
                    "split": split,
                    "cell": cell,
                    "label": f"{name}|{half_hours_counted(half_hours)}",
                    "half_hours": row["half_hours"],
                    "median_drift": row["median_drift"],
                    "median_label": signed_trimmed(row["median_drift"]),
                    "positive_share_pct": fixed(
                        percentage(Decimal(row["positive_share"]), Decimal(1)), 1
                    ),
                }
            )
    return chart_rows, left_out


def half_hour_day(half_hour):
    """'2026-08-19 21:00:00+00:00' as '19 Aug 2026'."""
    return day_label(half_hour.partition(" ")[0])


def q1_reading(verdict, left_out):
    reading = Q1_READING.format(
        half_hours=f"{int(verdict['complete_half_hours']):,}",
        dates=span(
            half_hour_day(verdict["first_half_hour"]),
            half_hour_day(verdict["last_half_hour"]),
        ),
    )
    if not left_out:
        return reading
    return f"{reading} {Q1_LEFT_OUT.format(cells=', '.join(left_out))}"


def draw_median_drifts(rows, reading, path):
    figure, axes = new_figure(len(rows))
    labels = []
    for position, row in enumerate(rows):
        drift = float(row["median_drift"])
        axes.barh(position, drift, height=0.6, color=NEUTRAL_MARK_COLOUR)
        signed_bar_label(
            axes,
            position,
            drift,
            f"{row['median_label']} ({row['positive_share_pct']}% upward)",
        )
        labels.append(row["label"])
    row_labels(axes, labels)
    axes.axvline(0, color=COMPARISON_COLOUR, linewidth=0.8)
    axes.margins(x=0.3)
    x_label(
        axes,
        f"{' '.join(Q1_AXIS_TITLE)} (left: revised down; right: revised up); "
        "in brackets, the share of non-zero changes that were upward",
    )
    png_title(axes, Q1_TITLE, [reading])
    save_figure(figure, path)


def write_q1_chart(splits, verdict_rows, output):
    name = "q1_median_drift_by_time_and_band"
    chart_rows, left_out = median_drift_rows(splits)
    (verdict,) = verdict_rows
    reading = q1_reading(verdict, left_out)
    columns = list(chart_rows[0])
    csv_name = write_chart_csv(output, name, CARBON_ATTRIBUTION, columns, chart_rows)
    draw_median_drifts(chart_rows, reading, output / f"{name}.png")

    data = csv_data(csv_name, ["half_hours", "median_drift", "positive_share_pct"])
    position = {
        "x": altair.X(
            "median_drift:Q",
            scale=altair.Scale(padding=SIGNED_SCALE_PADDING_PIXELS),
            axis=axis_title([*Q1_AXIS_TITLE, "left: revised down · right: revised up"]),
        ),
        "y": row_axis("label", column_of(chart_rows, "label")),
    }
    tooltip = [
        altair.Tooltip("row_name:N", title="Half-hours"),
        altair.Tooltip("median_label:N", title="Median change, g/kWh"),
        altair.Tooltip(
            "positive_share_pct:Q",
            title="Non-zero changes that were upward, %",
            format=".1f",
        ),
    ]
    # One series: the title and axis name it, so it needs no key.
    bars = (
        altair.Chart()
        .mark_bar(cornerRadiusEnd=BAR_CORNER_RADIUS, fill=NEUTRAL_MARK_COLOUR)
        .encode(tooltip=tooltip, **position)
    )
    chart = (
        altair.layer(
            zero_line(),
            bars,
            written_labels(position, "median_drift", "median_label"),
            data=data,
        )
        .transform_calculate(row_name="replace(datum.label, '|', ', ')")
        .properties(
            **page_layout(Q1_TITLE, reading, len(chart_rows) * TWO_LINE_ROW_STEP_PIXELS)
        )
    )
    write_spec(chart, output / f"{name}.vl.json")


def write_charts(result_folder, output_folder):
    results = Path(result_folder)
    output = Path(output_folder)
    output.mkdir(parents=True, exist_ok=True)

    copy_saved_output(results, output, Q2_RESULT, BMRS_ATTRIBUTION)
    q2_by_prefix = copy_saved_output(
        results, output, Q2_BY_PREFIX_RESULT, BMRS_ATTRIBUTION
    )
    write_q2_chart(q2_by_prefix, output)
    copy_saved_output(results, output, Q2_GAS_UNITS_RESULT, BMRS_ATTRIBUTION)
    carbon = copy_saved_output(
        results, output, CONTEXT_CARBON_RESULT, CARBON_ATTRIBUTION
    )
    demand = copy_saved_output(results, output, CONTEXT_DEMAND_RESULT, BMRS_ATTRIBUTION)
    plan = copy_saved_output(results, output, CONTEXT_PLAN_RESULT, BMRS_ATTRIBUTION)
    capacity = copy_saved_output(
        results, output, CONTEXT_CAPACITY_RESULT, BMRS_ATTRIBUTION
    )
    q3 = copy_saved_output(results, output, Q3_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, Q3_COVERAGE_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_UNIT_TYPES_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_COHORT_CHANGE_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, Q22_RESULT, BMRS_ATTRIBUTION)
    write_q3_chart(q3, plan, output)
    write_q3_energy_chart(q3, output)
    q12 = copy_saved_output(results, output, Q12_RESULT, BMRS_ATTRIBUTION)
    write_q12_chart(q12, q3, plan, output)
    q5 = copy_saved_output(results, output, Q5_RESULT, BMRS_ATTRIBUTION)
    write_q5_chart(q5, plan, output)
    copy_saved_output(
        results, output, CONTEXT_Q5_DRAWING_POWER_RESULT, BMRS_ATTRIBUTION
    )
    copy_saved_output(results, output, CONTEXT_ZERO_READINGS_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, Q6_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q6_ALIGNMENT_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q6_QUARTILES_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q6_TIMING_RESULT, BMRS_ATTRIBUTION)
    q23 = copy_saved_output(results, output, Q23_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q23_RUNS_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q23_ONE_WEEK_RESULT, BMRS_ATTRIBUTION)
    write_q23_typical_chart(q23, capacity, output)
    write_q23_monthly_chart(q23, capacity, output)
    q24 = copy_saved_output(results, output, Q24_RESULT, BMRS_ATTRIBUTION)
    write_q24_chart(q24, output)
    q37 = copy_saved_output(results, output, Q37_RESULT, BMRS_ATTRIBUTION)
    write_q37_chart(q37, output)
    q38 = copy_saved_output(results, output, Q38_RESULT, BMRS_ATTRIBUTION)
    write_q38_chart(q38, output)
    desnz = copy_saved_output(results, output, DESNZ_NUCLEAR_RESULT, OGL_ATTRIBUTION)
    write_q38_desnz_comparison(q38, desnz, demand, output)
    q25 = copy_saved_output(results, output, Q25_RESULT, BMRS_ATTRIBUTION)
    q25_corrected = copy_saved_output(
        results, output, Q25_CORRECTED_RESULT, BMRS_ATTRIBUTION
    )
    write_q25_chart(q25_corrected, q25, output)
    copy_saved_output(results, output, CONTEXT_Q25_BATTERY_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q25_CADL_RESULT, BMRS_ATTRIBUTION)
    q8_q28 = copy_saved_output(
        results, output, Q8_Q28_RESULT, BMRS_AND_CARBON_ATTRIBUTION
    )
    write_q28_chart(q8_q28, output)
    copy_saved_output(results, output, CONTEXT_Q28_RUNS_RESULT, BMRS_ATTRIBUTION)
    q28_reverse = copy_saved_output(
        results, output, Q28_REVERSE_RESULT, BMRS_AND_CARBON_ATTRIBUTION
    )
    write_q28_reverse_chart(q28_reverse, output)
    wind_cut = copy_saved_output(
        results, output, WIND_CUT_RESULT, BMRS_AND_CARBON_ATTRIBUTION
    )
    write_wind_shortfall_chart(wind_cut, output)
    copy_saved_output(
        results, output, Q28_REVERSE_STRATA_RESULT, BMRS_AND_CARBON_ATTRIBUTION
    )
    copy_saved_output(
        results, output, CONTEXT_Q28_WIND_LEVEL_RESULT, BMRS_AND_CARBON_ATTRIBUTION
    )
    q29 = copy_saved_output(results, output, Q29_RESULT, CARBON_ATTRIBUTION)
    write_q29_time_chart(q29, carbon, output)
    write_q29_month_chart(q29, carbon, output)
    write_q29_demand_chart(demand, output)
    q30 = copy_saved_output(results, output, Q30_RESULT, BMRS_AND_CARBON_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q30_LATENESS_RESULT, BMRS_ATTRIBUTION)
    copy_saved_output(
        results, output, CONTEXT_Q30_WIND_MISS_SIGN_RESULT, BMRS_ATTRIBUTION
    )
    write_q30_chart(q30, output)
    q1_verdict = copy_saved_output(
        results, output, Q1_VERDICT_RESULT, CARBON_ATTRIBUTION
    )
    q1_splits = copy_saved_output(results, output, Q1_SPLITS_RESULT, CARBON_ATTRIBUTION)
    write_q1_chart(q1_splits, q1_verdict, output)
    copy_saved_output(results, output, Q1_BESIDE_RESULT, CARBON_ATTRIBUTION)
    copy_saved_output(results, output, CONTEXT_Q1_POPULATION_RESULT, CARBON_ATTRIBUTION)
    copy_saved_output(results, output, Q10_RESULT, CARBON_ATTRIBUTION)
    copy_saved_output(
        results, output, CONTEXT_CARBON_ALIGNMENT_RESULT, ALIGNMENT_ATTRIBUTION
    )


if __name__ == "__main__":
    write_charts(sys.argv[1], sys.argv[2])
