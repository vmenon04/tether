"""Nightly metrics derived from the band's per-second records.

Each algorithm below states where it comes from and takes its numbers from
`Params`. Every one is a published or reference-project method, cited where it is
used; none is tuned to reproduce WHOOP's numbers. `METRICS_VERSION` names the whole
set: change any algorithm or default and it must change too, so results computed
under different definitions are never mixed. Nothing here is a WHOOP score, and
none of it is validated beyond what the `whoop-ble` skill records.

Pure functions: no database, no device.

Versions:
- ble-nightly-1: R-R cleaned with the 20% successive-difference rule, which breaks a
  run at every rejected beat; respiratory rate from 60 s FFT bins (1/min resolution).
- ble-nightly-2: R-R corrected with the Kubios-style threshold filter (Strong, 200 ms),
  the setting that agreed best with ECG for WHOOP during sleep; respiratory rate is
  the reference project's own function, unchanged.
- ble-nightly-3: the sleep period and the seconds asleep come from GGIR's published
  methods on the band's gravity vector, no longer from the band's own SLEEP label:
  HDCZA for the sleep period time window (van Hees et al. 2018) and sustained
  inactivity bouts for sleep within it (van Hees et al. 2015), with GGIR's defaults.
  The night's measures use only the seconds asleep inside the window. Respiratory rate
  is Count-adv (Schafer & Kratky 2008) on RRest's beat-interval signal, replacing the
  reference project's spectral function.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.signal import detrend, filtfilt, firwin, kaiserord
from scipy.signal.windows import tukey

from tether.protocol.decode import Biometric

METRICS_VERSION = "ble-nightly-3"


@dataclass(frozen=True)
class Params:
    """Every tunable number, with the reason for its default."""

    # Sleep, as GGIR detects it from a wrist-worn accelerometer, with GGIR's defaults
    # (GGIR's R/load_params.R, HASPT.R, HASIB.R and g.sib.det.R). The input is the
    # z-angle, atan(z / sqrt(x^2 + y^2)) in degrees, averaged over 5-second epochs.
    epoch_s: int = 5
    # HDCZA, the sleep period time window (van Hees et al., Sci Rep 2018;8:12975):
    # the 5-minute rolling median of the absolute change in z-angle; below a
    # threshold of the 10th percentile times 15 (kept within 0.13 to 0.50 degrees)
    # the arm counts as still; still blocks of 30 minutes or less are dropped, gaps
    # under 60 minutes are filled, and the longest block is the sleep period.
    hdcza_roll_s: int = 300
    hdcza_percentile: float = 10.0
    hdcza_multiplier: float = 15.0
    hdcza_threshold_min: float = 0.13
    hdcza_threshold_max: float = 0.50
    spt_min_block_s: int = 1800
    spt_max_gap_s: int = 3600
    # The night is searched from noon to noon, and again from 6 pm to 6 pm when the
    # period found ends within an hour of noon (GGIR's rule for late sleepers).
    night_window_start: time = time(12, 0)
    late_window_shift_h: int = 6
    late_window_margin_s: int = 3600
    # Sustained inactivity bouts, the seconds asleep (van Hees et al., PLoS One
    # 2015;10:e0142533): no change in z-angle above 5 degrees for more than 5 minutes.
    sib_angle_deg: float = 5.0
    sib_time_s: int = 300
    # Not GGIR's: a window with less than this share of its epochs recorded is skipped,
    # since GGIR would impute the rest from other days, which a band drain can't offer.
    min_recorded_share: float = 0.5

    # R-R range, as in LeonardSEO/wearable5.0 `rmssd_ms`. Outside it a run ends.
    rr_min_ms: int = 300
    rr_max_ms: int = 2000
    # Artifact correction in the style of Kubios threshold-based correction: each
    # interval is compared with the median of the intervals around it, and one that
    # differs by more than the threshold is replaced by cubic interpolation (as in the
    # `hrv` package's threshold filter, which follows Kubios). 200 ms is Kubios
    # "Strong" in the version Bellenger et al. tested: with WHOOP's own filter it gave
    # the best agreement with ECG during sleep (Sensors 2021;21:3571).
    rr_local_median_beats: int = 5
    rr_correction_threshold_ms: int = 200
    # A night with more than this share of corrected intervals is marked poor quality;
    # 5% is the limit the HRV literature uses for interpolated beats.
    rr_corrected_share_limit: float = 0.05
    # A beat was missed if the silence since the last one exceeds this many intervals,
    # plus an allowance because records carry whole-second timestamps.
    rr_gap_factor: float = 1.6
    rr_gap_allowance_ms: int = 1000
    # RMSSD needs enough valid beat-to-beat differences to mean anything.
    rmssd_min_differences: int = 100
    # The fixed window does not depend on sleep detection: 02:00 to 06:00 local.
    fixed_window_start: time = time(2, 0)
    fixed_window_end: time = time(6, 0)
    # Short windows for the median-of-windows figure (the usual 5-minute segment).
    segment_s: int = 300
    segment_min_differences: int = 100

    # Respiratory rate from respiratory sinus arrhythmia: Count-adv (Schafer & Kratky,
    # Ann Biomed Eng 2008;36:476-85) as implemented in Charlton's RRest v3, on its
    # beat-interval ("fm") signal, with RRest's settings (setup_universal_params.m):
    # linear resampling at 5 Hz, a 2 s Tukey taper, very low frequencies removed
    # (Kaiser FIR, 0.02/0.157 Hz), detrending and a 1 Hz low-pass (0.8899/1.2 Hz),
    # back-to-back 32 s windows after a 10 s settling buffer, extrema pairs below
    # 0.3 x the upper quartile of their amplitude differences merged, and rates
    # outside 4 to 60 a minute discarded. The night's value is the median window.
    resp_resample_hz: float = 5.0
    resp_tukey_taper_s: float = 2.0
    resp_vlf_stop_hz: float = 0.02
    resp_vlf_pass_hz: float = 0.157
    resp_hf_pass_hz: float = 0.8899
    resp_hf_stop_hz: float = 1.2
    resp_filter_deviations: tuple[float, float] = (0.01, 0.05)
    resp_window_s: float = 32.0
    resp_buffer_s: float = 10.0
    resp_count_threshold: float = 0.3
    resp_min_per_min: float = 4.0
    resp_max_per_min: float = 60.0

    # SpO2 arrives in windows of about 30 s every 20 minutes. Valid seconds closer
    # together than this belong to one window.
    spo2_min_valid_seconds: int = 5
    spo2_window_gap_s: int = 60


DEFAULT_PARAMS = Params()


@dataclass(frozen=True)
class SleepPeriod:
    start_unix: int
    end_unix: int  # the last second of the period

    @property
    def duration_s(self) -> int:
        return self.end_unix - self.start_unix + 1


@dataclass(frozen=True)
class NightSleep:
    """One night's sleep period time window and the seconds asleep inside it."""

    period: SleepPeriod
    asleep: frozenset[int]  # unix seconds in sustained inactivity, inside the period


