# Changelog

## [0.13.0](https://github.com/vmenon04/tether/compare/v0.12.0...v0.13.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* WHOOP_HOST, WHOOP_CAPTURES and WHOOP_DB_NAME are now TETHER_HOST, TETHER_CAPTURES and TETHER_DB_NAME; dashboard URLs change from /d/whoop-* to /d/tether-*.
* WHOOP_CLIENT_ID, WHOOP_CLIENT_SECRET, WHOOP_SYNC and PUBLIC_BASE_URL are no longer read by the app.

### Fixes

* **band:** find uv when the drain agent runs under launchd ([#62](https://github.com/vmenon04/tether/issues/62)) ([56d59cf](https://github.com/vmenon04/tether/commit/56d59cf0914c3b65ba26f62c8ee6b1b2d06b5618))


### Documentation

* **band:** the gaps after drains were off-wrist time, not a pause ([#59](https://github.com/vmenon04/tether/issues/59)) ([7ad392c](https://github.com/vmenon04/tether/commit/7ad392c1e01ea49ccabc0d17015973263dcc108c))


### Internal

* rename the remaining whoop settings and ids to tether ([#64](https://github.com/vmenon04/tether/issues/64)) ([7432e62](https://github.com/vmenon04/tether/commit/7432e62baf01ac96e80051df5799230394ad9a86))
* retire the WHOOP API integration ([#63](https://github.com/vmenon04/tether/issues/63)) ([bc7c84a](https://github.com/vmenon04/tether/commit/bc7c84a6ffcb750fade867ac559e0897904fe32d))

## [0.12.0](https://github.com/vmenon04/tether/compare/v0.11.0...v0.12.0) (2026-12-07)


### Features

* **pipeline:** switch WHOOP syncing off when the membership ends ([#57](https://github.com/vmenon04/tether/issues/57)) ([6f6b621](https://github.com/vmenon04/tether/commit/6f6b6213a122b2c75390aef3a95ec33d352891e7))

## [0.11.0](https://github.com/vmenon04/tether/compare/v0.10.0...v0.11.0) (2026-12-03)


### Features

* **today-page:** link the source code from every page ([#56](https://github.com/vmenon04/tether/issues/56)) ([8e62d87](https://github.com/vmenon04/tether/commit/8e62d8740923fe3b6a8ba3ed63847e87af28f30a))


### Documentation

* point links at the renamed repo and docs path ([#54](https://github.com/vmenon04/tether/issues/54)) ([7559d78](https://github.com/vmenon04/tether/commit/7559d7898e13501479758d11c09ec1c862a40bbe))

## [0.10.0](https://github.com/vmenon04/vhoop/compare/v0.9.0...v0.10.0) (2026-12-03)


### ⚠ BREAKING CHANGES

* rename vhoop to Tether ([#51](https://github.com/vmenon04/vhoop/issues/51))

### Features

* **today-page:** add the Tether icon as favicon and home-screen icon ([#50](https://github.com/vmenon04/vhoop/issues/50)) ([ab08e1d](https://github.com/vmenon04/vhoop/commit/ab08e1df69d8b7cf07e7333b8b39eb490f3a75d8))


### Documentation

* compare with WHOOP over 21 nights ([#46](https://github.com/vmenon04/vhoop/issues/46)) ([0a6142d](https://github.com/vmenon04/vhoop/commit/0a6142da47a2bbdb9bdd2d28a8beea7c6e2099e9))
* describe the images by their new names ([#53](https://github.com/vmenon04/vhoop/issues/53)) ([d545f23](https://github.com/vmenon04/vhoop/commit/d545f237a2db178022754f4c1d8c5c5983331a0d))


### Internal

* rename vhoop to Tether ([#51](https://github.com/vmenon04/vhoop/issues/51)) ([fa6e1fb](https://github.com/vmenon04/vhoop/commit/fa6e1fb825134d1259f1432ff2d171662806362b))

## [0.9.0](https://github.com/vmenon04/vhoop/compare/v0.8.1...v0.9.0) (2026-12-03)


### Features

* **ble:** drain the band automatically from the Mac ([#24](https://github.com/vmenon04/vhoop/issues/24)) ([bfcdb2c](https://github.com/vmenon04/vhoop/commit/bfcdb2ca60c6f068deb0bc54529a711fccded68c))
* **health:** remind when the band hasn't been drained, with the days left ([#43](https://github.com/vmenon04/vhoop/issues/43)) ([7fa97cd](https://github.com/vmenon04/vhoop/commit/7fa97cdba85f614896ea514bd3fe47c2e5611f45))

## [0.8.1](https://github.com/vmenon04/vhoop/compare/v0.8.0...v0.8.1) (2026-12-02)


### Fixes

* **setup:** let Grafana read the materialized views ([#35](https://github.com/vmenon04/vhoop/issues/35)) ([141e80c](https://github.com/vmenon04/vhoop/commit/141e80c9de3b21d9c4a5ef21f15c353772072ea1))
