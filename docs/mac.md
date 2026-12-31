# Tether on a Mac

Tether reads your WHOOP 5.0 band over Bluetooth and shows your sleep, HRV and other numbers in the menu bar. It runs on your Mac alone, without Docker or a server.

![Pairing the band, the first night, and the menu-bar window](images/mac.png)

## Before you start

You need:

- a Mac with Apple Silicon and macOS 15 or later
- about 5 GB of free space
- [Homebrew](https://brew.sh)
- a WHOOP 5.0 band. Other WHOOP bands don't work.

Know this first:

- **The band can be paired with one device.** Pairing your Mac unpairs your phone.
- **It may not work with every band.** Tether relies on a protocol that WHOOP doesn't publish. On one band, firmware 50.44.1.0 stopped handing over its history, and the app can't fix that ([what happened](history-authorization.md)).
- **The pages have no login.** Other people with an account on the same Mac can open them in a browser while Tether runs.
- **Recovery and Strain are not WHOOP's.** They use published methods and other scales ([methods](index.md)).

Your data stays on your Mac ([privacy](privacy.md)).

## Install

Paste this into Terminal:

```sh
curl -fsSL https://github.com/vmenon04/tether/releases/latest/download/install_mac.sh | bash
```

It says what it will install and asks before it starts. Then it asks for your time zone, your age (to estimate your maximum heart rate for Strain; you can skip it) and whether you still use the WHOOP app.

When it is done, the Tether icon is in the menu bar and the setup opens. If the install stops part-way, run the same command again.

## Set up your band

1. Say whether you still use the WHOOP app.
2. On your phone, close the WHOOP app and turn Bluetooth off.
3. Press **Start**. If macOS asks, let Tether use Bluetooth.
4. Tap the band firmly, again and again, until its light flashes blue. If macOS asks whether to pair, agree.
5. Choose what to read:
   - **Just what's new** takes about 6 minutes for each day on the band.
   - **Everything it has** takes up to 2½ hours. It includes nights the WHOOP app has already collected.

Keep the band near the Mac while it is read. You can close the window. Your first night appears a minute or two after the reading ends.

The band may record nothing for 10 to 70 minutes after pairing.

## Every day

Click the icon to see last night. **Open Tether** shows the full pages, and **Dashboards** opens every detail in your browser.

Tether opens when you log in. It reads the band about once a day, when the band is near and the Mac is awake. The band holds about three weeks, so a few days away lose nothing.

Some numbers need time: Recovery needs five earlier nights, and Strain for a day appears after the next night.

### If you still use the WHOOP app

Tether reads the band only when you click **Read the band now**. Each time, your phone is unpaired and you have to pair the band again in the WHOOP app. WHOOP still gets all your data. Wait until Tether has finished before you open the WHOOP app.

When you stop using the WHOOP app, click **Set up again** and answer **No, only Tether**, or run `tether-mac whoop-app no`.

## If something goes wrong

Tether shows a message under its icon when it needs you.

| Problem | What to do |
| --- | --- |
| No band found | Turn Bluetooth off on your phone, and bring the band near the Mac. |
| The band is found, but doesn't pair | Keep tapping until the light flashes blue. |
| "This Mac remembers an old pairing" | In System Settings, Bluetooth, choose WHOOP, then Forget This Device. Set up again. |
| "Bluetooth is off for Tether" | Turn it on in System Settings, Privacy & Security, Bluetooth. |
| The band recorded nothing | Its battery may have run out, which resets its clock. Click **Check the clock**. |
| The server isn't running | Click **Restart**, or run `tether-mac stop`, then `tether-mac start`. |

Logs are in `~/Library/Logs/tether`. If you need help, [open an issue](https://github.com/vmenon04/tether/issues). Issues are public, so don't attach logs or recordings.

## Update, stop or remove

If Terminal doesn't know `tether-mac`, use `~/.local/bin/tether-mac`.

| To | Run |
| --- | --- |
| Update | `tether-mac update` |
| Stop until you start it again | `tether-mac stop` |
| Start | `tether-mac start` |
| Remove | `tether-mac uninstall` |

If an update fails, the version you had is put back with its data. Removing Tether asks whether to keep your data. Homebrew's packages stay, and it shows the command that removes them.

Back up your data yourself, for example with Time Machine: the band keeps only about three weeks.

---

Not affiliated with or endorsed by WHOOP. Not a medical device or medical advice.
