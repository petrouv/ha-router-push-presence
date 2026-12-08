# Keenetic (experimental)

This page explains how to make a Keenetic router report its Wi-Fi clients to Home Assistant.
You install a few packages, copy three files to the router and start a service.

Set up the integration in Home Assistant first: see the [Quick start](../README.md#quick-start).

> [!WARNING]
> **This publisher has never run on a Keenetic.** The author has no Keenetic router. The
> script was written from public examples of the router's data (RCI dumps) and from
> documentation. It is tested only against a stand-in for the router (see
> [Not tested on a Keenetic](#not-tested-on-a-keenetic)).
>
> If you own a Keenetic, please help. Check the items in
> [keenetic/TESTING.md](../keenetic/TESTING.md) and report the results in an issue, or send a
> pull request with a fix. Reports and anonymised outputs of the RCI commands listed there
> are welcome.
>
> Before you post any output, remove your Wi-Fi keys and replace MAC addresses, names and
> SSIDs: see "Before you post an output" in
> [keenetic/TESTING.md](../keenetic/TESTING.md#before-you-post-an-output).

Words used on this page:

- **Publisher**: the small script that runs on the router. It sends the list of connected
  Wi-Fi clients to Home Assistant. Here it is `keenetic/presence-publisher.sh` in this
  repository.
- **Source**: the name of one router as Home Assistant knows it (Latin letters, digits, `_`
  and `-`).
- **Snapshot**: one report the publisher sends: the router's Wi-Fi access points, the
  connected Wi-Fi clients and the names of known devices.
- **Service**: the publisher running in the background. It sends a snapshot every few
  seconds.

The publisher only reads. It changes nothing on the router.

## Requirements

- A Keenetic router with the **OPKG component** (Open Package support) installed.
- **Entware** on a USB drive or on the router's internal storage.
  - Entware is an add-on that lets the router run extra programs from a USB drive or its
    internal storage. OPKG is the router component it needs.
  - How to install it: [Install Entware](#install-entware) below.
- SSH access to the Entware shell. Entware's SSH is on **port 222** if the router's own
  **SSH server** component is installed, and on port 22 if not (see
  [step 3](#3-log-in-to-the-router)).
- A computer with `ssh` and `scp`. macOS and Linux have them built in. On Windows 10 and 11
  they are usually installed already; if PowerShell does not find `ssh`, add **OpenSSH
  Client** under **Settings → Optional features**. The commands below work the same in
  PowerShell.
- The Entware packages `curl`, `jq` and `flock` (installed in [step 4](#4-install-the-packages)).
- For MQTT only:
  - the Entware package `mosquitto-client-nossl`, or `mosquitto-client-ssl` for TLS;
  - an MQTT broker, and the MQTT integration set up in Home Assistant (see the README's
    [Quick start, step 2](../README.md#2-choose-mqtt-or-webhook)).
- Router Push Presence installed in Home Assistant (see the
  [Quick start](../README.md#quick-start)).

> [!IMPORTANT]
> **Keenetic Wi-Fi System (mesh) with extenders.** A Wi-Fi System has a **controller** (the
> main router) and **extenders** (extra Keenetic devices that extend its Wi-Fi). An
> extender's **backhaul** is its own link to the main router.
>
> - A device shows `home` only while it is connected to the main router's own Wi-Fi.
> - On an extender, or when it is gone, it shows `unavailable`, never Away.
> - Run the publisher on the main router (the controller) or on standalone routers only.
>   Do not run it on an extender (see [keenetic/TESTING.md](../keenetic/TESTING.md), item
>   10).
>
> Details: [Wi-Fi System (mesh)](#wi-fi-system-mesh).

### Install Entware

Keenetic's guides show how to install the OPKG component and Entware. Keenetic publishes
each guide separately for each model. The steps are the same; each model's page names the
installer archive that fits its processor. More about the component:
[OPKG](https://support.keenetic.com/hero/kn-1011/en/18481-opkg.html).

**On a USB drive** (for a Keenetic with a USB port):
[Installing the Entware repository on a USB drive](https://support.keenetic.com/hero/kn-1012/en/20980-installing-the-entware-repository-on-a-usb-drive.html).
In short:

- The drive must be formatted as ext4.
- Install the **Open Package support** component.
- Put the installer archive for your router's processor into the folder `install` on the
  drive.
- On the **OPKG** page select the drive and save. Follow the installation in the system log.
- Log in over SSH as `root` with the password `keenetic` (see [step 3](#3-log-in-to-the-router)).

**On the internal storage**, without a USB drive:
[Installing OPKG Entware in the router's internal memory](https://support.keenetic.com/hero/kn-1012/en/18482-installing-opkg-entware-in-the-router-s-internal-memory.html).
How it differs:

- It needs KeeneticOS 3.7 or newer, and only some models support it. Keenetic does not list
  them. The guide is published for some models, for example Hero (KN-1011, KN-1012), Titan
  (KN-1811, called Ultra in Russia), Peak (KN-2710) and Hopper (KN-3810, KN-3811). Look for
  it among the guides of your model.
- Install two components: **Open Package support** and **Kernel modules for filesystems
  support**.
- On the **OPKG** page set the drive to **Internal storage** and save.
- Then install Entware with a command in the router's own command line (CLI). Keenetic's
  [SSH guide](https://support.keenetic.com/hero/kn-1012/en/22340-ssh-remote-access-to-the-router-command-line.html)
  shows how to open it over SSH. That needs a third component, **SSH server**; with it
  installed, Entware's SSH is on port 222 (see [step 3](#3-log-in-to-the-router)). The
  router can download the installer itself. For example, for a model with an ARM64 (aarch64)
  processor:

  ```
  opkg disk storage:/ https://bin.entware.net/aarch64-k3.10/installer/aarch64-installer.tar.gz
  ```

  For another processor, use the installer that your model's guide names. If the download
  fails, upload the archive into a folder `install` on the internal storage (in the web
  interface, where USB drives are managed), then run `opkg disk storage:/`.
- The log then warns `UBIFS partition is not tested. Please, use ext2/ext3/ext4 if something
  goes wrong`. This is Entware's own warning: the file system of the internal storage (UBIFS)
  is less tested than the ext4 of a USB drive.
- To open the Entware shell, run `exec sh` in the router's command line, or log in over SSH
  as `root` with the password `keenetic` (see [step 3](#3-log-in-to-the-router)). Change the
  password with `passwd`.
- The guide also shows how to remove Entware from the internal storage.

Either way, Entware is mounted at `/opt`, where the next steps put the publisher.

## Install

These steps use the webhook, which needs no MQTT broker.

**For MQTT:** in step 1, list the source under **Sources (comma-separated router names)**
only, and do not copy a webhook address. Do steps 2 to 5. Then follow [MQTT](#mqtt) instead
of steps 6 to 8.

The examples use `192.168.1.1` for the router and `192.168.1.10:8123` for Home Assistant.
Use your own addresses.

### 1. Prepare Home Assistant

The router needs a **source** name, for example `keenetic`.

1. Open the integration's settings: **Settings → Devices & services → Router Push Presence**,
   then **Reconfigure** in the entry's menu. (Or fill the fields when you add the
   integration.)
2. Add the source name to **Sources (comma-separated router names)**.
3. Add the same name to **Sources delivered by webhook (comma-separated, optional)**.
4. Open **Configure → Show webhook addresses** and copy the address of this source.
   - Home Assistant builds the address from its local network address (its internal
     address, set in **Settings → System → Network**).
   - If it has no usable internal address, only the path `/api/webhook/<id>` is shown. Put
     your Home Assistant address in front of it, for example
     `http://192.168.1.10:8123/api/webhook/<id>`.
   - Use Home Assistant's IP address, not a name that ends in `.local`, such as
     `homeassistant.local`. The router looks names up in ordinary DNS, which usually does not
     know `.local` names (they are found by mDNS).

The webhook address is a secret: anyone who knows it can send snapshots for that source.
Home Assistant accepts this address only from your local network. Details:
[docs/reference.md#webhook](reference.md#webhook).

### 2. Copy the files to the router

Installing the integration does not install the router scripts. Updating the integration
does not update them either. Get them on a computer:

- download the source archive of the
  [release](https://github.com/petrouv/ha-router-push-presence/releases) that matches your
  installed integration (**Source code (zip)**) and unpack it;
- or download the repository from GitHub as a ZIP file, or run
  `git clone https://github.com/petrouv/ha-router-push-presence`. This is the latest
  development version, which may differ from your installed release.

Run these on your computer, in the top folder of the repository (the one that contains the
`keenetic` folder):

```sh
scp -O -P 222 keenetic/presence-publisher.sh root@192.168.1.1:/opt/bin/presence-publisher
scp -O -P 222 keenetic/S99presence-publisher root@192.168.1.1:/opt/etc/init.d/S99presence-publisher
scp -O -P 222 keenetic/presence-publisher.conf root@192.168.1.1:/opt/etc/presence-publisher.conf
```

- The first line copies the publisher itself.
- The second copies the service script. It starts the publisher with the router.
- The third copies the settings file.
- `-P 222` is the port of Entware's SSH. Use `-P 22` if the router does not have the SSH
  server component (see [step 3](#3-log-in-to-the-router)). Note the capital `P`: `scp` uses
  `-P`, while `ssh` uses a small `-p`.
- `-O` makes `scp` use the older copy method (SCP). `scp` of OpenSSH 9.0 and newer uses SFTP
  by default. Entware's SSH server is dropbear, which has no SFTP server of its own, so
  without `-O` the copy fails (unless `openssh-sftp-server` is installed in Entware). If
  your `scp` says it does not know `-O`, it is older and already uses the old method: leave
  `-O` out.

The user is `root`. Entware's first password is `keenetic`, as Keenetic's guide says. Change
it with `passwd` after you log in.

### 3. Log in to the router

```sh
ssh -p 222 root@192.168.1.1
```

- Port 222 is the Entware shell. It is used when the router's own SSH server component is
  installed. Without it, Entware's SSH is on port 22: use `-p 22`.
- `opkg` and all the next commands run in this shell, on the router.

### 4. Install the packages

```sh
opkg update && opkg install curl jq flock
```

### 5. Set file permissions

```sh
chmod 755 /opt/bin/presence-publisher /opt/etc/init.d/S99presence-publisher
chmod 600 /opt/etc/presence-publisher.conf
```

- The first line makes the publisher and the service script runnable.
- The second makes the settings file readable by `root` only. It will hold a secret.

### 6. Set the webhook address

Open the settings file in the `vi` editor:

```sh
vi /opt/etc/presence-publisher.conf
```

Find the line that starts with `WEBHOOK_URL=`. Replace the whole value, host included, with
the address from step 1. The address must stay inside the single quotes:

```sh
WEBHOOK_URL='http://192.168.1.10:8123/api/webhook/...'
```

In the file you copied, `WEBHOOK_URL=''` is empty. While it is empty, the publisher stops with
`WEBHOOK_URL is not set or is not an http:// or https:// address`.

How to edit in `vi`:

1. Move to the line with the arrow keys.
2. Press `i` to start typing. Change the line.
3. Press `Esc`, type `:wq` and press `Enter` to save and quit. (`:q!` quits without
   saving.)

### 7. Test it

```sh
presence-publisher dump        # prints a snapshot, sends nothing
presence-publisher once        # sends one; the result is in the system log
```

- `dump` shows what the router would send. Check that your access points and the connected
  clients are listed.
- `once` sends one snapshot. It prints nothing when it works. It prints settings errors and
  missing tools on the screen, for example `curl is missing (opkg install curl)`.
- The result goes to the router's **system log**, with the tag `presence-publisher`. In the
  router's web interface, open **Management → Diagnostics**, and in the **System log**
  section press **Show log**. Look for
  `webhook: snapshots are accepted`.
- A line is written only when the result changes. So running `once` again may add no new
  line.

> [!NOTE]
> It is not yet confirmed that these lines reach the KeeneticOS system log
> ([keenetic/TESTING.md](../keenetic/TESTING.md), item 7). If you see nothing there, check in
> Home Assistant instead (below), and please report it.

`webhook: snapshots are accepted` means only that Home Assistant answered `200`. A wrong
address, or a request from outside the local network, gets `200` too and is ignored. See
[docs/reference.md#webhook](reference.md#webhook). To be sure, check in Home Assistant:

- **Configure → Add a device** should list this router's clients; or
- **Download diagnostics** should show a recent snapshot for the source.

### 8. Start the service

```sh
/opt/etc/init.d/S99presence-publisher start
/opt/etc/init.d/S99presence-publisher check
```

- `start` starts the service. From now on it sends a snapshot every 15 seconds.
- `check` should print `alive`. If it prints `dead`, the service stopped, usually on a
  settings error. Run `presence-publisher once` to see the error on the screen.

**Next:** add the devices to track ([README Quick start, step 5](../README.md#5-add-the-devices-to-track))
and assign the trackers to people ([step 6](../README.md#6-assign-trackers-to-people)).

## Run, stop and change settings

- KeeneticOS should start the service when it mounts the Entware storage (`/opt`), for
  example after the router starts. **This is not confirmed.** One report (KN-3610,
  KeeneticOS 5.0) says Entware start scripts did not run after a reboot. After a reboot or a
  firmware update, run `/opt/etc/init.d/S99presence-publisher check`. It should print
  `alive`.
- `/opt/etc/init.d/S99presence-publisher check` prints `alive` while the service runs, and
  `dead` otherwise.
- To stop the service: `/opt/etc/init.d/S99presence-publisher stop`.
- To keep the service from starting, set `ENABLED=no` in the service script
  `/opt/etc/init.d/S99presence-publisher`. This only keeps it from starting. `stop` ends a
  service that runs now.
- After you change `/opt/etc/presence-publisher.conf`, run
  `/opt/etc/init.d/S99presence-publisher restart` to apply it.

### Timing

- A snapshot is made every **15 seconds** by webhook, every **10 seconds** by MQTT.
- `INTERVAL` sets another period, from **5 to 300** seconds.
- The time is shared out as on OpenWrt:
  - Reading the router may take up to half the interval. A read that is cut short makes the
    snapshot incomplete.
  - Sending gets the rest. If less than a second is left, nothing is sent. The log then says
    `no time was left to send in this interval`.
- A run ends within its interval, and two runs never overlap.
- Details: [docs/openwrt.md#how-the-service-runs](openwrt.md#how-the-service-runs).

## MQTT

Use MQTT instead of the webhook if the MQTT integration is set up in Home Assistant (see the
README's [Quick start, step 2](../README.md#2-choose-mqtt-or-webhook)).

First do the steps of [Install](#install) as its MQTT note says. Then:

1. In Home Assistant, list the source under **Sources (comma-separated router names)**
   only. Do not list it under **Sources delivered by webhook (comma-separated, optional)**.
   If you listed it there earlier, remove it. A source listed under webhook sources is
   received by webhook only, so it does not receive MQTT snapshots.
2. On the router, install the MQTT client:
   - `opkg install mosquitto-client-nossl` for plain MQTT, or
   - `opkg install mosquitto-client-ssl` for TLS.
3. In `/opt/etc/presence-publisher.conf` (edit it with `vi` as in
   [step 6](#6-set-the-webhook-address)), set the lines below. In the file you copied, the
   MQTT lines start with `#`, which switches a line off. **Remove the `#` at the start of
   each line you set.**
   - `TRANSPORT='mqtt'`
   - `SOURCE`: the source name, as in Home Assistant.
   - `BASE_TOPIC`: must be set. Use the integration's **MQTT base topic**
     (`router-push-presence` unless you changed it).
   - `BROKER`: the broker's address.
   - `USERNAME` and `PASSWORD`, if the broker needs them.
4. Run `presence-publisher once` and look for `mqtt: snapshots are published` in the system
   log. Other lines: [docs/openwrt.md#mqtt-log-lines](openwrt.md#mqtt-log-lines).
5. Run `/opt/etc/init.d/S99presence-publisher restart`, then
   `/opt/etc/init.d/S99presence-publisher check`. It should print `alive`.

The topic, QoS, client id and TLS work as on OpenWrt (see
[docs/openwrt.md#mqtt](openwrt.md#mqtt)). The settings are shell variables in capital
letters. Skip the OpenWrt-only parts there: `uci`, `apk`, `sysupgrade` and `procd`. In short:

- Each snapshot goes to `<BASE_TOPIC>/sources/<SOURCE>` with QoS 1. It is never retained.
- The client id is `presence-<SOURCE>` by default. `CLIENT_ID` sets another one. Two
  publishers must not share one.
- `PORT` is 1883 by default, or 8883 with TLS.
- TLS needs `mosquitto-client-ssl`. It is on with `TLS='1'`, with `CAFILE`, `CAPATH` or
  `CERTFILE`, or with port 8883.
- Without `CAFILE` and `CAPATH`, the system CAs are trusted (package `ca-bundle`).
- The broker's certificate must name the broker as written in `BROKER`.
- `CERTFILE` and `KEYFILE` add a client certificate, if the broker asks for one. They go
  together. Keep the key at mode 600 (readable by `root` only).

The MQTT code is that of the OpenWrt publisher. It was tested there against a broker, but not
with Entware's `mosquitto-client-nossl` or `-ssl` packages.

## Settings

All settings are in `/opt/etc/presence-publisher.conf`, written as `NAME='value'`. A line
that starts with `#` is switched off: the setting keeps its default.

| Setting | What it does | Default |
|---|---|---|
| `TRANSPORT` | `webhook` or `mqtt`. | `webhook` |
| `INTERVAL` | Seconds from the start of one snapshot to the next, 5 to 300. | 15 (webhook), 10 (MQTT) |
| `HOSTS` | `0` leaves out device names and IP addresses (the hosts). Connected Wi-Fi clients are still sent, so presence still works. | `1` |
| `WEBHOOK_URL` | Webhook: the source's address from **Show webhook addresses**. A secret. | — |
| `SOURCE`, `BASE_TOPIC`, `BROKER` | MQTT: source name, the integration's **MQTT base topic**, broker address. All three must be set. | — |
| `PORT` | MQTT: the broker's port. | 1883, or 8883 with TLS |
| `USERNAME`, `PASSWORD` | MQTT: the broker login, if the broker needs one. `PASSWORD` needs `USERNAME`. | — |
| `CLIENT_ID` | MQTT: client id. Two publishers must not share it. | `presence-<SOURCE>` |
| `TLS`, `CAFILE`, `CAPATH`, `CERTFILE`, `KEYFILE` | MQTT over TLS. | off |
| `RCI` | The address of the router's RCI, which the publisher reads. Only for tests: keep the default. Must start with `http://`. | `http://127.0.0.1:79/rci` |

`ENABLED` is in the service script `/opt/etc/init.d/S99presence-publisher`, not in this file.

## What the publisher sends

This section is for advanced users and for testers. You do not need it to set up the
publisher.

### How it works

- It reads the router's own RCI, at `http://127.0.0.1:79/rci/`. RCI is the JSON form of the
  router's command line.
- It reads the answers with `curl` and builds the snapshot with `jq`.
- It sends the snapshot to Home Assistant by webhook (an HTTP POST with `curl`), or by MQTT
  with `mosquitto_pub`, through your MQTT broker.
- It changes nothing on the router.

### Access points

- Every `WifiMaster<N>/AccessPoint<M>` of `show rc interface` that has an SSID. Its id is
  that name.
- Its name is the interface description, or `AccessPoint<M>`.
- The name gets the band for `WifiMaster0` (2.4 GHz) and `WifiMaster1` (5 GHz).
- An access point or radio that is switched off is sent with `enabled` false.
- `running` is not sent. RCI's link state does not say whether clients can join.
- The bridge (`Bridge0` and so on) comes from `show interface`.

### Clients

- The stations of `show associations` that are authenticated.
- The snapshot is marked **incomplete** in these cases:
  - a station is on an access point that is not listed;
  - a station cannot be read;
  - the list cannot be read: no answer in time, an error status, invalid JSON, or a form
    the script does not know.

An incomplete snapshot never turns a device `not_home` (Away). A device that is in the
snapshot is still `home`. A device that is not in it becomes `unavailable` (unless another
selected source sees it). See [docs/reference.md#presence-rules](reference.md#presence-rules).

### Wi-Fi System (mesh)

A Wi-Fi System controller (the main router) lists only the clients of its own radios. So:

- With extenders, **every snapshot is incomplete**. A device seen on the controller's own
  radios is `home`. Otherwise it is `unavailable`, never `not_home` (Away).
- The router counts as having extenders when `show mws member` is not empty or has a form
  the script does not know, or when a client is an extender's backhaul (its link to the
  main router).
- On a router without a member list, the device names and IP addresses (hosts) of
  `show ip hotspot` are the only sign of extenders. There, a snapshot whose
  `show ip hotspot` cannot be read is incomplete too. The exception is a router that has no
  `show ip hotspot` at all, as in access point mode.
- Run the publisher on the Wi-Fi System controller or on standalone routers only, not on an
  extender. An extender sees only its own clients, but it sends its snapshots as complete,
  so a device that moves to another node could turn Away. (Open question: see
  [keenetic/TESTING.md](../keenetic/TESTING.md), item 10.)

### Device names (hosts)

- The registered clients and the active ones of `show ip hotspot`.
- `ip` is sent for an active client only.
- `label` is the name the owner gave a registered client.
- `HOSTS='0'` leaves them out. Presence is not affected.

## Secrets

- `/opt/etc/presence-publisher.conf` holds the webhook address or the MQTT password. Keep it
  at mode 600: only `root` can read it (the `chmod 600` from
  [step 5](#5-set-file-permissions)).
- Neither is logged or printed.
- `curl` reads the address, and `mosquitto_pub` the MQTT password, from files in
  `/tmp/presence-publisher`. That folder has mode 700 (only `root` can open it) and is in
  RAM (in memory; it is gone after a reboot). So neither is on a command line.
- The Wi-Fi keys in `show rc interface` are never copied.
- The RCI answers are deleted after each run.

## Troubleshooting

The publisher writes to the router's **system log** with the tag `presence-publisher`
(in the web interface: **Management → Diagnostics**, section **System log**, button **Show
log**; see Keenetic's
[System log](https://support.keenetic.com/hero/kn-1012/en/26740-system-log.html) guide).
It writes one line each time the result changes, not on every run.

- It is not yet confirmed that these lines reach the KeeneticOS system log
  ([keenetic/TESTING.md](../keenetic/TESTING.md), item 7). If you see nothing, check in Home
  Assistant: **Configure → Add a device** should list this router's clients, or **Download
  diagnostics** should show a recent snapshot for the source.
- `webhook: snapshots are accepted` alone does not prove that snapshots arrive. See
  [step 7](#7-test-it).

### Webhook log lines

| Log line | What it means |
|---|---|
| `webhook: snapshots are accepted` | Home Assistant answered `200`. It also answers `200`, and ignores the snapshot, for a wrong address or a request from outside the local network ([docs/reference.md#webhook](reference.md#webhook)). Check in Home Assistant that the snapshots arrive. |
| `webhook: HTTP error 400` (or another code) | The server answered with an error. The body of the answer is not logged, because it may repeat the address. The reason for a `400` is in Home Assistant's log and diagnostics. |
| `webhook: the host name cannot be resolved` | The host name in `WEBHOOK_URL` is unknown to the router. Use Home Assistant's IP address in `WEBHOOK_URL`. |
| `webhook: Connection refused` | Nothing answers at that address and port. Check the address, and that Home Assistant is running. |
| `webhook: no answer in N seconds` | Home Assistant did not answer in the time left for sending. |
| `webhook: TLS failed (curl exit code N)` | The TLS (`https://`) connection failed. |
| `webhook: send failed (curl exit code N)` | Another `curl` error. `N` is `curl`'s exit code. |
| `webhook: no HTTP status received` | `curl` ended without an error but gave no status code, for example because `/tmp` filled up during the run. |
| `/tmp/presence-publisher cannot be written` | A run could not write a file there (a full `/tmp`), so it sent nothing. |
| `the snapshot cannot be built (jq exit code N)` | `jq` failed while it built the snapshot, so nothing was sent. Check that the Entware `jq` package is installed and works (`jq --version`). |
| `the lock /tmp/presence-publisher/lock cannot be taken` | `flock` failed (a run that only waits for another one is not an error). Check that the Entware `flock` package is installed. |
| `webhook: no time was left to send in this interval` (`mqtt:` for MQTT) | Reading the router left less than a second of the interval for sending. Nothing was sent. |
| `started: webhook every 15 seconds` | The service started (MQTT: `started: mqtt every 10 seconds`). The number is the interval. |

### MQTT log lines

They are the same as on OpenWrt. `mqtt: snapshots are published` means that everything
works. The others are in [docs/openwrt.md#mqtt-log-lines](openwrt.md#mqtt-log-lines). The
differences: when a file cannot be written, the Keenetic publisher logs
`/tmp/presence-publisher cannot be written`, and it also logs
`the snapshot cannot be built (jq exit code N)` and
`the lock /tmp/presence-publisher/lock cannot be taken`, as for the webhook (see the table above).

### Settings errors

A settings error stops the service. It is logged, and `presence-publisher once` prints it on
the screen. Settings errors name the shell variables. The errors are:

- `/opt/etc/presence-publisher.conf cannot be read`
- `curl is missing (opkg install curl)`, and the same for `jq` and `flock`
- `RCI must be an http:// address`
- `TRANSPORT must be webhook or mqtt`
- `WEBHOOK_URL is not set or is not an http:// or https:// address`
- `WEBHOOK_URL contains a quote, a backslash or white space`
- `WEBHOOK_URL contains a line break`
- `SOURCE must consist of A-Z, a-z, 0-9, _ and -`
- `BASE_TOPIC must consist of A-Z, a-z, 0-9, _, - and /, not ending with /` (also when
  `BASE_TOPIC` is not set)
- `BROKER is not set`
- `TRANSPORT=mqtt needs mosquitto_pub (opkg install mosquitto-client-nossl, or -ssl for TLS)`
- `an MQTT setting contains a line break`
- `PASSWORD needs USERNAME`
- `CERTFILE and KEYFILE go together`
- `TLS needs mosquitto-client-ssl instead of mosquitto-client-nossl`
- `a TLS file (CAFILE, CERTFILE or KEYFILE) cannot be read`
- `CAPATH is not a directory`
- `PORT must be a number`
- `INTERVAL must be a number of seconds from 5 to 300`
- `/tmp/presence-publisher cannot be created`

The service is not retried. Fix the setting, then run
`/opt/etc/init.d/S99presence-publisher restart`. Until then `check` prints `dead`.

## Not tested on a Keenetic

No Keenetic model or KeeneticOS version is confirmed to work.

**What was tested:**

- The real `curl` and `jq`, against a stand-in RCI: a test program that answers like the
  router. Its answers are modelled on anonymised dumps of KeeneticOS 4.x.
- Under the busybox, jq, curl and flock of Entware, in a container. The builds were ARM
  (aarch64) and x64.
- Under dash (another shell).

**What is not known:**

- Whether the router lets the script read its data (RCI) without a password from
  `127.0.0.1`, on every firmware. If not, every snapshot is incomplete and presence stays
  `unavailable`.
- The answer of `show mws member` on a Wi-Fi System controller.
- A third radio (6 GHz).
- Whether the log lines reach the KeeneticOS system log.
- Whether the service starts after a reboot (one report, KN-3610 with KeeneticOS 5.0, says
  Entware start scripts did not) and after a firmware update.
- MIPS (`mipsel`), the processor of most Keenetic models: not tested, and whether a run fits
  in the interval is not known.

These and other open questions are in [keenetic/TESTING.md](../keenetic/TESTING.md), with the
commands to check them on a router. Before you post any output, read its section "Before you
post an output": RCI answers contain your Wi-Fi keys, MAC addresses and device names.

**You can help.** If you have a Keenetic with Entware, any item you check helps. Open an
issue with your model, the KeeneticOS version and the outputs asked for, or send a pull
request.
