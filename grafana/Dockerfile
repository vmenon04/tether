# Grafana with this repo's datasource and dashboards built in, published to
# ghcr.io/vmenon04/tether-grafana by .github/workflows/release.yml. The datasource reads
# TETHER_DB_NAME and GRAFANA_DB_PASSWORD from the environment; it holds no secrets. The
# database's address and the dashboards' folder have defaults, which a stack that runs this
# image without setting them relies on.
FROM grafana/grafana-oss:12.0.0@sha256:263cbefd5d9b179893c47c415daab4da5c1f3d6770154741eca4f45c81119884
LABEL org.opencontainers.image.source=https://github.com/vmenon04/tether
ENV TETHER_DB_ADDRESS=db:5432 TETHER_DASHBOARDS_PATH=/etc/grafana/dashboards
COPY provisioning /etc/grafana/provisioning
COPY dashboards /etc/grafana/dashboards
