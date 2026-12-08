# OpenWrt

This page explains how to make an OpenWrt router or access point report its Wi-Fi clients
to Home Assistant. You copy three small files to the router (the script, its service file
and its settings file) and turn it on as a service.

Set up the integration in Home Assistant first: see the [Quick start](../README.md#quick-start).

> [!WARNING]
> **Not tested on real hardware.** The OpenWrt publisher has only run in containers:
> simulated OpenWrt systems on a computer. The author has no OpenWrt device. If you have
> one, please help: check the items in [openwrt/TESTING.md](../openwrt/TESTING.md) and send
> the results in an issue, or send a pull request. Details:
> [Not tested on real hardware](#not-tested-on-real-hardware).

On this page:

- [Requirements](#requirements), with [Check your router first](#check-your-router-first)
- [Install](#install) (webhook)
- [MQTT](#mqtt), with [TLS (encryption)](#tls-encryption)
- [Update the publisher](#update-the-publisher)
- [Troubleshooting](#troubleshooting)
- [Settings](#settings)
- [Details (not needed for setup)](#details-not-needed-for-setup)
- [Not tested on real hardware](#not-tested-on-real-hardware)

Words used on this page:

- **Publisher**: the small script that runs on the router. It sends the list of connected
  Wi-Fi clients to Home Assistant.
- **Source**: the name of one router as Home Assistant knows it (Latin letters, digits, `_`
  and `-`).
- **Snapshot**: one report the publisher sends: access points, connected clients and DHCP
  names.
- **SSH**: a way to type commands on the router from your computer.
- **LuCI**: the router's web page.
- **uci**: OpenWrt's tool for changing settings from the command line.
- **procd**: OpenWrt's service manager. It starts and restarts the publisher.
- **sysupgrade**: OpenWrt's firmware upgrade.
- **SSID**: the name of a Wi-Fi network.
- **DHCP**: the router service that gives devices their addresses and names. On OpenWrt it is
  dnsmasq, or sometimes odhcpd.
- **hostapd** and **netifd**: the OpenWrt programs that run the Wi-Fi access points and the
  network interfaces. The publisher asks them through `ubus`, OpenWrt's internal message
  system.

## Requirements

- **OpenWrt 23.05 to 25.12**, the official OpenWrt image (the "stock image").
- **Webhook: nothing to install.** The official image has everything needed. Details: the
  publisher uses only `ubus` (netifd and hostapd), `jshn` and `uclient-fetch`, which the base
  image has.
- **MQTT:** one extra package with `mosquitto_pub`, an MQTT broker, and the MQTT integration
  in Home Assistant. See [MQTT](#mqtt).
- **SSH access to the router as `root`.** On OpenWrt, SSH is on by default. The user is
  `root`. The password is the one you use for the router's web page (LuCI).
- **A computer with `ssh` and `scp`.** macOS and Linux include them. On Windows 10 and 11
  they are usually installed already; if PowerShell does not find `ssh`, add **OpenSSH
  Client** under **Settings → Optional features**. Type the commands in Terminal on macOS,
  or in PowerShell on Windows: the `ssh` and `scp` commands on this page work the same there.

Two ways to send snapshots:

- **Webhook**: an HTTP POST to Home Assistant.
- **MQTT**: through an MQTT broker.

The publisher is `openwrt/presence-publisher.sh` in this repository. It needs three files
from the `openwrt` folder: `presence-publisher.sh`, `presence-publisher.init` and
`presence_publisher.config`. [Install, step 1](#1-get-the-files) shows how to get them.

### Check your router first

1. **The version must be 23.05 to 25.12.** LuCI shows it under **Status → Overview**. Or run
   `cat /etc/openwrt_release` on the router. 22.03 and older are not tested: their `ubus`
   replies and `uclient-fetch` differ. Reports are welcome; support is not promised.
2. **It must be the official OpenWrt image.** Firmware based on OpenWrt, such as GL.iNet 4.x,
   Turris OS and Teltonika RutOS, is not tested.
3. **The publisher must be able to see the Wi-Fi clients.** Run this on the router while
   Wi-Fi is on:

   ```sh
   ubus list 'hostapd.*'
   ```

   If it prints nothing, the publisher cannot see clients. This happens with some vendor
   Wi-Fi drivers. Then every snapshot is incomplete, and presence stays `unavailable`, never
   away. The publisher is of no use on such a router. Details: [Clients](#clients).

## Install

Install the publisher on **every** OpenWrt router or access point that serves Wi-Fi you want
to track. Give each one its own source name, such as `openwrt-ap1` and `openwrt-ap2`. List
every name under **Sources (comma-separated router names)**. If a phone moves to an access
point without a publisher, it is missing from the snapshots, and it turns away after the
away delay.

Which steps to do:

- **Webhook:** do steps 1 to 9.
- **MQTT:**
  1. Do step 1.
  2. Skip step 2. Do [MQTT step 1](#mqtt-1-prepare-home-assistant) instead.
  3. Do steps 3 to 5.
  4. Skip step 6. Do [MQTT steps 2 and 3](#mqtt-2-install-mosquitto_pub) instead.
  5. Do steps 7 to 9.

The examples use `192.168.1.1` for the router and `192.168.1.10:8123` for Home Assistant.
Use your own addresses.

### 1. Get the files

The Marketplace does not install the publisher. Get the files on your computer:

- download the source archive of a
  [release](https://github.com/petrouv/ha-router-push-presence/releases) (**Source code
  (zip)**) and unpack it;
- or run `git clone https://github.com/petrouv/ha-router-push-presence`.

Open a terminal in the top folder of the files: the one that contains the `openwrt` folder.
Run the computer commands below from there.

### 2. Prepare Home Assistant

1. Open the integration's settings: **Settings → Devices & services → Router Push Presence →
   Reconfigure**. (When you add the integration, the same fields are in its first form.)
2. Add the router's source name to **Sources (comma-separated router names)**. Example:
   `openwrt-ap1`. Use Latin letters, digits, `_` and `-` only.
3. Add the same name to **Sources delivered by webhook (comma-separated, optional)**.
4. Open **Configure → Show webhook addresses** and copy the address of this source.
   - If Home Assistant has no usable internal address, only the path `/api/webhook/<id>`
     is shown. (The internal address is the **Local network** address under **Settings →
     System → Network**.) Put your Home Assistant address in front of the path, for example
     `http://192.168.1.10:8123/api/webhook/<id>`.
   - Use Home Assistant's IP address, not a name that ends in `.local`, such as
     `homeassistant.local`. The router looks names up in ordinary DNS, which usually does not
     know `.local` names (they are found by mDNS).

For the webhook, the router never needs the source name: the address carries it.

The address is a secret. Anyone who knows it can send snapshots for this source. General
webhook rules (local networks only, answers, what is logged) are in
[docs/reference.md](reference.md#webhook).

### 3. Copy the files to the router

Run these on your computer, in the folder from step 1:

```sh
scp -O openwrt/presence-publisher.sh root@192.168.1.1:/usr/bin/presence-publisher
scp -O openwrt/presence-publisher.init root@192.168.1.1:/etc/init.d/presence-publisher
scp -O openwrt/presence_publisher.config root@192.168.1.1:/etc/config/presence_publisher
```

- The first line copies the publisher itself.
- The second copies the service file that starts it with the router.
- The third copies the settings file.
- `-O` makes `scp` use the older copy method that OpenWrt's SSH server understands.
- `scp` asks for the router's `root` password for each file.

If `scp` answers `unknown option -- O`, your `scp` is older and already uses the old method.
This happens, for example, with the `scp` built into Windows 10. Run the same three lines
without `-O`.

### 4. Log in to the router

```sh
ssh root@192.168.1.1
```

All the next commands run on the router.

### 5. Set file permissions

```sh
chmod 755 /usr/bin/presence-publisher /etc/init.d/presence-publisher
chmod 600 /etc/config/presence_publisher
```

- The first line makes the publisher and the service runnable.
- The second makes the settings file readable by `root` only. It will hold a secret.

### 6. Set the webhook address

```sh
uci set presence_publisher.main.webhook_url='http://192.168.1.10:8123/api/webhook/...'
uci set presence_publisher.main.enabled=1
uci commit presence_publisher
```

Replace the address between the quotes with the one you copied in step 2. Keep the quotes.

- The first line stores the address.
- The second lets the publisher run. `enabled=1` alone does not start it at boot: step 8
  does that. You need both.
- The third saves the settings.

### 7. Test it

```sh
presence-publisher dump        # prints a snapshot, sends nothing
presence-publisher once        # sends one; the result is in logread -e presence-publisher
```

`dump` shows what the publisher would send. Check:

- `"complete": true`. If `complete` is false, presence will show `unavailable`: see
  [Check your router first](#check-your-router-first).
- Your Wi-Fi names (`ssid`) under `interfaces`.
- Your phone's MAC address under `stations` (if it is connected).

`once` sends one snapshot. If the settings are wrong, it prints the error on screen. Read the
result in the log:

```sh
logread -e presence-publisher
```

- Webhook: success is `webhook: snapshots are accepted`.
- MQTT: success is `mqtt: snapshots are published`.

The log has one line per change of result. If the result has not changed since the last
line, no new line is added.

These lines show only that Home Assistant answered (webhook) or that the broker took the
message (MQTT). Home Assistant also answers `200` to a wrong address. So check in Home
Assistant too: **Configure → Add a device** now lists this router's clients, or
**Download diagnostics** shows the source as fresh. See
[Troubleshooting](#troubleshooting) if not.

`once` and `dump` work whatever `enabled` is.

### 8. Start the service

```sh
/etc/init.d/presence-publisher enable
/etc/init.d/presence-publisher start
```

- `enable` makes the service start when the router boots.
- `start` starts it now.

`enabled=1` (step 6) lets the publisher run. `enable` here makes it start at boot. You need
both. To stop it for good, set `enabled=0`, or run `/etc/init.d/presence-publisher disable`.

The log then shows `started: webhook every 15 seconds` (MQTT: `started: mqtt every 10
seconds`). That line confirms the service is running.

### 9. Keep the files over a firmware upgrade

This step is for both webhook and MQTT.

A firmware upgrade (sysupgrade) removes files it does not know about. List the publisher's
files in `/etc/sysupgrade.conf` so they are kept. Run on the router:

```sh
echo /usr/bin/presence-publisher >> /etc/sysupgrade.conf
echo /etc/init.d/presence-publisher >> /etc/sysupgrade.conf
echo /etc/rc.d/S99presence-publisher >> /etc/sysupgrade.conf
```

Or in LuCI: **System → Backup / Flash Firmware**, tab **Configuration**. Add these three
lines and save:

```
/usr/bin/presence-publisher
/etc/init.d/presence-publisher
/etc/rc.d/S99presence-publisher
```

- The third file is created by `enable` in step 8.
- The settings in `/etc/config` are kept anyway.
- MQTT users also lose `mosquitto_pub` in an upgrade: see
  [After a firmware upgrade](#after-a-firmware-upgrade).

This has not yet been checked on a real upgrade: see
[Not tested on real hardware](#not-tested-on-real-hardware).

## MQTT

Use MQTT if you already run an MQTT broker and the MQTT integration in Home Assistant. Do
these steps in the order given in [Install](#install).

### MQTT 1. Prepare Home Assistant

- List the source under **Sources (comma-separated router names)** only.
- Do **not** list it under **Sources delivered by webhook (comma-separated, optional)**. A
  webhook source is received by webhook only: it has no MQTT subscription, so its MQTT
  snapshots would be ignored.

### MQTT 2. Install mosquitto_pub

Choose one package:

| Package | When to use |
|---|---|
| `mosquitto-client-nossl` | Plain MQTT, no encryption. |
| `mosquitto-client-ssl` | MQTT over TLS (encrypted). It pulls in OpenSSL, a package of about 1.7 MB. |

```sh
opkg update && opkg install mosquitto-client-nossl   # OpenWrt 23.05 and 24.10
apk update && apk add mosquitto-client-nossl         # OpenWrt 25.12
```

Run only the line for your OpenWrt version. OpenWrt 25.12 uses `apk`; older versions use
`opkg`. If `opkg` is not found, use the `apk` line. Replace `nossl` with `ssl` for TLS.

The two packages conflict. To change from one to the other, remove the installed one
first:

- OpenWrt 23.05 and 24.10: `opkg remove mosquitto-client-nossl libmosquitto-nossl`.
- OpenWrt 25.12: `apk del mosquitto-client-nossl` (it removes the library by itself).

### MQTT 3. Set the MQTT settings

Replace every value with yours.

```sh
uci set presence_publisher.main.transport=mqtt
uci set presence_publisher.main.source=openwrt-ap1           # as in Home Assistant
uci set presence_publisher.main.base_topic=router-push-presence # the integration's base topic (its default)
uci set presence_publisher.main.broker=192.168.1.10
uci set presence_publisher.main.username=presence            # only if your broker asks for a login
uci set presence_publisher.main.password='...'               # only if your broker asks for a login
uci set presence_publisher.main.enabled=1
uci commit presence_publisher
presence-publisher once
```

- `transport=mqtt` switches from webhook to MQTT.
- `source` is the router's name, exactly as in Home Assistant. Required.
- `base_topic` is the integration's **MQTT base topic**. `router-push-presence` is its
  default. Required: the publisher has no default of its own.
- `broker` is the address of your MQTT broker. Required. If your broker runs inside Home
  Assistant (the Mosquitto broker app), `broker` is your Home Assistant address.
- `username` and `password` are the broker login for this router. Set them only if your
  broker asks for a login. A password needs a user name.
- `enabled=1` lets the publisher run (see [step 8](#8-start-the-service)).
- `once` sends one snapshot to test it. Read the result with `logread -e presence-publisher`.
  Success is `mqtt: snapshots are published`.

Then continue with [Install, step 7](#7-test-it): test, then start the service as in
[step 8](#8-start-the-service), then keep the files as in
[step 9](#9-keep-the-files-over-a-firmware-upgrade).

### What is sent

Details for broker setup:

- Topic: `<base_topic>/sources/<source>`.
- MQTT 5, so that the broker can say it refused a message. Mosquitto supports it from
  version 1.6.
- QoS 1, never retained, in a clean session. (These are MQTT delivery options: the broker
  confirms each message, does not keep it for later subscribers, and keeps nothing between
  connections.)
- Client id: `presence-<source>`. To set another one:
  `uci set presence_publisher.main.client_id=<id>`. Two publishers must not share one client
  id.
- `port` defaults to 1883.

The broker user needs permission to write `<base_topic>/sources/<source>`. (The broker's
access rules are called its ACL.)

### TLS (encryption)

Skip this unless your broker uses encryption.

TLS needs `mosquitto-client-ssl`. TLS is on when any of these is set:

- `uci set presence_publisher.main.tls=1`;
- `cafile`, `capath` or `certfile`;
- port 8883 (on that port `mosquitto_pub` uses TLS by itself).

With TLS on, the port defaults to 8883.

Which broker certificates are trusted:

- `cafile`: a PEM certificate file, such as the CA (the certificate that signed the broker's
  certificate) of a self-signed broker certificate. Example:
  `uci set presence_publisher.main.cafile=/etc/presence-publisher/ca.crt`.
- `capath`: a directory of `<hash>.0` files.
- Neither set: the system CAs of the `ca-bundle` package, which the base image has.

The broker's certificate must name the broker exactly as you wrote `broker`. If `broker` is
a host name, the certificate must list that host name. If it is an IP address, the
certificate must list that IP address. (Both go in the certificate's "subject alternative
names".)

`certfile` and `keyfile` add a client certificate, if the broker asks for one. They go
together.

Put these files under `/etc`. For example, on the router:

```sh
mkdir -p /etc/presence-publisher
```

Then on your computer:

```sh
scp -O ca.crt root@192.168.1.1:/etc/presence-publisher/
```

- Keep the key at mode 600: `chmod 600 /etc/presence-publisher/client.key`.
- List these files in `/etc/sysupgrade.conf` too, the same way as in
  [step 9](#9-keep-the-files-over-a-firmware-upgrade). Example:
  `echo /etc/presence-publisher/ca.crt >> /etc/sysupgrade.conf`.
- Save with `uci commit presence_publisher`, then run
  `/etc/init.d/presence-publisher reload`.

### After a firmware upgrade

A firmware upgrade (sysupgrade) installs only the packages of the image. So `mosquitto_pub`
is gone afterwards:

- the service logs `transport mqtt needs mosquitto_pub (package mosquitto-client-nossl or
  -ssl)`;
- procd stops retrying after five attempts.

To fix it, do one of these:

- Install the package again as above, then run `/etc/init.d/presence-publisher restart`.
- Or build the package into the image (firmware selector, `owut` or the image builder).

## Update the publisher

Updating the integration in Home Assistant does **not** update the router script.

To update the publisher:

1. Download the new release, as in [step 1](#1-get-the-files).
2. Copy only the script, and the service file if it changed. Run on your computer:

   ```sh
   scp -O openwrt/presence-publisher.sh root@192.168.1.1:/usr/bin/presence-publisher
   scp -O openwrt/presence-publisher.init root@192.168.1.1:/etc/init.d/presence-publisher
   ```

   **Do not copy `presence_publisher.config` again.** It would replace your settings with the
   template: `enabled '0'` and an empty webhook address. Your webhook address or MQTT
   password would be lost, and the publisher would stop at the next restart or reload.
3. On the router:

   ```sh
   chmod 755 /usr/bin/presence-publisher /etc/init.d/presence-publisher
   /etc/init.d/presence-publisher restart
   ```

## Troubleshooting

### First checks

Run these on the router:

- `/etc/init.d/presence-publisher status`: shows whether the service runs.
- `logread -e presence-publisher`: the publisher's log.
- `presence-publisher once`: sends one snapshot. A settings error is printed on screen.

The log has one line per change of result, not one per snapshot.

Then check Home Assistant: **Download diagnostics** shows each source's last snapshot and
the reason of the last rejected one. See
[Diagnostics and rejected snapshots](reference.md#diagnostics-and-rejected-snapshots) and
the README's [Troubleshooting](../README.md#troubleshooting).

### Webhook log lines

| Log line | What it means |
|---|---|
| `webhook: snapshots are accepted` | Home Assistant answered `200`. This alone does not prove that snapshots arrive: Home Assistant also answers `200` to a wrong or unknown address, and to a request from outside the local networks. See [docs/reference.md](reference.md#webhook). Check that the source is fresh in the [diagnostics](reference.md#diagnostics-and-rejected-snapshots). |
| `webhook: HTTP error 400` | Home Assistant rejected the snapshot. The reason is in Home Assistant's log and [diagnostics](reference.md#diagnostics-and-rejected-snapshots): `uclient-fetch` does not keep the body of an error answer. |
| `webhook: HTTP error` with another code | See the answer codes in [docs/reference.md](reference.md#responses). |
| `webhook: no answer in N seconds` | Home Assistant did not answer in time. |
| `webhook: Connection error: ...`, `webhook: ... timed out`, `webhook: Failed to ...` | The router cannot reach Home Assistant at that address and port. Check the address, and that Home Assistant runs. |
| `webhook: send failed (exit code N)` | `uclient-fetch` failed without one of the messages above. |
| `webhook: no time was left to send in this interval` | Reading the router left less than a second of the interval for sending. Nothing was sent. (`mqtt:` instead of `webhook:` for MQTT.) |
| `started: webhook every 15 seconds` | The service started (MQTT: `started: mqtt every 10 seconds`). The number is the interval. |

A settings error is logged too: see [Settings errors](#settings-errors).

### MQTT log lines

| Log line | What it means |
|---|---|
| `mqtt: snapshots are published` | The broker accepted the snapshots. This does not show that Home Assistant got them. Check that the source turns fresh in Home Assistant's [diagnostics](reference.md#diagnostics-and-rejected-snapshots). If it does not, check that `base_topic` and `source` match the integration exactly. |
| `mqtt: Connection error: Not authorized` | Wrong user name or password. |
| `mqtt: the broker refused the message (Not authorized)` | The broker's ACL (access rules) does not let this user write `<base_topic>/sources/<source>`. For example, a typo in the topic of the ACL. |
| `mqtt: Error: Connection refused` | No broker on that address and port. |
| `mqtt: no answer in N seconds` | The broker does not answer. |
| `mqtt: TLS handshake failed (Error: Protocol error)` | A certificate the CA did not sign, a broker name the certificate lacks, or no TLS on that port. |
| `mqtt: Error: The connection was lost` | The broker wants a client certificate. Or, with some OpenSSL versions, no TLS on that port. |
| `mqtt: the broker refused the message (no reason given)` | The broker refused the message without a reason. Check its ACL and its log. |
| `mqtt: publish failed (exit code N)` | `mosquitto_pub` failed without one of the messages above. `N` is its exit code. |
| `mqtt: /var/run/presence-publisher/mosquitto_pub cannot be written` | The publisher could not write the file with the MQTT settings, for example because `/tmp` is full (`/var/run` is in `/tmp` on OpenWrt). Nothing was sent. |
| `mqtt: no time was left to send in this interval` | Reading the router left less than a second of the interval for sending. Nothing was sent. |

The publisher cannot see whether Home Assistant accepted a message. The reason for a
rejected one is in Home Assistant's log and diagnostics.

### Settings errors

A settings error stops the service and logs the reason. `presence-publisher once` also
prints it on screen. The errors are:

- `/etc/config/presence_publisher cannot be read`
- `transport must be webhook or mqtt`
- `webhook_url is not set or is not an http:// or https:// address`
- `transport mqtt needs mosquitto_pub (package mosquitto-client-nossl or -ssl)`
- `broker is not set`
- `source must consist of A-Z, a-z, 0-9, _ and -` (also shown when `source` is missing)
- `base_topic must consist of A-Z, a-z, 0-9, _, - and /, not ending with /` (also shown
  when `base_topic` is missing)
- `an mqtt option contains a line break`
- `password needs username`
- `certfile and keyfile go together`
- `TLS needs mosquitto-client-ssl instead of mosquitto-client-nossl`
- `a TLS file (cafile, certfile or keyfile) cannot be read`
- `capath is not a directory`
- `port must be a number`
- `interval must be a number of seconds from 5 to 300`
- `/var/run/presence-publisher cannot be created`

procd retries up to five times, waiting 60 seconds between attempts. Then it gives up until
the next start or reload. After fixing the settings, run
`/etc/init.d/presence-publisher restart`.

## Settings

All settings are in `/etc/config/presence_publisher`, section `main`.

To change a setting, run on the router:

```sh
uci set presence_publisher.main.<option>='<value>'
uci commit presence_publisher
/etc/init.d/presence-publisher reload
```

| Option | Meaning | Default |
|---|---|---|
| `enabled` | `1` lets the service run. To start it at boot, also run `/etc/init.d/presence-publisher enable` ([step 8](#8-start-the-service)). | `0` |
| `transport` | `webhook` or `mqtt`. | `webhook` |
| `interval` | Seconds from the start of one snapshot to the start of the next, 5 to 300. | 15 (webhook), 10 (MQTT) |
| `hosts` | `0` leaves DHCP leases and static host names out. Home Assistant then gets no names or IP addresses from this router. | `1` |
| `webhook_url` | Webhook: the source's address from Home Assistant. A secret. | Empty. Until you set it ([step 6](#6-set-the-webhook-address)), the publisher stops with `webhook_url is not set or is not an http:// or https:// address`. |
| `source` | MQTT: the source name, as in Home Assistant. **Required for MQTT.** | — |
| `base_topic` | MQTT: the integration's MQTT base topic. **Required for MQTT.** | — (the integration's default is `router-push-presence`) |
| `broker` | MQTT: the broker's address. **Required for MQTT.** | — |
| `port` | MQTT: the broker's port. | 1883, or 8883 with TLS |
| `username`, `password` | MQTT: the broker login, only if the broker asks for one. A password needs a user name. | — |
| `client_id` | MQTT: client id. Two publishers must not share it. | `presence-<source>` |
| `tls`, `cafile`, `capath`, `certfile`, `keyfile` | MQTT: TLS, see [TLS](#tls-encryption). | off |

When settings take effect:

- After `uci commit`, run `/etc/init.d/presence-publisher reload`.
- `presence-publisher once` uses new settings at once, but only for its own snapshot.
- Wi-Fi and DHCP settings are read anew for every snapshot.
- `once` and `dump` work whatever `enabled` is.

## Details (not needed for setup)

### How the service runs

- A procd service sends one snapshot every 15 seconds (MQTT: 10).
- The time is measured from start to start. It can be up to a second less, because busybox
  (OpenWrt's set of basic commands) sleeps whole seconds.
- Two runs never happen at once. This holds also with `presence-publisher once` or a restart
  during a run.
- A run always ends within the interval:
  - Reading the router may use the first half of the interval. A read from the router (a
    `ubus` call) starts only in that half. It may run until the half ends, rounded up to a
    whole second. A read that is cut short makes the snapshot incomplete.
  - Sending gets the rest of the interval. A send that gets no answer (a broker that is slow
    or hangs) is ended when the interval ends.

### What the publisher reads

The publisher changes nothing on the router. It only reads.

#### Access points

- Every `wifi-iface` in mode `ap` (the default) that has an SSID.
- Its id is the uci section name, such as `default_radio0`.
- An unnamed section gets an id like `@wifi-iface[2]`. Adding or removing any `wifi-iface`
  section before it, named or not, renumbers it. So give sections names. LuCI does this.
- A section on several radios gives `<section>/<radio>`.
- Its name is the radio and band, such as `radio0 (2.4 GHz)`.
- A disabled section or radio is sent with `enabled` false.
- An interface whose radio is down is sent as not running.
- An access point is also sent as not running when hostapd runs other access points but has
  not set up this one yet. Example: a 5 GHz network that waits out the radar check (DFS),
  about a minute.

What this means for you: if you set up Wi-Fi in LuCI, the sections already have names, so
there is nothing to do. A hand-made unnamed section can change its id. Home Assistant then
sees a different access point (see
[docs/reference.md](reference.md#access-point-catalog)).

#### Clients

- Clients are stations that hostapd reports as `authorized` (they have finished joining the
  Wi-Fi).
- These make the snapshot incomplete:
  - a station list or status that cannot be read;
  - a client on an access point without an SSID, or on one netifd does not manage;
  - an access point that netifd has set up while hostapd has no ubus object at all. This
    happens with a vendor Wi-Fi driver, or briefly while hostapd restarts. Whether the
    access point runs is then left open (no `running`). With such a driver every snapshot
    is incomplete: see [Check your router first](#check-your-router-first).
- The wired 802.1X ports of hostapd (25.12) are not access points. (802.1X is a login method
  for network ports.)
- Client, mesh and monitor interfaces are not listed.

#### Hosts (DHCP names)

- The publisher reads dnsmasq leases: the `leasefile` of each dnsmasq section,
  `/tmp/dhcp.leases` by default.
- When `odhcpd.maindhcp` is `1`, it reads odhcpd's leases instead.
- The name of a static lease (`config host`) is sent as `label` instead of the client's host
  name.
- A static lease without a current lease is sent with its name only.
- An access point without a DHCP server sends only its static leases, if any.

DHCP gives names and IP addresses only. It is never used as proof that someone is home.

What this means for you: the name you give a device as a static lease (in LuCI under
**Network → DHCP and DNS → Static Leases**) becomes its name in Home Assistant. With
`hosts=0`, Home Assistant gets no names or IP addresses from this router.

### Secrets

- `/etc/config/presence_publisher` holds the webhook address or the MQTT password. Keep it at
  mode 600. `uci commit` keeps the mode. A backup includes the file.
- Neither secret is logged or printed.
- The MQTT password reaches `mosquitto_pub` through its options file
  `/var/run/presence-publisher/mosquitto_pub`. It is mode 600, in a directory of mode 700, in
  RAM. The password is never on the command line or in the environment.
- `uclient-fetch` takes the webhook address only as an argument. So, for as long as each
  POST takes, other users of the router can see it in `ps` (the list of running programs).
  On a router where only `root` logs in, that changes nothing.

### Webhook body format

OpenWrt 23.05 sends the body as `application/x-www-form-urlencoded`, because its
`uclient-fetch` cannot set a header. Home Assistant accepts it. 24.10 and newer send
`application/json`.

## Not tested on real hardware

The author has no OpenWrt device. So the publisher has never run on a real router.

What was tested, in containers (simulated OpenWrt systems on a computer) of OpenWrt 23.05.6,
24.10.8 and 25.12.6:

- The tests run the real busybox, uci, jshn, uclient-fetch and mosquitto_pub.
- A container has no radios. So `ubus` is answered with hand-written replies, modelled on the
  netifd, hostapd and odhcpd sources.
- MQTT is tested against a mosquitto broker in the container: with a password, over TLS with
  a self-signed CA (`cafile`, `capath`, the system CAs, a client certificate), and with the
  failures listed above.

Not tested:

- real hardware;
- Wi-Fi 7 multi-link (MLO) interfaces of 25.12;
- a real firmware upgrade.

The publisher is written so that a reply it does not expect makes a snapshot incomplete
(presence `unavailable`), never a false away.

**You can help.** If you run OpenWrt, any checked item helps.
[openwrt/TESTING.md](../openwrt/TESTING.md) lists what is still open and how to check it on a
device. Please report what you find in an issue, with the device, the OpenWrt version and
the outputs asked for. Before posting, remove Wi-Fi keys and replace MAC addresses, names,
SSIDs and public IP addresses with made-up ones. Pull requests with fixes are welcome too.