def z_angle_epochs(
    records: Sequence[Biometric], start_unix: int, epochs: int, params: Params = DEFAULT_PARAMS
) -> np.ndarray:
    """GGIR's anglez: atan(z / sqrt(x^2 + y^2)) in degrees, averaged per epoch.

    `records` must be oldest first. Epochs with no gravity reading are NaN.
    """
    sums = np.zeros(epochs)
    counts = np.zeros(epochs)
    for record in records:
        i = (record.unix_s - start_unix) // params.epoch_s
        x, y, z = record.gravity_x_g, record.gravity_y_g, record.gravity_z_g
        if not 0 <= i < epochs or x is None or y is None or z is None or (x == 0 and y == 0):
            continue
        sums[i] += math.degrees(math.atan(z / math.hypot(x, y)))
        counts[i] += 1
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(counts > 0, sums / counts, np.nan)


def _runs(values: np.ndarray) -> list[tuple[int, int, int]]:
    """(value, start, stop) for each run of equal values."""
    edges = np.flatnonzero(np.diff(values)) + 1
    starts = np.concatenate(([0], edges))
    stops = np.concatenate((edges, [len(values)]))
    return [(int(values[a]), int(a), int(b)) for a, b in zip(starts, stops, strict=True)]


def _carry_forward(angle: np.ndarray) -> np.ndarray:
    filled = angle.copy()
    last = np.nan
    for i, value in enumerate(filled):
        if np.isnan(value):
            filled[i] = last
        else:
            last = value
    result: np.ndarray = np.nan_to_num(filled, nan=0.0)
    return result


