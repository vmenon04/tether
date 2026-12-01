# How vhoop works

vhoop is a personal, self-hosted archive of one person's wearable data, and a small laboratory for testing everyday habits on themselves with randomized experiments. This page explains the technology and the exact methods, with their sources. It shows no data.

How closely each metric agrees with WHOOP's is on [compared with WHOOP](whoop-comparison.md). The rest of the documentation covers running it yourself: [getting started](../README.md), [experiments](experiments.md), [band data](band.md) and [architecture](architecture.md).

> Independent project, not affiliated with or endorsed by WHOOP. Self-experimentation on everyday habits, not medical advice.

## Where the data comes from

### The WHOOP developer API

With the owner's permission (OAuth), the app reads their recovery, sleep, cycle and workout records from WHOOP's public API. WHOOP announces new records by webhook, and every three hours a reconciliation re-reads the last seven days, so a missed notification is never a missing record. Every record is stored with WHOOP's original payload, and only records WHOOP has finished scoring are ever analysed.

### The band itself, over Bluetooth

The WHOOP 5.0 band keeps about three weeks of per-second history on the device. Its Bluetooth protocol is not published; independent projects have documented it by reverse engineering.[^wearable50][^noop] vhoop reads that history directly and computes its own metrics from it, so the archive does not depend on a subscription. Only a short allowlist of read commands can be sent to the band; nothing that changes its firmware, settings or alarms. When history is read, the band's sync position is put back afterwards, so the WHOOP app still receives everything.

Each second the band records heart rate, the beat-to-beat (R-R) intervals it detected, skin temperature, orientation, movement, a step counter and its own state (awake, still, asleep). It also logs events such as putting the band on or taking it off, charging and battery level. Scores such as Recovery, Strain and sleep stages are not on the band: WHOOP computes them on its servers, and vhoop does not try to reproduce them.

## What is computed from the band, and how

Every metric at a glance, generated from the code's registry. Only headline metrics are on the home dashboard; details are on the All metrics dashboard. The comparison with WHOOP is over the nights both recorded, and WHOOP is a yardstick, not ground truth.

<!-- metrics:start -->
| Metric | Unit | Shown | Method | Status | Against WHOOP |
| --- | --- | --- | --- | --- | --- |
| Recovery | z | headline | Last night's ln RMSSD against the previous 7 nights (at least 5), as a z-score: the rolling-baseline approach of HRV-guided monitoring (Plews et al. 2013) | published | different scale; r 0.84 (13 days) |
| Strain | TRIMP | headline | Edwards's TRIMP (Edwards 1993) from one wake-up to the next: minutes at 50-100% of maximum heart rate (the hr_max view), weighted 1 to 5 by zone | published | different scale; r 0.95 (17 days) |
| Sleep | h | headline | Seconds asleep in the sleep period: GGIR's HDCZA and sustained inactivity (van Hees et al. 2018, 2015) | published, validated against a reference | typical difference 0.4, average -0.4, r 0.94 (18 nights) |
| HRV | ms | headline | RMSSD over the seconds asleep (Task Force 1996), Kubios-style correction validated for WHOOP against ECG (Bellenger et al. 2021) | published, validated against a reference | typical difference 10.0, average -5.6, r 0.96 (18 nights) |
| Resting heart rate | bpm | detail | Median heart rate over the seconds asleep | a definition (no standard method) | typical difference 0.8, average +0.1, r 0.94 (18 nights) |
| Respiratory rate | /min | detail | Count-adv (Schafer & Kratky 2008) on RRest's beat-interval signal (Charlton et al.) | published | typical difference 1.6, average -1.6, r 0.89 (18 nights) |
| Skin temperature | C | detail | The band's reading, averaged over the seconds asleep | the band's own reading | typical difference 0.22, average -0.17, r 0.89 (18 nights) |
| Blood oxygen | % | detail | The band's reading (layout 18 byte 82), averaged over its measurement windows | the band's own reading | typical difference 0.2, average +0.0, r 0.98 (18 nights) |
| HRV, 02:00 to 06:00 | ms | detail | RMSSD over a fixed local window that ignores sleep detection | published, validated against a reference | no WHOOP counterpart |
| HRV, median of 5-minute segments | ms | detail | Median RMSSD of 5-minute segments, the standard short-term length (Task Force 1996) | published, validated against a reference | no WHOOP counterpart |
| Resting heart rate, lowest 5 minutes | bpm | detail | Lowest mean heart rate of a 5-minute segment asleep | a definition (no standard method) | no WHOOP counterpart |
| Beats with an interval | share | detail | Reported R-R intervals over the beats the heart rate implies | data quality | no WHOOP counterpart |
| Beats corrected | share | detail | Share of intervals the artifact correction replaced; above 5% is poor | data quality | no WHOOP counterpart |
| HRV quality ok | yes/no | detail | 1 when beats corrected are within 5%, the HRV literature's limit | data quality | no WHOOP counterpart |
| HRV segments | count | detail | 5-minute segments with enough beats for RMSSD | data quality | no WHOOP counterpart |
| Respiratory windows | count | detail | 32-second windows with a respiratory rate | data quality | no WHOOP counterpart |
| Blood oxygen windows | count | detail | Measurement windows with enough valid seconds | data quality | no WHOOP counterpart |
<!-- metrics:end -->

