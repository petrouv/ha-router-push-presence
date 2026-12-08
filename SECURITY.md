# Security policy

## Supported versions

Only the latest release is supported: fixes go into a new release, not into older ones. The
router publishers come from the same release. Home Assistant does not update them, so a fix to
a publisher takes effect only once it is installed on the router again: see the router guides
([RouterOS](docs/routeros.md#update-the-publisher), [OpenWrt](docs/openwrt.md#update-the-publisher),
[Keenetic](docs/keenetic.md#install)).

## Reporting a vulnerability

Report it privately through GitHub:
[report a vulnerability](https://github.com/petrouv/ha-router-push-presence/security/advisories/new)
(Security tab of the repository). Do not open a public issue, discussion or pull request for
it. There is no e-mail address for reports.

Include:

- the release or commit, the part affected (the integration, `routeros/generate_routeros.py` with its
  `--table`, the OpenWrt or the Keenetic publisher), and the Home Assistant and router firmware
  versions;
- what an attacker needs (network position, access to the broker, the router or Home
  Assistant) and what they gain;
- steps to reproduce, ideally with a minimal snapshot or request.

Never send a real webhook address or MQTT password: use made-up values.

## Scope

The integration, `custom_components/router_push_presence`:

- The webhook handler. A webhook source's id is its only credential. The webhook is registered
  for local networks and `POST` only; the handler keeps at most 1 MiB of body, received within
  10 seconds, never raises (Home Assistant would log the id with the exception) and logs a
  rejection by source name and reason only. It answers `413` without a body for a body over
  1 MiB, otherwise `400` with a fixed reason text: never the id, the address or body bytes. A
  way around any of this is in scope, for example the id or body bytes in a log or an answer, or
  an exception that escapes the handler.
- Snapshot handling, over MQTT and webhook: a snapshot that crashes or stalls the integration,
  changes the data of another source, or gets its content into the log. An unexpected error is
  logged with its class and stack frames only, since its message could quote snapshot text.
- Diagnostics redaction. Webhook ids are hidden; MAC addresses, IP addresses, SSIDs and
  interface ids are replaced by pseudonyms; device names, host names, names given on the router
  (`label`), interface names and the publisher text are hidden. A downloaded diagnostics file
  that shows any of these in clear is in scope. Source names and the MQTT base topic are kept,
  apart from any MAC address, IPv4 address or SSID of three or more characters in them.

The router publishers: `routeros/generate_routeros.py` and the scripts it generates,
`openwrt/presence-publisher.sh` and `keenetic/presence-publisher.sh`:

- The webhook address and the MQTT password. The OpenWrt and Keenetic publishers never log or
  print either. Their log lines are texts of the script. Messages of `uclient-fetch` and `curl`
  can name the address: on OpenWrt only fixed patterns such as `HTTP error 400` are kept from
  them, on Keenetic none (the text follows curl's exit code and the HTTP status). Of
  `mosquitto_pub` messages only fixed patterns are kept. The body of an answer is never logged.
  The script generated for RouterOS logs only `presence-<source>: snapshot not sent: <reason>`,
  where the reason is the error text of RouterOS, which names no address (checked on CHR 7.17
  and 7.25.1). With the default logging rules, the
  line RouterOS logs for each POST by `/tool fetch` names the host only, as in
  `Download from <host> FINISHED` or `Download from <host> FAILED: <reason>`. A rule that logs
  `fetch` debug lines writes the full address on every run, and one that logs its raw lines
  the address and the body; `topics=fetch` logs both (checked on CHR 7.17 and 7.25.1).
  The MQTT password reaches `mosquitto_pub` through an options file in a run directory of mode
  700 in RAM, never on its command line or in its environment; on Keenetic `curl` reads the
  address from a file there too. A secret that reaches a log or a command line (apart from the
  known cases below), the environment or a file that other users can read is in scope.
- Wi-Fi keys: a publisher that sends a Wi-Fi password or key in a snapshot.

Known and documented, not vulnerabilities:

- On OpenWrt, `uclient-fetch` takes the webhook address as an argument: while each POST runs,
  other users of the router can see it in `ps`.
- The generated RouterOS script contains the webhook address, and so does any export or backup
  of the router that includes the script. Installing or updating it also writes the whole
  script, address included, to the RouterOS log (topics `system,info`; in memory by default,
  on disk or a syslog server too if `info` goes there): RouterOS logs a script's source when the
  script is added or changed. Checked on CHR 7.17 and 7.25.1. [docs/routeros.md](docs/routeros.md#keep-the-address-out-of-the-log)
  gives an import that pauses logging to keep the address out.
- The publisher configuration files hold the address or the password in plain text, protected
  by mode 600 and by who can log into the router. An OpenWrt backup includes the file.
- The address goes with every request: over plain HTTP anyone on the path can read it, which is
  why [docs/reference.md](docs/reference.md#security) asks for a trusted link such as a VPN tunnel.

Not vulnerabilities of this project:

- A broker without authentication or with a loose ACL. An MQTT source is only as trusted as the
  broker: whoever may publish to `<base_topic>/sources/<source>` can send snapshots for it.
- Snapshots sent by someone who knows a webhook address and reaches Home Assistant from a local
  network: that is what the address allows. Home Assistant ignores requests from elsewhere and
  through Home Assistant Cloud.
- Home Assistant's own messages about webhooks, such as `Received remote request for local
  webhook <id>`, which name the id. They come from Home Assistant core.
- False presence data from a router, or a user on it, that is allowed to publish.
- Vulnerabilities in Home Assistant, RouterOS, OpenWrt, KeeneticOS, Entware or mosquitto
  themselves: report them to those projects.
