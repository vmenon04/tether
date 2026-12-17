---
name: whoop-ble
description: Facts and hard safety rules for talking to the WHOOP 5.0 band directly over Bluetooth LE. Use when writing or changing anything under src/tether/ble, scripts/band.py, the collector, BLE storage or decoders, or when deciding which commands may be sent to the band.
---

# WHOOP 5.0 over Bluetooth LE

The protocol is reverse-engineered by third parties. Nothing here comes from WHOOP. Every fact carries one of these labels:

- **BAND**: confirmed on the owner's own band by this project (model 5.0, hardware `WG50_r45`; firmware 50.43.2.0, and 50.44.1.0 by 2026-12-07 after the WHOOP app updated it), with the date.
- **SOURCES AGREE**: at least two independent projects say the same thing.
- **ONE SOURCE**: a single project, often a single band and firmware.
- **DISPUTED**: the projects disagree. Never pick a side by guessing; show the owner.

When the band contradicts this file, the band wins: update the file and say so.

## Safety rules, never relaxed

1. Send only commands in `tether.ble.commands.ALLOWED`, with exactly the argument bytes listed there. `build_allowed()` is the only way to build a command frame. Do not add a function that takes free arguments.
1a. The exceptions are `build_config_read()` (command 121, approved 2026-12-15 for one supervised read; it builds only the keys in `CONFIG_READ_KEYS`, now just `hello_lock_timeout_100ms`; any other key needs the owner again), `build_set_clock()` (command 10, approved 2026-12-14), which can only copy the computer's current time and refuses one that does not look like a real date, and `build_history_ack()`, which builds `HISTORICAL_DATA_RESULT` (23) from the band's own `HISTORY_END` frame and can only echo that frame's token. It consumes history (see below), so write and fsync the chunk before sending it. Never build command 23 from a page number: the only other form is `build_trim_restore()`, described under "One bond, one consumer". The firmware-staging builders `build_firmware_start_load()` (142), `build_firmware_load_data()` (143) and `build_firmware_verify()` (83) are a further exception, approved by the owner on 2026-12-16 for staging one image pulled from WHOOP's own update channel and reading the band's verify result. 142 and 143 write the band's flash and are destructive (OpenStrap classes them as data-loss/bricking, with no documented bound on what they overwrite); 83 only checks what is staged. Staging installs nothing on its own. The commit `PROCESS_FIRMWARE_IMAGE` (144) is the install, and the owner approved it on 2026-12-16 after being told it is irreversible from the host, can brick the band if the older firmware will not boot, would likely destroy the still-recoverable withheld history and the #68 lock/certificate evidence, and is not proven to restore history. It has its own builder `build_firmware_commit()`, but it is sent only by `firmware-stage --commit`, only after a same-session verify SUCCESS, a battery of at least 80%, and a second typed confirmation (`commit and downgrade`, distinct from the `stage` word). None of 142/143/83/144 is in `ALLOWED`, so `build_allowed` still refuses all four. `firmware_stage.py:plan_stage` assembles the sequence and `scripts/band.py firmware-stage` sends it, once, behind a typed `stage` confirmation and a battery-at-least-50% check, after which it must never retry mid-transfer. BAND (2026-12-16, firmware 50.44.1.0): the whole sequence ran on the owner's band — `maverick-50.41.1.0.zbin` (official WHOOP image, a downgrade), 9,005 chunks all SUCCESS, verify SUCCESS in 573 s, commit not sent. So the band accepts and checksums the image; by OpenStrap's note a verify SUCCESS is not proof the image would run, and it says nothing about whether a commit would lift the history lock. `GET_DATA_RANGE` read before staging was trim 42064 (unchanged since 11 Dec), write 60440 wrap 1, 18,376 pages unsynced — staging did not move trim. One `STRAP_CONDITION_REPORT` event arrived during the session (not otherwise seen; payload in the capture). BAND (2026-12-16, later the same evening): the owner then ran `firmware-stage --commit` — re-stage, verify SUCCESS, commit (144) SUCCESS. An `ERROR` event (id 1) fired at the commit instant but was not fatal. After a ~2-minute reboot the band read **firmware 50.41.1.0** (the downgrade installed), healthy, clock correct, recording ~239 pages/h, and the history ring survived: trim still 42064, ~18,570 pages unsynced. So on this band the downgrade neither bricked it nor wiped history. Whether 50.41 actually serves the withheld history is not yet tested (`peek` is the safe test).
2. Adding a command to `ALLOWED` is the band owner's decision. Ask first, every time, and say what the command changes on the band.
3. Never send anything in `NEVER`: reboot, power cycle, trim, read pointer, fuel gauge, calibration, certificates (155-158), lock, alarms, advertising name, LED or analog front-end settings, feature flags, device configuration. The firmware sequence 142/143/83/144 and the clock (10) left `NEVER` only as the owner-gated builders in rule 1a; the commit (144) is the heaviest and is double-confirmed. Everything else firmware-related (the gen4 trio 36/37/38, DFU 45) stays forbidden.
4. If a command's effect is not documented by a source, it is unknown. Do not send it. Ask.
5. Streams that raise battery drain or shrink the history buffer are in `OPT_IN_LATER` and stay off until the owner opts in.
6. Captured frames are biometric data. They live in `captures/` (git-ignored) and are never committed. Tests use synthetic frames built by the code under test.
7. `tests/test_ble_framing.py` proves every command number outside the allowlist is refused. Keep that test.