Every method is a published one or comes from the reference projects, and none is tuned to match WHOOP's numbers. Each set of definitions carries a version name, so results from different definitions are never mixed.

### Sleep

Sleep is found with GGIR's published methods for wrist-worn accelerometers, applied to the band's per-second gravity vector, not with WHOOP's own sleep label. Both methods work on the wrist's z-angle, averaged over 5-second epochs, and use GGIR's default settings.

- **The sleep period** runs from falling asleep to the final awakening, found with the HDCZA method.[^vanhees2018] The 5-minute rolling median of the change in angle marks the wrist as still when it is below 15 times its 10th percentile for the night. Still blocks of 30 minutes or less are dropped, gaps under 60 minutes are filled (so getting up in the night stays inside the period), and the longest block is the night's sleep. Each night is searched from noon to noon, and from 6 pm to 6 pm when the sleep runs to within an hour of noon.
- **The seconds asleep** inside that period are sustained inactivity bouts:[^vanhees2015] stretches of more than 5 minutes without a change in angle above 5 degrees. Every measure below uses only these seconds, so the wake bouts inside the period are left out; only the fixed 02:00 to 06:00 HRV window ignores sleep detection.

Both methods were validated against polysomnography (overnight lab sleep studies) in 28 sleep-clinic patients, and HDCZA also in 22 healthy sleepers, using a research accelerometer on the wrist, not this band. An independent study in children later found much wider disagreement with polysomnography for HDCZA's sleep period.[^children] On 18 nights (12 to 29 November 2026) the sleep period started a median of 2 minutes before WHOOP's and ended 2 minutes after it; two nights ended about an hour earlier than WHOOP's.

### Heart rate variability (RMSSD)

RMSSD is the root mean square of successive differences between R-R intervals, as defined by the 1996 Task Force standards.[^taskforce] Intervals outside 300 to 2000 ms end a run. Artifacts are corrected with a threshold filter in the style of Kubios HRV:[^kubios] each interval is compared with the median of the intervals around it, and one that differs by more than 200 ms is replaced by cubic interpolation. The 200 ms setting is the one that agreed best with ECG for WHOOP during sleep in an independent validation.[^bellenger] A night with more than 5% corrected intervals is flagged as poor quality.

RMSSD is reported over the seconds asleep, over a fixed 02:00 to 06:00 window that does not depend on sleep detection, and as the median of 5-minute segments, the standard short-term recording length.[^taskforce] Experiments analyse its natural logarithm, as is usual for day-to-day HRV monitoring,[^plews] so effects read as percent changes.

The band records beat-to-beat intervals for most beats during sleep and for few while awake, so HRV here is a sleep-time measure only.

### Resting heart rate

The median heart rate over the seconds asleep, and the lowest mean of its 5-minute segments. There is no standard algorithm for resting heart rate; this is the definition used here.

### Respiratory rate

Breathing makes heart rate rise and fall (respiratory sinus arrhythmia), so breathing rate can be estimated from R-R intervals.[^charlton] The method is Count-adv,[^schafer] which counts breaths as pairs of peaks and troughs in that rise and fall, implemented as in Charlton's open-source RRest toolbox, with its settings.[^charlton] The corrected intervals of the seconds asleep are resampled at 5 Hz. Very slow drift (below about 0.07 Hz) and anything faster than about 1 Hz are filtered out, and the signal is cut into back-to-back 32-second windows. In each window, extrema pairs smaller than 0.3 times the upper quartile of their amplitude differences are merged, and the remaining breaths are counted; rates outside 4 to 60 a minute are discarded. The night's value is the median over windows.

