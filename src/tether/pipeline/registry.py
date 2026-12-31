"""Every metric tether computes, declared once.

A metric's entry says what it is, where its method comes from and how far that method
has been validated, which WHOOP figure it is compared with, and whether it is a
headline metric or a detail. Values are stored in `metric_values`, one row per day,
metric and version (a night's day is its wake date); adding a metric means adding an
entry here, not a column.

Nightly metrics come from `pipeline.metrics.NightMetrics`; their version is that module's
`METRICS_VERSION`, so every value says which definition produced it. Derived metrics
(Recovery, Strain) are computed in the database from stored values, by the
`derived_metric_values` view (migration 0011); `all_metric_values` holds both kinds.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from tether.pipeline.metrics import NightMetrics

# How much a method can be trusted, strongest first:
# - validated: published and validated against a reference (ECG, polysomnography).
# - published: a published method, not validated against a reference for this use.
# - device: the band's own reading; we only average it.
# - definition: there is no standard method; this is the definition used.
# - quality: about the data, not about the person.
Status = Literal["validated", "published", "device", "definition", "quality"]
# Headline metrics are shown by default; details are kept, one step away.
Tier = Literal["headline", "detail"]


@dataclass(frozen=True)
class Metric:
    key: str  # the `metric` column of metric_values
    label: str
    unit: str
    status: Status
    tier: Tier
    method: str  # one line: the method and its source
    # How a night's value is computed; None for a derived metric, which the
    # derived_metric_values view computes from stored values instead.
    nightly: Callable[[NightMetrics], float | None] | None
    # WHOOP's counterpart, as an expression over the daily_outcomes view, if any.
    whoop: str | None = None
    decimals: int = 1
    # False when our value and WHOOP's are on different scales (Recovery is a z-score,
    # WHOOP's a percentage): then only correlation and direction compare.
    same_scale: bool = True


def _bool(value: bool | None) -> float | None:
    return None if value is None else float(value)


DERIVED: tuple[Metric, ...] = (
    Metric(
        "recovery",
        "Recovery",
        "z",
        "published",
        "headline",
        "Last night's ln RMSSD against the previous 10 nights (at least 5), as a z-score: "
        "the daily rule of HRV-guided training (Kiviniemi et al. 2007, da Silva et al. 2019)",
        None,
        whoop="recovery_score",
        decimals=2,
        same_scale=False,
    ),
    Metric(
        "strain",
        "Strain",
        "TRIMP",
        "published",
        "headline",
        "Edwards's TRIMP (Edwards 1993) from one wake-up to the next: minutes at 50-100% "
        "of maximum heart rate (the hr_max view), weighted 1 to 5 by zone",
        None,
        # WHOOP's strain for the day this wake-up starts (the next local date's cycle).
        whoop="(SELECT d.day_strain FROM daily_outcomes d "
        "WHERE d.local_date = daily_outcomes.local_date + 1)",
        decimals=0,
        same_scale=False,
    ),
)

DERIVED += (
    Metric(
        "active_minutes",
        "Active minutes",
        "min",
        "published",
        "detail",
        "Minutes from one wake-up to the next at 64-76% of maximum heart rate, plus twice "
        "those at 77% or more: ACSM's moderate and vigorous bands (Garber et al. 2011), "
        "counted as WHO's guideline counts them (Bull et al. 2020)",
        None,
        decimals=0,
    ),
    Metric(
        "sleep_efficiency",
        "Sleep efficiency",
        "%",
        "published",
        "detail",
        "Time asleep over the time recorded in the sleep period; 85% or more is good "
        "sleep quality (Ohayon et al. 2017)",
        None,
        whoop="sleep_efficiency_percentage",
        decimals=0,
    ),
    Metric(
        "midpoint_sd_minutes",
        "Sleep regularity",
        "min",
        "published",
        "detail",
        "Standard deviation of the sleep midpoint over the last 7 nights (at least 5); "
        "under 30 minutes is regular (Chung et al. 2021)",
        None,
        decimals=0,
    ),
    Metric(
        "moderate_minutes",
        "Moderate minutes",
        "min",
        "published",
        "detail",
        "Minutes from one wake-up to the next at 64-76% of maximum heart rate, ACSM's "
        "moderate band (Garber et al. 2011)",
        None,
        decimals=0,
    ),
    Metric(
        "vigorous_minutes",
        "Vigorous minutes",
        "min",
        "published",
        "detail",
        "Minutes from one wake-up to the next at 77% or more of maximum heart rate, ACSM's "
        "vigorous band (Garber et al. 2011)",
        None,
        decimals=0,
    ),
    Metric(
        "steps",
        "Steps",
        "steps",
        "device",
        "detail",
        "The band's own step counter, its increases from one wake-up to the next; it "
        "matched WHOOP's daily step counts within 2% on 17 days",
        None,
        decimals=0,
    ),
)

NIGHTLY: tuple[Metric, ...] = (
    Metric(
        "asleep_hours",
        "Sleep",
        "h",
        "validated",
        "headline",
        "Seconds asleep in the sleep period: GGIR's HDCZA and sustained inactivity "
        "(van Hees et al. 2018, 2015)",
        lambda n: n.seconds_recorded / 3600,
        whoop="asleep_minutes / 60.0",
    ),
    Metric(
        "rmssd_sleep_ms",
        "HRV",
        "ms",
        "validated",
        "headline",
        "RMSSD over the seconds asleep (Task Force 1996), Kubios-style correction "
        "validated for WHOOP against ECG (Bellenger et al. 2021)",
        lambda n: n.rmssd_sleep_ms,
        whoop="hrv_rmssd_milli",
    ),
    Metric(
        "resting_hr_median",
        "Resting heart rate",
        "bpm",
        "definition",
        "detail",
        "Median heart rate over the seconds asleep",
        lambda n: n.resting_hr_median,
        whoop="resting_heart_rate",
    ),
    Metric(
        "respiratory_rate",
        "Respiratory rate",
        "/min",
        "published",
        "detail",
        "Count-adv (Schafer & Kratky 2008) on RRest's beat-interval signal (Charlton et al.)",
        lambda n: n.respiratory_rate,
        whoop="respiratory_rate",
    ),
    Metric(
        "skin_temp_mean_c",
        "Skin temperature",
        "C",
        "device",
        "detail",
        "The band's reading, averaged over the seconds asleep",
        lambda n: n.skin_temp_mean_c,
        whoop="skin_temp_celsius",
        decimals=2,
    ),
    Metric(
        "spo2_mean",
        "Blood oxygen",
        "%",
        "device",
        "detail",
        "The band's reading (layout 18 byte 82), averaged over its measurement windows",
        lambda n: n.spo2_mean,
        whoop="spo2_percentage",
    ),
    Metric(
        "rmssd_fixed_ms",
        "HRV, 02:00 to 06:00",
        "ms",
        "validated",
        "detail",
        "RMSSD over a fixed local window that ignores sleep detection",
        lambda n: n.rmssd_fixed_ms,
    ),
    Metric(
        "rmssd_segment_median_ms",
        "HRV, median of 5-minute segments",
        "ms",
        "validated",
        "detail",
        "Median RMSSD of 5-minute segments, the standard short-term length (Task Force 1996)",
        lambda n: n.rmssd_segment_median_ms,
    ),
    Metric(
        "resting_hr_lowest_segment",
        "Resting heart rate, lowest 5 minutes",
        "bpm",
        "definition",
        "detail",
        "Lowest mean heart rate of a 5-minute segment asleep",
        lambda n: n.resting_hr_lowest_segment,
    ),
    Metric(
        "rr_coverage",
        "Beats with an interval",
        "share",
        "quality",
        "detail",
        "Reported R-R intervals over the beats the heart rate implies",
        lambda n: n.rr_coverage,
        decimals=3,
    ),
    Metric(
        "rr_corrected_share",
        "Beats corrected",
        "share",
        "quality",
        "detail",
        "Share of intervals the artifact correction replaced; above 5% is poor",
        lambda n: n.rr_corrected_share,
        decimals=3,
    ),
    Metric(
        "rr_quality_ok",
        "HRV quality ok",
        "yes/no",
        "quality",
        "detail",
        "1 when beats corrected are within 5%, the HRV literature's limit",
        lambda n: _bool(n.rr_quality_ok),
        decimals=0,
    ),
    Metric(
        "rmssd_segments",
        "HRV segments",
        "count",
        "quality",
        "detail",
        "5-minute segments with enough beats for RMSSD",
        lambda n: float(n.rmssd_segments),
        decimals=0,
    ),
    Metric(
        "respiratory_windows",
        "Respiratory windows",
        "count",
        "quality",
        "detail",
        "32-second windows with a respiratory rate",
        lambda n: float(n.respiratory_windows),
        decimals=0,
    ),
    Metric(
        "spo2_windows",
        "Blood oxygen windows",
        "count",
        "quality",
        "detail",
        "Measurement windows with enough valid seconds",
        lambda n: float(n.spo2_windows),
        decimals=0,
    ),
)

# Headlines first, then details, in declaration order: the order of every listing.
ALL: tuple[Metric, ...] = tuple(sorted((*DERIVED, *NIGHTLY), key=lambda m: m.tier != "headline"))
METRICS: dict[str, Metric] = {metric.key: metric for metric in ALL}
