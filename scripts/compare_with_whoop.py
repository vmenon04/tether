"""Compare tether's nightly metrics with WHOOP's, night by night.

Run it whenever a metric's method changes, and put its output in the pull request.
WHOOP is the yardstick, not the target: report disagreement, never tune to remove it.

    uv run python scripts/compare_with_whoop.py --print-query    # SQL to export WHOOP's values
    uv run python scripts/compare_with_whoop.py captures whoop.csv
    uv run python scripts/compare_with_whoop.py captures whoop.csv --update-docs docs/index.md

--update-docs rewrites the metrics table on the methods page (between its markers) from
the registry, with these agreement figures. --comparison-page does the same for the
statistics block of docs/whoop-comparison.md.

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

from tether.capture.files import NOTIFICATIONS_FILE
from tether.capture.records import load_biometrics
from tether.pipeline.metrics import METRICS_VERSION, nightly
from tether.pipeline.registry import ALL, Metric

COMPARED = [m for m in ALL if m.whoop is not None]


def export_query() -> str:
    """WHOOP's counterparts, and our own values of derived metrics (computed by the
    database, not from the captures) as band_<key>."""
    columns = ", ".join(f"{m.whoop} AS {m.key}" for m in COMPARED)
    derived = "".join(
        f", (SELECT a.value FROM all_metric_values a WHERE a.metric = '{m.key}' "  # noqa: S608
        f"AND a.version = '{METRICS_VERSION}' AND a.day = local_date + 1) AS band_{m.key}"
        for m in COMPARED
        if m.nightly is None
    )
    columns += derived
    return (
        # Built only from the registry's fixed expressions, and printed for a person to run.
        f"SELECT local_date + 1 AS wake_date, {columns} FROM daily_outcomes "  # noqa: S608
        "WHERE outcome_scored ORDER BY 1"
    )


START, END = "<!-- metrics:start -->", "<!-- metrics:end -->"
STATS_START, STATS_END = "<!-- comparison:start -->", "<!-- comparison:end -->"
STATUS = {
    "validated": "published, validated against a reference",
    "published": "published",
    "device": "the band's own reading",
    "definition": "a definition (no standard method)",
    "quality": "data quality",
}


def figures(pairs: list[tuple[float, float]]) -> dict[str, float] | None:
    if len(pairs) < 3:
        return None
    diffs = [b - w for b, w in pairs]
    sd = statistics.stdev(diffs)
    moves = [
        (pairs[i + 1][0] - pairs[i][0], pairs[i + 1][1] - pairs[i][1])
        for i in range(len(pairs) - 1)
        if pairs[i + 1][1] != pairs[i][1]
    ]
    return {
        "n": len(pairs),
        "typical": statistics.fmean(map(abs, diffs)),
        "bias": statistics.fmean(diffs),
        "low": statistics.fmean(diffs) - 1.96 * sd,
        "high": statistics.fmean(diffs) + 1.96 * sd,
        "r": statistics.correlation([b for b, _ in pairs], [w for _, w in pairs]),
        "same": sum((b > 0) == (w > 0) for b, w in moves),
        "moves": len(moves),
    }


def comparison_table(found: dict[str, dict[str, float] | None]) -> str:
    """Summary statistics only: no night's own values."""
    rows = [
        "| Metric | Nights | Average difference | 95% of differences within | Correlation "
        "| Same direction night to night |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for metric in COMPARED:
        f = found.get(metric.key)
        if not f:
            rows.append(f"| {metric.label} | too few | | | | |")
            continue
        d = metric.decimals
        unit = f" {metric.unit}"
        offset = (
            (f"{f['bias']:+.{d}f}{unit}", f"{f['low']:+.{d}f} to {f['high']:+.{d}f}{unit}")
            if metric.same_scale
            else ("different scale", "different scale")
        )
        rows.append(
            f"| {metric.label} | {int(f['n'])} | {offset[0]} | {offset[1]} | {f['r']:.2f} | "
            f"{int(f['same'])} of {int(f['moves'])} |"
        )
    return "\n".join(rows)


def replace_block(path: Path, start: str, end: str, body: str) -> None:
    text = path.read_text()
    before, rest = text.split(start, 1)
    _, after = rest.split(end, 1)
    path.write_text(f"{before}{start}\n{body}\n{end}{after}")


def metrics_table(found: dict[str, dict[str, float] | None]) -> str:
    """The methods page's table: every registered metric, headlines first."""
    rows = [
        "| Metric | Unit | Shown | Method | Status | Against WHOOP |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for metric in ALL:
        f = found.get(metric.key)
        whoop = (
            f"different scale; r {f['r']:.2f} ({int(f['n'])} days)"
            if f and not metric.same_scale
            else f"typical difference {f['typical']:.{metric.decimals}f}, "
            f"average {f['bias']:+.{metric.decimals}f}, r {f['r']:.2f} ({int(f['n'])} nights)"
            if f
            else "not compared yet"
            if metric.whoop
            else "no WHOOP counterpart"
        )
        tier = "headline" if metric.tier == "headline" else "detail"
        rows.append(
            f"| {metric.label} | {metric.unit} | {tier} | {metric.method} | "
            f"{STATUS[metric.status]} | {whoop} |"
        )
    return "\n".join(rows)


def update_docs(path: Path, found: dict[str, dict[str, float] | None]) -> None:
    replace_block(path, START, END, metrics_table(found))


def ours_value(metric: Metric, night: object, exported: dict[str, str]) -> float | None:
    if metric.nightly is not None:
        return metric.nightly(night)  # type: ignore[arg-type]
    value = exported.get(f"band_{metric.key}") or ""
    return float(value) if value else None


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
    parser.add_argument("--update-docs", type=Path, metavar="PAGE")
    parser.add_argument("--comparison-page", type=Path, metavar="PAGE")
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
    found: dict[str, dict[str, float] | None] = {}
    for metric in COMPARED:
        pairs = []
        for day in sorted(set(ours) & set(theirs)):
            band = ours_value(metric, ours[day], theirs[day])
            whoop = theirs[day].get(metric.key) or ""
            if band is not None and whoop and not math.isnan(float(whoop)):
                pairs.append((band, float(whoop)))
        note = "" if metric.same_scale else "  (different scale: read r and direction only)"
        print(f"{metric.label:20} ({metric.unit:>4})  {agreement(pairs)}{note}")
        found[metric.key] = figures(pairs)
    if args.update_docs:
        update_docs(args.update_docs, found)
        print(f"updated the metrics table in {args.update_docs}")
    if args.comparison_page:
        replace_block(args.comparison_page, STATS_START, STATS_END, comparison_table(found))
        print(f"updated the statistics in {args.comparison_page}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
