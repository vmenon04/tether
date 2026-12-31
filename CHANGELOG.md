# Changelog

## [0.22.0](https://github.com/vmenon04/tether/compare/v0.21.0...v0.22.0) (2026-12-31)


### Features

* **mac-app:** back up recordings, encrypted, to a folder ([#141](https://github.com/vmenon04/tether/issues/141)) ([ed99556](https://github.com/vmenon04/tether/commit/ed9955691021b3c2f74aefef979415be96cd6942))
* **mac-app:** restore a backup ([#142](https://github.com/vmenon04/tether/issues/142)) ([7295e8a](https://github.com/vmenon04/tether/commit/7295e8a41b24333346c95a0b0bee1701ea458187))
* **mac-app:** restore a backup in the app ([#146](https://github.com/vmenon04/tether/issues/146)) ([ddd8765](https://github.com/vmenon04/tether/commit/ddd8765a233880f8a0b3047ccd6ad1e4136b2d95))
* **mac-app:** set up backups in the app ([#145](https://github.com/vmenon04/tether/issues/145)) ([1aa6648](https://github.com/vmenon04/tether/commit/1aa664812cd5f72e277aa5e7574e35f8fd789ab0))


### Fixes

* **mac-app:** let a repair run while the services start ([#144](https://github.com/vmenon04/tether/issues/144)) ([d448300](https://github.com/vmenon04/tether/commit/d44830002834fccb5e823ae264c6f742ff545884))
* **pipeline:** read old recordings a few days at a time ([#143](https://github.com/vmenon04/tether/issues/143)) ([cfd6017](https://github.com/vmenon04/tether/commit/cfd6017de47c20b2277ea59bfe14b0943a1b9c9f))


### Documentation

* design encrypted backups on a Mac ([#139](https://github.com/vmenon04/tether/issues/139)) ([26c95f5](https://github.com/vmenon04/tether/commit/26c95f5e38b9f8480f465b941b2abf5127d898eb))
* lead with the Mac app and add its guide ([#136](https://github.com/vmenon04/tether/issues/136)) ([44b3d65](https://github.com/vmenon04/tether/commit/44b3d6517d5b096e3ff40154ed0c42469496c76e))
* say that respiratory rate agrees less over 26 nights ([#147](https://github.com/vmenon04/tether/issues/147)) ([4857ad0](https://github.com/vmenon04/tether/commit/4857ad00e588a16daf38343bcc8d0b8cd094329d))

## [0.21.0](https://github.com/vmenon04/tether/compare/v0.20.0...v0.21.0) (2026-12-31)


### Features

* **band:** add a lock, --now and progress to automatic drains ([#122](https://github.com/vmenon04/tether/issues/122)) ([09ebd51](https://github.com/vmenon04/tether/commit/09ebd51fc0f3ae1c7a64317d60c5303cc2861735))
* **band:** make the server optional for automatic drains ([#121](https://github.com/vmenon04/tether/issues/121)) ([08b9550](https://github.com/vmenon04/tether/commit/08b9550f9cf8131cbadc02f7579dc83470fd23fd))
* **band:** pause Wi-Fi while an automatic drain connects ([#112](https://github.com/vmenon04/tether/issues/112)) ([1aa5be5](https://github.com/vmenon04/tether/commit/1aa5be5931bd7b7105fc10f8be6152d5ac9c869a))
* let Grafana's database and dashboard paths be configured ([#123](https://github.com/vmenon04/tether/issues/123)) ([df44383](https://github.com/vmenon04/tether/commit/df443834fcf347a4805f25e63e8b506788e1b462))
* **mac-app:** add first-run setup and pairing ([#133](https://github.com/vmenon04/tether/issues/133)) ([e5c00a3](https://github.com/vmenon04/tether/commit/e5c00a3bb7db66d79f6b524b38d40578f027f096))
* **mac-app:** add the menu-bar app ([#130](https://github.com/vmenon04/tether/issues/130)) ([ff6b13f](https://github.com/vmenon04/tether/commit/ff6b13ffde57b515460af348fb0ea3bd2b8e1d89))
* **mac-app:** drain the band from the app ([#132](https://github.com/vmenon04/tether/issues/132)) ([f91df3f](https://github.com/vmenon04/tether/commit/f91df3f5e56fab5589d8a31f2890a5070fb2ab43))
* **mac-app:** guide the first-run setup ([#135](https://github.com/vmenon04/tether/issues/135)) ([29cafb2](https://github.com/vmenon04/tether/commit/29cafb2438ee8efed3269e41fea7005cdcd37b5d))
* **mac-app:** install Tether on a Mac with one command ([#127](https://github.com/vmenon04/tether/issues/127)) ([517d648](https://github.com/vmenon04/tether/commit/517d648129c146c180923a007f85b01258e9aee0))
* **mac-app:** run Tether's services natively under launchd ([#126](https://github.com/vmenon04/tether/issues/126)) ([5302510](https://github.com/vmenon04/tether/commit/5302510fcfe44a6fbd330f903393a33a5af52e5c))
* **mac-app:** update a Mac install and roll back on failure ([#128](https://github.com/vmenon04/tether/issues/128)) ([592fecf](https://github.com/vmenon04/tether/commit/592fecf911613e1194b7773382436d7a21747706))
* **metrics:** compare Recovery with the previous 10 nights ([#137](https://github.com/vmenon04/tether/issues/137)) ([daa541b](https://github.com/vmenon04/tether/commit/daa541b5463af8815a3a8b877da67148cd438dc6))
* refuse requests for unknown hosts when configured ([#125](https://github.com/vmenon04/tether/issues/125)) ([1358d3c](https://github.com/vmenon04/tether/commit/1358d3c2b787df38deb7149ec23c1dae25164497))
* **today-page:** serve today's numbers as JSON ([#124](https://github.com/vmenon04/tether/issues/124)) ([5856df7](https://github.com/vmenon04/tether/commit/5856df7b4d3ca849874767b187bddbafd34a8830))


### Fixes

* **band:** stop the drain when the automatic drain is stopped ([#118](https://github.com/vmenon04/tether/issues/118)) ([0c59807](https://github.com/vmenon04/tether/commit/0c598071ac783db324cddd4a376c5179ca041e4f))
* pass the band reminder settings through Compose ([#119](https://github.com/vmenon04/tether/issues/119)) ([7362c15](https://github.com/vmenon04/tether/commit/7362c154198b3516a16c80d5647b619abe173037))


### Documentation

* add a privacy page, and stop Grafana contacting its maker ([#134](https://github.com/vmenon04/tether/issues/134)) ([8d2c624](https://github.com/vmenon04/tether/commit/8d2c6243a8181de38fabb252abcebc9fc6225266))
* design Tether for a Mac ([#116](https://github.com/vmenon04/tether/issues/116)) ([8760bee](https://github.com/vmenon04/tether/commit/8760bee07d2e82d96aa988a99caff601b5ba9802))
* record the Bluetooth permission test on macOS 14 ([#129](https://github.com/vmenon04/tether/issues/129)) ([95576ea](https://github.com/vmenon04/tether/commit/95576ea8b5a1d0c6d13faef61b75ff5a0ef74ce7))
* record the decisions on the Mac design ([#120](https://github.com/vmenon04/tether/issues/120)) ([693e514](https://github.com/vmenon04/tether/commit/693e5145e5ad7c71235d0fbe3182c5b128229055))
* shorten and clarify the Mac design ([#117](https://github.com/vmenon04/tether/issues/117)) ([659ef81](https://github.com/vmenon04/tether/commit/659ef81d6f9d732ae0724c53de646e01001d8818))

## [0.20.0](https://github.com/vmenon04/tether/compare/v0.19.0...v0.20.0) (2026-12-26)


### Features

* **integrations:** export every night the phone has not written yet ([#109](https://github.com/vmenon04/tether/issues/109)) ([c69f91d](https://github.com/vmenon04/tether/commit/c69f91db08a239ebca06d0067ccd39e64a283664))

## [0.19.0](https://github.com/vmenon04/tether/compare/v0.18.1...v0.19.0) (2026-12-24)


### Features

* **integrations:** export last night's sleep and vitals for Apple Health ([#107](https://github.com/vmenon04/tether/issues/107)) ([200b25d](https://github.com/vmenon04/tether/commit/200b25de97ac2c7550c3a808e0a4cbba5833e030))


### Fixes

* **today-page:** fingerprint static URLs so a release's stylesheet is never served stale ([#106](https://github.com/vmenon04/tether/issues/106)) ([18132c3](https://github.com/vmenon04/tether/commit/18132c3a4e1b8a6c1e4882f05d1f03b7dab086a2))

## [0.18.1](https://github.com/vmenon04/tether/compare/v0.18.0...v0.18.1) (2026-12-24)


### Fixes

* **today-page:** make the vitals toggle read as a control ([#104](https://github.com/vmenon04/tether/issues/104)) ([57cdf60](https://github.com/vmenon04/tether/commit/57cdf60904ae963feca42225b731db2cdc6bdab0))

## [0.18.0](https://github.com/vmenon04/tether/compare/v0.17.0...v0.18.0) (2026-12-23)


### Features

* **today-page:** streamline the Today page and add a Trends page ([#103](https://github.com/vmenon04/tether/issues/103)) ([a4c9c5b](https://github.com/vmenon04/tether/commit/a4c9c5b6852b13692e017db6597f73f59a0123bd))


### Documentation

* plainer README metrics, shorter documentation links and a cropped screenshot ([#101](https://github.com/vmenon04/tether/issues/101)) ([a53eaca](https://github.com/vmenon04/tether/commit/a53eaca46f2cbbb216342371e4ee6a7e2167b4bf))

## [0.17.0](https://github.com/vmenon04/tether/compare/v0.16.0...v0.17.0) (2026-12-23)


### Features

* **today-page:** count today so far in the Activity ring ([#95](https://github.com/vmenon04/tether/issues/95)) ([f7f9ab8](https://github.com/vmenon04/tether/commit/f7f9ab8ba445c9ae6866eac86134cdfffb371848))


### Documentation

* match the docs to the code after the Linux drain, gaps and the end of the membership ([#97](https://github.com/vmenon04/tether/issues/97)) ([d560b01](https://github.com/vmenon04/tether/commit/d560b0140e2f0a68ce4f6da235a04ce1557df35b))
* point the README's documentation section at the docs site ([#100](https://github.com/vmenon04/tether/issues/100)) ([541e01f](https://github.com/vmenon04/tether/commit/541e01fbaff74b00ce65bd478955d1474c828cc7))
* rewrite the README for new readers and move setup, operations and development into their own pages ([#92](https://github.com/vmenon04/tether/issues/92)) ([ab2db91](https://github.com/vmenon04/tether/commit/ab2db91e0ece5495ffe6913e0cc28c70eb1467de))
* use an anonymized dashboard screenshot in the README ([#99](https://github.com/vmenon04/tether/issues/99)) ([0a84826](https://github.com/vmenon04/tether/commit/0a848262c6f6dc3152a07225e32873504d21825d))

## [0.16.0](https://github.com/vmenon04/tether/compare/v0.15.0...v0.16.0) (2026-12-23)


### Features

* **band:** find gaps in band history, with their cause, and alert on lost data ([#91](https://github.com/vmenon04/tether/issues/91)) ([4533b74](https://github.com/vmenon04/tether/commit/4533b74bb3d17f599eda64c824ff6baeb6716400))


### Documentation

* say the band can be drained from Linux too, and use a placeholder server name ([#89](https://github.com/vmenon04/tether/issues/89)) ([d1c3aea](https://github.com/vmenon04/tether/commit/d1c3aea38f69278c6a55ed95acd4e04f06a6b3f3))

## [0.15.0](https://github.com/vmenon04/tether/compare/v0.14.1...v0.15.0) (2026-12-22)


### Features

* **band:** run the automatic drain from a Raspberry Pi or other Linux ([#88](https://github.com/vmenon04/tether/issues/88)) ([b365cff](https://github.com/vmenon04/tether/commit/b365cfffdd0572c9b409f87f1c7eb885262c7182))


### Fixes

* **band:** count drains that send nothing or stop part-way as failures ([#83](https://github.com/vmenon04/tether/issues/83)) ([b2d80eb](https://github.com/vmenon04/tether/commit/b2d80eba713f55acd0ae944aa01e758849937aed))
* **band:** stop the whole drain process group when it times out ([#84](https://github.com/vmenon04/tether/issues/84)) ([2e04dcf](https://github.com/vmenon04/tether/commit/2e04dcf4030560998bc8c135fbe23b1f71846acd))
* **pipeline:** import captures that reach the server late ([#87](https://github.com/vmenon04/tether/issues/87)) ([c3375d0](https://github.com/vmenon04/tether/commit/c3375d04ac03429429f090daa3525658324ed902))
* **pipeline:** skip a half-written last line and isolate unreadable captures ([#85](https://github.com/vmenon04/tether/issues/85)) ([0e7f316](https://github.com/vmenon04/tether/commit/0e7f316484fe23a09f15aa883ee02b80fd6dc1d6))

## [0.14.1](https://github.com/vmenon04/tether/compare/v0.14.0...v0.14.1) (2026-12-17)


### Fixes

* **grafana:** give the dashboards new ids and files, so upgrades replace the old ones ([#79](https://github.com/vmenon04/tether/issues/79)) ([d416d22](https://github.com/vmenon04/tether/commit/d416d2253b7682463ea36c081f8c216f8b2ef6e7))

## [0.14.0](https://github.com/vmenon04/tether/compare/v0.13.0...v0.14.0) (2026-12-17)


### Features

* **band:** add read-only history authorization diagnostics ([#72](https://github.com/vmenon04/tether/issues/72)) ([1a5c96d](https://github.com/vmenon04/tether/commit/1a5c96d4b0dfbfd3ee7a25e592e397b2a8b923a0))
* **band:** count Memfault raw and diagnose stalled transfers ([#71](https://github.com/vmenon04/tether/issues/71)) ([6d79b1d](https://github.com/vmenon04/tether/commit/6d79b1d409dcc53144c46bc437121efb80209470))
* **band:** decode Memfault chunks and events from the band ([#77](https://github.com/vmenon04/tether/issues/77)) ([074fb79](https://github.com/vmenon04/tether/commit/074fb7941bff6b5e3959842de30bbb3de15daf16))
* **band:** include configuration reads in the capture diagnosis ([#76](https://github.com/vmenon04/tether/issues/76)) ([965b1d5](https://github.com/vmenon04/tether/commit/965b1d5c3105710aaaeb2f52ec60e854f943aba4))
* **band:** inspect, stage and install firmware images, owner-gated ([#78](https://github.com/vmenon04/tether/issues/78)) ([e07d0a0](https://github.com/vmenon04/tether/commit/e07d0a08eb5ece4a1686169fe934c699c1ee3d86))
* **band:** read one approved configuration key with command 121 ([#75](https://github.com/vmenon04/tether/issues/75)) ([f76e3f1](https://github.com/vmenon04/tether/commit/f76e3f1e7731b156ec0be387da190c8b2aa4fc09))
* **band:** save a diagnostic bundle with every band session ([#69](https://github.com/vmenon04/tether/issues/69)) ([0e5544d](https://github.com/vmenon04/tether/commit/0e5544da8abda0b9f2a8aa88f0a8e1c6c2de889b))


### Fixes

* **band:** set the band's clock after a flat battery ([#67](https://github.com/vmenon04/tether/issues/67)) ([fafd330](https://github.com/vmenon04/tether/commit/fafd33057d33bc4e5899c305ce53252b1d9ebcd0))


### Documentation

* **band:** correct config-read commands and parse 121 replies offline ([#73](https://github.com/vmenon04/tether/issues/73)) ([4006c25](https://github.com/vmenon04/tether/commit/4006c25021840a91cd8fff456f903cdec8038494))
* **band:** record the configuration key changes in firmware 50.44.1.0 ([#74](https://github.com/vmenon04/tether/issues/74)) ([cff9a59](https://github.com/vmenon04/tether/commit/cff9a599f2d8181f21d36d1cac8ecb81cd26c17a))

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
