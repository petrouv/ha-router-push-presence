# Presence snapshot protocol, version 1

Status: specification of version 1, the first version of the protocol. It is implemented by
release 0.1.0 of the integration and by the publishers in this repository:
`generate_routeros.py` (RouterOS), `openwrt/presence-publisher.sh` (OpenWrt) and the
experimental `keenetic/presence-publisher.sh` (Keenetic with Entware, not yet run on a
Keenetic).

Where a statement says *measured*, it was checked on MikroTik routers with RouterOS 7.25 and
7.25.1 (the `wifi` package, legacy `wireless` and legacy CAPsMAN), read-only except for a
test interface and its profile added to a `wifi` router (section 10); in official OpenWrt
root file system images run in a container; on RouterOS CHR 7.14.3, 7.15, 7.17 and 7.25.1
under QEMU; against a test instance of Home Assistant 2026.11.2 and the test client of Home
Assistant 2026.10.4 (section 4.2); or by running a copy of the integration's code.
Everything else comes from documentation and source code.

The key words MUST, SHOULD and MAY are used as in RFC 2119. A rule for publishers or for the
receiver that is written as a plain instruction or a plain statement of behaviour ("list
only…", "the receiver treats a source as fresh while…") is a MUST unless it says SHOULD or
MAY. Sentences that describe the integration ("in the integration", "the integration
accepts") are not rules.

## 1. Model

A **publisher** is a script on a router or access point. At a regular interval, from a few
seconds to a few minutes, it sends a **snapshot**: the complete current state it can see. A **receiver** (the integration) derives
presence from snapshots. There is no command channel and nothing is sent to the publisher.

A **source** is one publisher, identified by a name that the owner gives it in the receiver.
The name is carried by the transport address (MQTT topic or webhook address), not by the
snapshot. Everything in a snapshot except client MAC addresses is local to its source: interface identifiers, SSIDs,
bridges and VLANs of two sources are never assumed to be the same thing.

Two words are used strictly below. An **access point** is a physical device. An **interface**
is one record of `interfaces`: a place where stations attach and that has exactly one SSID.
One access point usually has several interfaces. (The integration's user interface says
"access point" for what is an interface here, for example in the option *Count access points
that are down*.)

A snapshot has three parts. The Wi-Fi part (`complete`, `interfaces`, `stations`) and `hosts`
are independent of each other:

| Part | What it is | Used for |
|---|---|---|
| `interfaces` | the interfaces this source is responsible for | which SSIDs exist; whether absence can be trusted |
| `stations` | the Wi-Fi clients connected right now, each on one interface | presence |
| `hosts` | what the source knows about clients by MAC: address, names | names and addresses only, never presence |

Three kinds of publisher follow from this, and all are valid:

- router with Wi-Fi and DHCP: all three parts;
- plain access point: `interfaces` and `stations`, no `hosts`;
- router without Wi-Fi: `hosts` only.

## 2. Snapshot

A snapshot is one JSON object. A full one, from a router with Wi-Fi and DHCP:

```json
{
  "version": 1,
  "interval": 10,
  "publisher": "routeros-wifi 0.1",
  "complete": true,
  "interfaces": [
    {"id": "48:A9:8A:00:11:22", "name": "wifi1", "ssid": "Home", "bridge": "bridge"},
    {"id": "4A:A9:8A:00:11:23", "name": "wifi1-guest", "ssid": "Guest", "enabled": false, "bridge": "bridge-guest", "vlan": 20}
  ],
  "stations": [
    {"mac": "3C:22:FB:10:20:30", "interface": "48:A9:8A:00:11:22"}
  ],
  "hosts": [
    {"mac": "3C:22:FB:10:20:30", "ip": "192.168.1.23", "hostname": "iPhone", "label": "Anna's phone"}
  ]
}
```

Two small ones: an access point that runs from cron with nobody connected, and a router
without Wi-Fi.

```json
{"version": 1, "interval": 60, "complete": true, "interfaces": [{"id": "wlan0", "ssid": "Home"}], "stations": []}
```

```json
{"version": 1, "interval": 60, "hosts": [{"mac": "3C:22:FB:10:20:30", "ip": "192.168.1.23"}]}
```

### 2.1 Top level

| Field | Type | Required | Meaning |
|---|---|---|---|
| `version` | integer | yes | `1` |
| `interval` | integer, 1–300 | yes | the longest time in seconds between the starts of two consecutive runs of this publisher (section 3.5) |
| `complete` | boolean | yes when `interfaces` is given | `true`: `interfaces` and `stations` are the whole truth for this source (section 3.1). Without `interfaces` it may be left out and then counts as `true` |
| `interfaces` | array | no | section 2.2; left out: this source has no interfaces. An empty array means the same but requires `complete` |
| `stations` | array | no | section 2.3; left out means empty |
| `hosts` | array | no | section 2.4; left out means "no host information this time" |
| `publisher` | string | no | free text naming the publisher script and its version; for diagnostics only |

### 2.2 Interface

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | non-empty string | yes | identifier, unique within the snapshot and the same in every snapshot (section 3.2) |
| `ssid` | non-empty string | yes | network name of this interface |
| `enabled` | boolean | no, default `true` | `false`: the owner switched this interface off; nobody is expected on it |
| `running` | boolean | no, default `true` | `false`: the interface should work but cannot serve clients now |
| `name` | string | no, default: `id` | name shown to the user |
| `bridge` | string | no | bridge the interface belongs to; shown, never compared |
| `vlan` | integer or string | no | VLAN of the interface; shown as text, never compared |

### 2.3 Station

One record per client connected now.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `mac` | string | yes | client MAC address (section 2.5) |
| `interface` | string | yes | `id` of an interface in the same snapshot |

### 2.4 Host

One record per client the source has information about.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `mac` | string | yes | client MAC address (section 2.5) |
| `ip` | string | no | one current IP address of the client |
| `hostname` | string | no | name the client announced about itself (DHCP host name) |
| `label` | string | no | name the router's owner gave this client |

### 2.5 MAC addresses

Six octets as two hexadecimal digits each, separated by colons, upper or lower case:
`3C:22:FB:10:20:30`. Publishers MUST convert other notations (`3c22.fb10.2030`,
`3C-22-FB-10-20-30`). The receiver compares MAC addresses without regard to case.

### 2.6 Validation

What decides presence is strict; what is only shown is lenient.

Types: an integer is a JSON number without a fraction or exponent; `true` and `false` are
never numbers. If a key is repeated in an object, the last one is used. A key whose value is
`null` is given, with a wrong type: in `complete`, `interfaces`, `stations`, `enabled` or
`running` it rejects the snapshot; in `hosts` or a display field it counts as left out.

The receiver MUST reject the whole snapshot, changing nothing, when:

- the body is not a JSON object, or `version` is not the integer `1`;
- `interval` is not an integer from 1 to 300;
- `complete` is given and is not a boolean, or `interfaces` is given and `complete` is not;
- `interfaces` or `stations` is given and is not an array, or one of its elements is not an
  object;
- an interface has no non-empty string `id` or `ssid`, repeats an `id`, or has an `enabled` or
  `running` that is not a boolean;
- a station has an invalid `mac`, or an `interface` that is not the `id` of an interface in
  this snapshot (so a non-empty `stations` without `interfaces` is rejected).

The receiver MUST ignore, without rejecting the snapshot:

- unknown fields at any level;
- a `hosts` that is not an array, and any host record that is not an object or has no valid
  `mac`: that record is dropped, the rest is used;
- `publisher`, `name`, `bridge`, `vlan`, `ip`, `hostname`, `label` of the wrong type, and empty
  strings in them: such a field counts as left out. A `label` or `hostname` of white space
  only also counts as left out.

An integer `vlan` is turned into its decimal text.

The same MAC MAY appear in several station records (a client seen on two interfaces at once);
the tracker is `home` if any of them is on a matching interface. Which record supplies the
displayed attributes is said in section 3.4. If a MAC appears in several host records of
one snapshot, only the last record is used.

A snapshot with neither `interfaces` nor `hosts` is valid: a source with nothing to report.

## 3. Semantics

### 3.1 `complete`

`complete: true` is the publisher's statement: "I read the list of my interfaces and the list
of their stations without an error; a client that is not in `stations` is not connected to
any of my interfaces."

`complete: false` means the Wi-Fi part may be missing something. The receiver still believes
every station that is listed (presence is positive evidence) but draws no conclusion from a
client not being listed.

A publisher on a device with Wi-Fi sends `interfaces` and `complete` in every snapshot. It
MUST send `complete: false` when

- reading interfaces or stations failed or was cut short; in that case it MUST NOT leave the
  Wi-Fi part out, because a snapshot without `interfaces` says "this source has no
  interfaces";
- it truncated a list, for example to fit a size limit;
- a station could not be attached to a listed interface, unless its interface is known not
  to be in access point mode (section 3.3, rule 2).

`complete` says nothing about `hosts`.

### 3.2 `interfaces`: the inventory

`interfaces` is an inventory, not a by-product of the station list. It answers two questions
the station list cannot: which SSIDs this source offers when nobody is connected, and whether
the interfaces that should see a client are working.

Rules for publishers:

1. List every interface this source is responsible for, **whether or not it has stations**.
   An interface MUST NOT appear and disappear with its clients.
2. List only interfaces in access point mode. Client-mode, monitor and mesh backhaul
   interfaces, and the stations on them, are left out silently. An interface in access point
   mode whose SSID reads empty or could not be read cannot be listed, because `ssid` is
   required; while it has stations, send `complete: false` (section 3.3, rule 2).
3. Choose the unit you can enumerate. A single device lists its own interfaces: one per radio
   and SSID. A controller lists one interface per access point, radio and SSID if it can
   enumerate those without clients. If it can enumerate only access point and SSID, or only
   the SSIDs, it uses that coarser unit and attaches each station to it. The receiver does not
   care what the unit is. A publisher MUST NOT guess an SSID: where the client list does not
   give the network, it takes the SSID from its own configuration only when that is
   unambiguous (one SSID per access point or band).
4. Keep `id` stable. An `id` MUST NOT depend on which clients are connected, MUST NOT change
   from one snapshot to the next while the interfaces of the device and their settings are
   unchanged, and MUST be the same whether the interface is enabled, switched off or not
   running. It SHOULD also stay the same after a reboot and after the owner renames the
   interface, the access point or the SSID. Build it from the interface's own MAC address
   (BSSID) or its system name; on a controller from the access point's MAC address or serial
   number, the radio and the controller's number or key of the SSID, for example
   `74:AC:B9:11:22:33/5g/2`. Where the system name or BSSID exists only while the interface is
   up, take the `id` from the configuration in every state (OpenWrt: a disabled `wifi-iface`
   has no interface name and no BSSID, so use the name of its uci section, which
   `ubus call network.wireless status` also gives for running interfaces). Put the SSID text
   into an `id` only where the platform has nothing else. When an `id` changes, the receiver
   sees a new interface and keeps the old one in its catalog: the old SSID stays on offer and,
   with the option *Count access points that are down*, the old entry blocks absence until the
   user refreshes the catalog. An `id` MUST be valid UTF-8, so an SSID that is not valid UTF-8
   cannot be copied into it as it is; plain ASCII is best.
5. Put what the user should see into `name`, for example `Kitchen 5 GHz`; without `name` the
   `id` is shown.
6. Send an interface that is configured but switched off with `enabled: false` wherever the
   platform can list it (firmware configuration usually can). Where it cannot, the interface
   is simply absent while it is off. In judging absence the receiver treats the two alike,
   except with the option *Count access points that are down*: see below.
7. Set `running: false` when you know the interface cannot serve clients (radio down, access
   point not connected to its controller). `running` MUST NOT depend on whether stations are
   connected: an idle interface is running. Where the only flag the platform has means "has a
   link" or "has a client", do not use it. When the platform cannot tell, leave the field out.
   Where the platform has no station list for an interface that its own state shows as
   switched off or not running (OpenWrt: there is no `hostapd.<ifname>` object while the radio
   is down), that is not a failed read and not a reason for `complete: false`. The reverse
   does not hold: do not derive `running: false` from a station read that failed. When the
   state says the interface is up and its stations cannot be read, send `complete: false`
   (section 3.1).
   With a coarser unit (rule 3), `enabled` and `running` describe the unit as a whole: send
   `running: false` only when none of the access points behind it can serve clients. One
   access point of several being offline cannot be expressed in a coarser unit and is not a
   reason for `complete: false`; the receiver then judges absence by the remaining access
   points, and the option *Count access points that are down* has nothing to count there.

How the receiver uses the inventory. It keeps, per source, a **catalog**: every interface it
was ever sent in an accepted snapshot, with its latest `ssid`, flags and display fields. The
catalog supplies the SSIDs offered to the user. Entries leave it only when the user asks to
refresh the catalog of a source. A refresh is carried out only while that source is fresh
(section 3.5) and its snapshot is `complete`; otherwise it is refused and nothing changes. It
replaces the catalog of that source with the interfaces of its current snapshot and restarts
the delay of every tracker that selects that source (section 8, rule 6); trackers of other
sources keep theirs.

For one tracker, with its selected sources and SSIDs, an interface *matches* when its source
is selected and its `ssid` is selected (or the tracker accepts any SSID). Flags play no part
in matching. Then:

1. **Presence.** The tracker is `home` if a fresh snapshot (section 3.5) of a selected source
   has a station record with its MAC on a matching interface. Neither `complete` nor the
   flags of that interface matter.
2. **Trusted absence.** Otherwise, absence is trusted if and only if all of these hold:
   - every selected source is fresh and its snapshot is `complete`;
   - at least one matching interface listed now is enabled and running;
   - if the option *Count access points that are down* is on: no matching interface is enabled
     but not running, and no catalog entry that matches and was last seen enabled is missing
     from its source's snapshot. (With the option on, an interface that is enabled but not
     running also satisfies the previous condition.)
3. If absence is not trusted, the tracker is `unavailable`.

Consequences worth knowing:

- An interface with `enabled: false` is never counted as down or missing. It does not support
  absence either. So switching a guest network off does not disturb a tracker that selected
  it together with a network that is still on, or any SSID. With the option *Count access
  points that are down* this holds only if the publisher goes on listing the interface, under
  the same `id` (rules 4 and 6). A tracker whose matching interfaces are all switched off is
  `unavailable`: nothing that could see the client works.
- With the option *Count access points that are down* off, an interface that is missing from
  the snapshot takes no part in judging absence, as if it had never existed, and the same is
  true of one listed with `running: false`. One listed with `enabled: false` takes no part
  with the option on or off. None of the three supports absence, and with the option off
  none blocks it: absence is then judged by the matching interfaces that are listed, enabled
  and running. So a
  tracker with two selected SSIDs goes on working when the only interface with one of them
  disappears, and a client that was on that interface becomes `not_home` after the delay
  unless it is seen elsewhere. When no matching interface is left that is enabled and
  running, the tracker is `unavailable`: nothing can see the client, just as if the tracker
  had been set up with an SSID that no interface has.
- For trusted absence the three differ only with the option on. A matching interface that is
  enabled and listed with `running: false` blocks absence. A missing one blocks it if its
  catalog entry matches and was last seen enabled, until it is listed again or the catalog is
  refreshed; that includes an interface left out while switched off (rule 6). One listed with
  `enabled: false` never blocks.
- A selected SSID that no listed interface has plays no part by itself; with the option on, a
  catalog entry with that SSID can still block, as above. The procedure does not tell an
  access point that failed from an SSID that was renamed: after a rename the tracker no
  longer matches that interface, a client on it is not seen, and if interfaces with other
  selected SSIDs are running the tracker becomes `not_home` after the delay. The user has to
  select the new name; section 9 says why such a tracker is not made `unavailable`.
- A source without interfaces (a router without Wi-Fi) is neutral: selected in a tracker, it
  neither confirms nor blocks absence, as long as it is fresh and its snapshot is `complete`,
  and its `interval` does not count for the delay (section 8, rule 6). A snapshot with
  `complete: false` blocks absence whether or not it lists an interface, so
  `"interfaces": []` sent after a failed read blocks it too (section 7, rule 7).

### 3.3 `stations`: presence

A station record says: this MAC is connected to this interface now. It is the only evidence
of presence in the protocol.

Rules for publishers:

1. A station is a client that the platform reports as associated now, together with the
   interface or access point it is on. On a single device this is the station list of each
   interface. On a controller, a client table qualifies for the rows that carry that
   association; rows of wired clients are not stations and are left out silently. Leases, ARP
   entries and "recently seen" lists do not qualify.
2. Every station refers to an interface of the same snapshot. Stations on an interface that
   the publisher knows is not in access point mode are left out silently (section 3.2,
   rule 2). Any other station that cannot be attached to a listed interface is left out, and
   the snapshot is sent with `complete: false`: its interface is unknown, the mode of its
   interface cannot be told, or the interface is in access point mode but was not listed
   because its SSID reads empty or could not be read. An empty SSID on an interface that has
   stations always counts as not read.
3. Where the platform tells clients that have completed association and, on a protected
   network, the key handshake from clients that are still joining, list only the former:
   RouterOS `authorized=yes`, hostapd `authorized` (not `auth`, which is set before
   association). Authorisation by a captive portal or a guest policy is something else and is
   not a filter: such a client is connected.
4. For a Wi-Fi 7 multi-link client, `mac` is the address the platform uses as the key of the
   station (its MLD address: the `Station` line of `iw`, the key of ubus `get_clients`).
   Per-link addresses (ubus `links[].address`, hostapd `peer_addr[N]`, RouterOS
   `mld-link-addresses`) MUST NOT be sent as `mac`: the receiver would see different clients.
   If the platform lists the client once per link or per interface, one record per listing is
   allowed (section 2.6).

Why stations are separate from hosts: the two lists come from different places, fail
independently, and often live on different devices. A DHCP lease lasts for hours after the
client left, so it cannot show presence; a station entry has no name or address.

### 3.4 `hosts`: names and addresses

`hosts` is enrichment. The receiver uses it to show a name, an IP address and a host name.
Every MAC reported in `stations` or `hosts` is offered for tracking. The receiver MUST NOT use `hosts` as evidence of presence or absence, and a
missing, empty, partial or malformed `hosts` MUST NOT affect any tracker state.

Rules for publishers:

1. The usual content is the DHCP server's current leases: `mac`, `ip`, `hostname`. Skip rows
   that are not keyed by a MAC address. Leave `hostname` out when the platform shows a
   placeholder instead of a name (`*` in a dnsmasq lease file, `?` on EdgeOS).
2. `label` is the name the owner gave the client on the router, whatever the platform calls
   it: the comment of a RouterOS lease, the name of a registered Keenetic host, a UniFi client
   alias, the description or name of a static lease. Leave it out when the owner set nothing,
   and when the platform's field merely falls back to the client's own name; do not copy
   `hostname` into it. Where the lease table shows the owner's static-lease name in place of
   the name the client sent (dnsmasq does this for a `dhcp-host` name), that value is the
   `label`: send it as `label` and leave `hostname` out for that client.
3. A client without a current lease MAY be included when the owner registered or named it on
   the router. Do not send history tables of every client ever seen. Send `ip` only for a
   current lease or a client that is online; a record without `ip` clears the address this
   source sent before.
4. When reading host data fails, leave `hosts` out, or send only the records that were read
   in full. Do not send a record that lacks a field because its table could not be read: a
   field left out clears what this source sent before.
5. A device that has no host information leaves `hosts` out.

How the receiver uses it:

- Host information is stored per MAC. For each of `ip`, `hostname` and `label` the receiver
  remembers which source supplied the stored value. A field present in a host record replaces
  the stored value, whichever source it came from. A field left out of the record clears the
  stored value only if that value came from the same source. That is how a removed owner's
  name disappears, and why a source that knows only part (a controller with the owner's name
  but no lease, a second DHCP server) does not erase what another source supplied. The one
  exception is a stored value whose source is no longer one of the receiver's sources: the
  source was removed from the receiver or renamed there. A record from any source that
  leaves the field out clears such a value; otherwise nothing could ever clear it. A source
  that still has the value sends it again in its next snapshot.
- Limit: when two sources keep sending different values of one field for the same MAC, the
  value that arrived last is shown, so it alternates.
- A MAC with no record in the snapshot is untouched. It is forgotten only after the retention
  period (30 days in the integration) without being reported by any source, as a host or as a
  station. A MAC that has a tracker is never forgotten.
- For display, `label` wins over `hostname`.
- The Wi-Fi attributes of a client (`ssid`, interface `name`, `bridge`, `vlan`, source) come
  from its latest station record: the last one in array order of the most recent snapshot
  that lists it, whatever the tracker's SSID filter. They are kept when it is away or when
  another source reports only its lease. A tracker takes them over only while their source is
  one of its selected sources, and otherwise keeps the ones it showed last. Until a client
  has had a station record, the first source that reported it in `hosts` is stored as its
  source, with no other Wi-Fi attribute, and a tracker shows it under the same rule: only
  if that source is one of its selected sources. What a tracker showed last need not
  survive a restart of the receiver. In the integration it does not, and a reload counts
  as a restart: after one, a tracker shows no Wi-Fi attributes until the stored ones come
  from one of its selected sources.

### 3.5 `interval` and freshness

`interval` is a promise about the publisher's cycle: at most this many seconds pass between
the starts of two consecutive runs. A publisher started by a scheduler states the scheduler
period (cron: 60). A publisher that loops states its sleep plus the longest time one run may
take, send timeout included. The time a scheduled run needs before its snapshot leaves is not
added: a run ends before the next one begins (section 7, rule 5), so two consecutive
snapshots are always less than 2 × `interval` apart, and the receiver's factors (3 for
freshness, 2 for the delay) allow for that. Running more often is always allowed.

