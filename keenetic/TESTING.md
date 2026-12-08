# Keenetic publisher: what is not known yet

`presence-publisher.sh` has not run on a Keenetic. It was written from public RCI dumps and
documentation, and is tested against a stand-in RCI (`tests/rci_stub.py`) under the busybox,
jq, curl and flock of a real Entware (`tests/entware.sh`, aarch64 and x64 builds). This page
lists what only a router can answer. If you have a Keenetic with Entware, any item checked
helps; please report it in an issue of this project, with the model, the KeeneticOS version
and the outputs asked for.

Whatever the answers turn out to be, the publisher is written so that a wrong guess makes a
snapshot incomplete (presence `unavailable`), never a false `not_home`. A wrong guess can
still make the publisher useless on some router, which is what these checks are for.

## Before you post an output

RCI answers contain the Wi-Fi keys of your access points (`show rc interface`) and the MAC
addresses, names and IP addresses of your devices. Remove the keys with the command below,
and replace MAC addresses, host names, SSIDs and public IP addresses by made-up ones before
posting anything. `presence-publisher dump` prints no keys, but it does print MAC addresses,
SSIDs and names.

```sh
# show rc interface without keys (jq of Entware has walk; it has no regular expressions)
curl -s http://127.0.0.1:79/rci/show/rc/interface \
  | jq 'walk(if type == "object" then del(.psk, .authentication, ."security-level", .wpa, .password, .key) else . end)'
```

## Open questions

1. **RCI without a password from the router itself.** The publisher reads
   `http://127.0.0.1:79/rci/` without logging in, as the documentation says works from the
   router itself. Confirmed for neither KeeneticOS 4.x nor 5.x.
   Check: `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:79/rci/show/version`
   should print `200`. With `401` every snapshot is incomplete with no interfaces.

2. **Wi-Fi System (mesh) controller.** On a router that is not a controller,
   `show mws member` is expected to answer 404, and on a controller a list of extenders.
   The form of that list (and of the answer on a controller without extenders) is not
   known; the publisher treats anything but an empty list as "there are extenders" and
   sends every snapshot incomplete.
   Check on a controller, with and without extenders:
   `curl -s -w '\n%{http_code}\n' http://127.0.0.1:79/rci/show/mws/member`.

3. **Access point and extender modes.** In these modes the router is expected to have no
   `show ip hotspot` (404), and then it cannot be a controller. If it answers with an error
   status instead, every snapshot there is incomplete.
   Check: `curl -s -w '\n%{http_code}\n' http://127.0.0.1:79/rci/show/ip/hotspot | tail -c 300`.
   Also: does `presence-publisher dump` there list the access points and clients?

4. **Radios and their names.** `WifiMaster0` is taken as 2.4 GHz and `WifiMaster1` as 5 GHz
   (from the documentation). A 6 GHz radio (`WifiMaster2`?) and Wi-Fi 7 multi-link setups are
   not known: their access points are listed by id, without a band in the name.
   Check: the `WifiMaster*` keys of `show rc interface` (keys removed as above), and
   `curl -s http://127.0.0.1:79/rci/show/interface | jq 'to_entries[] | select(.value.type == "WifiMaster") | {id: .key, channel: .value.channel}'`.

5. **The forms of `show associations`.** Known from real dumps: `{"station": [ ... ]}` with
   `"authenticated": true`. Not known: the answer with no clients at all (`{}` or
   `{"station": []}` are both accepted), whether a single client comes as an object, and
   whether other top-level keys can appear (any other key makes the snapshot incomplete).
   Check with no client, one client and several:
   `curl -s http://127.0.0.1:79/rci/show/associations | jq 'keys, (.station | type)'`.

6. **Service start after a reboot and after a firmware update.** KeeneticOS runs
   `/opt/etc/init.d/rc.unslung`, which starts `S99presence-publisher`. One report (KN-3610,
   KeeneticOS 5.0) says the Entware start scripts did not run after a reboot.
   Check: reboot, then `/opt/etc/init.d/S99presence-publisher check` (`alive`); the same after
   a firmware update.

7. **The system log.** The publisher logs with `logger -t presence-publisher`; this is
   expected to reach the KeeneticOS system log. Check that a line such as `webhook: snapshots
   are accepted` shows up there after `presence-publisher once`.

8. **MIPS speed.** Most Keenetic models are MIPS (`mipsel`), which the tests cannot run. A run
   makes 9 calls of `jq` (10 on a Wi-Fi System controller). If collecting takes more than
   half the interval, the snapshot is incomplete, and with less than a second left nothing is
   sent (the log says `no time was left to send in this interval`).
   Check: `time presence-publisher dump > /dev/null` (a few times; well under the interval).

9. **MQTT.** The MQTT path is that of the OpenWrt publisher and was tested there against a
   broker, not with Entware's `mosquitto-client-nossl` / `-ssl` packages.
   Check: `presence-publisher once` with `TRANSPORT='mqtt'`, and the log line it leaves.

10. **Extenders running their own publisher.** An extender sees only its own clients, but it
    is not a controller, so its snapshots are sent as complete. Whether `show mws member` or
    `show ip hotspot` on an extender shows that it is one is not known. Until then, run the
    publisher on the controller (where mesh makes snapshots incomplete) or on standalone
    routers only.

## Checked in the Entware container

Found by `tests/entware.sh`, which installs Entware's packages with Entware's `opkg`:

- busybox 1.38 of Entware has no `flock` and no `timeout` applet: `flock` is a package of its
  own (`opkg install flock`, as in [docs/keenetic.md](../docs/keenetic.md#4-install-the-packages)).
- Its `sleep` takes whole seconds only (`sleep 0.1` fails).
- jq 1.8 of Entware has no regular expressions (`test`, `match`, `sub`); the publisher uses
  none.
- The service script starts, finds (`check`), and stops the loop, and removes the files that
  hold the webhook address.
