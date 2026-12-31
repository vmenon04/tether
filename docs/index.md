# How Tether works

Tether is a personal, self-hosted archive of one person's wearable data: WHOOP's records from while the owner was a member, and the band's own measurements, read over Bluetooth and turned into nightly and daily metrics with published methods. This page explains the technology and the exact methods, with their sources. It shows no data.

How closely each metric agrees with WHOOP's is on [compared with WHOOP](whoop-comparison.md). The rest of the documentation covers running it yourself: [getting started](../README.md), [Tether on a Mac](mac.md), [Tether with Docker](docker.md), [band data](band.md), [deployment](deployment.md), [operations](operations.md), [privacy](privacy.md) and [architecture](architecture.md).

> Independent project, not affiliated with or endorsed by WHOOP. Not medical advice.

## Where the data comes from

### The WHOOP archive

While the owner was a WHOOP member, the app read their recovery, sleep, cycle and workout records from WHOOP's public API, with their permission (OAuth). Those records are kept, read-only, as the reference the band's metrics are compared with. Every record is stored with WHOOP's original payload, and only records WHOOP had finished scoring are ever analysed. The membership ended in December 2026 and the code that collected them was retired.

### The band itself, over Bluetooth

The WHOOP 5.0 band keeps about three weeks of per-second history on the device. Its Bluetooth protocol is not published; independent projects have documented it by reverse engineering.[^wearable50][^noop] Tether reads that history directly and computes its own metrics from it, so the archive does not depend on a subscription. Only a short allowlist of read and transfer commands can be sent to the band, plus one write that sets its clock to the computer's time; settings, alarms and anything undocumented are refused in code. The one exception is firmware: a separate, owner-gated procedure can stage an image and, with a second confirmation, install it ([firmware](firmware.md)). When history is read, the band's sync position can be put back afterwards, so a WHOOP app still in use receives everything.

Each second the band records heart rate, the beat-to-beat (R-R) intervals it detected, skin temperature, orientation, movement, a step counter and its own state (awake, still, asleep). It also logs events such as putting the band on or taking it off, charging and battery level. Scores such as Recovery, Strain and sleep stages are not on the band: WHOOP computes them on its servers, and Tether does not try to reproduce them.

## What is computed from the band, and how

Every metric at a glance, generated from the code's registry. Only headline metrics are on the home dashboard; details are on the All metrics dashboard. The comparison with WHOOP is over the nights both recorded, and WHOOP is a yardstick, not ground truth.

<!-- metrics:start -->
| Metric | Unit | Shown | Method | Status | Against WHOOP |
| --- | --- | --- | --- | --- | --- |
| Recovery | z | headline | Last night's ln RMSSD against the previous 10 nights (at least 5), as a z-score: the daily rule of HRV-guided training (Kiviniemi et al. 2007, da Silva et al. 2019) | published | different scale; r 0.78 (21 days) |
| Strain | TRIMP | headline | Edwards's TRIMP (Edwards 1993) from one wake-up to the next: minutes at 50-100% of maximum heart rate (the hr_max view), weighted 1 to 5 by zone | published | different scale; r 0.93 (24 days) |
| Sleep | h | headline | Seconds asleep in the sleep period: GGIR's HDCZA and sustained inactivity (van Hees et al. 2018, 2015) | published, validated against a reference | typical difference 0.4, average -0.4, r 0.94 (26 nights) |
| HRV | ms | headline | RMSSD over the seconds asleep (Task Force 1996), Kubios-style correction validated for WHOOP against ECG (Bellenger et al. 2021) | published, validated against a reference | typical difference 12.2, average -2.8, r 0.85 (26 nights) |
| Active minutes | min | detail | Minutes from one wake-up to the next at 64-76% of maximum heart rate, plus twice those at 77% or more: ACSM's moderate and vigorous bands (Garber et al. 2011), counted as WHO's guideline counts them (Bull et al. 2020) | published | no WHOOP counterpart |
| Sleep efficiency | % | detail | Time asleep over the time recorded in the sleep period; 85% or more is good sleep quality (Ohayon et al. 2017) | published | typical difference 7, average -6, r 0.20 (26 nights) |
| Sleep regularity | min | detail | Standard deviation of the sleep midpoint over the last 7 nights (at least 5); under 30 minutes is regular (Chung et al. 2021) | published | no WHOOP counterpart |
| Moderate minutes | min | detail | Minutes from one wake-up to the next at 64-76% of maximum heart rate, ACSM's moderate band (Garber et al. 2011) | published | no WHOOP counterpart |
| Vigorous minutes | min | detail | Minutes from one wake-up to the next at 77% or more of maximum heart rate, ACSM's vigorous band (Garber et al. 2011) | published | no WHOOP counterpart |
| Steps | steps | detail | The band's own step counter, its increases from one wake-up to the next; it matched WHOOP's daily step counts within 2% on 17 days | the band's own reading | no WHOOP counterpart |
| Resting heart rate | bpm | detail | Median heart rate over the seconds asleep | a definition (no standard method) | typical difference 0.9, average +0.1, r 0.91 (26 nights) |
| Respiratory rate | /min | detail | Count-adv (Schafer & Kratky 2008) on RRest's beat-interval signal (Charlton et al.) | published | typical difference 1.8, average -1.8, r 0.69 (26 nights) |
| Skin temperature | C | detail | The band's reading, averaged over the seconds asleep | the band's own reading | typical difference 0.21, average -0.13, r 0.88 (26 nights) |
| Blood oxygen | % | detail | The band's reading (layout 18 byte 82), averaged over its measurement windows | the band's own reading | typical difference 0.2, average -0.0, r 0.98 (26 nights) |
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

