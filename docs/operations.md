# Running Tether

## Everyday use

| Task | Command |
| --- | --- |
| Logs | `docker compose logs -f worker api` |
| Copy captures to a server | `./scripts/push_ble.sh` |
| Update | `git pull && docker compose up -d --build` (migrations run on start) |
| Back up | `./scripts/backup.sh` (writes `backups/`, keeps 30) |

## Updates

From a checkout, `git pull && docker compose up -d --build`. The `migrate` container applies migrations on every start. Each release also publishes `ghcr.io/vmenon04/tether` and `ghcr.io/vmenon04/tether-grafana`, with the dashboards built in, for running from images instead of a checkout.

## Backups

Band metrics and their history exist only here: the band keeps about three weeks. Run `./scripts/backup.sh` from cron and copy `backups/` somewhere else. To restore:

```sh
docker compose up -d db
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < backups/<file>.dump
docker compose up -d
```

## Notifications

Optional: set `NTFY_URL` to an [ntfy](https://ntfy.sh) topic URL. You get a reminder when the band hasn't been drained for 36 hours (`BAND_STALE_HOURS`), repeated daily with the days left before the band starts overwriting its history (`BAND_HISTORY_DAYS`, 22). The automatic drain alerts through ntfy too ([band.md](band.md)).

## Uptime monitoring

`GET /uptime` answers 200 while the database answers, 503 otherwise.
