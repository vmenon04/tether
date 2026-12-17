"""Nightly metrics on synthetic records with known answers. No real data."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, datetime
from itertools import pairwise
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from tether.pipeline.metrics import (
    DEFAULT_PARAMS,
    METRICS_VERSION,
    clean_rr,
    correct_run,
    count_adv,
    hdcza,
    night_sleep,
    nightly,
    respiratory_rate,
    rmssd,
    rr_runs,
    spo2_windows,
    sustained_inactivity,
    z_angle_epochs,
)
from tether.protocol.decode import Biometric

NY = ZoneInfo("America/New_York")


def at(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=NY).timestamp())


def second(
    unix_s: int,
    rr: tuple[int, ...] = (),
    *,
    hr: int = 60,
    state: str = "SLEEP",
    spo2: int | None = None,
    skin: float | None = 33.5,
    angle: float = 10.0,
) -> Biometric:
    """One second; `angle` is the z-angle in degrees the gravity vector describes."""
    x, z = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return Biometric(
        unix_s, unix_s, hr, rr, state, skin, spo2, gravity_x_g=x, gravity_y_g=0.0, gravity_z_g=z
    )


def beats(start: int, intervals: list[int], **fields: object) -> list[Biometric]:
    """Per-second records carrying the given beat intervals at the times they would occur."""
    by_second: dict[int, list[int]] = {}
    elapsed = 0.0
    for interval in intervals:
        elapsed += interval / 1000.0
        by_second.setdefault(start + int(elapsed), []).append(interval)
    last = max(by_second)
    return [
        second(t, tuple(by_second.get(t, ())), **fields)  # type: ignore[arg-type]
        for t in range(start, last + 1)
    ]


# --- R-R cleaning and RMSSD ---------------------------------------------------------------


def test_rmssd_of_an_alternating_series_is_the_step() -> None:
    records = beats(1_790_000_000, [1000, 1040] * 200)
    cleaned = clean_rr(records)
    assert len(cleaned.runs) == 1
    assert cleaned.corrected == 0
    assert rmssd(cleaned.runs, 100) == pytest.approx(40.0)


def test_slow_heart_rates_do_not_break_a_run() -> None:
    # 1,500 ms intervals: every third second has no beat at all. That is not missing data.
    records = beats(1_790_000_000, [1500, 1520] * 100, hr=40)
    assert any(not r.rr_ms for r in records)
    runs = rr_runs(records)
    assert len(runs) == 1
    assert len(runs[0][1]) == 200


def test_an_ectopic_beat_is_replaced_by_interpolation() -> None:
    clean = [1000, 1010] * 100
    with_ectopic = [*clean[:100], 600, 1400, *clean[100:]]  # premature beat, then a pause
    cleaned = clean_rr(beats(1_790_000_000, with_ectopic))
    assert len(cleaned.runs) == 1  # corrected in place: the run is not broken
    assert cleaned.corrected == 2
    assert cleaned.corrected_share == pytest.approx(2 / 202)
    value = rmssd(cleaned.runs, 100)
    assert value == pytest.approx(10.0, abs=1.0)
    unfiltered = math.sqrt(
        sum((b - a) ** 2 for a, b in pairwise(with_ectopic)) / (len(with_ectopic) - 1)
    )
    assert unfiltered > 60  # what the two bad intervals would have done


def test_out_of_range_intervals_are_rejected() -> None:
    runs = rr_runs(beats(1_790_000_000, [1000, 1000, 250, 1000, 1000, 2500, 1000, 1000]))
    assert [run for _, run in runs] == [[1000, 1000], [1000, 1000], [1000, 1000]]


def test_a_stretch_of_unreported_beats_ends_the_run() -> None:
    first = beats(1_790_000_000, [1000, 1040] * 60)
    later = beats(first[-1].unix_s + 30, [1000, 1040] * 60)  # 30 s with nothing reported
    silence = [second(t) for t in range(first[-1].unix_s + 1, later[0].unix_s)]
    runs = clean_rr([*first, *silence, *later]).runs
    assert len(runs) == 2
    # The difference across the gap is never taken.
    assert rmssd(runs, 100) == pytest.approx(40.0)


def test_too_few_differences_gives_no_value() -> None:
    assert rmssd(clean_rr(beats(1_790_000_000, [1000, 1040] * 10)).runs, 100) is None


def test_large_real_variability_is_kept() -> None:
    # Smooth swings of 180 ms over a five-beat breath: no beat is more than 200 ms from
    # its neighbours' median, so nothing is corrected, although some successive steps
    # exceed 20% of the interval and the ble-nightly-1 rule would have dropped them.
    intervals = [round(900 + 180 * math.sin(2 * math.pi * i / 5)) for i in range(400)]
    assert any(abs(b - a) > 0.2 * a for a, b in pairwise(intervals))
    values, corrected = correct_run(intervals)
    assert corrected == 0
    assert values == intervals


def test_a_flagged_beat_at_the_edge_is_dropped() -> None:
    values, corrected = correct_run([1600, 1000, 1010, 1000, 1010, 1000])
    assert corrected == 1
    assert values == [1000, 1010, 1000, 1010, 1000]


# --- sleep: GGIR's HDCZA and sustained inactivity ------------------------------------------


def moving(start: str, end: str, **fields: object) -> list[Biometric]:
    """Awake: the wrist's angle swings 20 degrees from one 5-second epoch to the next."""
    return [
        second(t, angle=20.0 if (t // 5) % 2 else 0.0, **fields)  # type: ignore[arg-type]
        for t in range(at(start), at(end))
    ]


def still(start: str, end: str, turns_every_min: int = 40, **fields: object) -> list[Biometric]:
    """Asleep: the angle holds, with a posture change of 30 degrees now and then."""
    t0 = at(start)
    return [
        second(t, angle=30.0 * (((t - t0) // (turns_every_min * 60)) % 2), **fields)  # type: ignore[arg-type]
        for t in range(t0, at(end))
    ]


def test_z_angle_is_ggirs_anglez_per_epoch() -> None:
    t0 = 1_790_000_000
    records = [second(t0 + i, angle=90.0 if i < 5 else 0.0) for i in range(10)]
    assert z_angle_epochs(records, t0, 3) == pytest.approx([90.0, 0.0, math.nan], nan_ok=True)


def test_the_sleep_period_is_the_long_still_block() -> None:
    records = [
        *moving("2026-06-09 12:00", "2026-06-09 23:30"),
        *still("2026-06-09 23:30", "2026-06-10 07:00"),
        *moving("2026-06-10 07:00", "2026-06-10 12:00"),
    ]
    sleep = night_sleep(records, date(2026, 6, 10), NY)
    assert sleep is not None
    assert sleep.period.start_unix == pytest.approx(at("2026-06-09 23:30"), abs=180)
    assert sleep.period.end_unix == pytest.approx(at("2026-06-10 07:00"), abs=180)


def test_getting_up_for_less_than_an_hour_stays_inside_the_period() -> None:
    records = [
        *moving("2026-06-09 12:00", "2026-06-09 23:30"),
        *still("2026-06-09 23:30", "2026-06-10 03:00"),
        *moving("2026-06-10 03:00", "2026-06-10 03:35"),
        *still("2026-06-10 03:35", "2026-06-10 07:00"),
        *moving("2026-06-10 07:00", "2026-06-10 12:00"),
    ]
    sleep = night_sleep(records, date(2026, 6, 10), NY)
    assert sleep is not None
    assert sleep.period.start_unix == pytest.approx(at("2026-06-09 23:30"), abs=180)
    assert sleep.period.end_unix == pytest.approx(at("2026-06-10 07:00"), abs=180)
    # The waking is inside the period but not asleep.
    assert at("2026-06-10 03:15") not in sleep.asleep
    assert at("2026-06-10 01:00") in sleep.asleep


def test_a_longer_waking_splits_the_night_and_the_longer_part_wins() -> None:
    records = [
        *moving("2026-06-09 12:00", "2026-06-09 22:00"),
        *still("2026-06-09 22:00", "2026-06-10 00:30"),
        *moving("2026-06-10 00:30", "2026-06-10 02:00"),  # an hour and a half up
        *still("2026-06-10 02:00", "2026-06-10 07:00"),
        *moving("2026-06-10 07:00", "2026-06-10 12:00"),
    ]
    sleep = night_sleep(records, date(2026, 6, 10), NY)
    assert sleep is not None
    assert sleep.period.start_unix == pytest.approx(at("2026-06-10 02:00"), abs=180)


def test_a_sleep_past_noon_is_found_in_the_six_pm_window() -> None:
    records = [
        *moving("2026-06-09 12:00", "2026-06-10 04:00"),
        *still("2026-06-10 04:00", "2026-06-10 13:30"),
        *moving("2026-06-10 13:30", "2026-06-10 18:00"),
    ]
    sleep = night_sleep(records, date(2026, 6, 10), NY)
    assert sleep is not None
    assert sleep.period.end_unix == pytest.approx(at("2026-06-10 13:30"), abs=180)


def test_a_half_empty_window_is_skipped() -> None:
    records = still("2026-06-09 23:30", "2026-06-10 07:00")  # nothing recorded around it
    assert night_sleep(records, date(2026, 6, 10), NY) is None


def test_hdcza_threshold_stays_within_ggirs_limits() -> None:
    flat = np.zeros(17_280)  # a day without any movement still yields a period
    assert hdcza(flat) == (0, 17_279)


def test_sustained_inactivity_needs_more_than_five_still_minutes() -> None:
    angle = np.zeros(400)
    angle[[10, 50, 130]] = 30.0  # posture changes at epochs 10, 50 and 130
    bouts = sustained_inactivity(angle)
    assert not bouts[20:40].any()  # 40 epochs = 200 s between changes: too short
    assert bouts[60:120].all()  # 80 epochs = 400 s: a bout


# --- respiration, blood oxygen ------------------------------------------------------------


@pytest.mark.parametrize("breaths_per_minute", [10, 15, 19])
def test_respiratory_rate_is_recovered_from_sinus_arrhythmia(breaths_per_minute: int) -> None:
    intervals: list[int] = []
    elapsed = 0.0
    while elapsed < 900:
        interval = 1000 + 60 * math.sin(2 * math.pi * breaths_per_minute / 60 * elapsed)
        intervals.append(round(interval))
        elapsed += interval / 1000.0
    rate, windows = respiratory_rate(beats(1_790_000_000, intervals))
    assert windows >= 10
    assert rate == pytest.approx(breaths_per_minute, abs=1.0)


def test_respiratory_rate_needs_data() -> None:
    assert respiratory_rate([]) == (None, 0)


def test_a_short_run_of_beats_gives_no_rate() -> None:
    # Under three 32-second windows: too short for the filters.
    intervals = [round(1000 + 60 * math.sin(2 * math.pi * 0.25 * i)) for i in range(80)]
    assert respiratory_rate(beats(1_790_000_000, intervals)) == (None, 0)


def test_count_adv_counts_the_breaths_in_a_window() -> None:
    t = np.arange(0, 32, 0.2)
    v = np.sin(2 * math.pi * (12 / 60) * t)  # 12 breaths a minute
    assert count_adv(t, v) == pytest.approx(12.0, abs=0.5)


def test_spo2_is_one_median_per_measurement_window() -> None:
    start = 1_790_000_000
    records = [second(start + t) for t in range(0, 4000)]
    for offset, values in ((100, [96, 97, 97, 98, 97, 96, 97]), (1300, [94, 95, 95, 95, 99])):
        for i, value in enumerate(values):
            records[offset + 3 * i] = second(start + offset + 3 * i, spo2=value)
    records[2500] = second(start + 2500, spo2=90)  # three stray seconds: too few to count
    records[2501] = second(start + 2501, spo2=90)
    records[2502] = second(start + 2502, spo2=90)
    assert spo2_windows(records) == [97.0, 95.0]


# --- the whole night ----------------------------------------------------------------------


def test_nightly_metrics_for_a_synthetic_night() -> None:
    start = at("2026-06-09 23:00")
    asleep = [
        replace(r, gravity_x_g=1.0, gravity_y_g=0.0, gravity_z_g=0.0)
        for r in beats(start, [1200, 1250] * 10_500, hr=49, skin=33.5)  # 7.1 hours, still
    ]
    morning = asleep[-1].unix_s + 1
    records = [
        *moving("2026-06-09 12:00", "2026-06-09 23:00"),
        *asleep,
        *[
            second(t, angle=20.0 if (t // 5) % 2 else 0.0)
            for t in range(morning, at("2026-06-10 12:00"))
        ],
    ]
    (result,) = nightly(records, NY)

    assert result.wake_date == date(2026, 6, 10)
    assert result.metrics_version == METRICS_VERSION
    assert result.sleep_start_unix == pytest.approx(start, abs=180)
    assert result.sleep_end_unix == pytest.approx(asleep[-1].unix_s, abs=180)
    assert result.rmssd_sleep_ms == pytest.approx(50.0, abs=0.1)
    assert result.rmssd_fixed_ms == pytest.approx(50.0, abs=0.1)  # 02:00 to 06:00 is inside
    assert result.rmssd_segment_median_ms == pytest.approx(50.0, abs=0.1)
    assert result.rmssd_segments >= 80
    assert result.resting_hr_median == 49
    assert result.resting_hr_lowest_segment == pytest.approx(49.0)
    assert result.rr_coverage == pytest.approx(1.0, abs=0.02)
    assert result.rr_corrected_share == 0
    assert result.rr_quality_ok is True
    assert result.skin_temp_mean_c == pytest.approx(33.5)
    assert result.spo2_mean is None
    assert result.spo2_windows == 0


def test_the_night_is_measured_only_while_asleep() -> None:
    # Up for 30 minutes at 95 bpm in the night: inside the sleep period, not in its numbers.
    records = [
        *moving("2026-06-09 12:00", "2026-06-09 23:00"),
        *still("2026-06-09 23:00", "2026-06-10 03:00", hr=49),
        *moving("2026-06-10 03:00", "2026-06-10 03:30", hr=95, skin=31.0),
        *still("2026-06-10 03:30", "2026-06-10 07:00", hr=49),
        *moving("2026-06-10 07:00", "2026-06-10 12:00"),
    ]
    (result,) = nightly(records, NY)
    assert result.sleep_start_unix == pytest.approx(at("2026-06-09 23:00"), abs=180)
    assert result.sleep_end_unix == pytest.approx(at("2026-06-10 07:00"), abs=180)
    assert result.resting_hr_median == 49
    # GGIR counts the epoch where a bout ends as part of it: a few seconds of the
    # waking get in, which moves the mean by well under a hundredth of a degree.
    assert result.skin_temp_mean_c == pytest.approx(33.5, abs=0.01)


def test_no_sleep_means_no_nights() -> None:
    assert nightly(moving("2026-06-10 09:00", "2026-06-10 12:00"), NY) == []
    assert nightly([], NY) == []


def test_defaults_are_the_documented_ones() -> None:
    """Changing a default changes what a metric means: bump METRICS_VERSION with it."""
    assert METRICS_VERSION == "ble-nightly-3"
    assert (DEFAULT_PARAMS.rr_min_ms, DEFAULT_PARAMS.rr_max_ms) == (300, 2000)
    assert DEFAULT_PARAMS.rr_local_median_beats == 5
    assert DEFAULT_PARAMS.rr_correction_threshold_ms == 200
    assert DEFAULT_PARAMS.rr_corrected_share_limit == 0.05
    assert (DEFAULT_PARAMS.fixed_window_start.hour, DEFAULT_PARAMS.fixed_window_end.hour) == (2, 6)
    # GGIR's defaults (R/load_params.R).
    assert DEFAULT_PARAMS.epoch_s == 5
    assert DEFAULT_PARAMS.hdcza_roll_s == 300
    assert (DEFAULT_PARAMS.hdcza_percentile, DEFAULT_PARAMS.hdcza_multiplier) == (10.0, 15.0)
    assert (DEFAULT_PARAMS.hdcza_threshold_min, DEFAULT_PARAMS.hdcza_threshold_max) == (0.13, 0.5)
    assert (DEFAULT_PARAMS.spt_min_block_s, DEFAULT_PARAMS.spt_max_gap_s) == (1800, 3600)
    assert (DEFAULT_PARAMS.sib_angle_deg, DEFAULT_PARAMS.sib_time_s) == (5.0, 300)
    # RRest v3's (setup_universal_params.m) and Count-adv's (CtA.m).
    assert DEFAULT_PARAMS.resp_resample_hz == 5.0
    assert (DEFAULT_PARAMS.resp_vlf_stop_hz, DEFAULT_PARAMS.resp_vlf_pass_hz) == (0.02, 0.157)
    assert (DEFAULT_PARAMS.resp_hf_pass_hz, DEFAULT_PARAMS.resp_hf_stop_hz) == (0.8899, 1.2)
    assert (DEFAULT_PARAMS.resp_window_s, DEFAULT_PARAMS.resp_buffer_s) == (32.0, 10.0)
    assert DEFAULT_PARAMS.resp_count_threshold == 0.3
    assert (DEFAULT_PARAMS.resp_min_per_min, DEFAULT_PARAMS.resp_max_per_min) == (4.0, 60.0)
