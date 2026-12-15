# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Release versions are separate from
the snapshot protocol version (`docs/protocol.md`).

## 0.1.2 - 2026-12-15

- Configure no longer fails with an unknown error while the integration is not running, for
  example while it waits for MQTT. Add a device, Configure a device and Refresh access point
  catalog then say that the integration is not running; Stop tracking a device and Show webhook
  addresses work as usual. Reported in the HACS review.
  Routers need no update.

## 0.1.1 - 2026-12-08

- The integration icon is again the person under Wi-Fi arcs, in place of the radar of 0.1.0.
  Nothing else changed: the integration, the publishers and the snapshot protocol are as in 0.1.0,
  so routers need no update.

## 0.1.0 - 2026-12-08

First release.

- Requires Home Assistant 2026.11 or newer. MQTT is needed only for sources that publish
  over MQTT; a setup whose sources all use the webhook works without the MQTT integration.
- Wi-Fi presence in Home Assistant from snapshots that each router publishes over MQTT or
  as an HTTP POST to a webhook. Snapshot protocol version 1; `docs/protocol.md` is the
  specification.
- One device tracker per MAC address and set of sources, with an away delay, a choice of
  sources and either any SSID or selected SSIDs. Several trackers per MAC for several homes.
- An access point that is down or missing takes no part in judging absence; the option
  *Count access points that are down* makes it block absence instead.
- Freshness per source of `max(45, 3 × interval)` seconds; the away delay is at least twice
  the longest interval of the selected sources that list access points.
- Names and addresses of the router's clients (DHCP leases, or the host list on Keenetic, with
  the names the owner gave them on the router), never used as presence. Each of the tracker
  attributes `ip`, `host_name` and `label` remembers the source that sent it.
- A rejected snapshot answers `400` with a fixed reason text on the webhook, is recorded per
  source in the diagnostics and is logged once per reason until a snapshot is accepted.
- The webhook accepts bodies sent with `Content-Length` or chunked, up to 1 MiB, and
  webhooks delivered through the WebSocket API.
- **Refresh access point catalog** (menu and button per source) accepts the current access
  points of one source and restarts the absence timers only of the devices that use that
  source.
- Adding, editing or removing a device under **Configure**, or deleting it on its device page,
  applies without reloading the entry: the other trackers keep their state and absence timers,
  and an edited device starts its timer again only when its sources or SSIDs change.
- Diagnostics with consistent pseudonyms for MAC and IP addresses, SSIDs and interface ids;
  two names or keys that come out the same after that are kept apart with `~2`, `~3`.
- `routeros/generate_routeros.py` builds the RouterOS publisher for the `wifi`, `wireless` and
  `capsman` menus. RouterOS 7.17 or newer. Without `--install` it updates an installed
  publisher: the script source and the scheduler interval, and stops before changing anything
  if the script or its scheduler is missing, or if the installed publisher uses another
  `--transport` (switching needs a new install). `-o FILE` writes the commands to a UTF-8 file
  instead of printing them, and leaves FILE unchanged on an error; interrupted while it writes
  (Ctrl+C, TERM, HUP), it removes its temporary file, which holds the webhook address. It refuses a source name or
  MQTT topic that Home Assistant would not accept, a configuration without an http:// or
  https:// webhook address for `--transport fetch` or with white space in it, and an output
  file that is the configuration file. While sending fails, the publisher logs one line every 10 minutes
  with the error text of RouterOS.
- The example configurations (`routeros/config.example.json`, `openwrt/presence_publisher.config`,
  `keenetic/presence-publisher.conf`) leave the webhook address empty, so a publisher stops
  with an error until it is filled in: Home Assistant answers `200` to a webhook id it does
  not know, so a placeholder address would look like a working setup.
- `openwrt/presence-publisher.sh`, a publisher for stock OpenWrt (`ubus`, `jshn`,
  `uclient-fetch`) run as a procd service, by webhook or by MQTT with `mosquitto_pub`
  (`mosquitto-client-nossl`, or `-ssl` for TLS): MQTT 5, so a message the broker's ACL
  refuses is logged as refused; QoS 1, not retained, client id
  `presence-<source>`, password, TLS with a CA file, CA directory or the system CAs, and an
  optional client certificate; the password never on a command line. Tested in containers of
  OpenWrt 23.05, 24.10 and 25.12 with hand-written `ubus` replies modelled on the netifd,
  hostapd and odhcpd sources, and with the real `mosquitto_pub` against a mosquitto broker
  (password, TLS, failures); not on real hardware.
- `keenetic/presence-publisher.sh`, an experimental publisher for Keenetic with Entware: reads
  the local RCI with `curl`, builds the snapshot with `jq` (no regular expressions, as Entware's
  `jq` has none) and sends it by webhook (the address in a `curl` config file, never on a
  command line) or by MQTT as on OpenWrt; an Entware service script with a pid file. A Wi-Fi
  System with extenders makes every snapshot incomplete. A `flock` or `jq` that fails is logged
  (by the service once while it lasts), never silently. Tested against a stand-in RCI
  modelled on public dumps; not on a Keenetic.