RMSSD is reported over the seconds asleep, over a fixed 02:00 to 06:00 window that does not depend on sleep detection, and as the median of 5-minute segments, the standard short-term recording length.[^taskforce] Day-to-day comparisons use its natural logarithm, as is usual for HRV monitoring.[^plews]

The band records beat-to-beat intervals for most beats during sleep and for few while awake, so HRV here is a sleep-time measure only.

### Resting heart rate

The median heart rate over the seconds asleep, and the lowest mean of its 5-minute segments. There is no standard algorithm for resting heart rate; this is the definition used here.

### Respiratory rate

Breathing makes heart rate rise and fall (respiratory sinus arrhythmia), so breathing rate can be estimated from R-R intervals.[^charlton] The method is Count-adv,[^schafer] which counts breaths as pairs of peaks and troughs in that rise and fall, implemented as in Charlton's open-source RRest toolbox, with its settings.[^charlton] The corrected intervals of the seconds asleep are resampled at 5 Hz. Very slow drift (below about 0.07 Hz) and anything faster than about 1 Hz are filtered out, and the signal is cut into back-to-back 32-second windows. In each window, extrema pairs smaller than 0.3 times the upper quartile of their amplitude differences are merged, and the remaining breaths are counted; rates outside 4 to 60 a minute are discarded. The night's value is the median over windows.

On 18 nights it read a steady 1.6 breaths a minute below WHOOP's figure (limits of agreement −2.3 to −0.9), while following WHOOP's night-to-night changes more closely than the spectral method used before (correlation 0.88 against 0.75). Over 26 nights the correlation is lower, 0.69, and the cause is not known yet. Neither figure was checked against a measured breathing signal, so which is closer to the truth is unknown. Counting methods can miss shallow breaths, which would bias them low.

### Blood oxygen and skin temperature

Skin temperature is the band's own reading, averaged over the seconds asleep. The blood-oxygen field is reported by one reverse-engineering project and doubted by another,[^wearable50][^noop] so it is shown as unconfirmed.

### Recovery and Strain

These carry WHOOP's names so the two can be compared, but they are not WHOOP's formulas, which are unpublished.

- **Recovery** is last night's HRV (the natural log of RMSSD) compared with your previous 10 nights, as a z-score: 0 is usual, −1 is one standard deviation below your baseline. It needs at least 5 of the 10 nights. Studies that adjust each day's training to that day's HRV use this rule: a value more than one standard deviation below the mean of the previous 10 days is low.[^kiviniemi][^dasilva][^manresa] Those studies took short readings while awake; ours covers the whole night, for which this rule has not been tested. A single night varies a lot, so Recovery swings from day to day: one low score says last night was unusual, not that something is wrong. The Trends page shows HRV as a 7-night mean.
- **Strain** is Edwards's training impulse (TRIMP)[^edwards] from one wake-up to the next: each minute at 50–60%, 60–70%, 70–80%, 80–90% or 90–100% of maximum heart rate scores 1 to 5. The maximum heart rate is the higher of an estimate from age, 208 − 0.7 × age,[^tanaka] and the highest full-minute average the band has recorded (minutes with at least 55 seconds of readings, so brief spikes never raise it). Only days the band recorded for at least 95% of are scored.

### Workouts