The receiver treats a source as **fresh** while its last accepted snapshot is no older than
`max(45, 3 × interval)` seconds. A source that is not fresh gives no information: neither
presence nor absence.

- A publisher on a 10 or 15 second scheduler is fresh for 45 seconds.
- A cron-driven publisher sends `"interval": 60` and is fresh for 180 seconds.

`interval` is required and has no default. The usual scheduler step on routers is one minute
(cron); a publisher that ran once a minute under an assumed 15 seconds would be stale a
quarter of the time, restart the away delay every minute and, with an away delay longer than
45 seconds, never reach `not_home`, with no error anywhere. A required field turns that into
a rejected snapshot.

The interval is the publisher's to state because only the publisher knows its scheduler. The
price of a long interval is paid in three places: arrival is noticed up to one interval late;
a source failure is noticed up to three intervals late; and a client that moves from one
source to another can be missing from both for one interval plus the difference in run time,
which is less than two intervals. Because of the last, the receiver waits at least two
intervals before `not_home` (section 8, rule 6); only sources that list interfaces count
there. Publishers SHOULD
use 10–15 seconds where the platform has a seconds-level scheduler, and 60 seconds or a sleep
loop elsewhere.

## 4. Transports

A source uses one transport. The snapshot is identical on both.

### 4.1 MQTT

