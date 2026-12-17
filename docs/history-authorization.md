# When the band withheld history (resolved)

**Resolved on 17 December 2026 by a firmware downgrade.** From mid-December 2026 the band, on firmware 50.44.1.0, accepted every history request and then sent nothing. On 16 December the owner downgraded it to firmware 50.41.1.0 (see [Recovery options](#recovery-options)); on 17 December it served history normally again, and a full drain recovered everything it still held — 215,041 one-per-second records spanning 14 December 10:52 to 17 December 00:11, plus 7,040 optical records, with the band reporting `HISTORY_COMPLETE` and the storage ring caught up to the write head, nothing pending. So the stored history was intact, and firmware 50.41.1.0 serves it without a new WHOOP-signed certificate. **Why 50.44.1.0 withheld it is still not known.** An authorization check that 50.44.1.0 has and 50.41.1.0 does not would look exactly like this, so the downgrade neither proves nor rules out that explanation, and going back to 50.44.1.0 or later could bring the withholding back. The only data genuinely lost is 10 December 06:27 to 14 December 10:29, which the band never recorded because its clock was invalid (see [band.md](band.md)).

The rest of this page is the investigation as it stood before the downgrade: what this band's own logs and public reports showed, and the authorization-lock hypothesis they pointed to, which remains untested. It is kept as the record of how the problem looked and how it was reasoned through. Everything in it was found by reading captures already on disk; nothing was sent to the band to find it.

Labels: **observed** means seen on this band (WHOOP 5.0, hardware WG50_r45, firmware 50.44.1.0). **Reported** means other people's public reports, which this project has not checked. **Hypothesis** means it fit what we saw but had not yet been tested.

`band.py authorization captures/*` prints the evidence below from your own captures. `band.py report captures/<run>` diagnoses one session.

## How a history transfer works

The commands this project sends, all on the allowlist in `src/tether/band/commands.py`:

1. `GET_HELLO` (145) and `GET_DATA_RANGE` (34) read the band's state and its storage ring: read, write and trim pages, and a record estimate.
2. `SEND_HISTORICAL_DATA` (22) asks for history. The band replies SUCCESS.
3. The band then sends `HISTORY_START`, data records, events and console logs on the data characteristic, and `HISTORY_END` with a token.
4. `HISTORICAL_DATA_RESULT` (23), echoing that token, acknowledges the chunk, and the band moves trim past it. The band repeats steps 3 and 4 until `HISTORY_COMPLETE`.
5. `ABORT_HISTORICAL_TRANSMITS` (20) stops a transfer that isn't finishing.

When history is withheld, step 2 still answers SUCCESS. Step 3 never happens: no `HISTORY_START`, no records, events or console logs. Trim stays where it was. `diagnostics.json` reports this as `outcome: accepted_but_no_transfer_started` with `transfer_stall.verdict: withheld_with_history_pending`.

## The authorization state, from the band's console log (observed)

The band logs its authorization state in its console, which arrives inside history. Across the captures from 12 November to 11 December:

- **Loading a certificate.** On 25 November the band logged `load cert successful` twice, then `verify cert successful … counter - 3888000`, `process certificate successful … counter - 3888000`, and `Lock status updated to UNLOCKED.`. That is the official app's certificate commands (155–158). This project has those commands in `NEVER` and does not send them. 3,888,000 seconds is 45 days.
- **Counting down.** At every boot the band logs `Flash: certificate counter at boot: <seconds> sec, recovered: 1`. Between boots the counter falls by the time that passed, to within seconds. There were 24 boots in that period; boots 14 and 21 show a fresh certificate shortly before them.
- **Checking it.** At the end of each session the band logs `BLE: Stored certificate is valid`. The last one we can see was on 11 December at 06:19.
- **Firmware 50.44.1.0** (installed 2 December) also logs `BLE_CMD: Lock state determined` at boot. Version 50.43.2.0 did not.
- **The configuration key lists changed with it.** The official app's hourly exchange makes the band log each key's index and name (`Send persistent config key, index i: name`), never a value. Every complete list in the captures is one of these:

  | | 50.43.2.0 (last 3 Dec 04:34 UTC) | 50.44.1.0 (first 3 Dec 06:14 UTC) |
  |---|---|---|
  | Device keys | 8, indexes 0–7 | 9: adds index 8, `hello_lock_timeout_100ms` |
  | Feature flags | 19, including index 15, `ir_hw_switching` | 20: drops `ir_hw_switching`, adds index 25, `spo2_group_add`, and index 26, `spo2_group_remove` |

  Every other name and index is the same in both. The value of `hello_lock_timeout_100ms` is never logged.
- **The last contact from the official app** was on 7 December at 10:45, when its hourly configuration-key exchange stopped.

The last counter reading, at boot 24 on 10 December, was 3,258,429 seconds. At the rate it has always fallen, **it reaches zero on 16 January 2027**. So the counter had not run out when history stopped.

## When it stopped (observed)

| Period | What a history request got |
|---|---|
| To 10 Dec 12:06 | Data records |
| 10 Dec 16:39 to 11 Dec 15:39 | A full transfer with no data records. The flat battery had reset the clock, and the band stored nothing until it was set. |
| From 13 Dec 12:05 | Nothing at all: accepted, then silence. Unchanged after the clock was set on 14 December. |

The change came between 11 December 15:39 and 13 December 12:05. No capture exists from 12 December. That is after the WHOOP membership ended (11 December), four to six days after the official app's last contact, and before the clock was set. The console logs that would show the moment are stored in the history the band is withholding.

## Firmware 50.44.1.0 compared with public reports

| | This band (observed) | Public reports |
|---|---|---|
| Request accepted, nothing sent | Yes, since 13 Dec | Yes, firmware 50.43.x, several users without a membership (OpenStrap/edge#673, ryanbr/noop#2890) |
| Certificate mechanism | Commands 155–158 through the official app, a 45-day counter | Same counter value; the certificate is described as a signed token from WHOOP's service, bound to the band, pushed about weekly |
| Live heart rate (`0x2A37`) still works | Yes (15 Dec, 2 minutes, no command sent): one reading a second, R-R as patchy by day as before the change | Yes, on locked bands, with no token |
| History served again after a valid certificate | Not tested | One report, one band |
| Trigger | Not the counter running out (see above) | Disputed: some bands on 50.43.2.0 without a membership still served history |
| `Lock state determined`, `hello_lock_timeout_100ms` | Logged on 50.44.1.0 | Not mentioned |

## Does the band show why, read-only? (observed)

Not through anything this project can read now:

- **`GET_HELLO`.** Every byte outside the battery, clock and identity fields, including `prep_status` (offset 103) and the state bytes noop names (offsets 5, 83, 87), is identical before and after the change. noop documents `prep_status` as identity-block flags, not authorization.
- **`GET_DATA_RANGE`.** No field changed at the transition except the pointers.
- **Live events.** Only battery levels.
- **The console.** It logs the state, but its logs arrive inside history, so none arrive while history is withheld.
- **Memfault (`fd4b0007`).** It is the only channel that still reports current state. Decoded on 15 December (`tether.protocol.memfault`): the payloads are standard Memfault SDK chunks, and all three messages pass the SDK's CRC. They hold one reboot event and two hourly heartbeats (next sections). None of them names a lock or authorization state. The heartbeats carry 117 metrics whose names are defined in WHOOP's firmware, so they stay numbers.

Both candidates have since been tried: the Memfault messages are decoded (above), and `hello_lock_timeout_100ms` has been read with command 121 (next section).

**Hypothesis**, untested: firmware 50.44 locks history once some time passes without the official app, using `hello_lock_timeout_100ms`. This fits the timing but rests on a key name and a gap of four to six days. The key's value, read on 15 December, makes this unlikely; see [How confident we are](#how-confident-we-are-15-december).

## Reading one configuration value: command 121

An earlier version of this page said commands 115 and 116 read configuration keys. That was wrong. In the vendored schema and in noop, 115 and 116 (and 117 and 118 for feature flags) list key **names** only, never values, and move a cursor shared between requests. The value of one key is read with **121, `GET_DEVICE_CONFIG_VALUE`**; 128, `GET_FF_VALUE`, does the same for a feature flag. 119 and 120 set values and are in `NEVER`.

The format of 121, as ryanbr/noop documents it (`PROTOCOL_CONFIGURATION.md`) for firmware **50.42.1.0**. Nothing here is confirmed on 50.44.1.0:

| | Bytes |
|---|---|
| Request body | revision `1`, then the key: 32 bytes, at most 31 ASCII characters and a NUL, zero-filled |
| Reply body | always 65 bytes, failures included: revision, the key echoed in 32 bytes, the value in 32 bytes of NUL-padded ASCII |

| Reply | Meaning (noop) |
|---|---|
| Result 1, a non-zero value | The value, as ASCII: `0`, `1`, `2`, an unsigned decimal, or one with one decimal place. Its meaning depends on the key. |
| Result 1, an all-zero value | A storage-slot read failure or a fallback, not a confirmed value |
| Result 0, the key echoed, an all-zero value | Unknown key, or the value could not be read or formatted |
| Result 0, 64 zero bytes after the revision | Unsupported request revision |

noop counts a value only with result 1 and an echoed key that matches the one asked for, and warns that a timeout proves nothing. It does not say whether 121 answers PENDING first, as hello and the range do, nor does it call 121 read-only: "supported" there means the band recognised the command. No console line shows the official app ever sending 121.

`tether.protocol.config_read` parses these replies. 121 is still not in `ALLOWED`. The owner approved one supervised read on 15 December 2026, so `build_config_read` can build exactly one request: `hello_lock_timeout_100ms`, revision 1. Any other key is refused, and nothing builds 115 to 120 or 128. `band.py config --key hello_lock_timeout_100ms --memfault` sends it, with hello and the history range read before and after.

**On 50.44.1.0 (observed, 15 December 2026, one read):**

| | Result |
|---|---|
| Replies | One, `SUCCESS`, 38 ms after the request. No PENDING reply first. |
| Body | 67 bytes: the documented 65 and two bytes of framing padding |
| Revision | 1 |
| Key echo | `hello_lock_timeout_100ms`, NUL-padded |
| Value | ASCII `0` (byte `0x30`), NUL-padded. A real value, not the zero-filled failure |
| Before and after | The history range was identical (trim 42064, write 52681). Hello changed only in its clock bytes (6, and the fraction of a second at 10–11). No Memfault notification and no event arrived. |

So the documented 50.42.1.0 layout holds on 50.44.1.0 for this key, and the read changed nothing the band reports.

What the value means is **not known**. In the name's unit `0` is zero milliseconds, but nothing documents whether 0 means "no timeout", "lock at once", or "feature off", nor whether the official app set it. One reading of one key on one band shows the format and the current value, not why history is withheld. What it does to the hypothesis above is set out in the next section.

## How the findings line up (observed)

All times are local. Every console line comes from history that has already been received, so the console stops at 11 December 06:19.

| When | Seen | Source |
|---|---|---|
| 25 Nov 23:27 | Certificate loaded (counter 3,888,000 s), `Lock status updated to UNLOCKED` | Console, boot 17 |
| 30 Nov 10:20 | `Command Start Firmware Load (0x8E)`: the official app starts the update | Console, boot 20 |
| 2 Dec 23:46 | Boot 21, the first on 50.44.1.0: `Stored certificate is valid`, then `Lock state determined`, 3.0 s after boot | Console |
| 3 Dec 01:05 | Boot 22: `Lock state determined` at 3.0 s | Console |
| 3 Dec 01:14 | The app's key-name exchange lists 9 keys for the first time, index 8 `hello_lock_timeout_100ms` | Console |
| 7 Dec 10:45 | Last exchange and last `Stored certificate is valid` while the app was in contact | Console |
| 7 Dec 10:47 | Boot 23 (our drain). The line that would hold the lock state is cut off mid-fragment | Console |
| 7 to 10 Dec | Drains receive records normally, three days after the app's last contact | Captures |
| 10 Dec 06:27 | Boot 24 after the flat battery. Clock at 2000-01-01; the lock-state line is again cut off | Console |
| 10 Dec 16:39 to 11 Dec 15:39 | Transfers start but hold no records (the clock is invalid) | Captures |
| 11 Dec 06:19 | Last `Stored certificate is valid` we can see; the console ends here | Console |
| 11 Dec, between 11:10 and 15:39 | The band's 2000-era clock falls back **exactly one day** (86,400 s), around its 2000-01-02 rollover. It runs evenly before and after | Hello, every capture |
| 11 Dec | WHOOP membership ends | Owner |
| 11 Dec 15:39 to 13 Dec 12:05 | **History stops being served.** No capture, no console. The band clock runs evenly through this window, so the band did not lose power | Hello |
| 13 Dec 12:05 onward | Accepted, nothing sent: 12 sessions, unchanged by setting the clock on 14 December | Captures |
| 14 Dec 11:40:47 | **The band reboots.** Memfault reboot event: reason `0x1001`, WHOOP's first custom *expected* reboot reason (not a crash: no coredump saved). Heartbeats follow exactly 1 and 2 hours later, as a heartbeat timer started at boot would. It was 9 seconds before this project's 11:40:56 session connected. | Memfault |
| 14 Dec 11:41 onward | Still accepted, nothing sent, on every session after the reboot | Captures |
| 15 Dec 12:03 | `hello_lock_timeout_100ms` reads `0` | Command 121 |
| 15 Dec 13:29 | Live heart rate streams (`0x2A37`) | `band.py hr` |

What this shows:

- **`Lock state determined` is logged at boot, not when history stops.** It appears on both 50.44.1.0 boots whose log survives (21 and 22), 3 seconds in, next to `Stored certificate is valid`. Transfers worked for a week after those boots. The line names no state, so it shows that 50.44 checks a lock at boot, not what the lock was.
- **The app's absence did not stop transfers at once.** Records arrived for three days after its last contact (7 to 10 December), and transfers still started for a day after that.
- **The value `0` does not fit an app-absence timer.** In its own unit a timeout of 0 would have locked history at 10:45 on 7 December, and it did not. If 0 means "off", this key is not what locked it. Either way, the key's current value does not explain a stop four to six days later.
- **The withholding survives a reboot.** The band rebooted on 14 December at 11:40:47 and refused every request after it. So the state is stored, or re-derived at boot by the same check that logs `Lock state determined`. It is not something held only in memory.
- **The change falls in a window with no evidence from the band.** The console is in the withheld history, and no session ran on 12 December.
- **What the band could have known.** Its only link to WHOOP is the official app, last in contact on 7 December. It had no way to be told that the membership ended on 11 December. If the timing is not chance, the band must decide from something it already held, such as an end date or allowance in the certificate it received around 2 December, or a timer. The 45-day counter is not that timer. A date check needs a valid clock, and the band's clock read 2000 from 10 to 14 December, while the change happened by 13 December. Nothing seen so far shows which, if any, of these it is.

## How confident we are (15 December, updated after decoding Memfault)

> **Overtaken by the 17 December downgrade.** The table below was the state before the firmware was changed. Downgrading to 50.41.1.0 restored transfers, and a full drain recovered the backlog. That rules out a lock that every firmware version obeys. It does not settle the top row: the gate may exist only in newer firmware. The table is kept as it stood.

| Explanation | Confidence | Why |
|---|---|---|
| The firmware is withholding history on purpose (an authorization gate), not failing | **Likely** | Accepted-but-silent on every session since 13 December, the same pattern public reports give for bands whose membership ended. Storage keeps writing, and the command channel keeps answering. It has lasted 2+ days and survived setting the clock. There is no direct log line for it. |
| The certificate counter ran out | **Ruled out**, as far as the counter goes | 37 days were left at the last reading (10 December). It reaches zero about 16 January 2027. |
| `hello_lock_timeout_100ms` timed out after the app's last contact | **Unlikely** (was: fits the timing) | The value is `0` and transfers carried on for days. Caveats: the value was read once, after the fact. Its meaning is undocumented, and the app may have changed it before 7 December. |
| The flat battery or invalid clock caused it by itself | **Unlikely** | Transfers still started for 33 hours with the invalid clock, and setting the clock changed nothing. An interaction with the change window can't be excluded. |
| A temporary stuck state that a reboot would clear | **Unlikely** (was: unknown) | Memfault shows an expected reboot on 14 December at 11:40:47, and history was still withheld afterwards |
| The official firmware update by itself | **Unlikely** | 50.44.1.0 served history for a week after it was installed |
| Absence of the official app by itself, at once | **Ruled out** | History was served for three days after its last contact |
| What triggered it on 11 to 13 December | **Not known** | The only record of that moment is the console inside the withheld history |

## What evidence is missing

Each of these could change the picture. None is available from the captures we have.

1. **The band's console between 11 December 06:19 and 13 December 12:05.** It would show the moment and the reason. It is inside the withheld history and arrives only if history is served again.
2. **What `hello_lock_timeout_100ms` means, and its value before 7 December.** No public source documents it. The only reading is from 15 December.
3. **Which state `Lock state determined` recorded at boots 23 and 24.** Those lines are cut off in the captures, and the line names no state anyway.
4. **What WHOOP's custom reboot reason `0x1001` and its 117 heartbeat metrics are called.** The names are in WHOOP's firmware, not in the Memfault SDK.
5. **What the certificate contains.** It is signed by WHOOP and was loaded by the official app. This project has never read it, and reading or sending certificates is in `NEVER`.
6. **Why the band's clock fell back a day on 11 December.** It may be unrelated: it happened while the clock was invalid, before transfers stopped starting.

Answered since this list was first written: the band has rebooted since 13 December (14 December 11:40:47, from Memfault). The Memfault messages are decoded. Live heart rate still streams.

Item 1 needs the history to be served again. The others need sources that do not exist publicly, or commands this project does not send.

## Was the stored history intact? (resolved — yes)

Before the downgrade, what the band reported was consistent with nothing being lost, but nothing could be read back to prove it. **The downgrade proved it.** On 17 December a full drain served every page from trim to the write head — 215,041 one-per-second records and 7,040 optical records, the band reporting `HISTORY_COMPLETE` with nothing left pending. So the roughly 2.5 days held back since 14 December were all intact, and are now recovered and imported.

As it stood on 15 December, before that was known:

- Trim had stayed at page 42064 since the 11 December 15:39 drain. Nothing had been acknowledged or released since.
- The write head kept rising, about 244 pages an hour since the clock was set (14 December 10:33 to 15 December 12:03). The band's record estimate rose by about one record a second, so it was storing a record each second again.
- This project moves trim only with command 23: the acknowledgement that echoes the band's own token, and the owner-approved restore and re-read. No drain sent either between 11 and 17 December, because no chunk arrived.

The earlier worry — that the write head would reach trim and the ring fill around 4 to 5 January 2027 before the lock lifted — no longer applies: the backlog was drained on 17 December, well before then. Data from 10 December 06:27 to 14 December 10:29 was never recorded, because the clock was invalid; that stretch is genuinely gone, not recoverable from the band.

## Recovery options

**What resolved it, on 16–17 December 2026.** The owner downgraded the band to firmware 50.41.1.0, an official WHOOP image, taken from WHOOP's own update channel. Installing it this way, without WHOOP's app, is not something WHOOP supports. It is a firmware write, which Tether otherwise never sends, of an encrypted image that cannot be checked offline, and it can make the band unusable if the older firmware will not boot. The risk was real and the choice was the owner's, on their own single-user device. On this band it installed without bricking, kept the clock and the stored history ring intact, and transfers worked again immediately: the next day's full drain pulled the whole backlog. Tether gates this behind staged, verified, owner-confirmed steps (`band.py firmware-stage`, then `--commit` with a second typed confirmation); it is never something the tool does on its own, and it is not a recommendation to anyone else.

Still ruled out, because they get around WHOOP's authorization rather than change the firmware:

- **Sending the certificate or lock commands (155–159).** These are WHOOP's authorization path. The certificate is signed by WHOOP and bound to the band.
- **Moving trim or the read pointer.** `FORCE_TRIM` and `SET_READ_POINTER` can lose data, and would not authorize anything.
- **Clock tricks**, such as setting the clock back to make a certificate look valid.
- **The official WHOOP app.** This project does not reconnect the band to it, even once. That is the owner's decision: the membership has ended, and reconnecting could lock the band further.

Also relevant, independent of history:

- **Live heart rate.** The standard heart-rate service (`0x2A37`) keeps working with no token, on a locked band or an unlocked one. It gives heart rate and R-R intervals only while connected, so it needs a collector that stays connected; the other nightly metrics are not on that service.
- **Keep the battery charged.** If it runs flat the clock resets and the band stores nothing until the clock is set — that is exactly how 10 to 14 December was lost. The battery fell about 7 points a day while idle in mid-December.
