"""Compare vhoop's nightly metrics with WHOOP's, night by night.

Run it whenever a metric's method changes, and put its output in the pull request.
WHOOP is the yardstick, not the target: report disagreement, never tune to remove it.

    uv run python scripts/compare_with_whoop.py --print-query    # SQL to export WHOOP's values
    uv run python scripts/compare_with_whoop.py captures whoop.csv

whoop.csv is that query's result as CSV (with a header), exported from the server. It
is personal data: keep it out of the repository, like the captures.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from whoop_lab.ble.capture import NOTIFICATIONS_FILE
from whoop_lab.ble.decode import load_biometrics
from whoop_lab.ble.metrics import METRICS_VERSION, nightly
from whoop_lab.registry import NIGHTLY

COMPARED = [m for m in NIGHTLY if m.whoop is not None]


def export_query() -> str:
    columns = ", ".join(f"{m.whoop} AS {m.key}" for m in COMPARED)
    return (
        # Built only from the registry's fixed expressions, and printed for a person to run.
        f"SELECT local_date + 1 AS wake_date, {columns} FROM daily_outcomes "  # noqa: S608
        "WHERE outcome_scored ORDER BY 1"
    )


def agreement(pairs: list[tuple[float, float]]) -> str:
    """Bias, typical difference, 95% limits of agreement, correlation, and how often the
    night-to-night change goes the same way."""
    if len(pairs) < 3:
        return f"n={len(pairs)}: too few nights"
    band = [b for b, _ in pairs]
    whoop = [w for _, w in pairs]
    diffs = [b - w for b, w in pairs]
    bias, sd = statistics.fmean(diffs), statistics.stdev(diffs)
    moves = [
        (band[i + 1] - band[i], whoop[i + 1] - whoop[i])
        for i in range(len(pairs) - 1)
        if whoop[i + 1] != whoop[i]
    ]
    same = sum((b > 0) == (w > 0) for b, w in moves)
    return (
        f"n={len(pairs):2}  bias {bias:+7.2f}  typical {statistics.fmean(map(abs, diffs)):6.2f}  "
        f"limits [{bias - 1.96 * sd:+7.2f}, {bias + 1.96 * sd:+7.2f}]  "
        f"r {statistics.correlation(band, whoop):.2f}  same direction {same}/{len(moves)}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("captures", type=Path, nargs="?")
    parser.add_argument("whoop_csv", type=Path, nargs="?")
    parser.add_argument("--timezone", default="America/New_York")
    parser.add_argument("--print-query", action="store_true")
    args = parser.parse_args()
    if args.print_query:
        print(export_query())
        return 0
    if args.captures is None or args.whoop_csv is None:
        parser.error("give the captures directory and the exported WHOOP CSV")

    files = sorted(d / NOTIFICATIONS_FILE for d in args.captures.iterdir())
    records = load_biometrics(f for f in files if f.is_file())
    ours = {n.wake_date: n for n in nightly(records, ZoneInfo(args.timezone))}
    with args.whoop_csv.open() as handle:
        theirs = {date.fromisoformat(row["wake_date"][:10]): row for row in csv.DictReader(handle)}

    print(f"{METRICS_VERSION} against WHOOP, {len(set(ours) & set(theirs))} nights in both")
    for metric in COMPARED:
        pairs = []
        for day in sorted(set(ours) & set(theirs)):
            band, whoop = metric.nightly(ours[day]), theirs[day].get(metric.key) or ""
            if band is not None and whoop and not math.isnan(float(whoop)):
                pairs.append((band, float(whoop)))
        print(f"{metric.label:20} ({metric.unit:>4})  {agreement(pairs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
