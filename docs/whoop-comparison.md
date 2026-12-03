# Compared with WHOOP

Every metric Tether computes from the band is compared, night by night, with WHOOP's own figure for the same night, over the nights both recorded. This page shows how closely they agree. It lists summary statistics only, never a night's own values.

## How to read it

- **Average difference** is Tether minus WHOOP, on average. A steady offset says the two measure on slightly different terms; it does not stop a metric from tracking changes.
- **95% of differences within** is the range most nights' differences fall in (Bland–Altman limits of agreement[^bland]). Narrow means the offset is consistent.
- **Correlation** (Pearson's r, from 0 to 1 here) says how well the two rise and fall together across nights.
- **Same direction night to night** counts how often Tether moved up or down from one night to the next when WHOOP did, out of the nights WHOOP changed.
- **Recovery and Strain** are on different scales from WHOOP's (a z-score against your own baseline and TRIMP points, against WHOOP's percentage and 0–21), so only their correlation and direction compare.

Three cautions. WHOOP is a yardstick, not ground truth: where the two disagree, either may be closer to the real value, and only a reference measurement (ECG, a sleep lab, a breathing sensor) can settle it. The sample is one person over a few weeks, so every figure here is rough. And no method was tuned to agree with WHOOP: each was chosen from the literature first and compared after.

## The comparison

<!-- comparison:start -->
| Metric | Nights | Average difference | 95% of differences within | Correlation | Same direction night to night |
| --- | --- | --- | --- | --- | --- |
| Recovery | 16 | different scale | different scale | 0.81 | 13 of 15 |
| Strain | 19 | different scale | different scale | 0.95 | 17 of 18 |
| Sleep | 21 | -0.4 h | -1.0 to +0.3 h | 0.95 | 19 of 20 |
| HRV | 21 | -3.9 ms | -26.8 to +18.9 ms | 0.96 | 18 of 20 |
| Sleep efficiency | 21 | -6 % | -16 to +4 % | 0.28 | 11 of 20 |
| Resting heart rate | 21 | +0.2 bpm | -2.1 to +2.5 bpm | 0.95 | 19 of 19 |
| Respiratory rate | 21 | -1.7 /min | -2.3 to -1.0 /min | 0.88 | 16 of 20 |
| Skin temperature | 21 | -0.15 C | -0.64 to +0.34 C | 0.87 | 18 of 20 |
| Blood oxygen | 21 | -0.0 % | -0.6 to +0.6 % | 0.98 | 20 of 20 |
<!-- comparison:end -->

## Workouts

WHOOP detects workouts from heart rate and motion; Tether only from heart rate (see the [overview](index.md)). Over the WHOOP workouts the band also recorded (14 November to 29 November 2026):

- **Every one of Tether's 14 detected bouts** fell inside a WHOOP workout: no false detections.
- **WHOOP workouts averaging moderate intensity or above** (64% of maximum heart rate or more): Tether found all 4.
- **Lighter ones, mostly walks:** Tether found 6 of 21, the ones with a stretch of at least 10 minutes at moderate intensity. The others don't meet the published threshold, by design.
- **Splits:** one basketball session came out as two bouts, split by a break of over 2 minutes.

## How the methods changed, and what that did

Each change below was chosen from published methods before comparing, then compared with WHOOP over the same nights.

- **Sleep: the band's own sleep label, replaced by GGIR's published methods** (ble-nightly-2 to -3). The band reports getting up in the night as a separate state, and the old rule ended the night there and kept the longest part: 9 of 18 nights ended 45 minutes to 4.4 hours before WHOOP's. With GGIR's HDCZA and sustained inactivity bouts, the sleep period started a median of 2 minutes before WHOOP's and ended 2 minutes after; two nights still ended about an hour early. Measured only while asleep, resting heart rate's typical difference fell from 1.0 to 0.8 bpm and skin temperature's from 0.30 to 0.22 °C.
- **Respiratory rate: a reverse-engineering project's spectral function, replaced by Count-adv** (ble-nightly-3). The old function read 0.6 breaths a minute above WHOOP with a correlation of 0.75; Count-adv reads a steady 1.6 below, but follows WHOOP's changes more closely (0.89). Which is nearer the true rate is unknown: neither was checked against a measured breathing signal.
- **Recovery and Strain, added**, as published analogues of WHOOP's unpublished scores: HRV against a 7-night personal baseline, and Edwards's TRIMP from one wake-up to the next.

The methods themselves, with their sources, are on the [overview](index.md).

[^bland]: Bland JM, Altman DG. Statistical methods for assessing agreement between two methods of clinical measurement. *The Lancet* 1986;327(8476):307–310. [doi:10.1016/S0140-6736(86)90837-8](https://doi.org/10.1016/S0140-6736(86)90837-8)