## One bond, one consumer (SOURCES AGREE)

- The band holds one encrypted bond and serves one central at a time. It advertises only when nothing is connected.
- Each stored record goes to whichever client acknowledges it first. `HISTORICAL_DATA_RESULT` (23) moves the band's **trim** position, and the WHOOP app syncs from trim.
- So a normal drain by this project means WHOOP's cloud never receives those hours, and the API side of this project gets gaps.
- Without an acknowledgement the band stops after the first burst and trim does not move. That is what `band.py peek` relies on, and it reads the range before and after to check.
- ONE SOURCE (wearable5.0, one band, firmware 50.43.2): an acknowledgement carrying an older position, sent during a transfer after a `HISTORY_END`, moves trim back, so a drain can be undone and the app then uploads everything. The owner approved this on 2026-11-12 for one purpose: `build_trim_restore()` puts trim back to the position the band reported at the start of the same drain. It takes that `DataRange`, never a page number. Not yet run on the band.
- Re-reading older history uses the same frame with an older page. `build_trim_rewind()` implements it (a bounded number of pages back from the write head, clamped to history the band still holds), and `band.py drain --reread-hours` always follows it with a restore. The owner ran it once on 2026-11-12 by typing the confirmation. That is consent for that run, not standing approval: do not build anything that rewinds unattended until the owner says so. No other use of command 23 exists.
- BAND (2026-11-12): pairing the Mac removed the phone's bond; the WHOOP app had to be re-paired afterwards. Swapping between the app and this project costs a re-pair each way.

## GATT (BAND, 2026-11-12)

| Role | UUID |
|---|---|
| Service | `fd4b0001-cce1-4033-93ce-002d5875f58a` |
| Command write | `fd4b0002-…` |
| Command responses | `fd4b0003-…` |
| Events | `fd4b0004-…` |
| Data | `fd4b0005-…` |
| Memfault diagnostics | `fd4b0007-…` (subscribed only with `band.py --memfault`; kept raw in `memfault.jsonl`, never WHOOP-framed) |
| Standard heart rate | `0x2A37`, notifies without a bond |
| Device information | `0x2A29`, `2A24`, `2A25`, `2A26`, `2A27` readable without a bond; no `2A28` |
| Battery | `0x2A19`, read and notify |

A neighbouring service `11500001-6215-11ee-8c99-0242ac120002` belongs to the battery pack and uses different framing.

## Observed on the band (BAND, 2026-11-12)