def hdcza(angle: np.ndarray, params: Params = DEFAULT_PARAMS) -> tuple[int, int] | None:
    """The sleep period time window as (first epoch, last epoch), or None. GGIR's HASPT.

    Epochs with no reading can't count as still. GGIR imputes them from other days
    before this step; here the rolling median sees the last known angle instead.
    """
    a = _carry_forward(angle)
    width = params.hdcza_roll_s // params.epoch_s
    half = width // 2
    x = np.zeros(len(a))  # zoo::rollapply(width, centred, fill = 0)
    for i in range(half, len(a) - (width - half) + 1):
        x[i] = np.median(np.abs(np.diff(a[i - half : i - half + width])))
    threshold = float(np.quantile(x, params.hdcza_percentile / 100) * params.hdcza_multiplier)
    threshold = min(max(threshold, params.hdcza_threshold_min), params.hdcza_threshold_max)
    still = np.concatenate(([0], ((x < threshold) & ~np.isnan(angle)).astype(np.int8), [0]))

    min_block = params.spt_min_block_s // params.epoch_s
    max_gap = params.spt_max_gap_s // params.epoch_s
    runs = _runs(still)
    for k, (value, a0, a1) in enumerate(runs):  # drop short still blocks
        if value == 1 and a1 - a0 <= min_block and 0 < k < len(runs) - 1:
            still[a0:a1] = 0
    runs = _runs(still)
    for k, (value, a0, a1) in enumerate(runs):  # fill short gaps
        if value == 0 and a1 - a0 < max_gap and 0 < k < len(runs) - 1:
            still[a0:a1] = 1
    blocks = [(a0, a1) for value, a0, a1 in _runs(still) if value == 1]
    if not blocks:
        return None
    a0, a1 = max(blocks, key=lambda block: block[1] - block[0])  # the first longest
    return a0 - 1, a1 - 2  # undo the padding; the end is inclusive


def sustained_inactivity(angle: np.ndarray, params: Params = DEFAULT_PARAMS) -> np.ndarray:
    """Per epoch, True inside a sustained inactivity bout. GGIR's HASIB, vanHees2015."""
    changes = np.flatnonzero(np.abs(np.diff(_carry_forward(angle))) > params.sib_angle_deg)
    bouts = np.zeros(len(angle), dtype=bool)
    longest_still = params.sib_time_s // params.epoch_s
    for a0, a1 in pairwise(changes):
        if a1 - a0 > longest_still:
            bouts[a0 : a1 + 1] = True
    return bouts


def night_sleep(
    records: Sequence[Biometric], wake_date: date, tz: ZoneInfo, params: Params = DEFAULT_PARAMS
) -> NightSleep | None:
    """The sleep that ends on the morning of `wake_date`, searched noon to noon."""
    noon = datetime.combine(wake_date, params.night_window_start, tz)
    found = _search(records, int((noon - timedelta(days=1)).timestamp()), params)
    late = noon.timestamp() - params.late_window_margin_s
    if found is not None and found.period.end_unix >= late:
        shift = timedelta(hours=params.late_window_shift_h)
        later = _search(records, int((noon - timedelta(days=1) + shift).timestamp()), params)
        if later is not None:
            found = later
    return found


