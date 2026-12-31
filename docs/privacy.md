# Privacy

Tether keeps your data on your own computer. There is no account, and the project runs no server that receives anything. Nobody else gets your data unless you set that up yourself.

This page covers Tether on a Mac, and with Docker on a computer or server of your own.

## What is read from the band

- Heart rate and the time between beats
- Skin temperature and blood oxygen
- Movement, steps and whether you are asleep
- Events, such as charging, battery level, and putting the band on or taking it off
- The band's serial number, firmware version and diagnostic messages

From these, Tether works out your sleep, workouts and other numbers. The Mac installer also asks for your time zone and, if you like, your age. It uses the age once, to estimate your maximum heart rate, and stores only that estimate.

## Where it is kept

On a Mac:

| What | Where |
| --- | --- |
| Recordings from the band, the database, settings and passwords | `~/Library/Application Support/tether` |
| Logs | `~/Library/Logs/tether` |

With Docker, the recordings are in `captures/` and the database is in a Docker volume.

- Data stays until you delete it.
- Tether does not encrypt it. On a Mac, FileVault encrypts the whole disk.
- Your own backups, such as Time Machine, may include it.
- If you turn on `tether-mac backup`, the folder you choose gets an encrypted copy of the recordings, your time zone, your estimated maximum heart rate, and whether you still use the WHOOP app. The names of the files show when the band was read. Only your recovery words open it, unless you had them put in the folder too. If you turned backups on in the app, the words are also in your Mac's keychain. If the folder is in iCloud Drive or another cloud, that company stores the encrypted files.
- The pages have no login. Only programs on the same computer can open them, but that includes other accounts on it.

## What goes over the internet

Tether's own pages load nothing from other sites, and there are no usage statistics or crash reports. These connections are made:

| When | To | What is sent |
| --- | --- | --- |
| You install or update | GitHub, Homebrew, the Python package index and grafana.com | Ordinary download requests. Homebrew also collects [its own statistics](https://docs.brew.sh/Analytics), which `brew analytics off` stops. |
| You run `tether-mac update` | GitHub | A request for the newest version |
| You turn on backups | Homebrew | An ordinary download of `age`, which encrypts them |
| You back up to a cloud folder | That company, through its own app | The encrypted files |
| You open a link | That site | An ordinary web request |

These sites see your internet address, as any site does. None of them gets data from your band that it can read.

Grafana, which draws the dashboards, can contact its maker for statistics, updates, plugins and news. Tether turns those off. If you sign in to Grafana as its administrator and browse its plugins, it contacts grafana.com.

### If you turn these on

They are off unless you set them up:

- **Phone notifications** go through the [ntfy](https://ntfy.sh) server you choose. They say when the band was last read, when data is missing or what went wrong. They hold no heart rate, sleep or other measurements.
- **Opening Tether from outside** through a Cloudflare Tunnel sends the pages through Cloudflare ([deployment](deployment.md)).
- **Copying recordings to your own server** sends them there over SSH ([band](band.md)).
- **Apple Health export** gives your iPhone the last nights' sleep times, resting heart rate, breathing rate and blood oxygen ([Apple Health](apple-health.md)).

## What is sent to the band

The app can only:

- ask for the band's battery, clock, firmware version and stored history;
- confirm each part of the history once it is saved, which moves the band's sync position;
- put that position back, if you still use the WHOOP app, or move it back once if you ask for older nights;
- set the band's clock, if it is wrong.

Everything else is refused, because other commands could change the band's settings or damage it. The code also has experimental firmware tools for the terminal ([firmware](firmware.md)). The app never uses them.

## WHOOP

Tether does not contact WHOOP. Reading the band does affect the WHOOP app:

- The band can be paired with one device, so reading it unpairs your phone.
- History that Tether has read does not reach WHOOP, unless you said that you still use the WHOOP app. Tether then puts the sync position back.

What WHOOP already has stays with WHOOP. Ask them to delete it.

## Deleting your data

On a Mac, run `tether-mac uninstall`, answer that you don't want to keep your data, and type `delete`. This removes Tether, the recordings, the database, the settings and the logs. The Homebrew packages stay, and so does a backup you made: delete its `Tether Backup` folder yourself. The recovery words stay in the keychain, because the backup can't be opened without them. To delete them, remove "Tether recovery words" in the Keychain Access app.

With Docker, `docker compose down --volumes` deletes the database. Then delete `captures/`, and `backups/` if you made any.

The band keeps its own copy of about three weeks until it records over it.

## Questions

Open an issue on [GitHub](https://github.com/vmenon04/tether/issues). Issues are public, so don't attach recordings or logs.