- With the WHOOP app connected the band still advertises its name, but without the `fd4b0001` service. With the phone's Bluetooth off it advertises the service.
- An unpaired connection works: device information reads, and `0x2A37` sends one notification a second.
- R-R intervals on `0x2A37` are patchy. In a 120-second capture while awake, 27 of 120 notifications carried one (31 intervals, where about 140 beats occurred), in two runs. The unpaired stream alone is not enough for HRV; whether it is complete during sleep is untested.
- Subscribing to the `fd4b` channels without a bond makes the band drop the connection (bleak reports `disconnected`), and the next connection attempt can fail during service discovery. The band has to be in pairing mode: tap it until it flashes blue.

- Pairing works from macOS once the band is in pairing mode, and the bond persists: a second connection minutes later needed no pairing mode.
- `GET_HELLO` and `GET_DATA_RANGE` both answer twice: a PENDING reply (for hello, 107 zero bytes), then SUCCESS. Take the reply whose result is not PENDING. The hello body gives battery in tenths at 1, clock at 6, the serial as ASCII at 14 and firmware at 91 to 97, matching Device Information.
- `GET_DATA_RANGE` body is 67 bytes (65 plus padding); pages and the 131,072-page ring parse as documented. `GET_BATTERY_LEVEL` body starts with the percentage as one byte.
- A history request without acknowledgement returned `HISTORY_START`, 30 layout-18 records of 124 bytes (one per second, contiguous record indexes, starting exactly at the trim clock), events, 55 console frames, then `HISTORY_END`, all in about one second. Trim stayed where it was; only the read page advanced, by two pages. So one chunk is about two pages, or 30 seconds.
- Layout 18 decodes sensibly at the documented offsets: heart rate at 22, skin temperature at 73 (hundredths of a degree), gravity vector of length 1.0 at 45.
- Those 30 daytime records carried no R-R intervals at all (`rr_count` 0). Sources report 92% of beats overnight. Daytime R-R may simply be absent; unknown until a night is drained.
- Write rate: 200 pages an hour measured over 3 minutes, 250 an hour from trim clock to newest clock. That is 20 to 25 MB a day and 22 to 27 days of ring.
- The console log on the band says "No active optical data collection sources" and "No active IMU data collection sources", and shows the WHOOP app writing feature flags on each connect. Raw optical and IMU records are not being stored by default.

