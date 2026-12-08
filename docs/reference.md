# Reference

This page describes exactly how Router Push Presence behaves. It is for advanced users.
To install and set up the integration, start with the [README](../README.md).

## Words used on this page

- **Publisher**: the small script that runs on the router. It sends the list of connected
  Wi-Fi clients.
- **Source**: the name of one router as Home Assistant knows it. It uses Latin letters, digits,
  `_` and `-`.
- **Snapshot**: one report a publisher sends. It lists the access points, the connected
  clients and the DHCP names.
- **Access point (AP)**: one Wi-Fi interface of a router that phones connect to. Its network
  name is the **SSID**.
- **MAC address**: the hardware address of a device's Wi-Fi, for example `00:11:22:AA:BB:CC`.
  The integration identifies devices by it.
- **Private Wi-Fi address**: a MAC address that a phone makes up for one network instead of
  using its hardware address. Technically it is a *locally administered* MAC.
- **DHCP**: the router service that hands out IP addresses. At the same time the device sends
  its name, the **host name**. The record the router keeps is a **lease**. A **static lease**
  is one the router owner set up by hand. On RouterOS a lease can have a **comment**.
- **Client**: any phone, laptop or other device that a router reports.
- **Device**: a client that you chose to track.
- **Connected to Wi-Fi**: the router lists the client as connected to one of its access points
  (as a *station*). Only this counts as presence.
- **Tracker**: the `device_tracker` entity "*device name* Presence".
- **Away delay**: how long a device must be unseen before it becomes away. The default is
  600 seconds.
- **Absence timer**: how long a device has been unseen so far. The device becomes away when
  the timer reaches the away delay.
