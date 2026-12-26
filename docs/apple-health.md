# Apple Health

Apple Health has no server API: only an app on the phone can write to it. A Shortcuts automation on the iPhone fetches last night's values from Tether each morning and writes them with **Log Health Sample**.

## What is written

`GET /api/health-export?after=2026-12-22` returns every finished night after that date, oldest first. The Shortcut keeps the date of the last night it wrote, so a night drained late is still written, and running it again writes nothing twice. Without a date it returns only the latest night.

```json
{
  "nights": [
    {
      "night": "2026-12-23",
      "sleep_start": "2026-12-22T23:40:00-05:00",
      "sleep_end": "2026-12-23T07:05:29-05:00",
      "resting_heart_rate": 50.0,
      "respiratory_rate": 13.9,
      "blood_oxygen": 96.1
    }
  ]
}
```

A night is finished once the band has recorded for an hour after the end of sleep. A drain before that leaves it for the next one.

A value is `null` when the night has none. Left out on purpose:

- HRV: Health's HRV type is SDNN; Tether's is RMSSD.
- Recovery, Strain and activity: Health has no type for them.
- Steps: the phone counts its own.

## Access

The phone passes Cloudflare Access with a service token, allowed on this one path only:

1. Zero Trust → Access → Service credentials → Service Tokens: create `tether-health`. The secret is shown once.
2. Zero Trust → Access → Applications: add a self-hosted application for `tether.vasumenon.com/api/health-export`, with one policy, action **Service Auth**, including the service token `tether-health`. The more specific path takes precedence over the Tether application, so the token opens nothing else.

To stop the export, revoke the token.

## The Shortcut

Make a shortcut named **Tether to Health**. It keeps its date in `tether-last-night.txt`, in the Shortcuts folder of iCloud Drive.

1. **Get File** `tether-last-night.txt` from the Shortcuts folder, with **Error If Not Found** off.
2. **Get Contents of URL** `https://tether.vasumenon.com/api/health-export?after=` followed by the file's text, with headers `CF-Access-Client-Id` and `CF-Access-Client-Secret` set to the token's values.
3. **Get Dictionary Value** `nights`, then **Repeat with Each** item:
   1. **Log Health Sample** Sleep, Asleep, from `sleep_start` to `sleep_end`.
   2. **Log Health Sample** Resting Heart Rate, Respiratory Rate and Blood Oxygen, each dated `sleep_end` and inside an **If** the value has any value.
   3. **Save File** the item's `night` to `tether-last-night.txt`, with **Ask Where to Save** off and **Overwrite If File Exists** on.

Then Shortcuts → Automation → Time of Day, daily, **Run Immediately**, running that shortcut. The time doesn't matter much: a night not ready yet is written by the next run.

If a run stops partway through a night, the next one writes that night again; delete the extra samples in Health. To write a night again on purpose, put the date before it in the file.