A workout is a bout of at least 10 minutes at moderate intensity or above, 64% of maximum heart rate (ACSM's threshold,[^garber] the same as active minutes), allowing breaks of up to 2 minutes below it: the bout rule used to measure activity by accelerometer in the US national health survey.[^troiano] Each bout runs from its first to its last minute at that intensity and gets its length, average heart rate and Strain (the same TRIMP zones). Heart rate can't tell one sport from another, so there are no sport names, and easy walks below moderate intensity aren't counted. A long break, such as halftime, splits one session into two bouts.

### The Today page

The app's home page answers "how am I today?" with three rings and a health check, all from the metrics above:

- **Sleep** fills against the recommended 7 hours or more for adults[^watson] and is green from 7 hours, amber from 6.
- **Recovery** shows the Recovery z-score as a percentile (a standard statistical conversion): 50 is your usual. It is red below 16, one standard deviation under your previous 10 nights, and green otherwise. There is no amber, because the method has only that one threshold.
- **Activity** fills against WHO's guideline of 150 minutes a week,[^bull] counting active minutes over the last 7 days, today so far included: minutes at 64–76% of maximum heart rate once and minutes at 77% or more twice, ACSM's moderate and vigorous bands[^garber] counted as WHO counts them.
- **Workouts** lists yesterday's, when there were any.
- **Vitals** show last night's values beside your 30-night average, with an arrow when the difference is more than half a standard deviation, and a dot against a published reference for adults at rest: resting heart rate 100 bpm or less (lower is common in fit people), breathing 12 to 20 a minute, blood oxygen 95% or more, sleep efficiency 85% or more,[^ohayon] sleep regularity under 30 minutes (the standard deviation of the sleep midpoint over the last 7 nights),[^chung] skin temperature within two standard deviations of your previous 30 nights, and 8,000 to 10,000 steps a day.[^paluch] These are population references, not diagnoses. Only the vitals outside their reference or moving the unfavourable way are listed; the rest fold under one line that says how many have nothing to flag.

### The Trends page

Trends shows Recovery, Strain, Sleep and HRV, then resting heart rate, breathing, skin temperature, blood oxygen, steps and active minutes, over the last 7, 30 or 90 days. Each chart has a dashed line at your usual, the mean of your last 30 nights. On 30 and 90 days the main line is a 7-night trailing mean, drawn where at least 4 of the 7 nights have a value, with each night faint behind it. Nights with no data are left as gaps. Strain, steps and active minutes end at yesterday, since today's are still counting. Grafana's dashboards keep the per-minute detail and data health.

### All-day data and wear time

Every minute is summarised: heart rate, activity class, movement and skin temperature. The band's step counter resets whenever the band goes back on the wrist, so only its increases are counted. A minute counts as worn when the band's latest wrist event before the minute ends is "on".

## Limits

One person, one band. The band's protocol is reverse engineered, so any field can be misread, and agreement with WHOOP over a few nights proves little. Treat every result as a careful personal note, not a finding about anyone else.

The code is open source under the MIT licence: [github.com/vmenon04/tether](https://github.com/vmenon04/tether).

[^wearable50]: LeonardSEO. wearable5.0: protocol schema and decoders for the WHOOP 5.0 band. [github.com/LeonardSEO/wearable5.0](https://github.com/LeonardSEO/wearable5.0) (MIT licence; its decoder is used here, with its command builders removed).
[^noop]: ryanbr. noop: protocol documentation for WHOOP bands. [github.com/ryanbr/noop](https://github.com/ryanbr/noop) (facts only; no code is used).
[^taskforce]: Task Force of the European Society of Cardiology and the North American Society of Pacing and Electrophysiology. Heart rate variability: standards of measurement, physiological interpretation and clinical use. *Circulation* 1996;93(5):1043–1065.
[^kubios]: Tarvainen MP, Niskanen JP, Lipponen JA, Ranta-aho PO, Karjalainen PA. Kubios HRV: heart rate variability analysis software. *Computer Methods and Programs in Biomedicine* 2014;113(1):210–220.
[^bellenger]: Bellenger CR, Miller DJ, Halson SL, Roach GD, Sargent C. Wrist-based photoplethysmography assessment of heart rate and heart rate variability: validation of WHOOP. *Sensors* 2021;21(10):3571. [doi:10.3390/s21103571](https://doi.org/10.3390/s21103571)
[^kiviniemi]: Kiviniemi AM, Hautala AJ, Kinnunen H, Tulppo MP. Endurance training guided individually by daily heart rate variability measurements. *European Journal of Applied Physiology* 2007;101(6):743–751. [doi:10.1007/s00421-007-0552-2](https://doi.org/10.1007/s00421-007-0552-2)
[^dasilva]: da Silva DF, Ferraro ZM, Adamo KB, Machado FA. Endurance running training individually guided by HRV in untrained women. *Journal of Strength and Conditioning Research* 2019;33(3):736–746. [doi:10.1519/JSC.0000000000002001](https://doi.org/10.1519/JSC.0000000000002001)
[^manresa]: Manresa-Rocamora A, Sarabia JM, Javaloyes A, Flatt AA, Moya-Ramón M. Heart rate variability-guided training for enhancing cardiac-vagal modulation, aerobic fitness, and endurance performance: a methodological systematic review with meta-analysis. *International Journal of Environmental Research and Public Health* 2021;18(19):10299. Table 2 lists each study's rule. [doi:10.3390/ijerph181910299](https://doi.org/10.3390/ijerph181910299)
[^plews]: Plews DJ, Laursen PB, Stanley J, Kilding AE, Buchheit M. Training adaptation and heart rate variability in elite endurance athletes: opening the door to effective monitoring. *Sports Medicine* 2013;43(9):773–781. [doi:10.1007/s40279-013-0071-8](https://doi.org/10.1007/s40279-013-0071-8)
[^schafer]: Schäfer A, Kratky KW. Estimation of breathing rate from respiratory sinus arrhythmia: comparison of various methods. *Annals of Biomedical Engineering* 2008;36(3):476–485. [doi:10.1007/s10439-007-9428-1](https://doi.org/10.1007/s10439-007-9428-1)
[^charlton]: Charlton PH, Bonnici T, Tarassenko L, et al. An assessment of algorithms to estimate respiratory rate from the electrocardiogram and photoplethysmogram. *Physiological Measurement* 2016;37(4):610–626. [doi:10.1088/0967-3334/37/4/610](https://doi.org/10.1088/0967-3334/37/4/610)
[^vanhees2018]: van Hees VT, Sabia S, Jones SE, et al. Estimating sleep parameters using an accelerometer without sleep diary. *Scientific Reports* 2018;8:12975. [doi:10.1038/s41598-018-31266-z](https://doi.org/10.1038/s41598-018-31266-z)
[^vanhees2015]: van Hees VT, Sabia S, Anderson KN, et al. A novel, open access method to assess sleep duration using a wrist-worn accelerometer. *PLoS One* 2015;10(11):e0142533. [doi:10.1371/journal.pone.0142533](https://doi.org/10.1371/journal.pone.0142533)
[^children]: Validation of actigraphy sleep metrics in children aged 8 to 16 years: considerations for device type, placement and algorithms. *International Journal of Behavioral Nutrition and Physical Activity* 2024;21. [doi:10.1186/s12966-024-01590-x](https://doi.org/10.1186/s12966-024-01590-x)
[^watson]: Watson NF, Badr MS, Belenky G, et al. Recommended amount of sleep for a healthy adult: a joint consensus statement of the American Academy of Sleep Medicine and Sleep Research Society. *Sleep* 2015;38(6):843–844. [doi:10.5665/sleep.4716](https://doi.org/10.5665/sleep.4716)
[^bull]: Bull FC, Al-Ansari SS, Biddle S, et al. World Health Organization 2020 guidelines on physical activity and sedentary behaviour. *British Journal of Sports Medicine* 2020;54(24):1451–1462. [doi:10.1136/bjsports-2020-102955](https://doi.org/10.1136/bjsports-2020-102955)
[^garber]: Garber CE, Blissmer B, Deschenes MR, et al. Quantity and quality of exercise for developing and maintaining cardiorespiratory, musculoskeletal, and neuromotor fitness in apparently healthy adults. *Medicine & Science in Sports & Exercise* 2011;43(7):1334–1359. [doi:10.1249/MSS.0b013e318213fefb](https://doi.org/10.1249/MSS.0b013e318213fefb)
[^ohayon]: Ohayon M, Wickwire EM, Hirshkowitz M, et al. National Sleep Foundation's sleep quality recommendations: first report. *Sleep Health* 2017;3(1):6–19. [doi:10.1016/j.sleh.2016.11.006](https://doi.org/10.1016/j.sleh.2016.11.006)
[^chung]: Chung J, Goodman M, Huang T, Bertisch S, Redline S. Multidimensional sleep health in a diverse, aging adult cohort: concepts, advances, and implications for research and intervention. *Sleep Health* 2021;7(6):699–707. [doi:10.1016/j.sleh.2021.08.005](https://doi.org/10.1016/j.sleh.2021.08.005)
[^paluch]: Paluch AE, Bajpai S, Bassett DR, et al. Daily steps and all-cause mortality: a meta-analysis of 15 international cohorts. *Lancet Public Health* 2022;7(3):e219–e228. [doi:10.1016/S2468-2667(21)00302-9](https://doi.org/10.1016/S2468-2667(21)00302-9)
[^edwards]: Edwards S. *The Heart Rate Monitor Book*. Sacramento: Fleet Feet Press, 1993.
[^troiano]: Troiano RP, Berrigan D, Dodd KW, Mâsse LC, Tilert T, McDowell M. Physical activity in the United States measured by accelerometer. *Medicine & Science in Sports & Exercise* 2008;40(1):181–188. [doi:10.1249/mss.0b013e31815a51b3](https://doi.org/10.1249/mss.0b013e31815a51b3)
[^tanaka]: Tanaka H, Monahan KD, Seals DR. Age-predicted maximal heart rate revisited. *Journal of the American College of Cardiology* 2001;37(1):153–156. [doi:10.1016/S0735-1097(00)01054-8](https://doi.org/10.1016/S0735-1097(00)01054-8)
