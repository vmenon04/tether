"""The metric registry: one entry per metric, few headlines, every entry computable."""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

from tether.pipeline.metrics import METRICS_VERSION, NightMetrics
from tether.pipeline.registry import ALL, DERIVED, METRICS, NIGHTLY


def test_keys_are_unique() -> None:
    assert len(METRICS) == len(ALL) == len(NIGHTLY) + len(DERIVED)
    assert all(m.nightly is None for m in DERIVED)
    assert all(m.nightly is not None for m in NIGHTLY)


def test_headlines_stay_few() -> None:
    """The main view shows headline metrics only; keep it short."""
    assert len([m for m in ALL if m.tier == "headline"]) <= 4


def test_every_nightly_metric_reads_a_night() -> None:
    night = NightMetrics(
        wake_date=date(2026, 6, 10),
        metrics_version=METRICS_VERSION,
        sleep_start_unix=0,
        sleep_end_unix=27_000,
        seconds_recorded=25_200,
        rr_coverage=0.95,
        rr_corrected_share=0.02,
        rr_quality_ok=True,
        rmssd_sleep_ms=60.0,
        rmssd_fixed_ms=58.0,
        rmssd_segment_median_ms=59.0,
        rmssd_segments=80,
        resting_hr_median=50.0,
        resting_hr_lowest_segment=47.0,
        respiratory_rate=15.0,
        respiratory_windows=300,
        spo2_mean=96.0,
        spo2_windows=20,
        skin_temp_mean_c=33.5,
    )
    values = {m.key: m.nightly(night) for m in NIGHTLY if m.nightly}
    assert values["asleep_hours"] == 7.0
    assert values["rr_quality_ok"] == 1.0
    assert all(isinstance(v, float) for v in values.values())
    empty = dataclasses.replace(night, rmssd_sleep_ms=None, rr_quality_ok=None)
    for key in ("rmssd_sleep_ms", "rr_quality_ok"):
        nightly = METRICS[key].nightly
        assert nightly is not None
        assert nightly(empty) is None


def test_the_methods_page_lists_every_metric() -> None:
    """docs/index.md's table is generated from the registry
    (scripts/compare_with_whoop.py --update-docs); rerun it after changing a metric."""
    page = (Path(__file__).parent.parent / "docs" / "index.md").read_text()
    table = page.split("<!-- metrics:start -->")[1].split("<!-- metrics:end -->")[0]
    rows = [line.split("|")[1].strip() for line in table.strip().splitlines()[2:]]
    assert rows == [m.label for m in ALL]


def test_the_comparison_page_lists_every_compared_metric() -> None:
    """docs/whoop-comparison.md's statistics come from scripts/compare_with_whoop.py
    --comparison-page; rerun it after changing a metric."""
    page = (Path(__file__).parent.parent / "docs" / "whoop-comparison.md").read_text()
    table = page.split("<!-- comparison:start -->")[1].split("<!-- comparison:end -->")[0]
    rows = [line.split("|")[1].strip() for line in table.strip().splitlines()[2:]]
    assert rows == [m.label for m in ALL if m.whoop is not None]
