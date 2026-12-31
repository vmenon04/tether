# Backups on a Mac

Status: proposal, 2026-12-31. Nothing is built.

The band keeps about three weeks of history. Everything older exists only on the Mac, so a lost or broken Mac loses it. Tether will copy each recording, encrypted, to a folder the person chooses. With ten recovery words, another Mac can get everything back.

## What the person sees

### Turning it on

After the first night, and later from the dropdown, the app offers **Keep your nights safe**. It is optional and takes two clicks.

1. **Where?** iCloud Drive is chosen already if the Mac uses it. The others are a connected disk or any folder. Tether warns if the folder is on the Mac's own disk and isn't synced. **Back up** starts the backup straight away.
2. **Your recovery words.** Ten ordinary words and one main button, **Send to my iPhone**, or **Save as PDF** on a Mac without AirDrop. They can be printed or copied too. Nothing has to be typed.

The PDF is a **recovery card**: the words, a QR code that holds them, and what to do with it.

Tether also keeps the words on the Mac, in a file only its owner can read. **Show** in the Backup window brings them back at any time, after Touch ID or the Mac's password. So nobody has to get this right the first time. If the words were never saved anywhere, the dropdown says so on one day a week, for four weeks.

**Skip** asks what to do instead: be reminded in a week, or keep the words with the backup, for people who would lose them. Tether then puts the words in the backup folder. Restoring needs nothing else, but the lock no longer protects anything from someone who can open that folder. The app says this in one sentence before it does it.

### Every day

Nothing. Each recording is copied after the band has been read. The Backup window, behind the "…" in the dropdown, shows how it went, where the backups are, and the words. The dropdown itself mentions backups only when something is needed.

| Problem | Message |
| --- | --- |
| No backup for 3 days, and there is something to copy | "Not backed up since Monday. Is the disk connected?" |
| The folder is gone | "The backup folder can't be found." Button: Choose a folder |
| No space | "The backup folder is full." |

### Getting it back

On a new Mac, install Tether and choose **Restore from a backup** on the first setup screen. Tether looks in iCloud Drive and on connected disks by itself, and says what it found: "71 recordings, from 12 November to 21 December".

Then drop the recovery card on the window, or type the words. Each word is completed after a few letters and checked against the list, so a typing mistake shows at once. If the words were kept with the backup, this step is left out. Then the setup goes on with pairing the band.

Tether copies the recordings back, computes the nights again and carries on backing up to the same folder. Then pair the band.

`tether-mac restore <folder>` does the same in Terminal. Restoring onto a Mac that has recordings adds what is missing, replaces nothing and leaves its settings alone. A damaged file is named and left out, and the rest still comes back.

### Losing the words

While the Mac works, nothing is lost: it can show them again.

If the Mac and the words are both lost, the data is gone. The words screen says what they are for, and the card says to keep it away from the Mac.

## What is copied

- **Every recording** in `captures/`. The database is computed from these, so it isn't copied.
- **The settings that change the results:** time zone, estimated maximum heart rate, and whether the WHOOP app is still used. Not the passwords, which every install makes for itself.

```text
Tether Backup/
  README.txt                     what this is, and how to open it without Tether
  <first characters of the public key>/
    key.age                      the key, locked with the recovery words
    settings.json.age
    captures/
      20261221-202413-drain.tar.gz.age
```

Each recording becomes one file, which is written once and never changed. That suits cloud folders, which handle a changing file badly. Tether never deletes from the backup, so a fault on the Mac can't empty it.

A recording is copied once no drain is writing it. It is encrypted into a temporary file on the Mac, copied under a temporary name, read back and compared, and only then given its real name. A half-copied file is never taken for a backup.

Anyone who can see the folder can read the file names, so when the band was read, and the sizes. They can't read anything inside.

## Encryption

