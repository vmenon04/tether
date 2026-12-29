# Grafana with this repo's datasource and dashboards built in, published to
# ghcr.io/vmenon04/tether-grafana by .github/workflows/release.yml. The datasource reads
# TETHER_DB_NAME and GRAFANA_DB_PASSWORD from the environment; it holds no secrets.
FROM grafana/grafana-oss:12.0.0
LABEL org.opencontainers.image.source=https://github.com/vmenon04/tether
COPY provisioning /etc/grafana/provisioning
COPY dashboards /etc/grafana/dashboards