- Topic: `<base_topic>/sources/<source>`. `<base_topic>` is chosen by the owner
  (`[A-Za-z0-9_/-]+`, not ending with `/`), `<source>` is the source name (`[A-Za-z0-9_-]+`).
- Payload: the snapshot, UTF-8 JSON.
- **Not retained.** The publisher MUST publish with the retain flag off, and the receiver MUST
  ignore a retained message: a retained snapshot would be delivered as current at any later
  time.
- QoS 0 or 1. Nothing is gained by QoS 2.
- No other topics: no status or last-will topic, no commands, no discovery.
- Broker address, credentials and TLS are configuration of the publisher and the broker.

### 4.2 Webhook (HTTP POST)

- Request: `POST` to the address the receiver shows for this source. The address contains a
  random identifier and is the only credential: whoever knows it can send snapshots for that
  source.
- Body: the snapshot. The receiver MUST accept a body sent with `Content-Length` and a body
  sent with `Transfer-Encoding: chunked`, and enforces the size limit while reading. Measured:
  OpenWrt's stock HTTP client `uclient-fetch`, which is also its `wget`, sends every POST body
  chunked and without `Content-Length`, on releases 19.07 to 25.12, and has no option to change
  that. Measured as well (Home Assistant 2026.11.2, aiohttp 3.14.5, `uclient-fetch` of OpenWrt
  19.07, 21.02, 22.03, 23.05, 24.10 and 25.12): Home Assistant's web server hands a chunked
  body to the webhook handler complete and unchanged, but without a declared length. The
  receiver therefore cannot refuse an oversized chunked body before reading it and MUST count
  the bytes as it reads. Home Assistant's own limit of 16 MiB applies only to a handler that
  reads the body in one call, and it is not the limit of section 4.3.
