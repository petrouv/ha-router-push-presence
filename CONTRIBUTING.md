# Contributing

## Layout

- `custom_components/router_push_presence/`: the integration. `core.py` is the presence engine,
  `redact.py` pseudonymizes diagnostics; neither knows about Home Assistant. `brand/` holds
  its icon, `icon.png` (256 px) and `icon@2x.png` (512 px), rendered from `docs/icon.svg`
  (see [Icon](#icon)).
- `README.md` and `README.ru.md`: the overview and quick start, in English and Russian.
- `routeros/`: `generate_routeros.py` builds the RouterOS publisher script from a local
  configuration; `config.example.json` is its example configuration. Everything else in
  `routeros/` (local copies such as `config.json`, generated `*.rsc`) is ignored by git; a
  new tracked file there needs its own `!` line in `.gitignore`.
- `openwrt/`: the OpenWrt publisher and its container test harness (`openwrt/tests/`).
- `keenetic/`: the experimental Keenetic (Entware) publisher, its stand-in RCI
  (`keenetic/tests/rci_stub.py`) and a container with Entware's own tools
  (`keenetic/tests/entware.sh`).
- `openwrt/TESTING.md`, `keenetic/TESTING.md`: what only a real device can answer, and how
  to check it there.
- `docs/routeros.md`, `docs/openwrt.md`, `docs/keenetic.md`: the guide for each router:
  requirements, install, update, log lines and troubleshooting.
- `docs/reference.md`: the integration itself: settings, presence rules, several homes, the
  webhook, diagnostics.
- `docs/protocol.md`: the snapshot protocol every publisher and the receiver follow.
- `docs/routeros-text-encoding.md`: how RouterOS lease comments that are not UTF-8 reach the
  integration, and how to find them.
- `tests/`: unit tests without Home Assistant; `tests_ha/`: tests in a real Home Assistant core.
- `pytest.ini`: the pytest settings for `tests_ha/`; it limits a bare `pytest` to `tests_ha/`,
  since `tests/` is run with `unittest`.
- `requirements-test.txt`: `pytest-homeassistant`, Home Assistant's own test fixtures, not
  pinned, so `tests_ha/` runs on the newest Home Assistant; `pip install -U -r
  requirements-test.txt` brings a local environment up to date.
- `.github/workflows/validate.yaml`: CI. It runs both suites, `tests_ha/` on the newest and on
  the minimum Home Assistant (`hacs.json`), the Keenetic publisher under Entware, hassfest and
  the HACS check. The HACS check reads the repository from GitHub by its name, not from the
  checkout, so it fails while the repository is private and checks what is on GitHub.
  It also runs every Monday, so a new Home Assistant release that breaks the integration
  fails it without any change here. There is no Dependabot: the actions are pinned to major
  versions, and the minimum Home Assistant in `hacs.json` is raised by hand.
- `.github/ISSUE_TEMPLATE/`: the bug report and feature request forms; blank issues are off.
- `SECURITY.md`: how to report a vulnerability privately, and what is in scope.
- `LICENSE`: the MIT license.

## Tests

Run both suites before a change is committed:

```sh
python3 -m unittest discover -s tests -v
# The Python that the pinned Home Assistant requires (its Requires-Python; 3.14 today).
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
# The MQTT config flow imports hassio; pytest-homeassistant does not install its requirements.
.venv/bin/pip install $(jq -r '.requirements[]' "$(.venv/bin/python -c 'import homeassistant,os; print(os.path.dirname(homeassistant.__file__))')/components/hassio/manifest.json")
.venv/bin/python -m pytest
```

`tests/` checks the engine, the diagnostics redaction and the translations (`test_helpers.py`), the
RouterOS generator (`test_routeros.py`) and the OpenWrt and Keenetic publishers (their scripts and
snapshot fixtures) without Home Assistant. Tests
whose tool is missing are skipped: the Keenetic script runs only with `curl` and `jq`, the
OpenWrt script only in docker with a harness image (`openwrt/tests/harness.py`) or inside an
OpenWrt rootfs, shellcheck only where it is installed (`requirements-test.txt` installs it;
in CI, `REQUIRE_SHELLCHECK=1` turns the skip into a failure). Where busybox is installed, the shell
scripts are run or syntax-checked under its ash, as on the routers.

`tests_ha/test_integration.py` runs the integration in Home Assistant with mocked MQTT, and
without MQTT for webhook-only setups:
tracker states, device registry entries, stale registry cleanup, device deletion,
diagnostics, saving on reload, inventory retention, associated zones, several trackers per
MAC, webhook sources and their responses, recorded rejections, and the options flow: SSID
filters, editing one device, the source selector and the catalog refresh.
`tests_ha/test_device_changes.py` checks that devices added, edited or removed under
**Configure**, or deleted on their device page, apply in place without a reload: the other
trackers keep their state and absence timers (and, when a device is added, persons and
`zone.home` do not change), an edited device starts again only when its sources or SSIDs
change, a change of the connection settings still reloads, and a new tracker of a tracked MAC
never takes a key in use. It imports its helpers (`setup`,
`payload`, `tracker_id` and others) from `test_integration.py`, so a change to them must keep
both files passing. CI runs both suites, the Keenetic publisher under Entware
(`keenetic/tests/entware.sh`), hassfest and the HACS check.

- `tests/` loads `core.py` and `redact.py` by file path. Both must stay free of `homeassistant`
  imports and of relative imports, or these tests stop loading them.
- `tests_ha/` collects only `test_*.py`. Do not add standalone scripts there: they are never
  run and quietly go stale.
- A test for a new behaviour should fail when the behaviour is removed. Check that once by
  breaking the code on purpose.
- The generator tests compare script text only. A change to the RouterOS script also needs a
  run on a router, and [docs/routeros.md](docs/routeros.md#what-was-checked-on-hardware) says which
  tables were checked on hardware.
- A change to `openwrt/presence-publisher.sh` needs a run of `openwrt/tests/harness.py --save`
  (with `--mqtt` for the MQTT transport) in docker, and the regenerated fixtures in
  `tests/fixtures/openwrt/` are committed with it. `--mqtt` installs packages from
  downloads.openwrt.org; when its CDN fails, set `OPENWRT_MIRROR` to an official mirror, for
  example `OPENWRT_MIRROR=https://mirror-03.infra.openwrt.org`.
- A change to `keenetic/presence-publisher.sh` or to the scenarios in
  `keenetic/tests/rci_stub.py` needs a run of `python3 -B keenetic/tests/rci_stub.py --save`
  (needs `curl` and `jq`), and the regenerated fixtures in `tests/fixtures/keenetic/` are
  committed with it, and a run of `keenetic/tests/entware.sh` (docker; CI runs it too). The
  stand-in answers are modelled on public dumps: an answer captured on a real Keenetic
  replaces a modelled one, never the other way round.
- A Keenetic test that needs a stand-in program writes it with `Box.tool` (`keenetic/tests/rci_stub.py`),
  which also starts it once right away: macOS checks a new program on its first start, which can take over
  a second and would land inside a run the test times.
- A report from a real device that answers an item of a `TESTING.md` moves that item out of
  the file, into the code or the router's guide ([docs/openwrt.md](docs/openwrt.md),
  [docs/keenetic.md](docs/keenetic.md)).

## Rules that protect users

- The webhook id is the only secret: whoever knows it can post snapshots. Home Assistant logs
  it together with any exception a webhook handler raises, so the handler must never raise.
  Log rejections by source name, never by webhook id or URL. Body bytes never go into the log
  or into the text of a `400` answer.
- A rejected snapshot is recorded per source with a fixed reason text, and a `400` answer
  carries that text (protocol section 8, rule 2).
- Doubtful data must make a snapshot incomplete, so trackers become `unavailable`, never a
  false `not_home`.
- `routeros/config.json`, other local files in `routeros/` and its `*.rsc` are ignored by git. They
  hold a real webhook URL, broker and router identity: never commit them or paste them into
  an issue.

## Texts

- hassfest checks the keys of `strings.json`. A new or changed text goes into `strings.json`,
  `translations/en.json` (the same bytes) and `translations/ru.json` (the same keys and
  placeholders); `tests/test_helpers.py` checks both.
- A change to `README.md` goes into `README.ru.md` too, and the other way round.
- A change users notice goes into `CHANGELOG.md`. A change to the snapshot format goes into
  `docs/protocol.md` first.

## Icon

`docs/icon.svg` is the source; the two PNGs in `brand/` are rendered from it with transparent
corners and committed with it. Any renderer that keeps the alpha channel will do; with Google
Chrome (on macOS `chrome` is `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`), for each size `N` (256 for `icon.png`, 512 for `icon@2x.png`), write a page that shows
`docs/icon.svg` as an `<img>` of `N`×`N` pixels on a transparent page with no margin, and run:

```sh
chrome --headless=new --hide-scrollbars --force-device-scale-factor=1 \
  --default-background-color=00000000 --window-size=N,N --screenshot=icon.png page.html
```

## Style

- No new type hints and no formatter.
- `__init__.py`, the generator and the tests are written densely. `core.py`, `redact.py` and
  `diagnostics.py` are closer to PEP 8. Follow the file you are in.
- Comments are in English and say why, not what.