def _search(records: Sequence[Biometric], start_unix: int, params: Params) -> NightSleep | None:
    epochs = 24 * 3600 // params.epoch_s
    inside = [r for r in records if start_unix <= r.unix_s < start_unix + epochs * params.epoch_s]
    angle = z_angle_epochs(inside, start_unix, epochs, params)
    if np.mean(~np.isnan(angle)) < params.min_recorded_share:
        return None
    window = hdcza(angle, params)
    if window is None:
        return None
    first, last = window
    period = SleepPeriod(
        start_unix + first * params.epoch_s, start_unix + (last + 1) * params.epoch_s - 1
    )
    bouts = sustained_inactivity(angle, params)
    asleep = frozenset(
        start_unix + int(i) * params.epoch_s + k
        for i in np.flatnonzero(bouts[first : last + 1]) + first
        for k in range(params.epoch_s)
    )
    return NightSleep(period, asleep)


def rr_runs(
    records: Sequence[Biometric], params: Params = DEFAULT_PARAMS
) -> list[tuple[int, list[int]]]:
    """Runs of consecutive R-R intervals as (start second, intervals), uncorrected.

    A run ends wherever beat-to-beat adjacency can no longer be assumed: more time
    has passed since the last reported beat than one interval can explain (a beat
    went unreported), or an interval is outside the physiological range.
    Differences are only ever taken inside a run, never across a break.

    A second with no interval is not by itself a gap: below 60 beats a minute some
    seconds simply contain no beat.
    """
    runs: list[tuple[int, list[int]]] = []
    current: list[int] = []
    last_beat_second: int | None = None

    for record in records:
        if not record.rr_ms:
            continue
        if current and last_beat_second is not None:
            silent_ms = (record.unix_s - last_beat_second) * 1000
            # Records are stamped to the second, hence the allowance.
            if silent_ms > params.rr_gap_factor * current[-1] + params.rr_gap_allowance_ms:
                current = []
        last_beat_second = record.unix_s
        for interval in record.rr_ms:
            if not params.rr_min_ms <= interval <= params.rr_max_ms:
                current = []
                continue
            if not current:
                runs.append((record.unix_s, current))
            current.append(interval)
    return [(start, run) for start, run in runs if len(run) >= 2]


def correct_run(run: Sequence[int], params: Params = DEFAULT_PARAMS) -> tuple[list[float], int]:
    """Threshold-based artifact correction of one run: (corrected intervals, beats corrected).

    Each interval is compared with the median of the `rr_local_median_beats` intervals
    centred on it (fewer at the ends of the run). One that differs by more than
    `rr_correction_threshold_ms` is replaced by a cubic spline through the accepted
    intervals, by beat number. A flagged interval before the first or after the last
    accepted one cannot be interpolated and is dropped; it still counts as corrected.
    """
    values = np.asarray(run, dtype=float)
    half = params.rr_local_median_beats // 2
    medians = np.array(
        [np.median(values[max(0, i - half) : i + half + 1]) for i in range(len(values))]
    )
    flagged = np.abs(values - medians) > params.rr_correction_threshold_ms
    corrected = int(flagged.sum())
    if not corrected:
        return values.tolist(), 0
    accepted = np.flatnonzero(~flagged)
    if len(accepted) < 2:
        return [], len(values)
    inner = np.arange(accepted[0], accepted[-1] + 1)
    if len(accepted) >= 3:
        spline = CubicSpline(accepted, values[accepted])
        filled = np.where(flagged[inner], spline(inner), values[inner])
    else:
        filled = np.where(
            flagged[inner], np.interp(inner, accepted, values[accepted]), values[inner]
        )
    return [float(v) for v in filled], corrected