- A publisher MUST NOT send `Content-Length` and `Transfer-Encoding: chunked` in one request,
  which is what adding a `Content-Length` header by hand to a chunked request does (measured
  with `uclient-fetch --header` of OpenWrt 24.10 and 25.12). Measured: Home Assistant's web
  server answers such a request `400` and closes the connection before the receiver sees it,
  whether or not the length is correct.
- The receiver MUST NOT depend on `Content-Type`: `curl -d` and `wget --post-data` send
  `application/x-www-form-urlencoded` unless told otherwise. Publishers SHOULD send
  `Content-Type: application/json` when the tool allows it.
- Responses: `200` accepted; `400` unreadable body or invalid snapshot; the body SHOULD carry the
  reason as plain text (section 8, rule 2); `413` body too large; `405` for another method,
  except `HEAD`, answered `200`, and `OPTIONS`, answered `403`. Home Assistant gives these
  answers without calling the receiver (measured, Home Assistant 2026.10.4). A request with
  broken framing (both length headers, a malformed chunk) is answered `400` by Home
  Assistant's web server, not by the receiver: that `400` carries the web server's text, and
  the only record of it is an error of `aiohttp.server` with the sender's address in Home
  Assistant's log, one for every such request, not a reason kept for the source (section 8,
  rule 2). For a malformed chunk, both the response and the log entry include the first bytes
  of the request body (measured). A body that ends early, with the connection closed before
  the last chunk or before `Content-Length` bytes, gets no response at all: Home Assistant
  cancels the handler (measured). The receiver MUST use a body only after reading it to its
  end.
