# Apple Health

Apple Health has no server API: only an app on the phone can write to it. A Shortcuts automation on the iPhone fetches last night's values from Tether each morning and writes them with **Log Health Sample**.

## What is written

`GET /api/health-export` returns last night, on its wake date only, so a Shortcut run once a day writes each night once. The day after, it returns `{"night": null}`.

```json
{
  "night": "2026-12-23",
  "sleep_start": "2026-12-22T23:40-05:00",
  "sleep_end": "2026-12-23T07:05-05:00",
  "asleep_hours": 7.13,
  "resting_heart_rate": 50.0,
  "respiratory_rate": 13.9,
  "blood_oxygen": 96.1
}
```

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

Shortcuts → Automation → New → Time of Day, daily, after the morning drain (for example 10:00), **Run Immediately**:

1. **Get Contents of URL** `https://tether.vasumenon.com/api/health-export`, with headers `CF-Access-Client-Id` and `CF-Access-Client-Secret` set to the token's values.
2. **If** `night` has any value:
   - **Log Health Sample** Sleep Analysis, Asleep, from `sleep_start` to `sleep_end`.
   - **Log Health Sample** Resting Heart Rate, Respiratory Rate and Blood Oxygen, each dated `sleep_end`.

Check that **Log Health Sample** offers Sleep Analysis on your phone; if it doesn't, the other three still work.
