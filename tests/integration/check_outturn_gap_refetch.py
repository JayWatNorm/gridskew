"""Run the outturn history gap query and the warning test for half-hours
without an actual against a disposable PostgreSQL.

The unit tests replace the query with a mock. This loads controlled rows, asks
which history windows hold missing periods and which half-hours the warning
test lists, and rolls everything back, so the database is left as it was
found. The warning test reads a staging view, so a `dbt build` comes first.

Run from the repository root with the dbt environment set, for example:
    GRIDSKEW_DISPOSABLE_TEST=1 DBT_HOST=localhost DBT_DBNAME=gridskew_dev ...
    python -m tests.integration.check_outturn_gap_refetch
"""

import os
from datetime import datetime, timedelta, timezone

import psycopg

from ingestion.carbon_intensity.outturn_poller import (
    floor_to_period,
    gap_windows,
    missing_period_starts,
)
from tests.integration.check_analyses_compile import compile_analyses

DAY = timedelta(days=1)
HALF_HOUR = timedelta(minutes=30)
RUN_TIME = datetime(2026, 10, 12, 6, 0, 17, tzinfo=timezone.utc)
REQUEST_END = RUN_TIME - DAY
HORIZON_START = REQUEST_END - timedelta(days=365)
RECENT_START = REQUEST_END - timedelta(days=7)
HISTORY_START = datetime(2025, 8, 19, 6, 0, tzinfo=timezone.utc)
FIRST_CAPTURE = datetime(2026, 8, 19, 6, 0, tzinfo=timezone.utc)
SECOND_CAPTURE = datetime(2026, 8, 20, 6, 0, tzinfo=timezone.utc)

# An interrupted initial load left this hole in old history: 12 periods.
OLD_GAP_START = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
OLD_GAP_END = datetime(2026, 2, 1, 6, 0, tzinfo=timezone.utc)
# A paused DAG left this hole just behind the seven-day look-back: 96 periods.
RECENT_GAP_START = datetime(2026, 9, 30, 6, 0, tzinfo=timezone.utc)
RECENT_GAP_END = datetime(2026, 10, 2, 6, 0, tzinfo=timezone.utc)
# The source published these with no actual in either capture: 4 periods.
NO_ACTUAL_START = datetime(2026, 2, 1, 6, 0, tzinfo=timezone.utc)
NO_ACTUAL_END = datetime(2026, 2, 1, 8, 0, tzinfo=timezone.utc)

INSERT_EVERY_HALF_HOUR = (
    "INSERT INTO raw.carbon_intensity_outturn (period_start, period_end, "
    "retrieved_at, actual, forecast_final, intensity_index) "
    "SELECT period_start, period_start + interval '30 minutes', "
    "%s, %s, 100, 'moderate' "
    "FROM generate_series(%s::timestamptz, "
    "%s::timestamptz - interval '30 minutes', interval '30 minutes') "
    "AS period_start"
)
AN_ACTUAL = 100
NO_ACTUAL = None

WARNING_TEST = "warn_outturn_period_without_actual"
# The warning test checks up to two days before the newest capture.
OLDER_CAPTURE = datetime(2026, 10, 11, 6, 0, tzinfo=timezone.utc)
NEWEST_CAPTURE = datetime(2026, 10, 12, 6, 0, tzinfo=timezone.utc)
LAST_CHECKED_PERIOD = datetime(2026, 10, 10, 6, 0, tzinfo=timezone.utc)
FIRST_UNCHECKED_PERIOD = datetime(2026, 10, 10, 6, 30, tzinfo=timezone.utc)
WARNING_HISTORY_START = datetime(2026, 9, 20, 0, 0, tzinfo=timezone.utc)
WARNING_HISTORY_END = datetime(2026, 10, 11, 6, 0, tzinfo=timezone.utc)
NEVER_STORED = datetime(2026, 9, 25, 10, 0, tzinfo=timezone.utc)
NO_ACTUAL_IN_EITHER_CAPTURE = datetime(2026, 9, 26, 10, 0, tzinfo=timezone.utc)
ACTUAL_IN_THE_LATER_CAPTURE = datetime(2026, 9, 27, 10, 0, tzinfo=timezone.utc)
ACTUAL_IN_THE_EARLIER_CAPTURE = datetime(2026, 9, 28, 10, 0, tzinfo=timezone.utc)
ACTUAL_OF_ZERO = datetime(2026, 9, 29, 10, 0, tzinfo=timezone.utc)


def disposable_connection():
    return psycopg.connect(
        host=os.environ["DBT_HOST"],
        port=os.environ["DBT_PORT"],
        user=os.environ["DBT_USER"],
        password=os.environ["DBT_PASSWORD"],
        dbname=os.environ["DBT_DBNAME"],
    )


def execute(conn, query, params=()):
    with conn.cursor() as cursor:
        cursor.execute(query, params)


def delete_periods(conn, gap_start, gap_end):
    execute(
        conn,
        "DELETE FROM raw.carbon_intensity_outturn "
        "WHERE period_start >= %s AND period_start < %s",
        (gap_start, gap_end),
    )


def holds(windows, period_start):
    for window_start, window_end in windows:
        if window_start <= period_start < window_end:
            return True
    return False


def store_every_half_hour(conn, retrieved_at, actual, first_start, end):
    execute(conn, INSERT_EVERY_HALF_HOUR, (retrieved_at, actual, first_start, end))


def store_one_period(conn, period_start, retrieved_at, actual):
    store_every_half_hour(
        conn, retrieved_at, actual, period_start, period_start + HALF_HOUR
    )