@dataclass(frozen=True)
class CleanRR:
    runs: list[tuple[int, list[float]]]
    intervals: int  # intervals in range, before correction
    corrected: int  # intervals replaced or dropped by the correction

    @property
    def corrected_share(self) -> float | None:
        return self.corrected / self.intervals if self.intervals else None


def clean_rr(records: Sequence[Biometric], params: Params = DEFAULT_PARAMS) -> CleanRR:
    """Runs of R-R intervals with artifacts corrected (see `rr_runs` and `correct_run`)."""
    runs: list[tuple[int, list[float]]] = []
    intervals = corrected = 0
    for start, run in rr_runs(records, params):
        values, count = correct_run(run, params)
        intervals += len(run)
        corrected += count
        if len(values) >= 2:
            runs.append((start, values))
    return CleanRR(runs, intervals, corrected)


def rmssd(runs: Sequence[tuple[int, Sequence[float]]], min_differences: int) -> float | None:
    """Root mean square of successive differences, in ms, over differences inside runs."""
    squares = [(b - a) ** 2 for _, run in runs for a, b in pairwise(run)]
    if len(squares) < min_differences:
        return None
    return math.sqrt(sum(squares) / len(squares))


def _between(records: Sequence[Biometric], start_unix: int, end_unix: int) -> list[Biometric]:
    return [r for r in records if start_unix <= r.unix_s <= end_unix]