- **Re-read and restore work on this band** (BAND, 2026-11-12, run by the owner): trim was moved back about 4,100 pages, 1,095 chunks covering 16.4 hours (8.1 MB over the air) arrived in 264 seconds with no bytes lost and no gaps in the record index, and the restore put trim back on its original page, confirmed by a range read. About 220 times real time.
- **Overnight R-R is nearly complete; daytime R-R is not.** While the band reports SLEEP, over 90% of expected beats carry an R-R interval. While awake about a fifth do, and almost none in active hours. HRV from this band is a sleep-time measure.
- The vendored experimental helpers (sleep period from band state, RMSSD, respiratory rate from R-R, SpO2 windows from byte 82, skin temperature) all produced plausible values for one night, close to WHOOP's API values except HRV, where WHOOP's figure is not a whole-night RMSSD and its definition has to be matched, not assumed. One night proves nothing about agreement. The numbers themselves are biometric data and are not recorded in this repository.
- **Four nights against WHOOP's API** (BAND, 2026-11-15, ble-nightly-1 and -2): resting heart rate (median over the sleep window) within 1 bpm of WHOOP's every night; byte-82 blood oxygen within about 1 point, following WHOOP's night-to-night changes; skin temperature within about 0.25 C; respiratory rate from R-R 0.2 to 1.5 breaths a minute above WHOOP's (wearable5.0's method notes an upward bias from missed beats). RMSSD followed WHOOP's direction; on the three high-HRV nights it read 10 to 19% lower under ble-nightly-2, and lower still under the 20% rule and wearable5.0's 200 ms step filter, which discard real large beat-to-beat changes. Four nights prove nothing; this supports, but does not settle, the SpO2 field. Values are not recorded here.
- **Eighteen nights against WHOOP's API** (BAND, 2026-12-01, 12 to 29 Nov). The band's own SLEEP label splits the night: it reports UP for 20 to 40 minutes when the wearer gets up, so under ble-nightly-2 (label, 10-minute bridge, longest part) 9 of 18 nights ended 45 minutes to 4.4 hours before WHOOP's. ble-nightly-3 drops the label for GGIR's HDCZA and sustained inactivity bouts on the gravity vector's z-angle (layout 18 offset 45, `gravity_*_g`), with GGIR's defaults. Against WHOOP: sleep start median -2 min (range -17 to +1), end median +2 min, two nights about an hour early (14 and 26 Nov); resting heart rate MAE 0.8 bpm, skin temperature 0.2 C, SpO2 0.2 points (r 0.98), RMSSD MAE 10 ms (r 0.96), night-to-night ln RMSSD in the same direction 15 of 17 times, respiratory rate 0.6 a minute high. 6 of 18 nights exceed the 5% corrected-beat limit. Which band axis GGIR's z corresponds to is not established; z was used as GGIR's default. Respiratory rate under -3 is Count-adv (Schafer & Kratky 2008) on RRest v3's beat-interval signal and settings, chosen before comparing: against WHOOP bias -1.6 a minute, limits -2.3 to -0.9, r 0.88 (the reference project's spectral function: +0.6, -0.4 to +1.6, r 0.75). Neither was checked against a measured breathing signal. Values are not recorded here.
- The share of beat-to-beat jumps rises with real HRV. It is not by itself evidence of noise: on 2026-11-15 a rise taken for noise was confirmed real by WHOOP's own HRV.
- **Daytime fields in R18** (BAND, 2026-11-15, 3.5 days): heart rate, band state, activity class (still, walk, run), movement (`dynamic_accel_g`), gravity, skin temperature and two step counters arrive every second all day. R-R does not (see above), and SpO2 only during sleep.
- **Step counters reset at every WRIST_ON** (BAND, 2026-11-29, 12 Nov to 29 Nov): `step_counter` (noop and johga agree on it) drops to 0 within a second of every WRIST_ON event, in all 18 cases where it was above 0, including two wrist-on events with no boot (18 Nov after charging, 23 Nov). The resets once blamed on our sessions follow from this: each session started with a boot, and a boot logs a WRIST_ON a few seconds later (see the events bullet). `hw_step_counter` (undocumented) also drops to 0 mid-wear and counted 20 to 75% more. Count increases only (`ble/minutes.py`). Which counter is steps is open until compared with WHOOP's per-cycle `step_count` (Data health dashboard).
- **No records while off the wrist; our drains were the only time it came off** (BAND, 2026-12-07, 12 Nov to 7 Dec): every WRIST_OFF to WRIST_ON stretch longer than 15 minutes (10 of them, 26 to 72 minutes) holds at most one recorded minute, and each lines up with a drain: the owner took the band off to tap it into pairing mode and kept it off until the drain ended (7 Dec: WRIST_OFF 10:45:53 among the taps, BOOT, PAIRING_MODE, drain 10:47 to 11:15, WRIST_ON 11:29:59). There were no other off-wrist stretches that long; the battery pack charges on the wrist. The "recording pauses around our sessions" noted earlier (26 minutes after the 12 Nov drain, 10 after the 13 Nov one) were this off-wrist time, not something sessions cause.
- **A session with the bond already in place needs no pairing mode** (BAND, 2026-12-07, firmware 50.44.1.0): the automatic drain at 13:54 logged only BLE_CONNECTION_UP, with no BOOT, PAIRING_MODE or WRIST_OFF. Drain, re-read and restore all worked on 50.44.1.0 that day.
- **Events (packet type 48)** (BAND, 2026-11-29, 9,500 events in 18 days): arrive in history on `fd4b0005` and live on `fd4b0004`; the same event can come on both, so `ble_events` keys on time, sub-second field and number. Seen: WRIST_ON/OFF, CHARGING_ON/OFF, BATTERY_LEVEL (decoded `soc_percent`, `millivolts`), BATTERY_PACK_CONNECTED/REMOVED, BOOT, PAIRING_MODE, BLE_BONDED, BLE_CONNECTION_UP/DOWN, DOUBLE_TAP, alarms and haptics, and undecoded numbers 61, 62, 110, 112, 116, 117, 120, 121. Payloads of 61, 62 and BATTERY_PACK_INFO hold ASCII serial numbers, so Grafana does not read `payload_hex`. The battery pack charges the band on the wrist: CHARGING_ON comes without a WRIST_OFF.
- **Every BOOT is followed within seconds by PAIRING_MODE** (16 of 16), then a WRIST_ON/WRIST_OFF blip. Our sessions start with the band put into pairing mode, and each one shows a BOOT just before it, so entering pairing mode appears to reboot the band. Some boots have no session of ours (15 Nov 11:14, 17 Nov 10:34, 24 Nov 15:17), plausibly the WHOOP app re-pairing. Four boots were followed by 26 to 50 minutes without records: the band was off the wrist for the drain (see above), not paused by the boot.
- **Wear time** (`ble_wear_days`, migration 0009): a recorded minute is worn when the latest wrist event before it ends is WRIST_ON. The band records little or nothing while off the wrist, so worn and recorded hours are close; on 11 to 29 Nov they differed only before the first wrist event and on the first day.
- Records seen in 16 hours: layout 18 (one per second, 124 bytes), layout 26 compact optical (88 bytes, in bursts roughly every 20 minutes), events, console logs. No layout 20 or 21.