- The integration accepts webhooks from local networks only and over plain HTTP; the path
  between publisher and receiver has to be trusted (LAN or VPN). A request to an address the
  receiver does not know, or from outside the local networks, is also answered `200` and
  ignored, so `200` alone does not prove that snapshots arrive.

### 4.3 Size

A snapshot is one message. The receiver accepts up to 1 MiB (1 048 576 bytes). There is no
splitting across messages. A publisher whose platform limits message size (RouterOS: 64 KB for
an HTTP body, 32 KB for an MQTT message since 7.18) and whose snapshot does not fit MUST drop `hosts`
first, and if the Wi-Fi part still does not fit, MUST send it with `complete: false`.

## 5. Versioning

- `version` is a single integer. A receiver rejects a snapshot whose version it does not
  implement.
- The version changes only when an existing publisher or receiver would misread the new
  format: a field changes meaning, a new field becomes required, a required field becomes
  optional, or a rule of section 3 changes.
- A field may be added without changing the version only if a receiver that ignores it
  derives the same tracker states from every snapshot: fields for display and diagnostics. A
  field that takes part in presence, trusted absence or freshness changes a rule of section 3
  and needs a new version, even when it is optional and has a default, because an older
  receiver would silently assume the default. Receivers ignore unknown fields, so old
  receivers keep working.
- This document is version 1, the first version of the protocol. A snapshot with any other
  `version` is rejected (section 2.6): a webhook publisher gets `400`; over MQTT the source
  simply stops being fresh, and the receiver records why (section 8, rule 2).
- The release version of the integration, its configuration schema and its storage format are
  numbered separately.

## 6. Text

- Publishers MUST send JSON encoded as UTF-8 without a byte order mark. The one exception is
  router text that is not valid UTF-8 (below): its bytes may stand inside a string as they
  are. A receiver MUST accept
  and skip a leading UTF-8 byte order mark. Other encodings are outside the protocol; a
  receiver MAY accept them (the integration accepts UTF-16 and UTF-32).
- All strings are text for people except `mac`, `id`, `interface` and `ssid`, which are also
  compared. `id`, `interface` and `ssid` are compared as decoded strings, code point for code
  point: no case folding, no trimming, no Unicode normalization.
- Publishers MUST decode what the platform encoded before building JSON: `hostapd_cli` and
  `iw` print SSID bytes outside the printable ASCII range as `\xNN`, FreeBSD `ifconfig` may
  print an SSID as `0x…` hex. The JSON carries the SSID itself. (hostapd over ubus on OpenWrt
  returns the bytes as they are.)