- **MQTT** and **webhook**: the two ways a publisher can send snapshots to Home Assistant.
- **Catalog**: the list of access points each source has reported. See
  [Access point catalog](#access-point-catalog).
- **Entry** (integration entry): one added copy of the integration.
- **Fresh** and **stale**: a source is fresh while its last snapshot is recent enough. Stale
  means not fresh. See [Fresh sources and unavailable](#fresh-sources-and-unavailable).
- **States** of a tracker:
  - `home`: the device is connected.
  - `not_home`, shown as Away: the device has been unseen for the away delay.
  - `unavailable`: the integration cannot decide right now.
  - `unknown`: not decided yet, for example after a restart.

## Contents

- [Integration settings](#integration-settings)
- [Device settings](#device-settings)
- [Tracker attributes](#tracker-attributes)
- [Device names and stored data](#device-names-and-stored-data)
- [Presence rules](#presence-rules)
- [Several homes](#several-homes)
- [Other router integrations](#other-router-integrations)
- [Access point catalog](#access-point-catalog)
- [Webhook](#webhook)
- [Diagnostics and rejected snapshots](#diagnostics-and-rejected-snapshots)
- [Snapshot format](#snapshot-format)
- [Versions](#versions)

## Integration settings

The integration's page is **Settings → Devices & services → Router Push Presence**. On it:

- **Configure** opens the menu for single devices and access points.
- The **⋮** menu of the entry has **Reconfigure**, **Disable** and **Download diagnostics**.

You set these settings when you add the integration and later under **Reconfigure**:

- **MQTT base topic**: Latin letters, digits, `_`, `-` and `/`, with no trailing slash.
  - The default is `router-push-presence`. Keep it unless you changed it in the publisher:
    both sides must use the same topic.
  - Each integration entry needs its own topic. Two entries cannot share one.
- **Sources (comma-separated router names)**: every router, by its source name.
- **Sources delivered by webhook (comma-separated, optional)**: the routers that send by
  webhook instead of MQTT. A webhook source is listed in both fields.
- **Count access points that are down**: off by default. See
  [Access points that are down](#access-points-that-are-down).

Sources that publish over MQTT need the built-in MQTT integration, set up first. A setup whose
sources all use the webhook does not need it.

**Configure** has these items:

- **Add a device**, **Configure a device**, **Stop tracking a device**: for a single device.
  See [Device settings](#device-settings).
- **Refresh access point catalog**: see [Access point catalog](#access-point-catalog).
- **Show webhook addresses**: see [Webhook](#webhook). Shown only when there is a webhook
  source.

One integration entry tracks up to 32 devices (trackers).

## Device settings

Each device has these settings:

- **Name**.
- **Away delay (seconds)**: from 10 to 86400 in the form, 600 by default. See
  [Away](#away) for the minimum that applies.
- **Sources**: the routers that count for this device. With a single source there is no
  source field; its name is shown in the form description.
- **Any SSID on the selected sources**: a switch. Turn it on to accept every Wi-Fi network of
  the selected sources.
- **Selected SSIDs**: used when the switch is off. Choose the networks from the list. You can
  also type a name.

SSID names are discovered from the access point configuration, even when no client is
connected to it.

A MAC address normally has one tracker. With several sources you can add more trackers for
the same MAC. Each one then needs its own sources, which no other tracker of that MAC uses
(see [Several homes](#several-homes)).

A tracker's name is its device's name followed by *Presence*. This word is shown in the Home
Assistant server language. English and Russian are built in.

A person who uses several devices can have several trackers. Assign them all to one Home
Assistant person.

### Changes apply at once

Saving **Add a device**, **Configure a device** or **Stop tracking a device** takes effect at
once, without reloading the entry. Other trackers, persons and `zone.home` do not change state
at all: they do not turn `unavailable` or `unknown` for a moment.

What happens to the device itself:

- **Added.** Its tracker starts as a new one: `home` if it is seen now, `unavailable` if one of
  its sources has no fresh, complete snapshot, otherwise `unknown`. It turns `not_home` after
  its away delay.
- **Name changed.** The device and the tracker's shown name change at once. A name you gave
  the tracker in Home Assistant still wins. The entity ID, the state and the absence timer are
  kept.
- **Away delay changed.** The absence timer is kept and the new delay applies at once. A
  shorter delay can turn `unknown` into `not_home` at once. A tracker that is already
  `not_home` stays `not_home` when the delay grows.
- **Sources, Any SSID or Selected SSIDs changed.** Only this tracker starts again, as if it
  were new. It goes straight to `unknown` (or `home` if it is seen, or `unavailable` if a
  source is not fresh); it does not pass through `unavailable` on the way. A tracker that was
  `home` but is not seen on the new selection turns `unknown`. Its Wi-Fi attributes from
  sources it no longer uses disappear (see [Tracker attributes](#tracker-attributes)).
- **Stopped tracking**, also by deleting the device on its Home Assistant device page. The
  device and its tracker disappear at once. The tracker's state is removed, not shown as
  `unavailable`. If you add the device again later, its absence timer starts fresh.

Renaming the integration entry does not reload it either.

## Tracker attributes

Each tracker can have these attributes. `interface`, `bridge` and `vlan` are the router's
internal names; most users can ignore them.

Only `mac` and `private_mac` are always there. Every other attribute is left out while it has
no value: it is absent, not empty.

| Attribute | Meaning | Absent |
|---|---|---|
| `mac` | The device's MAC address. | Never. |
| `private_mac` | Whether the address is locally administered, which usually means a private Wi-Fi address. | Never. |
| `ip` | The device's IP address. | Until a source reports it for this MAC. Again after it is cleared (see below). |
| `host_name` | The name the client sent to the DHCP server. | As `ip`. |
| `label` | The name the owner gave the client on the router (see below). | As `ip`. |
| `ssid` | The Wi-Fi network name. | Until one of the tracker's sources has reported the client connected to Wi-Fi. |
| `interface` | The access point interface. | As `ssid`. |
| `bridge` | The bridge of that interface. | As `ssid`, and while the interface has no bridge. |
| `vlan` | The VLAN of that interface. | As `ssid`, and while the interface has no VLAN. |
| `source` | The router that reported the device. | Until one of the tracker's sources has reported the client. |

The **Wi-Fi attributes** are `ssid`, `interface`, `bridge`, `vlan` and `source`.

- A tracker that no source has reported yet shows only `mac` and `private_mac`, besides Home
  Assistant's own attributes such as `source_type` and `friendly_name`.
- A client that one of the tracker's sources has reported only by DHCP, not yet on Wi-Fi,
  shows `source` but no `ssid` or `interface`.
- In a template, `state_attr(...)` gives `none` for an absent attribute. To test whether a
  value exists, check whether the attribute is there, for example
  `'ip' in states.device_tracker.phone_presence.attributes`.

Where `label` comes from:

- RouterOS: the DHCP lease comment.
- OpenWrt: the name of a static lease (`config host`).
- Keenetic: the name of a registered client (a client saved in the Keenetic client list).

Rules for the values:

- The attributes show the last reported values.
- They are kept while the device is away.
- Each of `ip`, `host_name` and `label` remembers the source that sent it.
  - When that source later sends the client's DHCP record without the value, the value is
    cleared: the attribute disappears.
  - A record from another source does not clear it (unless the source that sent the value
    is no longer in the Sources list).
- The DHCP server and the access point can be different routers. Then `source` is the router
  where the client last connected to Wi-Fi. The DHCP router is shown only for a client that
  has never connected to Wi-Fi.
- A tracker shows the Wi-Fi attributes of its own sources only.
- `ip`, `host_name` and `label` are shared by all trackers of a MAC, whichever source
  reported them.

For phones that use private Wi-Fi addresses, see
[Phones with private Wi-Fi addresses](../README.md#phones-with-private-wi-fi-addresses).

## Device names and stored data

### Names in the device list

- In the **Add a device** list, each client is shown with the name the owner gave it on the
  router (`label`). That name is also suggested as the device name.
- If there is no `label`, the client's host name is used.
- Device lists add markers in the Home Assistant server language (English or Russian; other
  languages get English):
  - `private MAC`: the address is a private Wi-Fi address.
  - `tracked`: in **Add a device**, a MAC that already has a tracker. It can be added again
    for other sources.
  - `not currently observed`: in **Selected SSIDs**, a network that is not in the access point
    catalog, for example one you typed.

### The client list

- The integration remembers clients for this list. A client counts when a router reports it
  as a host (DHCP) or as connected to Wi-Fi.
- A client that no router has reported for 30 days is forgotten.
- Tracked devices are kept.
- Changes are written to disk within 30 seconds.
- Deleting the integration deletes this stored data and the access point catalog.

### Removing and pausing

- Deleting a device on its Home Assistant device page stops tracking it. This is the same as
  **Configure → Stop tracking a device**. Either way the device and its tracker are removed
  at once (see [Changes apply at once](#changes-apply-at-once)).
- Devices, trackers and buttons that are no longer configured are also removed from the
  registries whenever the entry loads.
- To stop tracking for a while, disable the integration entry (**⋮ → Disable**). This pauses
  every device of this entry.
- Do not edit the integration's storage files while Home Assistant is running. They are
  `.storage/router_push_presence.<entry id>` in the Home Assistant configuration folder.

## Presence rules

Only a connection to Wi-Fi is evidence of presence. DHCP provides names and IP addresses,
never presence. So a device connected by cable never shows as `home`.

The integration uses no ping, no ARP probing and no MQTT command channel. It never contacts
the devices or the router. It only receives what the router sends.

### Home

- A device is `home` as soon as a selected source reports it connected to one of the selected
  SSIDs (or to any SSID, when **Any SSID on the selected sources** is on). This happens
  immediately.
- A device that the router reports connected to an AP marked disabled or not running is still
  `home`. The state of an AP matters only when deciding that a device is away.

### Away

- A device becomes `not_home` (Away) when, for the whole away delay:
  - every selected source is fresh;
  - its snapshot is complete (it lists all connected clients);
  - none of them lists the device on a selected SSID.
- The default away delay is 600 seconds.
- While the delay runs, a device that was `home` keeps showing `home`. Otherwise it shows
  `unknown`.
- The delay used is at least twice the longest snapshot interval of the selected sources
  that list access points.
  - If you set a shorter away delay, this minimum is used instead.
  - A selected source without Wi-Fi (one that sends DHCP names only) does not count for this
    minimum.
- With the default intervals of the publishers in this repository, the minimum is:
  - 20 seconds over MQTT (a snapshot every 10 seconds);
  - 30 seconds by webhook (a snapshot every 15 seconds).
- The RouterOS publishers always use these intervals. On OpenWrt and Keenetic you can change
  the interval (5 to 300 seconds). The minimum is then twice that interval.

### Access points that are down

An access point can be in one of these states:

- **Running**: switched on and working.
- **Down** (not running): switched on in the router settings, but not working.
- **Disabled**: switched off in the router settings.
- **Missing**: no longer listed in the snapshot.

A disabled AP never blocks absence, in either setting of **Count access points that are down**.

#### With the option off (default)

- An AP that is down, or missing from the snapshot, takes no part in judging absence. Absence
  is judged by the running APs.
- So a client of a failed AP becomes `not_home` after the away delay, unless it reconnects to
  a running AP.
- A selected SSID that no AP offers now is ignored when judging absence too.
- If no running AP offers a selected SSID, the device is `unavailable` (see
  [Fresh sources and unavailable](#fresh-sources-and-unavailable)).

#### With the option on

Set **Count access points that are down** when adding the integration or under
**Reconfigure**.

- An enabled AP that was seen before and is now missing or down blocks absence. Its clients
  may still be there.
- This applies only to devices that could use that AP: it carries one of their selected
  SSIDs, on one of their selected sources. With **Any SSID on the selected sources**, every AP
  of those sources counts.
- Such a device is `unavailable` instead of away. If another selected source or AP shows it
  connected, it is `home`.
- The device stays `unavailable` until the AP is running again. For a missing AP, it stays so
  until the AP is listed again or you refresh the [access point catalog](#access-point-catalog).
- Turn the option on if some place is covered only by that access point. Then, if the AP
  fails, people there show as `unavailable` instead of Away.

### Fresh sources and unavailable

- A source is fresh while its last accepted snapshot is no older than three snapshot
  intervals or 45 seconds, whichever is longer.
  - With the default intervals that is 45 seconds for every publisher in this repository,
    including both RouterOS publishers.
  - On OpenWrt and Keenetic with a changed interval, it is three times the interval or 45
    seconds, whichever is longer.
- These make a device `unavailable`:
  - a selected source that is not fresh (stale);
  - an incomplete snapshot;
  - no running AP with a selected SSID.
- The exception: if another selected source or AP shows the device connected, it is `home`.
- A [rejected snapshot](#rejected-snapshots) is ignored. A router that sends only rejected
  snapshots goes stale.

### Unknown and the absence timer

- A device that is seen is `home` at once, and its absence timer is cleared.
- The timer starts when the device is not seen while all its selected sources are fresh and
  complete. While it runs, a device that was `home` keeps showing `home`. Any other device
  shows `unknown`.
- After a restart of the timer, a device that is not connected shows `unknown` until the away
  delay passes again. This is true also for a device that was Away.
- **After `unavailable`.** While a device is `unavailable`, it has no timer. When its sources
  are fresh and complete again, the timer starts from zero. So a device that is not seen
  shows `unknown` for one full away delay, then `not_home`, even if it was Away before. A
  device that is seen is `home` at once, as always.

Everything that restarts the absence timers:

| What | Which devices | Reloads the entry |
|---|---|---|
| A Home Assistant restart | All devices of the entry | — |
| **⋮ → Reload** on the entry | All devices of the entry | Yes |
| Saving a change in **Reconfigure** (base topic, sources, webhook sources or **Count access points that are down**), also when it takes a removed source off devices | All devices of the entry | Yes |
| Disabling the entry and enabling it again | All devices of the entry | — (it unloads and loads) |
| Enabling or disabling an entity of this integration (a tracker or a button) | All devices of the entry | Yes: Home Assistant reloads the entry 30 seconds later |
| Changing a device's sources, **Any SSID** or **Selected SSIDs** under **Configure** | Only the edited device | No |
| A catalog refresh (see [Access point catalog](#access-point-catalog)) | Only the devices that use that source | No |
| A period of `unavailable` | Only that device | No |

These do not restart any other device's timer, and do not reload the entry: adding a device
(its own timer starts new), changing only a device's name or away delay, stopping tracking a
device, deleting a device on its Home Assistant device page, and renaming the entry. Saving a
**Configure** form without a change and **Show webhook addresses** restart nothing. See
[Changes apply at once](#changes-apply-at-once).

What a reload looks like today:

1. All trackers of the entry turn `unavailable` at once. The integration keeps the timers,
   the last states and the last snapshots in memory only, so the reload starts them anew.
2. The first accepted snapshot of each selected source arrives within one snapshot
   interval: 10 seconds with MQTT, 15 seconds by webhook (by default).
3. Then a device in the snapshot is `home` at once. A device not in it shows `unknown` for one
   full away delay, then `not_home`. This includes a phone that was `home` but is missing from
   that first snapshot, for example because it sleeps.

Home Assistant persons ignore trackers that are `unknown` or `unavailable`. So during a reload
a person whose only trackers are from this entry shows `unknown`, and `zone.home` can drop to
0, although everyone is at home. It lasts some seconds, until the first snapshot. It lasts
longer for a person whose phone is missing from the snapshots for a while.

An example: MQTT, away delay 600 seconds. Anna's phone has been Away since 16:10; Boris is
at home. At 18:00:00 you reload the entry (**⋮ → Reload**):

- 18:00:00: all trackers are `unavailable`. Anna and Boris (the persons) are `unknown`.
  `zone.home` is 0.
- 18:00:07, the first snapshot: Boris is `home` again if his phone is in it. The other
  trackers are `unknown`.
- 18:10:07: Anna's tracker is `not_home` again.

For automations:

- Trigger on a change **from** `home` **to** `not_home`. A trigger on "changed to `not_home`"
  alone fires again at 18:10:07.
- For "nobody is at home", require `zone.home` to stay 0 for a while (`for`), for example a
  few minutes. Without it, the trigger fires at 18:00:00.

### SSIDs and sources

- If you rename a Wi-Fi network, update every device that uses **Selected SSIDs**:
  **Configure → Configure a device → Selected SSIDs**, and pick the new name.
  - Otherwise a phone on the renamed network is not seen. The device shows Away after the
    away delay, or `unavailable` if no other selected network is running.
  - Devices set to **Any SSID on the selected sources** need no change.
- Sources scope SSIDs: the same SSID name on a source that is not selected does not count.

### Zones

Trackers are connection trackers. To show another zone instead of `home`, set
**Associated zone** in the tracker's entity settings (open the tracker entity, then its
settings). An example is a router at a second home.

## Several homes

With several sources, for example one router per home, you can add a second tracker for a MAC
that is already tracked:

1. Choose **Add a device**.
2. Select the MAC that is already tracked (it is marked `tracked`).
3. Give the new tracker its own sources. They must be sources that no other tracker of this
   MAC uses.

Then:

- Set **Associated zone** on each tracker. A person then shows `home` at one place and the
  other zone's name at the other.
- When a person has several trackers, Home Assistant uses the connected tracker that was
  updated last. A phone is in only one home at a time, so the person shows the right place.
- Keep each home's sources out of the other homes' trackers. A tracker with both sources
  would report `home` at either home.
- Internally (in the entity's unique ID) the first tracker of a MAC is identified by the MAC.
  Further ones are identified by `MAC@source`, with the first of their sources in sorted order
  (capital letters, digits, `-` and `_` come before lower-case letters) whose ID is not in use
  yet. If all are in use, a number is added to the first one
  (`MAC@source#2`). The ID never changes, even when you change the tracker's sources. You
  normally never see this.
- When you remove a tracker, its ID is free again, and a later new tracker of that MAC can
  get it. Home Assistant then gives the new tracker the removed tracker's entity ID and
  settings, such as its name, area and **Associated zone**. Because the ID does not say which
  sources a tracker uses, that zone can be the other home's. After adding a tracker, check its
  **Associated zone**.
- A tracker shows the Wi-Fi attributes of its own sources only.
- A phone with a private MAC usually has a different MAC in each network. Then add it once
  per home, as separate devices: one tracker per MAC (see
  [Phones with private Wi-Fi addresses](../README.md#phones-with-private-wi-fi-addresses)).

## Other router integrations

Inside this integration, devices are identified by MAC. They carry no MAC connection in Home
Assistant: the integration does not link its devices to a MAC address in Home Assistant's
device list.

Some integrations scan a router for clients (router-scanner integrations). Home Assistant
could switch on a second, duplicate tracker from such an integration for the same phone.
Because this integration's devices have no MAC connection, those duplicate trackers are not
switched on.

## Access point catalog

The integration keeps a catalog of the access points each source has reported.

- The catalog keeps APs that went missing. Their SSIDs stay selectable in **Selected SSIDs**.
- If **Count access points that are down** is on and you remove an access point for good,
  refresh the catalog. Otherwise the devices that could use that AP stay `unavailable`.
- The same applies on MikroTik when a CAPsMAN controller creates and removes access points by
  itself (dynamic CAPsMAN provisioning).

### Refreshing the catalog

A refresh makes the catalog accept the current list of access points of one source, for
example after you removed an AP on purpose.

It needs a fresh, complete snapshot from that source.

- Without one, the form shows the error "No fresh complete snapshot from this source…" and
  the button is unavailable.
- Check that the router is sending, then try again.

To refresh, do one of these:

- Open **Configure → Refresh access point catalog** and select the source.
- Press the button "Refresh access point catalog *source*". It belongs to no device. Find it
  under **Settings → Devices & services → Entities** by searching for "Refresh access point
  catalog".

What the refresh does:

- APs missing from the last snapshot are removed from the catalog. An SSID that no remaining
  AP of any source carries is no longer offered.
- It saves the catalog at once.
- It restarts the absence timers of the devices that use that source. Their `not_home` turns
  `unknown` until the away delay passes again.
- Devices on other sources keep their timers.
- Device settings (including **Selected SSIDs**) and person assignments are unchanged.
- Only the selected source is updated.
- It does not reload the entry.

## Webhook

A webhook source sends each snapshot as an HTTP POST to its own address. It is received by
webhook only: it has no MQTT subscription. For RouterOS specifics see
[docs/routeros.md](routeros.md#webhook-notes).

### The address

- The address appears under **Configure → Show webhook addresses**. This item is shown only
  when there is a webhook source.
- The full address looks like `http://192.168.1.10:8123/api/webhook/<id>`. It includes
  `http://`, the IP address or host name of Home Assistant, and its port (usually 8123).
- If Home Assistant has no usable internal address, only the path `/api/webhook/<id>` is
  shown. Put your Home Assistant address in front of it:
  `http://192.168.1.10:8123` + `/api/webhook/<id>` = `http://192.168.1.10:8123/api/webhook/<id>`.
  The full address is shown once a local network address is set in Home Assistant under
  **Settings → System → Network**.
- Taking a source off **Sources delivered by webhook** drops its address. Listing it there
  again creates a new one, and the router must be updated with it. The form says so.
- Diagnostics hide webhook addresses.

### Security

- **The address is a secret.** Anyone who knows it can send snapshots for that source.
- Home Assistant accepts it from local networks only (`local_only`).
- The request is plain HTTP. Send it over a trusted link, such as a VPN tunnel. This matters
  most for a router outside the network Home Assistant is on, for example at a second home.
- Local means, as seen by Home Assistant:
  - loopback: the request comes from Home Assistant's own machine;
  - `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`: addresses that start with `10.`,
    `172.16.` to `172.31.`, or `192.168.`;
  - `fd00::/8`: IPv6 addresses that start with `fd`;
  - link-local: `169.254.0.0/16` (addresses that start with `169.254.`) and `fe80::/10`
    (IPv6 addresses from `fe80:` to `febf:`; in practice they start with `fe80:`).
- `100.64.0.0/10` (addresses from `100.64.0.0` to `100.127.255.255`), which some VPNs use
  (for example Tailscale), is **not** local.
- A request from elsewhere, or through Home Assistant Cloud, is answered `200` and ignored.
  - The router sees nothing wrong.
  - The integration logs nothing. The only sign is this warning from Home Assistant itself in
    its log: `Received remote request for local webhook <id>`.
  - The source then goes stale.
- This line and Home Assistant's other webhook log lines name the id. The id is the secret
  part of the address: do not paste these lines in public.

### Responses

You need this part only if you write a publisher for another router, or test the address by
hand (for example with `curl`).

A request for an unknown address is answered `200` and ignored. So `200` alone does not prove
that snapshots arrive. To check that they do, use
[Download diagnostics](#download-diagnostics) and look at the age of that source's latest
snapshot. Or watch whether the trackers on that source leave `unavailable`.

A known address accepts a `POST` body with a `Content-Length`, or sent chunked. It answers:

| Code | When |
|---|---|
| `200` | The snapshot is accepted. |
| `413` | The body is over 1 MiB. |
| `400` | Anything else, with the reason as plain text. |

The `400` reasons:

- the reason the snapshot is invalid (see
  [Diagnostics and rejected snapshots](#diagnostics-and-rejected-snapshots));
- `body not received in time` (after 10 seconds);
- `body could not be read`;
- `internal error`.

Home Assistant itself answers other methods:

- `HEAD` with `200`;
- `OPTIONS` with `403`;
- the rest with `405`.

## Diagnostics and rejected snapshots

### Download diagnostics

**Download diagnostics** is in the **⋮** menu of the integration entry
(**Settings → Devices & services → Router Push Presence**). It exports:

- per source:
  - the latest snapshot: its age, interval, whether it is fresh and complete, its access
    points and connected clients (interfaces and stations);
  - the latest rejection;
- the catalog;
- the client list, with the days since each client was last reported;
- each device's state, private-MAC flag and absence timer.

Privacy in the export:

- MAC addresses, IP addresses, SSIDs and interface ids are replaced by stand-in names
  (pseudonyms).
  - The same value gets the same stand-in throughout one download.
  - If a source name contains an SSID, a MAC or an IP address, that part is replaced too; a run
    of 12 or more hex digits that is not exactly one MAC (a serial number, say) is replaced as a
    whole by `**REDACTED**`.
  - If two source names or two device IDs come out the same after that, the later ones get
    `~2`, `~3` and so on, the same in every part of the download. Any other two keys of one
    object that come out the same are kept apart the same way. A `#2` at the end of a
    device ID is part of the ID itself (see [Several homes](#several-homes)).
- Device names, host names, names given on the router (`label`), interface names and the
  publisher text are redacted.
- Webhook addresses are hidden.
- An entry that is not loaded (for example disabled, or failed to start) exports its
  configuration only.

### Rejected snapshots

A snapshot that breaks a rule of the [protocol](protocol.md) is rejected as a whole. It
changes nothing.

- Its reason is a short fixed text. Examples: `version is not 1`,
  `interval is not an integer from 1 to 300`,
  `a station names an interface not in this snapshot`.
- The diagnostics show, per source:
  - the latest reason;
  - how many snapshots of that source were rejected;
  - how long ago the last one was.
- The Home Assistant log gets a warning with the source name and the reason. It is logged
  once per reason, until the source sends a snapshot that is accepted.
- An `internal error` is logged as an error, without the snapshot's content.
- A webhook source also gets the reason in the `400` response.

## Snapshot format

You need this section only if you write a publisher for another router, or test by hand.

A snapshot contains access points, connected clients and DHCP names. It never contains Wi-Fi
passwords or security keys.

[docs/protocol.md](protocol.md) is the specification. This is a summary.

### Delivery

- Only snapshot protocol version 1 is accepted, over MQTT or in a webhook body.
- An MQTT source: publish non-retained snapshots (MQTT retain flag off) to
  `<base_topic>/sources/<source>`.
- A webhook source: send them as an HTTP POST to its address.
- A snapshot is one JSON object of up to 1 MiB.

### Fields

- `version` (`1`): required.
- `interval`: required. From 1 to 300: the longest time in seconds between two runs of the
  publisher.
- `publisher`: optional free text naming the script. Redacted in diagnostics.
- `complete`: required with `interfaces`. `true` means the lists of interfaces and stations
  were read in full. So a client not listed is not connected to this source.
- `interfaces`: every access point interface, with or without clients.
  - `id` (stable, unique in the snapshot) and `ssid` are required.
  - `enabled` and `running` are optional and default to `true`.
  - `name`, `bridge` and `vlan` are for display only.
- `stations`: the connected clients. Each is a `mac` and the `interface` id it is on. This is
  the only evidence of presence.
- `hosts`: names and addresses, never presence. Each is a `mac` and optional `ip`,
  `hostname` (the name the client sent) and `label` (the name set on the router).

### Optional parts

A source may leave out the Wi-Fi part or `hosts`.

A router without Wi-Fi sends `hosts` only. It offers no SSIDs and never makes a device `home`
or away by itself. If it is selected for a device and stops sending (or marks a snapshot
incomplete), that device becomes `unavailable`, as with any other stale source. A device's
first tracker selects all sources by default, so such a router is usually selected.

### Validation

- Unknown fields are dropped.
- Ignored, without rejecting the snapshot:
  - display fields of the wrong type;
  - empty strings;
  - malformed host records.
- Rejecting the whole snapshot:
  - a missing or mistyped required field;
  - a mistyped `complete`, `interfaces`, `stations`, `enabled` or `running`.

### Text encoding

- Text must be UTF-8 (the usual modern encoding).
- Invalid bytes, such as a legacy Windows-1251 lease comment, are shown as `�`. The snapshot
  is not dropped.
- [docs/routeros-text-encoding.md](routeros-text-encoding.md) explains how to find such
  comments.

How each router's publisher builds its snapshot is described in
[docs/routeros.md](routeros.md), [docs/openwrt.md](openwrt.md) and
[docs/keenetic.md](keenetic.md).

## Versions

These each use version 1:

- the snapshot protocol;
- the configuration entry;
- the stored client list and catalog.

They are numbered separately from releases. Changes are listed in
[CHANGELOG.md](../CHANGELOG.md).