def segment_rmssd_median(
    records: Sequence[Biometric], params: Params = DEFAULT_PARAMS
) -> tuple[float | None, int]:
    """Median RMSSD over fixed-length segments, and how many segments qualified."""
    segments: dict[int, list[Biometric]] = {}
    for record in records:
        segments.setdefault(record.unix_s // params.segment_s, []).append(record)
    values = [
        value
        for group in segments.values()
        if (value := rmssd(clean_rr(group, params).runs, params.segment_min_differences))
        is not None
    ]
    return (statistics.median(values) if values else None), len(values)


def _kaiser_lowpass(pass_hz: float, stop_hz: float, params: Params) -> np.ndarray:
    """MATLAB's kaiserord + fir1(..., 'scale'), as RRest builds its filters."""
    ripple = -20 * math.log10(min(params.resp_filter_deviations))
    width = abs(stop_hz - pass_hz) / (params.resp_resample_hz / 2)
    taps, beta = kaiserord(ripple, width)
    taps += 1 - taps % 2  # fir1 takes an order: an odd number of taps
    taps_array: np.ndarray = firwin(
        taps, (pass_hz + stop_hz) / 2, window=("kaiser", beta), fs=params.resp_resample_hz
    )
    return taps_array


def _respiratory_signal(
    beat_times: np.ndarray, intervals: np.ndarray, params: Params
) -> tuple[np.ndarray, np.ndarray]:
    """RRest's linB resampling, band limiting (bpf_signal_to_remove_non_resp_freqs)
    and its second removal of very low frequencies (ELF)."""
    fs = params.resp_resample_hz
    vlf = _kaiser_lowpass(params.resp_vlf_stop_hz, params.resp_vlf_pass_hz, params)
    hf = _kaiser_lowpass(params.resp_hf_pass_hz, params.resp_hf_stop_hz, params)
    t = np.arange(beat_times[0], beat_times[-1], 1 / fs)
    v = np.interp(t, beat_times, intervals)
    v = v * tukey(len(v), alpha=min(1.0, 2 * params.resp_tukey_taper_s * fs / len(v)))
    one = np.ones(1)  # the filters are FIR: a = [1]
    v = v - filtfilt(vlf, one, v)
    v = filtfilt(hf, one, detrend(v))
    v = v - filtfilt(vlf, one, v)
    return t, v


def count_adv(t: np.ndarray, v: np.ndarray, params: Params = DEFAULT_PARAMS) -> float | None:
    """Breaths per minute in one window by Count-adv, as RRest's CtA.m."""
    d = np.diff(v)
    peaks = np.flatnonzero((d[:-1] > 0) & (d[1:] < 0)) + 1
    troughs = np.flatnonzero((d[:-1] < 0) & (d[1:] > 0)) + 1
    extrema = list(np.sort(np.concatenate((peaks, troughs))))
    if len(extrema) < 3:
        return None
    threshold = params.resp_count_threshold * np.percentile(np.abs(np.diff(v[extrema])), 75)
    while len(extrema) >= 3:
        steps = np.abs(np.diff(v[extrema]))
        smallest = int(np.argmin(steps))
        if steps[smallest] > threshold:
            break
        del extrema[smallest : smallest + 2]
    if len(extrema) >= 3 and v[extrema[0]] < v[extrema[1]]:
        extrema = extrema[1:]
    if len(extrema) >= 3 and v[extrema[-1]] < v[extrema[-2]]:
        extrema = extrema[:-1]
    if len(extrema) < 3:
        return None
    breaths = (len(extrema) - 1) / 2
    rate = 60 * breaths / float(t[extrema[-1]] - t[extrema[0]])
    return rate if params.resp_min_per_min <= rate <= params.resp_max_per_min else None


def respiratory_rate(
    records: Sequence[Biometric], params: Params = DEFAULT_PARAMS
) -> tuple[float | None, int]:
    """Breaths per minute (median over windows) and the number of windows with a value.

    Count-adv on each run of corrected R-R intervals long enough for the filters
    (three windows); windows never span a break in the beats.
    """
    rates: list[float] = []
    for start, run in clean_rr(records, params).runs:
        beat_times = start + np.cumsum(np.asarray(run, dtype=float)) / 1000
        if beat_times[-1] - beat_times[0] < 3 * params.resp_window_s:
            continue
        t, v = _respiratory_signal(beat_times, np.asarray(run, dtype=float), params)
        window_starts = np.arange(
            t[0] + params.resp_buffer_s, t[-1] - params.resp_window_s, params.resp_window_s
        )
        for w0 in window_starts:
            inside = (t >= w0) & (t < w0 + params.resp_window_s)
            rate = count_adv(t[inside], v[inside], params)
            if rate is not None:
                rates.append(rate)
    return (statistics.median(rates) if rates else None), len(rates)


def spo2_windows(records: Sequence[Biometric], params: Params = DEFAULT_PARAMS) -> list[float]:
    """One value per measurement window: the median of its valid seconds.

    The band reports blood oxygen in bursts (about 30 s every 20 minutes of sleep).
    Whether byte 82 is truly SpO2 is disputed between the reference projects.
    """
    windows: list[float] = []
    current: list[int] = []
    last_second: int | None = None

    def close() -> None:
        nonlocal current
        if len(current) >= params.spo2_min_valid_seconds:
            windows.append(float(statistics.median(current)))
        current = []

    for record in records:
        if record.spo2_percent is None:
            continue
        if last_second is not None and record.unix_s - last_second > params.spo2_window_gap_s:
            close()
        current.append(record.spo2_percent)
        last_second = record.unix_s
    close()
    return windows


@dataclass(frozen=True)
class NightMetrics:
    """Everything computed for the night that ends on `wake_date`."""

    wake_date: date
    metrics_version: str
    sleep_start_unix: int
    sleep_end_unix: int
    seconds_recorded: int  # seconds asleep with a record, inside the sleep period
    rr_coverage: float | None  # reported intervals / beats implied by the heart rate
    rr_corrected_share: float | None  # intervals corrected / intervals in range
    rr_quality_ok: bool | None  # corrected share within `rr_corrected_share_limit`
    rmssd_sleep_ms: float | None  # over the seconds asleep
    rmssd_fixed_ms: float | None  # over the fixed local window
    rmssd_segment_median_ms: float | None
    rmssd_segments: int
    resting_hr_median: float | None  # median heart rate over the seconds asleep
    resting_hr_lowest_segment: float | None  # lowest mean over one segment
    respiratory_rate: float | None
    respiratory_windows: int
    spo2_mean: float | None
    spo2_windows: int
    skin_temp_mean_c: float | None


def _fixed_window(wake_date: date, tz: ZoneInfo, params: Params) -> tuple[int, int]:
    start = datetime.combine(wake_date, params.fixed_window_start, tz)
    end = datetime.combine(wake_date, params.fixed_window_end, tz)
    if end <= start:  # a window that starts the evening before
        start -= timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp()) - 1