On 18 nights it read a steady 1.6 breaths a minute below WHOOP's figure (limits of agreement −2.3 to −0.9), while following WHOOP's night-to-night changes more closely than the spectral method used before (correlation 0.88 against 0.75). Neither figure was checked against a measured breathing signal, so which is closer to the truth is unknown. Counting methods can miss shallow breaths, which would bias them low.

### Blood oxygen and skin temperature

Skin temperature is the band's own reading, averaged over the seconds asleep. The blood-oxygen field is reported by one reverse-engineering project and doubted by another,[^wearable50][^noop] so it is shown as unconfirmed.

### Recovery and Strain

These carry WHOOP's names so the two can be compared, but they are not WHOOP's formulas, which are unpublished.

- **Recovery** is last night's HRV (the natural log of RMSSD) compared with your own previous 7 nights, as a z-score: 0 is usual, −1 is one standard deviation below your baseline. Comparing each day's HRV with a rolling personal baseline is the approach of HRV-guided training.[^plews] It needs at least 5 of the 7 nights.
- **Strain** is Edwards's training impulse (TRIMP)[^edwards] from one wake-up to the next: each minute at 50–60%, 60–70%, 70–80%, 80–90% or 90–100% of maximum heart rate scores 1 to 5. The maximum heart rate is the higher of an estimate from age, 208 − 0.7 × age,[^tanaka] and the highest full-minute average the band has recorded (minutes with at least 55 seconds of readings, so brief spikes never raise it). Only days the band recorded for at least 95% of are scored.

### All-day data and wear time

Every minute is summarised: heart rate, activity class, movement and skin temperature. The band's step counter resets whenever the band goes back on the wrist, so only its increases are counted. A minute counts as worn when the band's latest wrist event before the minute ends is "on".

## Experiments

An experiment asks one question of one person's data, such as "does a noon caffeine cutoff raise my next-morning HRV?". It is an n-of-1 trial: one participant, randomly assigned to treatment or control day by day.[^kravitz]

### Design

- **Fixed in advance.** The hypothesis, the outcome, the number of days and the analysis are locked before the first day, and cannot change afterwards. An experiment ends when its days run out, never because of its results.
- **Permuted blocks.** Days are randomized in blocks (by default four days, two of each arm, in random order), which keeps the arms balanced over time.[^rosenberger] Weekdays and weekends can be randomized separately. Each block has its own random seed.
- **Blind until the evening before.** Tomorrow's arm is drawn in the evening, and nothing shows a day's arm before it exists.
- **Washout.** For habits with carry-over, each assigned day can be followed by days that are left out, whichever arm it was.
- **The outcome.** Day D's outcome comes from the main sleep that ends on the morning of D+1. WHOOP's Recovery score is deliberately not an outcome: it is a proprietary composite of the measures above, so an effect on it would be hard to interpret.

### Analysis

- **Primary: intention to treat.**[^hollis] Days are compared by the arm they were assigned, whether or not the plan was followed. The p-value comes from a randomization test:[^edgington] the same block randomization is re-drawn 10,000 times (or enumerated in full when there are fewer possible assignments), and the observed difference is compared with those draws. The 95% interval comes from inverting that test. It relies on the randomization itself, not on assumptions about the data's distribution.
- **Secondary, labelled as such:** a regression adjusted for the previous week's mean of the outcome and the day's strain, with HC3 robust standard errors;[^mackinnon][^long] a per-protocol estimate, labelled biased because following the plan is not randomized; and the other outcomes, as exploratory.
- **Missing mornings** are dropped and counted. If more than 20% are missing, or the two arms differ by more than three missing days, the result is marked compromised.

### Checking the analysis

Before the analysis is trusted it is run on many simulated experiments built with the same randomization code. With no real effect it must reject the null 3 to 7% of the time, and its intervals must contain the true effect 93 to 97% of the time. The same checks must fail when the test ignores the block design, which shows that the test is tied to the design actually used.

## Limits

One person, one band. The band's protocol is reverse engineered, so any field can be misread, and agreement with WHOOP over a few nights proves little. Treat every result as a careful personal note, not a finding about anyone else.