- Publishers MUST escape `"`, `\` and control characters as JSON requires. This matters most
  where JSON is assembled by hand.
- Router text is not always UTF-8: an SSID is any 32 bytes, an owner's comment may be in a
  legacy code page. Publishers SHOULD send such bytes as they are. A publisher whose JSON builder
  cannot do that replaces each invalid sequence with U+FFFD itself, which is what the receiver
  would have done; it does not drop the record. Measured: RouterOS `:serialize`
  (`docs/routeros-text-encoding.md`) and OpenWrt `jshn` (23.05, 24.10, 25.12;
  `openwrt/tests/harness.py`, scenario `text`) pass such bytes through unchanged.
  The receiver MUST decode invalid UTF-8 by replacing each bad sequence with U+FFFD and
  continue; invalid bytes alone MUST NOT cause a rejection. It also replaces lone surrogates
  that arrive as `\uD800`–`\uDFFF` escapes.
- Limit of that rule: strings that differ only in invalid bytes can become equal. A name is
  then merely shown with `�`. Two SSIDs of one source that are both not UTF-8 may collapse into
  one filter choice, and two such `id` values would repeat and reject the snapshot, which is
  why an `id` MUST be valid UTF-8 (section 3.2, rule 4). SSIDs that are valid UTF-8, which is
  what phones display correctly, are never affected.
- No secrets: publishers MUST NOT send Wi-Fi passwords, keys or other credentials in any
  field.

## 7. Publisher requirements

1. **Whole snapshots.** Every message is a full snapshot. There are no deltas and no
   connect/disconnect messages.
2. **Period.** Start a run at least every `interval` seconds, and one as soon as possible
   after start. Each run sends one snapshot, or none when it cannot send (rule 4).
3. **Extra snapshots are welcome.** A publisher MAY send a snapshot at any time, for example
   right after a connect or disconnect event on platforms that have such events. It is still a
   full snapshot.
4. **No retained messages, no queueing.** When the receiver or broker cannot be reached, drop
   the snapshot and send a new one at the next period. Never store snapshots to send later: a
   delayed snapshot would be taken as current. With MQTT, do not use a persistent session that
   queues messages.
5. **Time limit.** A send that hangs MUST end before the next period begins, and two runs of
   the publisher MUST NOT overlap.
6. **Honest `complete`.** Section 3.1.
7. **Failure is `complete: false`.** A publisher on a device with Wi-Fi that could not read
   its interfaces or stations sends `complete: false` with the interfaces and stations it did
   read, `"interfaces": []` if it read none (section 3.1). Trackers then become `unavailable`
   unless another source sees the client, which is the correct result. It MUST NOT send an
   empty `stations` list with `complete: true` instead. Only a publisher that cannot run or
   cannot send is silent; the source then stops being fresh (section 3.5).
8. **One publisher per source name.** Two devices MUST NOT publish under one name: each
   snapshot replaces the previous one.
9. **Each access point is covered once.** Where a controller reports the clients of all its
   access points, publish from the controller. Otherwise run a publisher on every access
   point, each as its own source, and select all of them in the tracker.
10. **A dead access point that publishes for itself is a stale source**, not a down interface:
    trackers that select it are `unavailable` until it returns or is deselected. Only a
    controller can report one of its access points as not running.

## 8. Receiver requirements

1. Validate as in section 2.6. A rejected snapshot changes nothing, and the previous one ages
   normally.
2. Make rejections visible: the receiver MUST record the reason (per source, without
   flooding the log) and SHOULD return it as plain text in the body of the `400` response.
   Publishers MUST NOT depend on the text.
3. An accepted snapshot replaces the source's previous Wi-Fi observation (`complete`,
   `interfaces`, `stations`) entirely, and adds its interfaces to the catalog (section 3.2).
   The catalog is not reduced by a snapshot.
4. Judge freshness by the time of arrival and section 3.5. Snapshots carry no timestamp.
5. Presence, trusted absence and `unavailable`: the procedure of section 3.2.
6. While absence is trusted but has lasted less than the tracker's delay, the tracker keeps
   `home` if its state immediately before was `home`; in every other case (it was `unavailable`
   or `unknown`, it has no earlier state after a start, or it was `not_home` and a catalog
   refresh restarted the delay) it is `unknown`. After the delay it is `not_home`, and it
   stays `not_home` until the delay starts again, also when the delay grows in the meantime
   (a selected source states a longer `interval` or starts to list interfaces). The delay is the tracker's away delay, but not less than twice the largest
   `interval` among those of its selected sources whose current snapshot lists at least one
   interface, whatever its flags. A source without interfaces cannot hold a station, so it
   cannot hide a roaming client. Whenever the client is seen, absence is not trusted, or a
   catalog is refreshed, the delay starts again.
7. A source that sends only `hosts` offers no SSIDs and is neutral in a tracker (section 3.2).
8. Never use `hosts` as presence evidence; apply it as in section 3.4.

## 9. Decisions that could have gone the other way

- **`ssid` stays required.** It could be optional for views that know a client's access point
  but not its network. The cost of requiring it: clients of AiMesh nodes cannot be reported
  from the main router (a publisher has to run on each node, which needs Merlin there); a
  UniFi publisher has to use the unofficial API; Freetz-NG is not covered. The cost of making
  it optional: an interface without an SSID could serve only "any SSID" trackers and would
  make every filtered tracker of that source `unavailable`. The rule against guessing an SSID is in section 3.2, rule 3. Relaxing this later means version 2 (section 5).
- **`interval` required, in the snapshot.** It could be optional with a default, or a setting
  in the receiver. Required costs one number per publisher and removes a failure that is
  otherwise silent (section 3.5).
- **`max(45, 3 × interval)`, not plain `3 × interval`.** A 10-second publisher would be stale
  after 30 seconds; 45 seconds lets two or three lost snapshots in a row do no harm.
- **U+FFFD for invalid bytes, not a one-to-one mapping.** A mapping that keeps different byte
  strings different (each bad byte to its own code point) would avoid the SSID collapse of
  section 6, at the price of showing legacy-code-page comments as unrelated letters instead
  of `�`, and of a decoder that no JSON library has. The collapse needs two non-UTF-8 SSIDs on
  one source, which phones would already display wrongly.
- **No access point field.** A controller puts the access point into the interface `id` and
  `name` instead. The receiver has no use for it except display, and `name` already is display.
- **VLAN per interface only.** RouterOS, Cisco and hostapd with dynamic VLANs know a VLAN per
  station. The integration shows one VLAN per tracker and takes it from the interface; a
  publisher with dynamic VLANs leaves `vlan` out.
- **No timestamp in the snapshot.** A router's clock cannot be assumed correct, least of all
  right after boot (the author's reasoning, not a research result); the rule against queueing
  (section 7, rule 4) does the job instead.
- **Events are not messages.** Platforms with connect events use them to send a full snapshot
  early (section 7, rule 3). Most platforms have no usable events.
- **Neither transport is preferred by the protocol.** HTTP POST is the one most scripting
  platforms have without installing anything, so the first publisher for a new platform is
  expected to use the webhook.
- **A flat snapshot.** Interfaces, stations and hosts are three arrays of small objects, not
  a tree of access points, radios and clients, so that a publisher without a JSON serializer
  can write a snapshot with `printf` (section 6).
- **A selected SSID that nothing lists is ignored, not an error.** Making a tracker
  `unavailable` in that case would catch an SSID renamed under the tracker. The price: one
  failed access point with an SSID of its own would stop a tracker that running interfaces
  could still serve, and a catalog refresh would not help. The user documentation states the
  rule ([docs/reference.md](reference.md#with-the-option-off-default)): an access point that
  is down or missing takes no part in judging absence. The other things such a condition
  would catch are covered: a failed read by `complete: false` (section 3.1), a client on an
  interface that could not be listed by rule 2 of section 3.3, no interface left at all by
  the condition that a matching interface runs, an access point that may still hold its
  clients by the option *Count access points that are down*. Not covered: the rename of one
  of several selected SSIDs. Requiring every selected SSID to be in the catalog would catch
  that only where the `id` survives the rename, would make the state depend on what the
  receiver saw in the past, and would turn a tracker `unavailable` when a catalog refresh
  removes the access point.

## 10. Open questions

They do not block the protocol; each needs a device.

- **Wi-Fi 7 multi-link clients on RouterOS.** hostapd, `iw` and the development branch of
  OpenWrt list such a client under its MLD address, once per multi-link access point (read
  from source, no device). On RouterOS the multi-link interface is its own item of
  `/interface wifi` with an SSID, next to its radios (forum posts with output); what a
  registration-table row of such a client holds in `mac-address` and `interface` has not been
  seen anywhere. OpenWrt 24.10 and 25.12 have no multi-link code in their ubus interface.
  Rule 4 of section 3.3 and the same-MAC rule of section 2.6 cover every case found. Still to
  check on a device: a multi-link registration on RouterOS, and `get_clients` on OpenWrt 24.10
  or 25.12 with a multi-link access point.
- **Inventory on controllers.** Whether UniFi consoles, the Cisco 9800 and a Keenetic mesh
  controller can list every access point, radio and SSID without clients is unproven; rule 3
  of section 3.2 gives the fallback.
- **Stable interface identifiers.** Which identifier survives a reboot or a change of
  settings was not researched; MiWiFi is reported to re-pair interface names and SSIDs. The
  catalog refresh is the fallback.
- **Stale station entries.** How long each platform keeps a client that left in its station
  list was not recorded. It only delays `not_home`.
- **Wi-Fi mode set nowhere in RouterOS.** `print as-value` returns an SSID and mode that an
  interface inherits from a `/interface wifi configuration` profile under the same keys as
  inline ones, so such an interface is published (measured on CHR 7.15, 7.17 and 7.25.1,
  interfaces without a radio; CHR 7.14.3 returns only inline values, but the script needs
  7.17). But when `mode` is set neither on the interface nor in its profile,
  `configuration.mode` comes back empty rather than `ap`, the default (same measurement). A
  publisher that requires mode `ap` would skip the interface even though it has an SSID, and
  lose its clients or, by rule 2 of section 3.3, send `complete: false` for as long as one of
  them is connected. The profiles in the manual's CAPsMAN examples set no mode. Measured on a
  real radio as well (`wifi` package, RouterOS 7.25, a disabled virtual interface with a profile
  that sets only the SSID): the inherited SSID is returned and `configuration.mode` is empty.
  Enabled, it still reads an empty mode, and it shows `bound=true` with `inactive=true` while
  the other interfaces of that radio show `inactive=false`: the one measured row where
  `bound` and `not inactive` disagree. A scan from a computer next to the router found the other
  networks of the router and not this one, so `inactive` told the truth and `bound` did
  not (Appendix A). Why the interface stayed inactive is not known. It is not the unset mode alone: with
  `mode=ap` set in the profile it stayed inactive (the test interface had no bridge, unlike
  the working ones). So whether an interface with an unset mode can serve clients is open.
  Until it is measured, a version 1 `wifi` publisher treats an empty `configuration.mode` as
  `ap`, the default the manual states: it lists the interface and its stations, and takes
  `running` from `bound` and `inactive` as in Appendix A. An empty mode is not a
  mode that "cannot be told" in the sense of section 3.3, rule 2. The generator of release
  0.1.0 (`generate_routeros.py`) does this.
  Not measured: an interface that a CAPsMAN manager creates from such a profile, and what
  `inactive` shows there for a CAP that is offline.
- **Disabled and offline interfaces on RouterOS.** Not measured: whether a disabled virtual
  interface still returns `mac-address` (the `id` must not change when it is switched off),
  the same for a static CAPsMAN interface of an offline CAP, and what `wireless` and CAPsMAN
  show for a virtual interface under a disabled master (Appendix A).
- **OpenWrt radio down.** That no `hostapd.<ifname>` object exists while a radio is down is
  read from source, not run (section 3.2, rule 7).

## 11. Possible extensions

Out of scope here; one line each, not developed.

- Publishers for other platforms: Asuswrt-Merlin, FreshTomato, UniFi OS, OPNsense/pfSense, generic hostapd.
- A JSON Schema and test snapshots for publisher authors.
- Receiver-side adapters for vendor feeds: Omada controller webhook, UniFi Alarm Manager webhook, Meraki MR MQTT, Aruba IoT transport, Ruckus SmartZone streaming, remote syslog.
- Polling a router from outside (FRITZ!Box TR-064, Synology SRM web API, UniFi and Peplink APIs).
- Presence for wired clients or hosts-only sources from ARP or lease activity.
- Per-station VLAN and per-station access point as display fields.
- Optional `ssid` for sources that know the access point but not the network (version 2).
- Authenticated or HTTPS webhooks for publishers outside the local network.
- Receiver side of queueing: the integration subscribes with QoS 1; check that a persistent broker session cannot deliver old snapshots after Home Assistant was offline.
- A generated script for RouterOS below 7.17. The script needs 7.17, where `:serialize` got `json.no-string-conversion` (changelog). Measured on CHR 7.14.3 and 7.15: the script does not parse there, it stops at `options=json.no-string-conversion`; on CHR 7.17 it runs. 7.16 and real routers below 7.17 were not run.
- The MQTT base topic is asked for even when every source uses the webhook.
- The integration could raise a repair notice when a tracker selects an SSID that no selected source offers; that would signal a renamed SSID (section 9).
- `generate_routeros.py` has no hosts-only mode: on a router without Wi-Fi a version 1 script has to leave out `interfaces` and `complete` instead of sending `complete: false`.

## Appendix A. RouterOS mapping

How a RouterOS publisher fills a snapshot, as `generate_routeros.py` does. The script reads
one of three menus, chosen with `--table`: `/interface wifi` (`wifi`, the `wifi` package), the
legacy `/interface wireless` (`wireless`), or legacy CAPsMAN (`/caps-man interface`,
`capsman`; not the CAPsMAN of the `wifi` package), and the registration table of the same
menu.

- **Interfaces.** Only interfaces in access point mode with a non-empty SSID are listed
  (section 3.2, rule 2): mode `ap` in the `wifi` menu; `ap-bridge`, `bridge` and `wds-slave`
  in the `wireless` menu; every CAPsMAN interface. In the `wifi` menu an empty
  `configuration.mode` counts as `ap`: `ap` is the default there, and RouterOS returns
  nothing for a mode set neither on the interface nor in its profile (measured, section 10).
- **`id`, `name`, `ssid`.** `id` is the interface's `mac-address`, else its name; `name` is
  the interface name, sent when it differs from `id`. The SSID is `configuration.ssid` in the
  `wifi` menu, which also returns an SSID inherited from a configuration profile
  (section 10), and `ssid` in the `wireless` menu. In the CAPsMAN menu `configuration.ssid`
  holds only an SSID set on the interface itself; when it is empty, the SSID of the
  interface's configuration profile is used.
- **`enabled`.** `false` when the interface is `disabled`.
- **`running`.** The RouterOS `running` flag (`R`) is false on an access point interface
  without clients in all three menus (measured), so it is not the protocol's `running`
  (section 3.2, rule 7). In the `wifi` menu an interface is running when it is `bound` and
  not `inactive`. `inactive` is the manual's flag for "has not selected a channel"; it agreed
  with `bound` in every measured row but one, an enabled interface that was `bound` and
  `inactive` and was not on air (measured by a scan, section 10), so `bound` alone is not
  enough. In the CAPsMAN menu `running` is taken from `bound`, which is false for the
  interfaces of a CAP that is offline. The `wireless` menu has no `bound`, and its `running`
  flag follows the clients: with `disable-running-check=no`, the default, the manual says an
  access point runs only while a client is registered, and the link history of a `wireless`
  router showed a master that was not running for 90 minutes come up in the second its first
  client registered. So a `wireless` publisher leaves `running` out, and a radio there that
  is enabled but cannot serve clients is not detected, also not by the option *Count access
  points that are down*. In all three menus a virtual interface whose master interface is
  disabled is sent with `running: false`, because it cannot serve clients; the `disabled`
  flag of the master is reliable, unlike its `running` flag. In the `wifi` menu the manual
  says that `bound` is false in that case anyway; for `wireless` and CAPsMAN it was not
  measured (section 10).
- **`bridge`, `vlan`.** `bridge` is `datapath.bridge`, else the bridge of the interface in the
  bridge port table. `vlan` is `datapath.vlan-id` in the `wifi` menu, and `vlan-id` in the
  `wireless` menu unless `vlan-mode` is `no-tag`; the CAPsMAN menu gives none.
- **Stations.** The rows of the registration table, in the `wifi` menu only those with
  `authorized=yes` (section 3.3, rule 3). RouterOS prints MAC addresses in the notation of
  section 2.5.
- **Hosts.** The bound leases of `/ip dhcp-server lease`: `address` as `ip`, `host-name` as
  `hostname`, `comment` as `label`.
- **Strings.** `:serialize to=json` turns a string such as `"123"` into a number unless it is
  given `options=json.no-string-conversion`, which RouterOS has since 7.17, so the script
  needs RouterOS 7.17 or newer (section 11 for older versions). Bytes that are not UTF-8
  pass through unchanged (section 6).
- **Period.** The script runs from the scheduler every 10 seconds when it publishes by MQTT
  (`/iot mqtt publish`, not retained) and every 15 seconds when it posts with `/tool fetch`,
  whose idle timeout of 10 seconds can hold up a run; it states that period as `interval`.
  A source with either is fresh for 45 seconds (section 3.5), and a tracker that selects it
  waits at least 20 or 30 seconds before `not_home` (section 8, rule 6).
- **Source name.** The commands that `generate_routeros.py` prints stop with an error on a
  router whose `/system identity` differs from the source name. That is a safety check of the
  generator, not part of the protocol: the receiver knows a source by its transport address
  (section 1).
