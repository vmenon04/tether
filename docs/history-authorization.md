# When the band withholds history

Since mid-December 2026 the band accepts every history request and then sends nothing. This page records what is known about why, from this band's own logs and public reports, and what can be done without changing its firmware or getting around its authorization. Everything here was found by reading captures already on disk; nothing was sent to the band to find it.

Labels: **observed** means seen on this band (WHOOP 5.0, hardware WG50_r45, firmware 50.44.1.0). **Reported** means other people's public reports, which this project has not checked. **Hypothesis** means it fits what we see but has not been tested.

`band.py authorization captures/*` prints the evidence below from your own captures. `band.py report captures/<run>` diagnoses one session.

## How a history transfer works

The commands this project sends, all on the allowlist in `src/tether/ble/commands.py`:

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
| Live heart rate (`0x2A37`) still works | Not tested since the change | Yes, on locked bands, with no token |
| History served again after a valid certificate | Not tested | One report, one band |
| Trigger | Not the counter running out (see above) | Disputed: some bands on 50.43.2.0 without a membership still served history |
| `Lock state determined`, `hello_lock_timeout_100ms` | Logged on 50.44.1.0 | Not mentioned |

## Does the band show why, read-only? (observed)

Not through anything this project can read now:

- **`GET_HELLO`.** Every byte outside the battery, clock and identity fields, including `prep_status` (offset 103) and the state bytes noop names (offsets 5, 83, 87), is identical before and after the change. noop documents `prep_status` as identity-block flags, not authorization.
- **`GET_DATA_RANGE`.** No field changed at the transition except the pointers.
- **Live events.** Only battery levels.
- **The console.** It logs the state, but its logs arrive inside history, so none arrive while history is withheld.
- **Memfault (`fd4b0007`).** It is the only channel that still reports current state. It has not been decoded.

Two candidates were not tried: decoding the Memfault messages, which needs no new command, and reading `hello_lock_timeout_100ms`'s value with command 121 (next section), which is not on the allowlist.

**Hypothesis**, untested: firmware 50.44 locks history once some time passes without the official app, using `hello_lock_timeout_100ms`. This fits the timing but rests on a key name and a gap of four to six days.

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

`tether.ble.config_read` parses these replies. 121 is still not in `ALLOWED`. The owner approved one supervised read on 15 December 2026, so `build_config_read` can build exactly one request: `hello_lock_timeout_100ms`, revision 1. Any other key is refused, and nothing builds 115 to 120 or 128. `band.py config --key hello_lock_timeout_100ms --memfault` sends it, with hello and the history range read before and after.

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

What the value means is **not known**. In the name's unit `0` is zero milliseconds, but nothing documents whether 0 means "no timeout", "lock at once", or "feature off", nor whether the official app set it. One reading of one key on one band shows the format and the current value, not why history is withheld. It neither confirms nor rules out the hypothesis above.

## Is the stored history intact? (observed, partly)

What the band reports is consistent with nothing being lost, but nothing can be read back to prove it:

- Trim has stayed at page 42064 since the 11 December 15:39 drain. Nothing has been acknowledged or released since.
- The write head keeps rising, about 210 pages an hour. The band's record estimate has risen by about one record a second since the clock was set, so it is storing a record each second again.
- This project moves trim only with command 23: the acknowledgement that echoes the band's own token, and the owner-approved restore and re-read. No drain has sent either since 11 December, because no chunk has arrived.

At the current rate **the write head reaches trim around 8 January 2027**, when the ring is full. What the band does then (stop, overwrite the oldest, or something else) is not known. Data from 10 December 06:27 to 14 December 10:29 was never recorded, because the clock was invalid.

## Recovery options

Ruled out, because they modify firmware or get around authorization:

- **Downgrading the firmware.** An unofficial 50.41.1.0 image is reported to restore history. It is a firmware write (`NEVER`), from an unverified image, and could make the band unusable.
- **Sending the certificate or lock commands (155–159).** These are WHOOP's authorization path. The certificate is signed by WHOOP and bound to the band.
- **Moving trim or the read pointer.** `FORCE_TRIM` and `SET_READ_POINTER` can lose data, and would not authorize anything.
- **Clock tricks**, such as setting the clock back to make a certificate look valid.
- **The official WHOOP app.** This project does not reconnect the band to it, even once. That is the owner's decision: the membership has ended, and reconnecting could lock the band further.

Still open:

- **Keep watching, read-only.** Every drain records a full diagnosis. If the band starts serving history again, the next drain records it, and acknowledges it only as each chunk reaches disk.
- **Live heart rate.** The standard heart-rate service (`0x2A37`) is reported to keep working on locked bands without a token. It gives heart rate and R-R intervals only while connected, so it needs a collector that stays connected. The other nightly metrics would not be available.
- **Decode Memfault** (no new command). `hello_lock_timeout_100ms` has been read once: its value is `0`, meaning unknown (see above).
- **The deadline.** If history is to be read at all, it has to be before the ring fills, around 8 January 2027.