[age](https://github.com/FiloSottile/age), a small and widely used tool for encrypting files. Homebrew installs it when backups are turned on.

age works with a pair of keys: one encrypts, the other opens. Daily backups need only the first. The second is in the backup folder as `key.age`, locked with the recovery words. The words are picked at random from a list of 2,048, which is how age makes its own passphrases, and are far beyond guessing.

Keeping the words on the Mac gives little away: the same Mac holds the recordings themselves, not encrypted by Tether. The encryption is for the copy that leaves the Mac.

If Tether no longer exists, two commands still open a backup. The first asks for the words, with hyphens between them:

```sh
age -d -i key.age 20261221-202413-drain.tar.gz.age > recording.tar.gz
tar -xzf recording.tar.gz
```

| Alternative | Why not |
| --- | --- |
| A password the person picks | People pick weak ones, or one they use elsewhere. |
| Show the key itself | It is 74 random characters. Nobody can type that without mistakes. |
| Save the words to iCloud Keychain, so they appear on the phone | The best answer, but Apple's [newer keychain](https://developer.apple.com/documentation/technotes/tn3137-on-mac-keychains) needs an app with entitlements, which most likely means the $99 a year developer programme. Worth another look if Tether joins it. |
| restic | A good backup program, but its password has to stay on the Mac, and its folder can't be opened without restic. |
| An encrypted disk image | Built into macOS, but it changes all the time, and a sync that stops half-way can damage it. |
| Only recommend Time Machine | Fine where it is used. Many people don't, and it isn't in the cloud. |

## How it runs

`tether-mac backup` does the work, with Python's standard library and `age`.

| Command | |
| --- | --- |
| `tether-mac backup on <folder>` | Makes the key, shows the words, and makes the first backup. With `--keep-words`, the words go in the folder too |
| `tether-mac backup` | Copies what is new |
| `tether-mac backup status` | Where backups go, and how the last one went |
| `tether-mac backup off` | Stops. The backups made so far stay |

`tether-mac backup words` shows the words again. The app asks for Touch ID or the Mac's password first. That is against a glance, not against a program running as the same person, which could read the recordings themselves.

The app starts it after each drain and once a day, so macOS asks for access to the folder in Tether's name. `backup-config.json` says where backups go, and `backup-state.json` how the last one went, for the app. It uses its own lock and doesn't touch the band.

A drain that is due goes ahead during a backup. An update waits for a backup to finish, as it does for a drain.

## Tested

On 2026-12-31, on macOS 14.4.1, with 71 recordings made over 40 days and a temporary key:

| Question | Result |
| --- | --- |
| How big is a backup? | 1.2 GB became 205 MB, a sixth. At 10 GB of recordings a year, that is under 2 GB. |
| How long does it take? | 6 seconds for everything with `tar` and `age` alone, 4 seconds to get it back. `tether-mac backup` took 24 seconds, on a busy Mac, and `tether-mac restore` 7 |
| Does it come back the same? | Yes, every file |
| What about a damaged file, or the wrong key? | Both are refused, even for one missing byte or one changed bit |
| Can ten words lock the key? | Yes, and wrong words are refused |
| Can the app keep the words in the keychain? | Not with a self-signed app. macOS refused the entry to the next version, though it was signed with the same certificate |

## Not tested

- How long it takes to compute a year of nights again.
- Whether macOS asks again for the folder after an update of the app, and on macOS 15.
- A folder whose files iCloud has moved off the Mac to save space. Tether looks only at names and sizes, which should not download them.

## Plan

| # | Pull request | |
| --- | --- | --- |
| 1 | `feat(mac-app): back up recordings, encrypted, to a folder` | `tether-mac backup`, and the settings it needs |
| 2 | `feat(mac-app): restore a backup` | `tether-mac restore`. CI backs up, uninstalls with the data, installs again, restores, and compares |
| 3 | `feat(mac-app): set up backups and restore in the app` | The recovery card too. Screens approved from pictures first |

[Privacy](../privacy.md) and the Mac guide change with the pull request they describe. Docker keeps `scripts/backup.sh`.
