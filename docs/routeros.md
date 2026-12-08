# MikroTik RouterOS

This page explains how to set up a MikroTik router so that Home Assistant knows who is at home.
Start with the [Quick start](../README.md#quick-start) in the README. Come back here at the step "set up the router".

## Words used on this page

- **Publisher**: a small script that runs on the router. It sends the list of connected Wi-Fi clients to Home Assistant.
- **Source**: the name of one router as Home Assistant knows it. Only Latin letters, digits, `_` and `-` are allowed.
- **Snapshot**: one report that the publisher sends. It lists the access points, the connected Wi-Fi clients and the
  DHCP names and addresses.
- **Tracker**: the entity "<device name> Presence" in Home Assistant. It shows whether one device is at home.
- **Away delay**: how long a device must be unseen before its tracker turns away (`not_home`). The default is 600
  seconds. You set it per device.
- **Fresh and stale**: a source is **fresh** while its latest accepted snapshot is at most 45 seconds old. Otherwise it
  is **stale**. A tracker that uses a stale source turns `unavailable`, unless another of its sources sees the device.
  You can see this in the tracker states and in the diagnostics (see [Step 7](#step-7-check-that-it-works)).
- **MQTT broker**: a message server, for example Mosquitto. The router sends snapshots to
  it, and Home Assistant reads them from it.
- **DHCP lease**: the IP address the router gave to a device. A **lease comment** is the name you typed for that device
  on the router.
- **Connected clients (stations)**: the devices connected to the router's Wi-Fi right now. RouterOS lists them in the
  registration table.
- **CAPsMAN**: a MikroTik feature where one router (the controller) manages the Wi-Fi of several MikroTik access
  points. Each managed access point is a **CAP**.
- **CHR** (Cloud Hosted Router): RouterOS running in a virtual machine. It has no Wi-Fi. Some facts on this page were
  checked only on CHR.

## Requirements

- **RouterOS 7.17 or newer.** The publisher needs `:serialize` with `json.no-string-conversion`, which appeared in
  7.17. On an older version the script stops with the error `RouterOS 7.17 or newer is needed` and installs nothing.
- **A Wi-Fi menu the publisher can read:** the `wifi` menu, the legacy `wireless` menu or the legacy CAPsMAN
  (`/caps-man`). See [Step 3](#step-3-choose-the-wi-fi-menu).
- **A device mode that allows the scheduler (both ways of sending) and `fetch` (webhook).** Device mode `home`
  disables both. See [Device mode](#device-mode).
- **For MQTT only: the IoT package** (`iot`). It needs 0.5 to 0.9 MiB of free storage (flash), depending on the
  router's processor (`architecture-name`). Routers with the `smips` processor, such as hAP lite and hAP mini, have
  no IoT package at all, so MQTT is not possible on them. Without the package, use the webhook.
- **A computer with Python 3** and a copy of this repository. The router script is generated there.
- **Home Assistant with the integration added.** Installing the integration does not install anything on the router.

[Step 1](#step-1-check-the-router) shows how to check the version, the device mode and the free storage.

### Test status

- **Checked on real routers** with RouterOS 7.25 and 7.25.1: the `wifi` menu, the legacy `wireless` menu and the
  legacy CAPsMAN, over MQTT and by webhook. For the legacy CAPsMAN, the clients of an online CAP were checked only with
  a development version of the script.
- **RouterOS 7.17:** checked only on CHR, a virtual router without Wi-Fi.
- **Checked on CHR 7.17 and 7.25.1 only:** the log lines of a failed send, how the script keeps no state between runs
  (global variables and the `policy` policy), the broker access rules (ACL, with mosquitto 2.0.21) and the logging
  rules for `fetch`. This page marks each of these points "Checked on CHR 7.17 and 7.25.1".
- **RouterOS 7.18 to 7.24:** no check is recorded.
- **The `wifi-qcom` CAPsMAN** (`/interface wifi capsman`): not checked. See
  [the warning](#warning-the-wifi-qcom-capsman).

Details: [Wi-Fi menus and what was checked on hardware](#wi-fi-menus-and-what-was-checked-on-hardware).

### Device mode

The device mode decides which RouterOS features may run. The publisher needs the scheduler (both ways of sending) and
`fetch` (webhook only). The MQTT publisher sends with `/iot mqtt publish`, not with `fetch`.

Check it on the router:

```
/system device-mode print
```

If it shows `mode: home`, the publisher cannot run:

- Device mode `home` is the factory mode of home routers shipped with RouterOS 7.17 or newer.
- It disables `fetch` and the scheduler. So it stops the MQTT publisher too, not only the webhook.

To change the mode, read MikroTik's
[Device-mode](https://manual.mikrotik.com/docs/system-information-and-utilities/device-mode/) page first. It lists what
each mode allows. In short:

- You start the change on the router with `/system device-mode update ...`.
- Then you confirm it at the router itself: press the reset or mode button, or unplug the power and plug it in again.
  Do this within the activation timeout, 5 minutes by default.
- A normal reboot (`/system reboot`) does not confirm the change. It cancels it.
- Some older models accept only the power cycle, not the button.

Follow MikroTik's page for the exact steps.

## Choose MQTT or webhook

The publisher can send snapshots in two ways. Both give the same result in Home Assistant.

| | MQTT | Webhook |
|---|---|---|
| What it is | The router sends to an MQTT broker. Home Assistant reads from the same broker. | The router sends an HTTP POST straight to Home Assistant (`/tool fetch`). |
| Needs on the router | The IoT package (0.5 to 0.9 MiB; none for `smips` routers) and an MQTT broker entry | Nothing extra: `/tool fetch` is in the base package |
| Needs in Home Assistant | The MQTT integration, set up first | Nothing extra |
| How often it sends | Every 10 seconds | Every 15 seconds |
| `--transport` option | `mqtt` (default) | `fetch` |
| Good for | Routers with enough free storage, setups that already use MQTT | Routers with little free storage (some models have 16 MiB in total) |

A webhook source is received by webhook only. Home Assistant does not subscribe to MQTT for it.

## Install

You run these steps once per router. Each router is one source.

### Where to type the commands

Each command block on this page says where it goes:

- **On the router**: in the RouterOS terminal. Open it with **New Terminal** in WinBox, with **Terminal** in WebFig
  (the router's web page), or over SSH (`ssh admin@<router address>`).
- **On the computer**: in a terminal on your computer, inside the folder of this repository: Terminal on macOS or
  Linux, PowerShell on Windows. Go there with `cd`, for example `cd ~/Downloads/ha-router-push-presence-0.1.0`.
  A release archive unpacks to a folder whose name ends with the version; a `git clone` folder has no version in
  its name.

Where the commands differ, this page gives them for macOS and Linux and for Windows (PowerShell):

- The Python command is `python3` on macOS and Linux, and `py` on Windows. If `py` is not found, use `python`.
- `ssh` and `scp` are usually already installed on Windows 10 and 11. If PowerShell does not find `ssh`, add
  **OpenSSH Client** under **Settings → Optional features**.

The Windows commands were not run on Windows.

In every command, replace `router-home` with your source name. Replace each part in `<...>`, including the brackets,
with your own value.

### Step 1. Check the router

On the router:

```
/system resource print
/system device-mode print
```

Look at these lines:

- `version`: it must be 7.17 or newer.
- `free-hdd-space`: for MQTT, the IoT package needs 0.5 to 0.9 MiB of it.
- `architecture-name`: if it is `smips`, there is no IoT package for the router. Use the webhook.
- `mode` (second command): if it is `home`, the publisher cannot run. See [Device mode](#device-mode).

### Step 2. Give the router its source name

The router's name (its **identity**) must be the same as the source name in Home Assistant. It may use only Latin
letters, digits, `_` and `-`. The match is exact, including capital letters. If the current identity already uses only
these characters, you can keep it as the source name. The examples on this page use `router-home`.

On the router:

```
/system identity print
/system identity set name=router-home
```

The first command shows the current name. The second command changes it. The generated script checks the identity
and stops with `Wrong router` on any other router.

In Home Assistant, the same name must be listed in "Sources (comma-separated router names)". Add it with
**Reconfigure** if it is not there yet. Otherwise Home Assistant ignores this router.

### Step 3. Choose the Wi-Fi menu

Tell the generator which Wi-Fi menu your router uses with `--table`:

| Option | Menu on the router | Typical use |
|---|---|---|
| `--table wifi` (default) | `/interface wifi` | The current Wi-Fi menu |
| `--table wireless` | `/interface wireless` | The legacy Wi-Fi menu (the `wireless` package) |
| `--table capsman` | `/caps-man` | The legacy CAPsMAN, which controls other access points |

How to tell which menu you have. On the router:

```
/interface wifi print
/interface wireless print
```

The command that lists your radios shows your menu. The other one fails or lists nothing. In WinBox and WebFig, the
left menu shows **WiFi** or **Wireless** in the same way.

Use `--table capsman` only if this router is the controller of a legacy CAPsMAN: `/caps-man interface print` lists the
access points it manages. Install the publisher on that controller, not on each CAP.

With the wrong menu, the publisher reads no Wi-Fi clients, and this router gives no presence.

`--table capsman` does not apply to the `wifi-qcom` CAPsMAN, which is `/interface wifi capsman`. For that one, read
[the warning](#warning-the-wifi-qcom-capsman).

### Step 4. Prepare the configuration file

On the computer, get this repository first. Use either way:

- download the source archive of a release from the
  [Releases page](https://github.com/petrouv/ha-router-push-presence/releases) and unpack it, or
- `git clone https://github.com/petrouv/ha-router-push-presence`.

Run all computer commands on this page from the top folder of the repository.

Then copy `routeros/config.example.json` to a local file, for example `routeros/config.json`:
`cp routeros/config.example.json routeros/config.json` on macOS and Linux,
`copy routeros\config.example.json routeros\config.json` in PowerShell. Your copy and the scripts you generate
in `routeros/` are ignored by git. Open `routeros/config.json` in a text editor. Any text editor works,
Notepad included: the generator reads UTF-8 (with or without a byte order mark) and UTF-16. The file has three
settings:

| Setting | Used by | Meaning |
|---|---|---|
| `base_topic` | MQTT | The MQTT base topic. It must match "MQTT base topic" in Home Assistant (default `router-push-presence`). Latin letters, digits, `_`, `-` and `/`, not ending with `/`. |
| `broker` | MQTT | The name of the MQTT broker entry on the router (required for MQTT). |
| `webhook_url` | Webhook | The webhook address from Home Assistant (required for the webhook). |

The generator reads only the settings of the chosen way of sending. The other settings may stay in the file.

Then follow 4a or 4b.

#### 4a. MQTT

1. Make sure the MQTT integration is set up in Home Assistant, and that this source is **not** listed in "Sources
   delivered by webhook (comma-separated, optional)".
2. Install the IoT package on the router if it is missing. On the router, `/system package print` lists the installed
   packages. To install it:
   1. On [mikrotik.com/download](https://mikrotik.com/download), download the "Extra packages" archive for your exact
      RouterOS version and CPU. `/system resource print` shows both (`version` and `architecture-name`).
   2. Unpack it on the computer. Copy the file `iot-<version>-<architecture>.npk` into the **Files** window of WinBox
      or WebFig. Put it at the top level of the file list, not into a folder.
   3. Reboot the router (`/system reboot`).

   The package installs while the router starts. MikroTik's
   [Packages](https://manual.mikrotik.com/docs/getting-started/installation-and-upgrade/packages/) page has the details.
3. Create the broker entry once. The generated script does not create it. On the router:

   ```
   /iot mqtt brokers add name=<broker> address=<host> port=1883 username=<user> password=<password>
   ```

   - `name` is the value of `broker` in your configuration file.
   - `address` is the IP address of the computer that runs the MQTT broker. If the broker runs on the Home Assistant
     machine, this is the IP address of Home Assistant.
   - `port=1883` is the usual port for MQTT without encryption.
   - `address`, `username` and `password` are those of your MQTT broker: the same broker that the Home Assistant
     MQTT integration uses. The user needs the right to write (see the next item).
4. Make sure the broker lets this user write to `<base_topic>/sources/<source>`, for example
   `router-push-presence/sources/router-home`. If the broker's access rules (ACL) refuse it, every snapshot is lost
   silently. See [MQTT problems](#mqtt-problems).

A filled-in `config.json` for MQTT, with the values of `config.example.json`:

```json
{
  "base_topic": "router-push-presence",
  "broker": "homeassistant"
}
```

#### 4b. Webhook

1. In Home Assistant, add the source to **both** fields: "Sources (comma-separated router names)" and "Sources
   delivered by webhook (comma-separated, optional)". You can do this when you add the integration or later with
   **Reconfigure**.
2. Open **Configure → Show webhook addresses** and copy the address of this source.
   If Home Assistant has no usable internal address, it shows only the path `/api/webhook/<id>`. Put your Home Assistant
   address (protocol, host and port) in front of it, for example `http://192.168.1.10:8123/api/webhook/<id>`.
   Use Home Assistant's IP address, not a name that ends in `.local`, such as `homeassistant.local`. RouterOS looks
   names up in ordinary DNS only. MikroTik documents no way for the router to find a `.local` name itself (by mDNS).
3. Put the full address in your configuration file as `webhook_url`. In `config.example.json` it is empty. The
   generator refuses an empty value, any value that does not start with `http://` or `https://`, and a value with a
   space or a line break in it.

A filled-in `config.json` for the webhook:

```json
{
  "webhook_url": "http://192.168.1.10:8123/api/webhook/<id>"
}
```

The address is a secret. Read [Webhook notes](#webhook-notes) before you go on.

### Step 5. Generate the script

On the computer, generate the script. For MQTT, on macOS or Linux:

```sh
python3 routeros/generate_routeros.py routeros/config.json router-home --install -o routeros/router-home.rsc
```

For MQTT, on Windows (PowerShell):

```powershell
py routeros/generate_routeros.py routeros/config.json router-home --install -o routeros/router-home.rsc
```

For the webhook, on macOS or Linux:

```sh
python3 routeros/generate_routeros.py routeros/config.json router-home --install --transport fetch -o routeros/router-home.rsc
```

For the webhook, on Windows (PowerShell):

```powershell
py routeros/generate_routeros.py routeros/config.json router-home --install --transport fetch -o routeros/router-home.rsc
```

What the parts mean:

- `routeros/config.json` is your configuration file.
- `router-home` is the source name. It must match the router identity.
- `--install` creates a new publisher. Leave it out to update one (see [Update the publisher](#update-the-publisher)).
- Add `--table wireless` or `--table capsman` if your router does not use the `wifi` menu.
- `--transport fetch` selects the webhook. Without it, MQTT is used.
- `-o routeros/router-home.rsc` saves the script to a file, as UTF-8 text. Use `-o` rather than `>`: Windows
  PowerShell 5.1 saves the output of `>` as UTF-16 text, not as the plain text the router expects.

The generator stops with an error if a needed setting is missing or invalid:

- no `broker` or `base_topic` for MQTT;
- for the webhook, no `webhook_url`, or one that does not start with `http://` or `https://`, or that contains a
  space or a line break (check the end of a copied address);
- a source name with other characters;
- a configuration file that cannot be read (`routeros/config.json cannot be read: ...`), that is not valid JSON
  (`routeros/config.json is not valid JSON: ...`), or that holds something else than one JSON object
  (`routeros/config.json must hold a JSON object`);
- an output file that is the configuration file itself (`-o routeros/config.json`).

On an error, `-o` writes no file. A file from an earlier run stays as it was, so do not import it by mistake. Fix
the setting and run the command again. The script is first written to a temporary file next to the output file
(`.router-home.rsc.` and random letters). If the generator is stopped while it writes (Ctrl+C, or a TERM or HUP
signal), it removes that file too.

A webhook script contains the webhook address. Keep the file as private as the address itself. On macOS and Linux,
`-o` creates the file readable only by your user account.

### Step 6. Review and import the script

1. Open the `.rsc` file in a text editor and check it:
   - It starts with `:if ([/system identity get name] = "router-home")`. This must be your source name.
   - For the webhook: the address after `/tool fetch url=` must be the one from **Show webhook addresses**. In the
     file it stands between `\22` and `\22`, an escaped quote: `url=\22http://192.168.1.10:8123/api/webhook/<id>\22`.
2. Copy the file to the router. For example, drag it into the **Files** window of WinBox or WebFig, or use `scp`
   (the same command in PowerShell): `scp routeros/router-home.rsc admin@<router address>:`.
3. Import it on the router:
   - **MQTT:** run

     ```
     /import file-name=router-home.rsc
     ```

   - **Webhook:** do **not** use the plain import. It writes the address to the router log. Paste the one-line
     command from [Keep the address out of the log](#keep-the-address-out-of-the-log) instead.

If you already used the plain import for a webhook script, the address is in the memory log until the next reboot. It
is also wherever a logging rule sends `info` lines (to disk or to a syslog server).

The import creates:

- a script named `presence-<source>`, for example `presence-router-home`;
- a scheduler with the same name. It runs the script every 10 seconds (MQTT) or every 15 seconds (webhook). It keeps
  running after a reboot.

The import stops with `Presence already installed` if this publisher already exists. Use an update instead.

The generator does not change Wi-Fi, bridge or VLAN settings. The publisher only reads them.

### Step 7. Check that it works

In Home Assistant, open **Configure → Add a device**. The list should now include the devices this router reported:
its Wi-Fi clients and its DHCP hosts. It also shows clients of your other sources. Devices that are already tracked on
all sources are not listed.

For a precise check, open the integration entry and choose **Download diagnostics**. In the file, under
`observations`, each source has:

- `fresh`: `true` while the latest accepted snapshot is at most 45 seconds old;
- `age_seconds`: the age of that snapshot.

For MQTT, you can also watch snapshots arrive at the broker. Open the MQTT integration, choose **Configure**, and under
**Listen to a topic** enter `router-push-presence/sources/#` (use your `base_topic`).

If nothing arrives, see [Nothing arrives in Home Assistant](#nothing-arrives-in-home-assistant).

## Update the publisher

Updating the integration does not update the router script. When a new release changes the RouterOS script:

1. Download the new release and read `CHANGELOG.md`.
2. Generate the script again **without** `--install`. On the computer, for MQTT, on macOS or Linux:

   ```sh
   python3 routeros/generate_routeros.py routeros/config.json router-home -o routeros/router-home.rsc
   ```

   For MQTT, on Windows (PowerShell):

   ```powershell
   py routeros/generate_routeros.py routeros/config.json router-home -o routeros/router-home.rsc
   ```

   For the webhook, on macOS or Linux:

   ```sh
   python3 routeros/generate_routeros.py routeros/config.json router-home --transport fetch -o routeros/router-home.rsc
   ```

   For the webhook, on Windows (PowerShell):

   ```powershell
   py routeros/generate_routeros.py routeros/config.json router-home --transport fetch -o routeros/router-home.rsc
   ```

   Use the `--transport` you installed with, and the `--table` of the router's current Wi-Fi menu.
3. Review the file and import it as in [Step 6](#step-6-review-and-import-the-script). For the webhook, use the
   log-safe import again: an update also writes the address to the log (`changed script settings by ...`).

An update:

- replaces the script source;
- sets the scheduler interval to the period of the transport (10 or 15 seconds);
- keeps the policies as they were.

An update checks the router first, before it changes anything:

- It stops with `Expected one existing presence script` if the router does not have exactly one publisher script for
  this source.
- It stops with `Expected one existing presence scheduler` if the router does not have exactly one scheduler
  `presence-<source>`, for example because it was deleted. Without the scheduler, the script would never run.
- It stops with `Installed presence-<source> does not use --transport <transport>` if the installed publisher sends
  the other way (MQTT or webhook), or has neither send command, as a script written by hand may. To change the
  transport, see [Switch between MQTT and webhook](#switch-between-mqtt-and-webhook).

## Switch between MQTT and webhook

An update keeps the old policies, so it cannot switch the transport: an update with the other `--transport` stops with
`Installed presence-<source> does not use --transport ...` and changes nothing. Remove the publisher and install it
again:

1. Remove the script and the scheduler `presence-<source>`. On the router:

   ```
   /system script remove [find where name="presence-router-home"]
   /system scheduler remove [find where name="presence-router-home"]
   ```

2. Change the Home Assistant side in **Reconfigure**: add the source to, or remove it from, "Sources delivered by
   webhook (comma-separated, optional)".
   - To MQTT: the MQTT integration must be set up first. Otherwise Reconfigure stops with "Sources that are not webhook
     sources publish over MQTT, and the MQTT integration is not set up."
   - Taking a source off the webhook list drops its address. Listing it again later creates a new address.
3. Set the matching settings in `config.json` first: follow [Step 4a](#4a-mqtt) (to MQTT: IoT package, broker entry,
   `broker` and `base_topic`) or [Step 4b](#4b-webhook) (to webhook: the new address from **Show webhook addresses** as
   `webhook_url`).
4. Generate the script with `--install` and the new `--transport`. Import it as in
   [Step 6](#step-6-review-and-import-the-script): for the webhook, the log-safe way.

## Remove the publisher

The same two `remove` commands remove the publisher for good. On the router:

```
/system script remove [find where name="presence-router-home"]
/system scheduler remove [find where name="presence-router-home"]
```

Then, in Home Assistant, take the name out of "Sources (comma-separated router names)" (and out of the webhook list)
with **Reconfigure**. Devices that used this source lose it. If a device would have no sources left, Reconfigure stops
with "A device would have no sources. Change its settings first."

## How the publisher runs

- **Interval.** MQTT: every 10 seconds. Webhook: every 15 seconds, because a hung `fetch` waits up to its 10-second
  idle timeout. With both, the source stays fresh for 45 seconds after the last accepted snapshot.
- **Away delay.** Home Assistant uses an away delay of at least twice the longest snapshot interval of the device's
  sources that report access points: 20 seconds with MQTT, 30 with the webhook. A lower value in the device settings
  is raised automatically.
- **Policies** (the permissions RouterOS gives a script). MQTT: `read,write,test`. Webhook: `ftp,read,write,test`.
  RouterOS does not document what `/tool fetch` needs. If the log shows a permission error, add `policy` to the
  script and the scheduler. On the router:

  ```
  /system script set [find where name="presence-router-home"] policy=ftp,read,write,test,policy
  /system scheduler set [find where name="presence-router-home"] policy=ftp,read,write,test,policy
  ```

  An update keeps the policies, so this change stays after updates.
- **No memory between runs.** RouterOS keeps the global variables of a scheduled script only with the policy `policy`,
  which the publisher does not get. So the script keeps no state between runs. Checked on CHR 7.17 and 7.25.1.
- **Read-only.** The publisher reads the Wi-Fi interfaces, the list of connected clients (registration table) and the
  DHCP leases. It sends no Wi-Fi passwords or security keys.
- **Name in the snapshot.** Each snapshot names its script as `routeros-<table> 0.1`, for example `routeros-wifi 0.1`.

The device mode must allow the scheduler and, for the webhook, `fetch`. See [Device mode](#device-mode).

## Webhook notes

MQTT users can skip this section.

What to do:

1. Keep the `.rsc` file and the webhook address private.
2. Import the script with the one-line command from [Keep the address out of the log](#keep-the-address-out-of-the-log).
3. Optional: add `!fetch` to a logging rule, so the publisher does not flood the log. See
   [Keep the `fetch` lines out of the memory log](#keep-the-fetch-lines-out-of-the-memory-log).

The rest of this section explains why. The general rules of the Home Assistant webhook (which networks count as local,
the answers it sends) are in [docs/reference.md#webhook](reference.md#webhook).

### The address is a secret

- Anyone who knows the address can send snapshots for that source.
- Home Assistant accepts it from local networks only (`local_only`). `100.64.0.0/10`, which some VPNs use (for example
  Tailscale), does not count as local.
- The request is plain HTTP, not encrypted. Anyone who can see the traffic on its way can read the address and the
  snapshot. Send it over a trusted link, such as a VPN tunnel.
- Home Assistant's webhook log lines name the id, which is the secret part of the address. Do not paste them in public.
- Removing a source from the webhook list drops its address. Listing it again creates a new address, and you must
  update the router with it. The form says so.
- The diagnostics of the integration hide webhook addresses.

### Installing writes the address to the router log

RouterOS logs a script's source when the script is added or changed. So installing or updating the publisher writes
the whole script, address included, to the router log. The lines are `new script added by ...` or
`changed script settings by ...`, with the topics `system,info`.

- By default these lines stay in the memory log until a reboot. The memory log keeps the last 1000 lines of all topics.
- A rule that sends `info` to disk or to a syslog server sends the address there too.

Sending a snapshot does not log the address with the default rules. Each run logs one `fetch,info` line with the
host only:

- `Download from <host> FINISHED`, or
- `Download from <host> FAILED: <reason>`.

But a rule that logs `fetch` debug lines writes the full address on every run. A rule that logs `fetch` raw lines
writes the address and the body. `topics=fetch` logs both. Checked on CHR 7.17 and 7.25.1.

### Keep the address out of the log

Upload the file to the router. Then import it with the enabled logging rules paused, in one line. On the router:

```
:local r [/system logging find where disabled=no]; /system logging disable $r; :delay 1s; :do { /import file-name=router-home.rsc } on-error={ :put "import failed" }; :delay 1s; /system logging enable $r
```

What it does: it remembers which logging rules are on and turns them off. It waits a second, imports the script, waits
a second and turns the same rules back on.

- **Why the delays.** RouterOS writes log lines with a short lag. Without the delays, a line issued while the rules are
  off can still be logged. One second was enough on CHR. A slower router may need more.
- **Side effect.** Other log events of those seconds are lost too.
- **If the import fails.** The rules come back on, but the error shows only as `import failed`. To see the error, run
  the plain `/import file-name=router-home.rsc`. Note that this one logs the address if the import succeeds.

### Keep the `fetch` lines out of the memory log

Each run logs one `fetch,info` line. At one run every 15 seconds, the publisher alone pushes all other entries out of
the default memory log (1000 lines) in about 4 hours.

To keep these lines out, add `!fetch` to the topics of the rule that sends `info` to memory. With the default rules,
on the router:

```
/system logging set [find where action=memory and topics="info"] topics=info,!fetch
/system logging print
```

The first command changes the rule. The second shows the rules, so you can check the result.

- If that rule has other topics too, `find` matches nothing. Then `set` changes nothing and shows no error. Check the
  rule with `print` and add `!fetch` to its topics yourself.
- The rule then also leaves out the `fetch,info` lines of your other scripts.
- A lasting failure is still logged by the publisher's own `script` line every 10 minutes (see
  [Log messages](#log-messages)). A shorter failure may leave no line in the log. Home Assistant still shows the source
  as stale.

To undo it on the default rule:

```
/system logging set [find where action=memory and topics=[:toarray "info,!fetch"]] topics=info
```

Checked on CHR 7.17 and 7.25.1.

## Log messages

### How to see the router log

- In WinBox or WebFig, open **Log**.
- In the router terminal, run `/log print`.

Each log line has **topics**: short tags that say where the line comes from and how serious it is, for example
`script,warning` or `fetch,info`. Logging rules choose by topic which lines are kept and where.

### What the publisher logs

While sending fails, the publisher logs one `script,warning` line every 10 minutes:

```
presence-<source>: snapshot not sent: <reason>
```

- The reason is the error text of RouterOS. Examples: `failure: Connection failed (/iot/mqtt/publish; line N)` on
  7.25.1, or `failure: Fetch failed with status 400` on 7.17.
- The line never names the address.
- The first line comes within 10 minutes. So a shorter failure may leave no line.
- The end of a failure is not logged. Home Assistant shows both: the source turns stale, then fresh again. Trackers
  that rely on this router turn `unavailable` and then come back. The diagnostics show `fresh` for each source.
- The script keeps no state between runs. It counts its own runs instead: it writes the line on every 60th run (MQTT)
  or every 40th run (webhook), which is every 10 minutes.

RouterOS itself also adds one line per failed run. The script cannot hold it back:

- MQTT: `mqtt,warning <broker>: couldn't write packet (-1) [Connection refused]` (or `[Host is unreachable]`).
- Webhook: the `fetch,info` line described in [Webhook notes](#installing-writes-the-address-to-the-router-log).
  `FINISHED` means that Home Assistant answered `200`. This alone does not prove that the snapshot was accepted (see
  [Webhook problems](#webhook-problems)).

Checked on CHR 7.17 and 7.25.1.

## Troubleshooting

| What you see | What to do |
|---|---|
| Nothing arrives in Home Assistant: the "Add a device" list does not show this router's devices, or trackers stay `unavailable` | Go through [Nothing arrives in Home Assistant](#nothing-arrives-in-home-assistant). |
| Import stops with `RouterOS 7.17 or newer is needed` | Upgrade RouterOS to 7.17 or newer. |
| Import stops with `Wrong router` | The router identity is not the source name. Fix it with `/system identity set name=...`, or generate the script for the right name. |
| Import stops with `Presence already installed` | The script or the scheduler `presence-<source>` exists. Generate without `--install` to update it. |
| Import stops with `Expected one existing presence script` | There is no publisher script to update. Generate with `--install`. If `--install` then stops with `Presence already installed`, a scheduler `presence-<source>` is left over: remove it (see [Remove the publisher](#remove-the-publisher)) and install again. |
| Import stops with `Installed presence-<source> does not use --transport ...` | The update was generated for the other transport than the installed publisher uses. Generate it again with the installed `--transport`. To change the transport, follow [Switch between MQTT and webhook](#switch-between-mqtt-and-webhook): remove the script and the scheduler, then generate with `--install`. |
| Import stops with `Expected one existing presence scheduler` | The publisher script exists, but its scheduler `presence-<source>` is missing, for example deleted. Remove the script with `/system script remove [find where name="presence-router-home"]` and generate with `--install`. Or add the scheduler back by hand. |
| The log-safe import prints `import failed` | Run the plain `/import file-name=router-home.rsc` to see the error. Note that it logs the address if the import succeeds. |
| `presence-<source>: snapshot not sent: ...` in the log | Sending fails. Read the reason. See [Log messages](#log-messages). |
| Permission error in the log (webhook) | Add `policy` to the policies of the script and the scheduler. The commands are in [How the publisher runs](#how-the-publisher-runs). |
| No log lines from the publisher at all | Check `/system device-mode print`: mode `home` disables `fetch` and the scheduler. For MQTT, also check the causes the router does not log: see [Nothing arrives in Home Assistant](#nothing-arrives-in-home-assistant). |
| A lease comment shows `�` in Home Assistant | The comment is not UTF-8, for example legacy Windows-1251. See [docs/routeros-text-encoding.md](routeros-text-encoding.md). |
| Wi-Fi clients of a `wifi-qcom` CAPsMAN look absent | See [the warning](#warning-the-wifi-qcom-capsman). |

For problems on the Home Assistant side (rejected snapshots, diagnostics), see
[docs/reference.md#diagnostics-and-rejected-snapshots](reference.md#diagnostics-and-rejected-snapshots).

### Nothing arrives in Home Assistant

Check these, in this order:

1. **Device mode.** `/system device-mode print` must not show `mode: home`. See [Device mode](#device-mode).
2. **Source name.** The name must be listed in "Sources (comma-separated router names)", exactly as the router
   identity, including capital letters. See [Step 2](#step-2-give-the-router-its-source-name).
3. **MQTT or webhook in Home Assistant.** An MQTT router must **not** be listed in "Sources delivered by webhook
   (comma-separated, optional)": Home Assistant does not subscribe to MQTT for a webhook source. A webhook router must
   be listed there.
4. **MQTT topic.** `base_topic` in `config.json` must match "MQTT base topic" in Home Assistant.
5. **Broker access rules (MQTT).** The broker must let the user write `<base_topic>/sources/<source>`. See
   [MQTT problems](#mqtt-problems).
6. **Webhook address.** `webhook_url` must be the full address from **Show webhook addresses**, with Home Assistant's
   IP address. See
   [Webhook problems](#webhook-problems).
7. **Wi-Fi menu.** The `--table` must match the router's menu. See [Step 3](#step-3-choose-the-wi-fi-menu).
8. **Message size.** A very large network can make the snapshot incomplete. See
   [Message size limits](#message-size-limits).
9. **Rejected snapshots.** The diagnostics show why Home Assistant rejected a snapshot. See
   [docs/reference.md#diagnostics-and-rejected-snapshots](reference.md#diagnostics-and-rejected-snapshots).

### MQTT problems

A message that the broker's access rules (ACL) refuse is not a failure for RouterOS. The router logs nothing for it.

- RouterOS publishes over MQTT 3.1.1 with QoS 0: the broker does not confirm such a message.
- So when the ACL does not let the user write `<base_topic>/sources/<source>`, every snapshot is dropped, while the
  publish succeeds.
- Home Assistant shows it as a source that is not fresh (stale).
- To see refused messages in Mosquitto, set `log_type all`. It then logs `Denied PUBLISH from <client id>`. With its
  default log types it logs no such line. Checked on CHR 7.17 and 7.25.1 with mosquitto 2.0.21.

### Webhook problems

Home Assistant answers `200` to a request for an unknown address, and to a request from a network that is not local. So
`200` alone does not prove that snapshots arrive. On the router, `200` shows as `Download from <host> FINISHED`. The
full list of answers is in [docs/reference.md#webhook](reference.md#webhook).

## Wi-Fi menus and what was checked on hardware

### What the publisher reads in each menu

Technical detail; not needed for setup.

**Access points.** The script lists the interfaces in access point mode that have an SSID:

| Menu (`--table`) | Interfaces it lists | When an interface counts as running |
|---|---|---|
| `wifi` | Mode `ap`. A mode set nowhere also counts as `ap`. | It is `bound` and not `inactive`. |
| `wireless` | Modes `ap-bridge`, `bridge` and `wds-slave` | Not reported, except a virtual interface whose master is disabled (see below). This menu has no usable flag, so a radio that is down is not detected. |
| `capsman` | Every interface. An SSID set on the interface itself wins over the SSID of its configuration profile. | It is `bound`. |

What this means on `--table wireless`: a radio that stops working while the router stays up still counts as running.
Its clients turn away after the away delay. "Count access points that are down" cannot prevent this. A disabled radio
is still sent as not enabled.

Other rules:

- A virtual interface whose master is disabled is sent as not running.
- A client on an interface that was not listed, and is not known to be in another mode, makes the snapshot incomplete.
- On `wifi`, only clients that are `authorized` are read.
- DHCP: only `bound` leases are read. The lease comment becomes the client's `label` (the name you gave it on the
  router). `host-name` becomes its host name. DHCP gives names and addresses only, never presence.

### Message size limits

RouterOS limits the size of a message: 32 KB for MQTT since RouterOS 7.18, 64 KB for `fetch`.

- If the message is too big, the publisher first leaves out the DHCP names and addresses (leases). The snapshot stays
  complete, and presence still works.
- If it is still too big, the publisher also leaves out the connected clients (stations) and sends the snapshot as
  incomplete. Trackers that rely on this router then turn `unavailable`.

### What was checked on hardware

- The 0.1.0 script was checked on hardware with RouterOS 7.25 and 7.25.1, with all three Wi-Fi menus: `--table wifi`,
  `--table capsman` (which reads the legacy `/caps-man` menu of the `wireless` package) and `--table wireless`. Over
  MQTT and by webhook.
- For `--table capsman`, clients of an online CAP were checked on hardware only with a development version of the
  script that read the same menu.
- A CAP that was offline had its interfaces sent as not running, and the snapshot stayed complete.
- With `--table wifi` and `--table capsman`, access points without clients, which RouterOS shows as not running, were
  sent as running. The publisher goes by `bound` there (see the table above), not by RouterOS's running flag.
- With `--table wireless`, idle virtual access points were checked only while their master radio had clients. A master
  radio without clients was not checked on hardware. The publisher sends `wireless` access points as running in any case
  (see the table above).
- On the real routers, the current script only ever sent successfully. So the line it logs while sending fails was
  checked only on CHR 7.17 and 7.25.1.
- Reading an SSID set on the `/caps-man interface` itself (`configuration.ssid`) is not checked with an interface that
  has one. On 7.25.1 the router accepts that field and returns it empty for an SSID that comes from a profile.

### Warning: the `wifi-qcom` CAPsMAN

Status: **not checked.** `--table capsman` does not apply to the `wifi-qcom` CAPsMAN, which is
`/interface wifi capsman`.

To try it:

1. Install the publisher with `--table wifi` on the controller.
2. On the controller, check that the managed radios appear in `/interface wifi`.
3. Check that their clients appear in `/interface wifi registration-table`.

If they do not, their clients look absent, and this setup does not work yet. Please open an issue.

## More

- [docs/reference.md](reference.md): how home and away are decided, tracker attributes, the webhook, diagnostics.
- [docs/protocol.md](protocol.md): the snapshot specification. Its Appendix A maps it to RouterOS.
- [docs/routeros-text-encoding.md](routeros-text-encoding.md): how lease comments reach the integration, and how to
  find comments that are not UTF-8.
