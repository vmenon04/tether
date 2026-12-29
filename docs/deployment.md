# Putting Tether online

Tether has no login of its own, so anything that reaches it from outside must pass a login first. These steps use a Cloudflare Tunnel with Cloudflare Access, which needs no open router ports. `api` and `grafana` listen on `127.0.0.1` only, so the tunnel is the only way in.

1. **Tunnel.** Route a hostname, say `tether.example.com`, to this machine, with `/grafana` going to Grafana and everything else to the app:
   ```yaml
   ingress:
     - hostname: tether.example.com
       path: ^/grafana(/.*)?$
       service: http://localhost:3001
     - hostname: tether.example.com
       service: http://localhost:8000
     - service: http_status:404
   ```
   To run the connector inside this stack instead, set `CLOUDFLARE_TUNNEL_TOKEN` and start with `--profile cloudflared`. The services are then `http://api:8000` and `http://grafana:3000`.

2. **Access.** In Cloudflare Zero Trust, create one self-hosted application for `tether.example.com` that allows your email address only. Nothing in the app needs to be public.

3. **Settings.** In `.env`, set `PUBLIC_BASE_URL=https://tether.example.com` (Grafana builds its links from it) and delete the `GRAFANA_URL` line. Optionally set `ALLOWED_HOSTS=tether.example.com`, so the app refuses requests for any other name. Then run `docker compose up -d`.

Check it: `curl -sI https://tether.example.com/` should redirect to the Access login.

If the stack runs on a server and the band is drained on another machine, copy the captures to the server with `./scripts/push_ble.sh` ([band.md](band.md)).
