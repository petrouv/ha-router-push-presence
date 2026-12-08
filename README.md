# Router Push Presence

**English** | [Русский](README.ru.md)

Router Push Presence is a Home Assistant integration that shows who is at home, based on your Wi-Fi router.
A small script on your MikroTik, OpenWrt or Keenetic router reports which phones and other devices are connected to its Wi-Fi.
Home Assistant turns these reports into home and away states that you can attach to people.

## What it does

- A small script on your router (the **publisher**) sends a report, called a **snapshot**. By default it sends one every 10 seconds over MQTT, or every 15 seconds over the webhook.
- A snapshot lists:
  - the router's **access points** (its Wi-Fi radios and networks);
  - the connected Wi-Fi clients;
  - the DHCP names and addresses. DHCP is the part of the router that gives devices their IP addresses and names.
- The integration reads these snapshots. For each device you choose, it creates a **tracker**: an entity named "*device name* Presence".
- A tracker is **home** while the device is connected to your Wi-Fi. It turns **away** when the device has been gone for a while (10 minutes by default).
- You choose which devices to track. You can also choose which routers and which Wi-Fi networks (SSIDs) count for each device.
- The router pushes the snapshots. Home Assistant does not ping devices, does not probe the network and sends no commands to the router.
- Only a Wi-Fi connection counts as presence. DHCP gives names and IP addresses only, never presence.
- The snapshots contain no Wi-Fi passwords or security keys.

A snapshot can travel in one of two ways:

- **Webhook**: the router sends it straight to Home Assistant over HTTP. Nothing else is needed.
- **MQTT**: the router sends it to an MQTT broker (a message server), and Home Assistant reads it from there.

## Will it work with my setup?

You need Home Assistant **2026.11 or newer** and one of these routers:

| Router | What it needs | How well it is tested |
|---|---|---|
| **MikroTik RouterOS 7.17 or newer**, with the `wifi` menu, the legacy `wireless` menu or the legacy CAPsMAN (`/caps-man`) | A computer with Python 3 to create the script. For MQTT: the IoT package (0.5 to 0.9 MiB, depending on the router's processor). Routers with the `smips` processor, such as hAP lite and hAP mini, have no IoT package and can use only the webhook. The webhook needs no extra package. A device mode that allows `fetch` and the scheduler: home routers shipped with RouterOS 7.17 or newer come in mode `home`, which blocks the publisher (check with `/system device-mode print`; see [Device mode](docs/routeros.md#device-mode)). | **Checked on real hardware** with RouterOS 7.25 and 7.25.1 (all three Wi-Fi menus, MQTT and webhook). RouterOS 7.17 was checked only on CHR, a virtual router. **Not verified:** the newer CAPsMAN in `/interface wifi capsman` (`wifi-qcom`). See [what was checked](docs/routeros.md#wi-fi-menus-and-what-was-checked-on-hardware). |
| **OpenWrt 23.05 to 25.12**, stock image | Nothing extra for the webhook. For MQTT: one package, `mosquitto-client-nossl` or `mosquitto-client-ssl`. | **Tested in containers only** (23.05.6, 24.10.8, 25.12.6). Not tested on real hardware. |
| **Keenetic with Entware** (experimental) | The OPKG component, Entware on a USB drive or the internal storage, and the packages `curl`, `jq` and `flock`. For MQTT: `mosquitto-client-nossl` or `mosquitto-client-ssl`. **With Wi-Fi System extenders (mesh):** a device shows home only while it is on the main router's own Wi-Fi. Otherwise it shows unavailable, never Away. Run the publisher on the main router, not on an extender. See [Wi-Fi System (mesh)](docs/keenetic.md#wi-fi-system-mesh). | **Experimental. It has never run on a Keenetic.** Tested only against a stand-in: a simulated router that gives prepared answers. |
| Any other router | It must send the same snapshots. [docs/protocol.md](docs/protocol.md) describes them. | See [Other routers](#other-routers). |

Good to know before you start:

- **The script must run where your Wi-Fi is.** It sees only devices connected to that router's own access points (or, on MikroTik, the access points its legacy CAPsMAN manages). A router without Wi-Fi only gives names and IP addresses.
- **MQTT is optional.** Use it only if you have an MQTT broker. Otherwise use the webhook.
- **Only Wi-Fi clients give presence.** A device on a cable is never shown as home.
- **The webhook works only inside your local network** (or over a VPN tunnel with local addresses). Home Assistant ignores webhook requests from the internet. The router sends the snapshot over plain HTTP, and the secret webhook address goes with every request. Send it only over a link you trust, such as your home network or a VPN tunnel.
- **Phones use a private Wi-Fi address** by default, a different one for each network. Some phones also change it over time, and then the tracker stays away. See [Phones with private Wi-Fi addresses](#phones-with-private-wi-fi-addresses).
- **MikroTik with the newer CAPsMAN** (`/interface wifi capsman`, `wifi-qcom`): this setup is not verified. Read [the warning](docs/routeros.md#warning-the-wifi-qcom-capsman) before you rely on it.
- The OpenWrt and Keenetic publishers were never run on real hardware. See [Help wanted](#help-wanted-openwrt-and-keenetic).

## Quick start

### 1. Install the integration

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=petrouv&repository=ha-router-push-presence&category=integration)

Click the button, or open **Settings → Marketplace** (HACS) and search for *Router Push Presence*. Install it, then restart Home Assistant.

### 2. Choose MQTT or webhook

Each router (each **source**) uses one of the two ways. You can mix them.

| | Webhook | MQTT |
|---|---|---|
| What you need | Nothing extra | An MQTT broker and the MQTT integration in Home Assistant |
| How often the router sends a snapshot | Every 15 seconds by default | Every 10 seconds by default |
| Good for | No broker; a router with little free storage | You already run a broker |

On MikroTik, MQTT needs the IoT package: 0.5 to 0.9 MiB, depending on the router's processor. That is too much for a router with little free storage: some models have only 16 MiB in total. Routers with the `smips` processor, such as hAP lite and hAP mini, have no IoT package at all, so MQTT is not possible on them. Use the webhook there.

If you choose MQTT, set up the broker and the MQTT integration **first**:

1. **The broker.** If you have none yet, the usual choice is the **Mosquitto broker** app. (Apps were called add-ons before Home Assistant 2026.2.) Install and start it:

   [![Open your Home Assistant instance and show the dashboard of an app.](https://my.home-assistant.io/badges/supervisor_app.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=core_mosquitto)

   The app needs Home Assistant OS. Any other installation needs a broker of its own, for example Mosquitto in its own Docker container. Home Assistant Container has no apps, and the Core and Supervised installations are no longer supported since Home Assistant 2025.12.
2. **The MQTT integration.** Add it and connect it to the broker:

   [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=mqtt)

If every source uses the webhook, you do not need MQTT at all.

### 3. Add the integration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=router_push_presence)

Click the button, or add **Router Push Presence** in **Settings → Devices & services**. Fill in the form:

| Field | What to enter |
|---|---|
| **MQTT base topic** | Used only by MQTT sources. Keep `router-push-presence`. The router must use the same topic. Allowed: Latin letters, digits, `_`, `-` and `/`, with no `/` at the end. Two entries cannot share a topic. |
| **Sources (comma-separated router names)** | A name for each router, for example `router-home`. Use Latin letters, digits, `_` and `-` only. On MikroTik the name must be the router's identity (`/system identity`). |
| **Sources delivered by webhook (comma-separated, optional)** | The routers that use the webhook. Each of them must also be listed under *Sources*. Leave it empty if all routers use MQTT. |
| **Count access points that are down** | Leave it off for now. [How home and away are decided](#how-home-and-away-are-decided) explains it. |

This creates the **integration entry**: *Router Push Presence* under **Settings → Devices & services**. Its **Configure** button holds the device settings. Its **⋮** menu holds **Reconfigure** and **Download diagnostics**.

To change these settings later, use **Reconfigure** on the integration entry. Taking a source off the webhook list drops its address. Listing it again creates a new address, and you must update the router.

**For a webhook source:** open the entry's **Configure → Show webhook addresses** and copy the router's address. If only a path (`/api/webhook/<id>`) is shown, put your Home Assistant address in front of it. Use the **local** address of Home Assistant on your home network, for example `http://192.168.1.10:8123`. Do not use a Home Assistant Cloud or internet address: such requests are ignored, even though the router gets `200`. Keep the address private: anyone who knows it can send snapshots for that router. Home Assistant accepts them from local addresses only, but that includes a VPN tunnel with local addresses.

### 4. Set up the router

The **publishers** (the router scripts) are **not** installed by the Marketplace. Get them from this repository on a computer:

- On the [releases page](https://github.com/petrouv/ha-router-push-presence/releases), download **Source code (zip)** of the latest release and unpack it.
- Or run `git clone https://github.com/petrouv/ha-router-push-presence`.

Run the commands below from the unpacked folder. Then install the publisher on the router. Updating the integration does **not** update the publishers.

**MikroTik RouterOS.**

1. Check the device mode with `/system device-mode print`. Mode `home`, the factory mode of home routers shipped with RouterOS 7.17 or newer, blocks the publisher. See [Device mode](docs/routeros.md#device-mode).
2. On the computer, copy `routeros/config.example.json` to `routeros/config.json`.
   - MQTT: set `broker` to any name for the broker entry on the router, for example `homeassistant` (not the broker's address). You create the entry with this name on the router in step 4 below. Set `base_topic` to the integration's MQTT base topic.
   - Webhook: set `webhook_url` to the webhook address. The example file leaves it empty, and the generator refuses an empty address.
3. Create the script. Open a terminal in the unpacked folder: Terminal on macOS or Linux, PowerShell on Windows. Replace `router-home` with your source name. It must equal the router's identity (`/system identity`), or the import stops with `Wrong router`. If your router uses the legacy `wireless` menu, add `--table wireless`. For the legacy CAPsMAN (`/caps-man`), add `--table capsman`. The default is `--table wifi` (`/interface wifi`). See [Step 3. Choose the Wi-Fi menu](docs/routeros.md#step-3-choose-the-wi-fi-menu).

   macOS or Linux:

   ```sh
   # MQTT:
   python3 routeros/generate_routeros.py routeros/config.json router-home --install -o routeros/router-home.rsc
   # Webhook:
   python3 routeros/generate_routeros.py routeros/config.json router-home --install --transport fetch -o routeros/router-home.rsc
   ```

   Windows (PowerShell):

   ```powershell
   # MQTT:
   py routeros/generate_routeros.py routeros/config.json router-home --install -o routeros/router-home.rsc
   # Webhook:
   py routeros/generate_routeros.py routeros/config.json router-home --install --transport fetch -o routeros/router-home.rsc
   ```

   Run one of the two `generate_routeros.py` lines: the one under `# MQTT:` for MQTT, the one under `# Webhook:` for the webhook. On Windows, if `py` is not found, use `python`. `-o` saves the script as UTF-8 text, which the router expects, in any terminal. The Windows commands were not run on Windows.

4. For MQTT, also install the IoT package and create the broker entry once on the router, with the same name as `broker`:
   `/iot mqtt brokers add name=<broker> address=<host> port=1883 username=<user> password=<password>`.
5. Copy the file to the router and import it.
   - **Webhook:** the script contains the secret address, and a plain import writes it to the router log. Import it the log-safe way: [Keep the address out of the log](docs/routeros.md#keep-the-address-out-of-the-log). Each run also adds a `fetch` line to the memory log; see [Keep the `fetch` lines out of the memory log](docs/routeros.md#keep-the-fetch-lines-out-of-the-memory-log).

Full steps: [docs/routeros.md](docs/routeros.md#install).

**OpenWrt.** Copy three files to the router, set the webhook address or the MQTT settings with `uci`, and start the service. Full steps: [docs/openwrt.md](docs/openwrt.md#install).

**Keenetic (experimental).** Install Entware and the packages `curl`, `jq` and `flock`. Copy three files, set the address in the configuration file and start the service. Full steps: [docs/keenetic.md](docs/keenetic.md#install).

For OpenWrt and Keenetic, the `scp` and `ssh` commands work the same in PowerShell on Windows.

### 5. Add the devices to track

Open the entry's **Configure → Add a device**. Pick a device from the list, or type its MAC address: the device's Wi-Fi hardware address, shown in its Wi-Fi settings. The list fills once a router has sent its first snapshot. If the list is still empty a minute after the router was set up, the router is not sending: see [Troubleshooting](#troubleshooting) and the router's page.

Adding a phone? First read [Phones with private Wi-Fi addresses](#phones-with-private-wi-fi-addresses). A phone on two SSIDs may appear twice: add both.

Then set:

- **Name**: by default, the name you gave the device on the router, or else its own host name.
- **Away delay (seconds)**: how long the device must be unseen before it is away. Default 600 (10 minutes).
- **Sources**: which routers count. This field is shown only when you have more than one source.
- **Any SSID on the selected sources**: leave it on to count every Wi-Fi network of those routers. Turn it off and pick networks under **Selected SSIDs** to count only some of them (for example, not the guest network).

A tracker named "*name* Presence" appears. One entry tracks up to 32 devices (trackers; a phone tracked in two homes counts twice).

### 6. Assign trackers to people

Open **Settings → People**, choose a person and add their trackers. A person with a phone and a watch can have both. If a phone has two trackers (two addresses), add both.

## Choosing and configuring devices

### Changing and removing

- Change a device: **Configure → Configure a device**.
- Stop tracking: **Configure → Stop tracking a device**, or delete the device on its Home Assistant device page. The device and its tracker disappear at once.
- Changes under **Configure** take effect at once, without reloading the integration. Other trackers keep their state and their away timers.
- Pause all tracking for a while: disable the integration entry.
- Do not edit the integration's storage files while Home Assistant is running.
- Devices, trackers and **Refresh access point catalog** buttons that are no longer configured are also removed whenever the integration entry loads: when Home Assistant starts, and when the entry is reloaded, reconfigured or enabled again.

### Names in the device list

- A device is named after the name you gave it on the router: the DHCP lease comment on RouterOS, the name of a static lease on OpenWrt, the name of a registered client on Keenetic. Without one, its host name is used.
- The lists add these markers:
  - `private MAC`: a phone with a private address.
  - `tracked`: in **Add a device**, a device that already has a tracker. You can add it again for other sources (see [Several homes](#several-homes)).
  - `not currently observed`: in **Selected SSIDs**, a network that is not in the access point catalog, for example one you typed.
- The word "Presence" and these markers are shown in the language of the Home Assistant server. Russian is built in.

### What the integration remembers

- Devices that a router reports are remembered for the device list in **Add a device**.
- A device that no router reports for 30 days is forgotten. Tracked devices are kept.
- Changes are written to disk within 30 seconds.
- Deleting the integration deletes this list and the access point catalog: the list of access points the integration has seen (see [When you remove or replace an access point](#when-you-remove-or-replace-an-access-point)).

### Wi-Fi networks (SSIDs)

- SSIDs are found from the router's settings, even when nobody is connected.
- An SSID counts only on the selected sources. The same name on another router does not count.
- If you rename an SSID, update the devices that select it.

### Other details

- Each tracker shows the device's MAC, IP address, names and the access point it uses. The full list: [Tracker attributes](docs/reference.md#tracker-attributes).
- The integration identifies devices by MAC only inside itself; its devices carry no MAC connection. So router-scanner integrations do not enable duplicate trackers for the same device.
- More about names and stored data: [docs/reference.md](docs/reference.md#device-names-and-stored-data).

## How home and away are decided

| State | When |
|---|---|
| **home** | At once, when a selected router reports the device on a selected SSID, whatever the state of its access point. |
| **Away** (`not_home`) | The selected routers have sent complete snapshots without the device for the whole away delay. |
| **unavailable** | Home Assistant cannot tell. A router is silent, its snapshot is incomplete, or no access point with a selected SSID is running. Another selected router that sees the device still makes it home. |
| **unknown** | The device is not seen, and the away delay has not yet passed since its timer started. A device that was home keeps showing home until then. Only these start the timer again: Home Assistant starting, a reload of the integration entry (see below), adding the device, changing its sources or SSIDs, the end of a period of unavailable, and a catalog refresh of one of its routers. A device that is seen is home at once. |

More rules:

- **The away delay has a minimum.** It is at least twice the longest snapshot interval of the selected routers that report access points: 20 seconds with the MQTT publisher, 30 with the webhook publisher.
- **A silent router.** A router counts as silent when its last accepted snapshot is older than three snapshot intervals or 45 seconds, whichever is longer. For both RouterOS publishers that is 45 seconds.
- **A rejected snapshot is ignored.** A router that sends only rejected snapshots therefore counts as silent.
- **An access point that is down (not running) or missing** is ignored when deciding that a device is away. Its clients become away after the away delay, unless they move to an access point that runs. A selected SSID that no access point offers now is ignored too. A device that a selected router reports on a selected SSID is home, whatever the state of its access point.
- **Count access points that are down** (off by default). When it is on, an access point that was seen before and is enabled, but is now missing or not running, makes unavailable every device that could connect to it (same router, matching SSID; with *Any SSID*, all devices on that router). They stay unavailable until the access point is back or, for a missing one, until you refresh the access point catalog. Turn it on if some places are covered by that access point only, so its failure must not make people there away. An example is a separate access point in a garage or a garden house. A disabled access point never blocks away.
- **What restarts the away timers of all devices:** a Home Assistant restart and a reload of the integration entry. The entry reloads when you save a change in **Reconfigure**, on **⋮ → Reload**, when you disable and enable it, and when you enable or disable one of its entities. Under **Configure**, adding or removing a device restarts no other device's timer, and renaming a device or changing its away delay restarts none at all. Changing a device's sources or SSIDs restarts only that device's timer. Details: [Unknown and the absence timer](docs/reference.md#unknown-and-the-absence-timer).
- **Zones.** These are connection trackers: they know only whether the device is on your Wi-Fi, not where it is. To show another zone instead of home, for example at a second home, set **Associated zone** in the tracker's entity settings.

### When you remove or replace an access point

The integration keeps a catalog of every access point it has seen. Their SSIDs stay selectable. With **Count access points that are down** on, a removed access point keeps devices unavailable. CAPsMAN that creates access points on the fly needs the same care.

To accept the new layout, use **Configure → Refresh access point catalog** and choose the router. Each router also has a button "Refresh access point catalog *source*". It needs a fresh, complete snapshot from that router. It updates only that router. Its devices restart their away timers: away turns unknown until the away delay passes again. Device settings and people stay as they are.

The exact rules: [Presence rules](docs/reference.md#presence-rules) and [Access point catalog](docs/reference.md#access-point-catalog).

## Phones with private Wi-Fi addresses

Phones use a private Wi-Fi address (MAC) by default, a different one for each network.

- **Two SSIDs mean two addresses**, for example separate 2.4 and 5 GHz networks. You then get two trackers. *Any SSID* does not join them.
- **Some phones change the address over time**: iOS 18 with *Rotating*, and some Android versions. After a change, the tracker stays away.
- **What to do:** set the private address to *Fixed* on iOS. On Android, use a stable address for each network. Do this for your home networks.
- The tracker attribute `private_mac` shows whether an address is private.

## Several homes

You can track one phone in two homes with one router (source) in each:

1. Track the phone with the first home's source only. The form selects all sources by default, so remove the other home's source.
2. Choose **Add a device** again, select the same phone and give it the other home's source. This makes a second tracker.
3. Set **Associated zone** on each tracker. The person then shows home at one place and the other zone's name at the other.

Rules:

- Keep each home's sources out of the other home's trackers. A tracker with both sources would show home at either place.
- A person takes the connected tracker that was updated last. A phone is in one home at a time.
- A tracker shows the Wi-Fi details of its own sources only.
- A phone with a private address usually has a different address in each home. Then you need one tracker per address anyway.

Details: [Several homes](docs/reference.md#several-homes).

## Troubleshooting

**Start with the diagnostics.** In the integration entry's **⋮** menu, choose **Download diagnostics**. For each router it shows the last snapshot: its age, whether it is fresh and complete, and the last rejection with its reason. MAC addresses, IP addresses and SSIDs are replaced by stand-ins (made-up values). Names and webhook addresses are hidden. Details: [Diagnostics and rejected snapshots](docs/reference.md#diagnostics-and-rejected-snapshots).

**Rejected snapshots.** The Home Assistant log (**Settings → System → Logs**) gets a warning with the router name and the reason, such as `version is not 1`. It comes once per reason, until the router sends a good snapshot.

| Problem | What to check |
|---|---|
| A tracker stays **unavailable** | The router is not sending, or its snapshots are incomplete. Or no access point with a selected SSID is running. Or (with **Count access points that are down**) an access point is down: the tracker stays unavailable until it runs again. If you removed an access point for good, use **Refresh access point catalog**. With Keenetic Wi-Fi System extenders every snapshot is incomplete: a device that is not on the main router's own Wi-Fi shows unavailable, never Away (see [Wi-Fi System (mesh)](docs/keenetic.md#wi-fi-system-mesh)). Check the router's log (below) and the diagnostics. See [How home and away are decided](#how-home-and-away-are-decided). |
| A tracker stays **unknown** | It waits for the away delay after a start, a reload, Reconfigure, or a change of its sources or SSIDs. See [How home and away are decided](#how-home-and-away-are-decided). |
| Setup says MQTT is not available | Set up the MQTT integration, or list every source as a webhook source. |
| Webhook snapshots do not arrive | The request must come from a local address, as Home Assistant sees it: the usual home network ranges, such as 192.168.x.x. Exactly: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fd00::/8`, link-local or loopback. `100.64.0.0/10`, which some VPNs use, is not local. Requests through Home Assistant Cloud are ignored. Home Assistant then logs `Received remote request for local webhook <id>`. |
| The router gets `200` but nothing changes | Home Assistant answers `200` to an unknown address too. Check the address under **Show webhook addresses**. |
| MikroTik sends over MQTT but nothing arrives | The broker's access rules (ACL) may refuse the topic `<base_topic>/sources/<source>`. RouterOS does not notice this and logs nothing. |
| MikroTik does not send at all | Device mode `home`, the factory mode of home routers shipped with RouterOS 7.17 or newer, blocks the publisher (`/system device-mode print`). See [Device mode](docs/routeros.md#device-mode). |
| A phone shows away while at home | It changed its private address. See [Phones with private Wi-Fi addresses](#phones-with-private-wi-fi-addresses). |
| A device is missing from the list | No router has reported it yet, or not for 30 days. Type its MAC address instead. |
| A name shows `�` | A RouterOS lease comment is not UTF-8. See [docs/routeros-text-encoding.md](docs/routeros-text-encoding.md). |

**Do not share webhook addresses or ids in public.** Home Assistant's webhook log lines contain the id, which is the secret part of the address.

**Router logs:**

- MikroTik: `presence-<source>: snapshot not sent: <reason>`, at most every 10 minutes. See [docs/routeros.md](docs/routeros.md#troubleshooting).
- OpenWrt: `logread -e presence-publisher`. See [docs/openwrt.md](docs/openwrt.md#troubleshooting).
- Keenetic: the system log, tag `presence-publisher`. See [docs/keenetic.md](docs/keenetic.md#troubleshooting).

The webhook's answers and limits: [Webhook](docs/reference.md#webhook).

## Help wanted: OpenWrt and Keenetic

The OpenWrt and Keenetic publishers have **never been run on real hardware**. The author has no OpenWrt or Keenetic device.

- **OpenWrt** is tested in containers with the real system tools. The Wi-Fi answers there are hand-written, because a container has no radios. Not tested: real hardware, Wi-Fi 7 multi-link (MLO) interfaces of 25.12, and a real firmware upgrade.
- **Keenetic** was written from public documentation and command outputs. It is tested only against a stand-in for the router: a simulated router that gives prepared answers.

If you own such a router, please help:

1. Follow the checks in [openwrt/TESTING.md](openwrt/TESTING.md) or [keenetic/TESTING.md](keenetic/TESTING.md).
2. Open an issue with the outputs they ask for. Remove personal data first.
3. Send a pull request with fixes. Pull requests from people with such hardware are very welcome.

## Other routers

Any router or script can feed this integration if it sends the same snapshots. [docs/protocol.md](docs/protocol.md) is the specification. In short:

- A snapshot is one JSON object of up to 1 MiB, protocol version 1.
- Over MQTT, it goes to `<base_topic>/sources/<source>`, not retained.
- Over the webhook, it is the body of an HTTP POST to the router's address.
- A router without Wi-Fi can send names and addresses only. It then offers no SSIDs. While it keeps sending complete snapshots, it does not affect trackers. If it goes silent, trackers that select it become unavailable, unless another selected router shows the device connected.

The fields: [Snapshot format](docs/reference.md#snapshot-format).

## Documentation

- [docs/routeros.md](docs/routeros.md): MikroTik RouterOS setup, webhook notes, logs, what was checked on hardware.
- [docs/openwrt.md](docs/openwrt.md): OpenWrt setup, MQTT and TLS, logs.
- [docs/keenetic.md](docs/keenetic.md): Keenetic setup (experimental).
- [docs/reference.md](docs/reference.md): exact behaviour for advanced users: attributes, rules, webhook, diagnostics, versions.
- [docs/protocol.md](docs/protocol.md): the snapshot protocol.
- [docs/routeros-text-encoding.md](docs/routeros-text-encoding.md): RouterOS lease comments that are not UTF-8.
- [CHANGELOG.md](CHANGELOG.md): changes by release.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report bugs and ideas through [issues](https://github.com/petrouv/ha-router-push-presence/issues). Report a security problem privately, as [SECURITY.md](SECURITY.md) explains.

## License

MIT. See [LICENSE](LICENSE).