- **A flat battery stops all recording until the clock is set** (BAND, 2026-12-14, firmware 50.44.1.0): the battery ran down overnight 9 to 10 Dec (1.8% at 01:58 local). At 06:27 on 10 Dec the band booted as the battery pack went on, with its clock at 2000-01-01, and from then on its console repeated "Flash: RTC timestamp … is invalid; not saving data to flash": no layout-18 records for four days, only events and console logs. Drains "succeeded" with nothing in them. ryanbr/noop documents the same message and fix on another WHOOP 5. The WHOOP app used to set the clock on every connect; with the app gone, nothing did. `band.py clock` sent `SET_CLOCK` (10, Unix seconds + 4 zero bytes, the form noop confirmed on hardware): SUCCESS, and hello and `GET_CLOCK` read the Mac's time to within 1 s. wearable5.0 names 10 `SET_CLOCK_DEPRECATED` and 146 `SET_CLOCK`; 146 is untested and stays in `NEVER`.

- **History transfers withheld since mid-December** (BAND, 2026-12-14, firmware 50.44.1.0, `band.py report` on every drain since): the Dec 11 drains at 11:10 and 15:39 started transfers that completed and moved trim but held no data records (the band's own `PullStats: Data: 0`, and `RTC timestamp … is invalid; not saving data to flash`). Every capture from Dec 13 12:05 on, before and after the clock was set at 10:29 on Dec 14, is the same: `SEND_HISTORICAL_DATA` answered SUCCESS, then nothing at all on `fd4b0005` (no HISTORY_START, events or console logs), trim unchanged, thousands of pages pending, while the band keeps recording and answering other commands. So the change came between Dec 11 15:39 and Dec 13 12:05 (no capture on Dec 12), after the membership ended and before the clock was set. Every console session logged before then ends `BLE: Stored certificate is valid`. Whether a certificate gates the transfer is not established (issue #68).
- **The authorization trail in the console** (BAND, 2026-12-14, all captures, `band.py authorization`):
  - Every boot logs `Flash: certificate counter at boot: <s> sec, recovered: 1`. The counter falls by elapsed band time, to within seconds, across 24 boots.
  - On 25 Nov (boot 17) the official app loaded a certificate: `load cert successful` x2, `verify`/`process certificate successful … counter - 3888000` (45 days), `Lock status updated to UNLOCKED.`. Reloads also came before boots 14 and 21.
  - Firmware 50.44.1.0 (from 2 Dec) logs `BLE_CMD: Lock state determined` at boot, and the app's hourly config-key exchange (names only, no values) gained device key 8 `hello_lock_timeout_100ms`, and the feature flags dropped 15 `ir_hw_switching` and gained 25 `spo2_group_add` and 26 `spo2_group_remove` (19 to 20). The exchange, the app's last contact, stopped 7 Dec 10:45.
  - Boot 24 (10 Dec 06:28) read 3,258,429 s, so the counter reaches zero about 16 Jan 2027. The last `Stored certificate is valid` was 11 Dec 06:19.
  - So the counter had not run out when transfers stopped. The `hello_lock_timeout` hypothesis is now unlikely (value 0, see below).
  - The withholding survives a reboot: Memfault shows an expected reboot on 14 Dec 11:40:47, and every request afterwards was accepted with nothing sent (BAND, 2026-12-15).
  - Live heart rate on `0x2A37` still streams while history is withheld (BAND, 2026-12-15, `band.py hr`, no command sent, 120 s, R-R patchy by day as before).
- **No read-only lock indicator** (BAND, 2026-12-14): `GET_HELLO` is identical outside battery, clock and identity across the change. `prep_status` (offset 103) is always 0; noop documents it as identity-block flags. The noop-named state bytes 5, 83 and 87 do not change either. `GET_DATA_RANGE` changes only its pointers. Console logs arrive inside history, so none arrive while it is withheld. 115/116 and 117/118 only list key names (shared cursor); one value is read with 121 `GET_DEVICE_CONFIG_VALUE` (128 for feature flags). noop documents 121 for 50.42.1.0 only: request revision 1 + 32-byte NUL-terminated key; reply always 65 bytes (revision, key echo, 32-byte ASCII value); result 1 with a zero value is a failure, result 0 with key echo is an unknown key, 64 zero bytes an unsupported revision. `ble/config_read.py` parses replies and builds nothing. BAND (2026-12-15, one read via `band.py config`): the layout holds on 50.44.1.0; one SUCCESS reply, no PENDING, 67-byte body (65 + padding), key echoed, `hello_lock_timeout_100ms` = ASCII `0`; range and hello unchanged apart from the clock. What 0 means is unknown, but transfers went on for days after the app's last contact, so the value does not fit an app-absence timer. `Lock state determined` is logged 3 s into every 50.44 boot whose log survives, next to `Stored certificate is valid`, and transfers worked after it. It marks a boot-time check, not the lock. Confidence and missing evidence: docs/history-authorization.md.
- **`record_estimate`** (GET_DATA_RANGE body offset 25) equalled the pending page count while the clock was invalid (no data records stored). Since the clock was set it has risen by about 1 a second, one layout-18 record a second. Trim has stayed at 42064 since 11 Dec 15:39. At about 210 pages an hour the write head reaches trim about 8 Jan 2027, behaviour then unknown.
- **Memfault on `fd4b0007`** (BAND, 2026-12-14, one peek): 5 notifications (101, 244, 54, 244, 39 bytes) within about 6 s of subscribing. First bytes `08`, `48`, `80`, `48`, `80`. Decoded 2026-12-15 (`ble/memfault.py`, following the Memfault firmware SDK): standard Memfault chunks (bit 7 continuation, bit 6 more data, varint length/offset, CRC-16/CCITT little-endian; all three CRCs pass). Each message is an event (type 2) with a 32-character project key: WHOOP's Memfault credential, never stored or shown by our code. Events: a reboot ("trace") at 11:40:47 local, reason `0x1001` = WHOOP's first custom expected reason, no coredump; heartbeats at 12:40:51 and 13:40:55 (hourly, 117 unnamed metrics). Software type `maverick`. They arrived 4.3 s after subscribing, so a session shorter than that misses them (the 4.4 s `config` session got none). Whether sending empties the band's queue is unknown.

## Frame (SOURCES AGREE)

`AA 01`, u16 length (frame length minus 8), destination, source, CRC16-Modbus of the first 6 bytes, body padded to a multiple of 4, CRC32 of the body. Implemented in `ble/framing.py`. The first write of a session is the fixed hello `aa0108000001e67123019101363e5c8d`, and `build_allowed(GET_HELLO, 1)` must reproduce it exactly.

- Body starts `[packet type][sequence][command or layout]`.
- Command response (type 36): command at frame offset 10, origin sequence 11, result 12 (0 failure, 1 success, 2 pending, 3 unsupported), body from 13.
- Data record (types 43 and 47): layout at 9, record index u32 at 11, band time u32 at 15. Layout plus record index plus band time is the natural idempotency key.
- Metadata (type 49): type at 10 (1 start, 2 end, 3 complete); `HISTORY_END` carries an 8-byte token at 21.
- A record can span many notifications; only the first fragment starts with `AA 01`. Reassemble per characteristic.

## Commands in use

| Number | Name | Argument | Effect |
|---|---|---|---|
| 145 | `GET_HELLO` | `01` | Opens the session; reply has battery, clock, firmware |
| 11 | `GET_CLOCK` | `00` | Reads the clock: u32 Unix seconds at body 0, then a u16 fraction (BAND, 2026-12-14) |
| 10 | `SET_CLOCK` | Unix seconds u32 LE + 4 zero bytes | Sets the clock. Built only by `build_set_clock()` from the current time |
| 26 | `GET_BATTERY_LEVEL` | `00` | Reads battery |
| 34 | `GET_DATA_RANGE` | `00` | Reads ring pointers. Two replies: a short PENDING, then 65 bytes |
| 22 | `SEND_HISTORICAL_DATA` | `00` | Starts a history transfer from trim. Consumes nothing by itself |
| 20 | `ABORT_HISTORICAL_TRANSMITS` | `00` | Stops the transfer |

whoop-vault documents 22 with no argument and wearable5.0 with `00`; after zero-padding both are the same bytes.

## What is on the wire (labels as noted)

- **History ring** (SOURCES AGREE on structure, ONE SOURCE on numbers): 131,072 pages of 4 KB; about 245 pages an hour in normal use, so roughly 24 MB a day and about three weeks of buffer.
- **R18** (layout 18, one per second): heart rate, R-R intervals, gravity, steps, skin temperature, band state (wake, still, sleep, up). SOURCES AGREE.
- **R-R unit is milliseconds**, in R18 and in `0x2A37`, not the 1/1024 s the Bluetooth standard specifies. SOURCES AGREE (early noop builds had it wrong).
- **SpO2**: R18 byte 82 during 30-second windows every 20 minutes of sleep. DISPUTED: wearable5.0 calls it proven on three bands; noop keeps it uninterpreted because of two contrary nights.
- **R20** optical blocks, **R21** 100 Hz six-axis IMU, **R26** compact optical bursts (about 40 s every 19 minutes at 25 Hz). Structure decoded; LED wavelengths, gyro scale and units open.
- **Raw capture costs buffer** (ONE SOURCE): persistent raw records write about 3,600 pages an hour, cutting the ring to about 36 hours, and turning them on needs configuration writes that rule 3 forbids.
- **No scores on the wire** (SOURCES AGREE): recovery, strain and sleep stages are computed on WHOOP's servers. Respiratory rate is not sent either; it has to be derived from R-R.

## Reference projects

| Project | License | Use |
|---|---|---|
| LeonardSEO/wearable5.0 | MIT | Schema and decoders with evidence per fact. Vendor `python/whoop5` at a pinned commit, with its LICENSE, when decoding starts |
| Sophonbot0/whoop-vault | MIT | Linux and BlueZ pairing sequence only. It ships a command fuzzer and alarm writes; do not copy its command code |
| ryanbr/noop, vishk23/noop | PolyForm Noncommercial | Protocol facts only (its license says the facts are free to reuse). Copy no code |

## Platform notes

- macOS: bleak cannot pair explicitly. The system pairs when an encrypted characteristic is first used, and may show a prompt. The terminal needs Bluetooth permission, and without it the first scan hangs silently; `band.py` checks for that. Device addresses are per-Mac UUIDs.
- Linux: needs BlueZ and an adapter (untested by this project). whoop-vault's working order is: agent `NoInputNoOutput`, keep `scan on` running, then `trust`, `connect`, `pair`. DISPUTED minimum BlueZ version: 5.66 or 5.85.