def check_gap_windows(conn):
    execute(conn, "DELETE FROM raw.carbon_intensity_outturn")
    # Two captures of every period: a stored period has several rows.
    for retrieved_at in (FIRST_CAPTURE, SECOND_CAPTURE):
        store_every_half_hour(conn, retrieved_at, AN_ACTUAL, HISTORY_START, RUN_TIME)

    complete = gap_windows(conn, HORIZON_START, RECENT_START, REQUEST_END)
    assert complete == [], f"complete history reported gaps: {complete}"

    delete_periods(conn, OLD_GAP_START, OLD_GAP_END)
    delete_periods(conn, RECENT_GAP_START, RECENT_GAP_END)
    delete_periods(conn, NO_ACTUAL_START, NO_ACTUAL_END)
    for retrieved_at in (FIRST_CAPTURE, SECOND_CAPTURE):
        store_every_half_hour(
            conn, retrieved_at, NO_ACTUAL, NO_ACTUAL_START, NO_ACTUAL_END
        )

    missing = missing_period_starts(
        conn,
        floor_to_period(HORIZON_START) + DAY,
        floor_to_period(RECENT_START) - HALF_HOUR,
    )
    assert len(missing) == 12 + 4 + 96, f"expected 112 periods, got {len(missing)}"
    assert missing[0] == OLD_GAP_START
    assert missing[15] == NO_ACTUAL_END - HALF_HOUR
    assert missing[-1] == RECENT_GAP_END - HALF_HOUR

    windows = gap_windows(conn, HORIZON_START, RECENT_START, REQUEST_END)
    assert len(windows) == 2, f"expected two windows with gaps, got {windows}"
    assert holds(windows, OLD_GAP_START), "the old gap's window is missing"
    assert holds(windows, RECENT_GAP_START), "the recent gap's window is missing"
    print("Outturn gap re-fetch: missing periods and their windows are found")


def compiled_warning_test():
    manifest = compile_analyses(also_compiled=(WARNING_TEST,), selected=())
    for node in manifest["nodes"].values():
        if node["resource_type"] == "test" and node["name"] == WARNING_TEST:
            return node["compiled_code"]
    raise AssertionError(f"dbt did not compile {WARNING_TEST}")


def periods_the_warning_lists(conn, warning_sql):
    with conn.cursor() as cursor:
        cursor.execute(warning_sql)
        rows = cursor.fetchall()
    listed = []
    for (period_start,) in rows:
        listed.append(period_start)
    return sorted(listed)


def check_warning_for_periods_without_an_actual(conn, warning_sql):
    execute(conn, "DELETE FROM raw.carbon_intensity_outturn")
    store_every_half_hour(
        conn, OLDER_CAPTURE, AN_ACTUAL, WARNING_HISTORY_START, WARNING_HISTORY_END
    )
    store_one_period(conn, WARNING_HISTORY_END, NEWEST_CAPTURE, AN_ACTUAL)

    nothing_listed = periods_the_warning_lists(conn, warning_sql)
    assert nothing_listed == [], f"complete history listed {nothing_listed}"

    for period_start in (
        NEVER_STORED,
        NO_ACTUAL_IN_EITHER_CAPTURE,
        ACTUAL_IN_THE_LATER_CAPTURE,
        ACTUAL_IN_THE_EARLIER_CAPTURE,
        ACTUAL_OF_ZERO,
        LAST_CHECKED_PERIOD,
        FIRST_UNCHECKED_PERIOD,
    ):
        delete_periods(conn, period_start, period_start + HALF_HOUR)
    store_one_period(conn, NO_ACTUAL_IN_EITHER_CAPTURE, OLDER_CAPTURE, NO_ACTUAL)
    store_one_period(conn, NO_ACTUAL_IN_EITHER_CAPTURE, NEWEST_CAPTURE, NO_ACTUAL)
    store_one_period(conn, ACTUAL_IN_THE_LATER_CAPTURE, OLDER_CAPTURE, NO_ACTUAL)
    store_one_period(conn, ACTUAL_IN_THE_LATER_CAPTURE, NEWEST_CAPTURE, AN_ACTUAL)
    store_one_period(conn, ACTUAL_IN_THE_EARLIER_CAPTURE, OLDER_CAPTURE, AN_ACTUAL)
    store_one_period(conn, ACTUAL_IN_THE_EARLIER_CAPTURE, NEWEST_CAPTURE, NO_ACTUAL)
    store_one_period(conn, ACTUAL_OF_ZERO, OLDER_CAPTURE, 0)

    listed = periods_the_warning_lists(conn, warning_sql)
    assert listed == [
        NEVER_STORED,
        NO_ACTUAL_IN_EITHER_CAPTURE,
        LAST_CHECKED_PERIOD,
    ], f"the warning test listed {listed}"
    print("Outturn warning: only settled half-hours with no actual are listed")


def main():
    if (
        os.getenv("GRIDSKEW_DISPOSABLE_TEST") != "1"
        or os.getenv("DBT_HOST") not in {"localhost", "127.0.0.1"}
        or os.getenv("DBT_DBNAME") != "gridskew_dev"
    ):
        raise RuntimeError(
            "Outturn gap checks require opt-in to a local disposable gridskew_dev"
        )
    warning_sql = compiled_warning_test()
    conn = disposable_connection()
    try:
        check_gap_windows(conn)
        check_warning_for_periods_without_an_actual(conn, warning_sql)
    finally:
        conn.rollback()
        conn.close()


if __name__ == "__main__":
    main()