The code is open source under the MIT licence: [github.com/vmenon04/vhoop](https://github.com/vmenon04/vhoop).

[^wearable50]: LeonardSEO. wearable5.0: protocol schema and decoders for the WHOOP 5.0 band. [github.com/LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0) (MIT licence; its decoder is used here, with its command builders removed).
[^noop]: ryanbr. noop: protocol documentation for WHOOP bands. [github.com/ryanbr/noop](https://github.com/ryanbr/noop) (facts only; no code is used).
[^taskforce]: Task Force of the European Society of Cardiology and the North American Society of Pacing and Electrophysiology. Heart rate variability: standards of measurement, physiological interpretation and clinical use. *Circulation* 1996;93(5):1043–1065.
[^kubios]: Tarvainen MP, Niskanen JP, Lipponen JA, Ranta-aho PO, Karjalainen PA. Kubios HRV: heart rate variability analysis software. *Computer Methods and Programs in Biomedicine* 2014;113(1):210–220.
[^bellenger]: Bellenger CR, Miller DJ, Halson SL, Roach GD, Sargent C. Wrist-based photoplethysmography assessment of heart rate and heart rate variability: validation of WHOOP. *Sensors* 2021;21(10):3571. [doi:10.3390/s21103571](https://doi.org/10.3390/s21103571)
[^plews]: Plews DJ, Laursen PB, Stanley J, Kilding AE, Buchheit M. Training adaptation and heart rate variability in elite endurance athletes: opening the door to effective monitoring. *Sports Medicine* 2013;43(9):773–781. [doi:10.1007/s40279-013-0071-8](https://doi.org/10.1007/s40279-013-0071-8)
[^schafer]: Schäfer A, Kratky KW. Estimation of breathing rate from respiratory sinus arrhythmia: comparison of various methods. *Annals of Biomedical Engineering* 2008;36(3):476–485. [doi:10.1007/s10439-007-9428-1](https://doi.org/10.1007/s10439-007-9428-1)
[^charlton]: Charlton PH, Bonnici T, Tarassenko L, et al. An assessment of algorithms to estimate respiratory rate from the electrocardiogram and photoplethysmogram. *Physiological Measurement* 2016;37(4):610–626. [doi:10.1088/0967-3334/37/4/610](https://doi.org/10.1088/0967-3334/37/4/610)
[^kravitz]: Kravitz RL, Duan N, eds. *Design and Implementation of N-of-1 Trials: A User's Guide.* Agency for Healthcare Research and Quality, 2014.
[^rosenberger]: Rosenberger WF, Lachin JM. *Randomization in Clinical Trials: Theory and Practice*, 2nd ed. Wiley, 2016.
[^hollis]: Hollis S, Campbell F. What is meant by intention to treat analysis? Survey of published randomised controlled trials. *BMJ* 1999;319:670–674.
[^edgington]: Edgington ES, Onghena P. *Randomization Tests*, 4th ed. Chapman & Hall/CRC, 2007.
[^mackinnon]: MacKinnon JG, White H. Some heteroskedasticity-consistent covariance matrix estimators with improved finite sample properties. *Journal of Econometrics* 1985;29(3):305–325.
[^vanhees2018]: van Hees VT, Sabia S, Jones SE, et al. Estimating sleep parameters using an accelerometer without sleep diary. *Scientific Reports* 2018;8:12975. [doi:10.1038/s41598-018-31266-z](https://doi.org/10.1038/s41598-018-31266-z)
[^vanhees2015]: van Hees VT, Sabia S, Anderson KN, et al. A novel, open access method to assess sleep duration using a wrist-worn accelerometer. *PLoS One* 2015;10(11):e0142533. [doi:10.1371/journal.pone.0142533](https://doi.org/10.1371/journal.pone.0142533)
[^children]: Validation of actigraphy sleep metrics in children aged 8 to 16 years: considerations for device type, placement and algorithms. *International Journal of Behavioral Nutrition and Physical Activity* 2024;21. [doi:10.1186/s12966-024-01590-x](https://doi.org/10.1186/s12966-024-01590-x)
[^edwards]: Edwards S. *The Heart Rate Monitor Book*. Sacramento: Fleet Feet Press, 1993.
[^tanaka]: Tanaka H, Monahan KD, Seals DR. Age-predicted maximal heart rate revisited. *Journal of the American College of Cardiology* 2001;37(1):153–156. [doi:10.1016/S0735-1097(00)01054-8](https://doi.org/10.1016/S0735-1097(00)01054-8)
[^long]: Long JS, Ervin LH. Using heteroscedasticity consistent standard errors in the linear regression model. *The American Statistician* 2000;54(3):217–224.
