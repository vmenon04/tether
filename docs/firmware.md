# Firmware images (experimental)

Tether can look inside a firmware image file without touching the band, and, separately, stage an image on the band and install it. Installing firmware this way is not something WHOOP supports. It is irreversible from the Mac and can leave the band unusable. It was built for one owner's decision about their own band, described in [When the band withheld history](history-authorization.md), and is not a recommendation to anyone else.

Image files (`*.zbin`) are git-ignored and never committed.

## Offline inspection

These read a file on disk and never talk to the band:

```sh
uv run tether firmware inspect IMAGE          # hash, container type, version strings, known markers
uv run tether firmware compare OLDER NEWER    # strings found in only one of two images
uv run tether firmware stage-plan IMAGE       # the frames a staging run would build, as JSON
```

A string found in an image shows that the text is in the file, not that the code behind it runs. Nothing here decrypts or verifies WHOOP's container format.

`stage-plan` numbers its frames from 0. A live run uses the session's own sequence numbers, so its frames differ from the plan in that byte.

## Staging on the band

`scripts/band.py firmware-stage --image IMAGE` writes the image into the band's flash as a staged image, then asks the band to verify it. It installs nothing. In order, it:

1. Reads and plans the image, prints its size and SHA-256, and asks you to type `stage`. Anything else stops it before Bluetooth is used.
2. Connects and reads the band's hello. Below 50% battery it stops: a flash that loses power can brick the band.
3. Reads the history range and warns if pages are unsynced. Staging overwrites flash with no documented bound, so drain first.
4. Sends start-load (command 142), every chunk as load-data (143, 128 bytes each by default, `--chunk` 1 to 255), then verify (83).

Any reply that is not SUCCESS, or no reply, stops it there. It never retries mid-transfer; a dropped link means starting over. A verify SUCCESS means the band accepted and checksummed the image, not that the image would run.

Exit codes: 0 verified, or declined at the first prompt; 2 the image could not be read or planned, 3 no connection, 4 no hello or battery too low, 5 staging or verify failed.

## Installing

With `--commit`, and only after a verify SUCCESS in the same session, it then:

1. Checks the battery is at least 80%.
2. Asks you to type `commit and downgrade`. The staging word does not work here.
3. Sends the install (144) once, and reports the band's reply. Let the band reboot, then read its firmware version with `status`. Never resend a commit blindly.

Without `--commit`, or if either check fails, the image stays staged and nothing is installed. While `--commit` is given, the first warning still says the commit is never sent; that text predates `--commit` and is tracked in [#81](https://github.com/vmenon04/tether/issues/81).

## In the code

Staging and the install are the only firmware commands Tether can send. None of the four is on the command allowlist, so `build_allowed` refuses them. Each has its own builder in `band/commands.py`, and `band/firmware_live.py` is the only module that sends them: staging through `StagingLink`, the install through `CommitLink`, which only the confirmed install path creates. The everyday `Session` used by `status`, `peek` and `drain` has no firmware methods, and `tests/test_architecture.py` checks that.

## On this band

On 16 December 2026, on firmware 50.44.1.0, the owner staged and verified an official WHOOP 50.41.1.0 image (9,005 chunks, verify SUCCESS in 573 s), and later that evening installed it. The band rebooted on 50.41.1.0 with its clock and stored history intact, and on 17 December a full drain recovered the history 50.44.1.0 had withheld. One band and one downgrade prove little about any other. An upgrade could bring the withholding back, so the band is not upgraded casually.