def night_metrics(
    records: Sequence[Biometric],
    wake_date: date,
    sleep: NightSleep,
    tz: ZoneInfo,
    params: Params = DEFAULT_PARAMS,
) -> NightMetrics:
    period = sleep.period
    # Only the seconds asleep inside the sleep period, never the wake bouts within it.
    asleep = [
        r for r in _between(records, period.start_unix, period.end_unix) if r.unix_s in sleep.asleep
    ]
    rates = [r.heart_rate for r in asleep if r.heart_rate > 0]
    expected_beats = sum(rates) / 60.0
    reported = sum(len(r.rr_ms) for r in asleep)

    by_segment: dict[int, list[int]] = {}
    for record in asleep:
        if record.heart_rate > 0:
            by_segment.setdefault(record.unix_s // params.segment_s, []).append(record.heart_rate)
    full = [statistics.fmean(v) for v in by_segment.values() if len(v) >= params.segment_s // 2]

    segment_median, segments = segment_rmssd_median(asleep, params)
    breaths, breath_windows = respiratory_rate(asleep, params)
    cleaned = clean_rr(asleep, params)
    share = cleaned.corrected_share
    oxygen = spo2_windows(asleep, params)
    skin = [r.skin_temp_c for r in asleep if r.skin_temp_c is not None]
    fixed = _between(records, *_fixed_window(wake_date, tz, params))
    return NightMetrics(
        wake_date=wake_date,
        metrics_version=METRICS_VERSION,
        sleep_start_unix=period.start_unix,
        sleep_end_unix=period.end_unix,
        seconds_recorded=len(asleep),
        rr_coverage=reported / expected_beats if expected_beats else None,
        rr_corrected_share=share,
        rr_quality_ok=None if share is None else share <= params.rr_corrected_share_limit,
        rmssd_sleep_ms=rmssd(cleaned.runs, params.rmssd_min_differences),
        rmssd_fixed_ms=rmssd(clean_rr(fixed, params).runs, params.rmssd_min_differences),
        rmssd_segment_median_ms=segment_median,
        rmssd_segments=segments,
        resting_hr_median=float(statistics.median(rates)) if rates else None,
        resting_hr_lowest_segment=min(full) if full else None,
        respiratory_rate=breaths,
        respiratory_windows=breath_windows,
        spo2_mean=statistics.fmean(oxygen) if oxygen else None,
        spo2_windows=len(oxygen),
        skin_temp_mean_c=statistics.fmean(skin) if skin else None,
    )


def nightly(
    records: Sequence[Biometric], tz: ZoneInfo, params: Params = DEFAULT_PARAMS
) -> list[NightMetrics]:
    """Metrics for every night in `records` (oldest first) with a sleep period."""
    if not records:
        return []
    first = datetime.fromtimestamp(records[0].unix_s, UTC).astimezone(tz).date()
    last = datetime.fromtimestamp(records[-1].unix_s, UTC).astimezone(tz).date()
    nights = []
    for offset in range((last - first).days + 2):
        wake_date = first + timedelta(days=offset)
        sleep = night_sleep(records, wake_date, tz, params)
        if sleep is not None and sleep.asleep:
            nights.append(night_metrics(records, wake_date, sleep, tz, params))
    return nights
