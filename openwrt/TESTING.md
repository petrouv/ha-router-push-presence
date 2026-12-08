# OpenWrt publisher: what is not known yet

`presence-publisher.sh` is tested in containers of OpenWrt 23.05, 24.10 and 25.12 with the
real busybox, uci, jshn, uclient-fetch and mosquitto_pub (`tests/harness.py`). A container has
no radios, so `ubus` answers there are hand-written, modelled on the netifd, hostapd and
odhcpd sources. It has not run on real hardware. This page lists what only a device can
answer. If you run OpenWrt, any item checked helps; please report it in an issue of this
project, with the device, the OpenWrt version and the outputs asked for.

Whatever the answers turn out to be, the publisher is written so that a reply it does not
expect makes a snapshot incomplete (presence `unavailable`), never a false `not_home`.

## Before you post an output

`ubus` and `uci` outputs contain MAC addresses, host names, SSIDs and, in `uci show wireless`,
the Wi-Fi keys (`key`). Leave `key` lines out and replace MAC addresses, names, SSIDs and
public IP addresses by made-up ones before posting anything. `presence-publisher dump`
prints no keys.

## Open questions

1. **Real radios.** The replies of `network.wireless status` (netifd) and of `hostapd.*`
   (`get_status`, `get_clients`) are modelled on the sources. Check on a device, with a few
   clients connected, that `presence-publisher dump` lists every access point and every
   client the LuCI page *Associated Stations* shows, and post (anonymised):
   `ubus call network.wireless status`, `ubus list 'hostapd.*'`,
   `ubus call hostapd.<name> get_status` and `ubus call hostapd.<name> get_clients`.

2. **Radio down, DFS and channel changes.** An interface whose radio is down or waits out a
   DFS check is sent as not running. Check on a 5 GHz radio with a DFS channel (52–144):
   `dump` while it waits (about a minute after `wifi up`) and after it starts.

3. **Wi-Fi 7 multi-link (MLO), 25.12.** How such interfaces appear in netifd and hostapd,
   and whether clients are listed by their MLD address, is read from source only.
   Check on an MLO-capable device: the four `ubus` outputs of item 1 and `dump`.

4. **Firmware upgrade.** [docs/openwrt.md](../docs/openwrt.md#9-keep-the-files-over-a-firmware-upgrade)
   lists the files to keep in `/etc/sysupgrade.conf`, and
   says that `mosquitto_pub` is gone after an upgrade (packages are not kept), so the MQTT
   service stops with `transport mqtt needs mosquitto_pub`. Check after a real sysupgrade:
   `/etc/init.d/presence-publisher status` and `logread -e presence-publisher`.

5. **Drivers without hostapd over ubus.** Vendor Wi-Fi drivers (some GL.iNet, Broadcom or
   Qualcomm builds) may have no `hostapd.*` objects. When netifd has set up an access point
   but hostapd has no object at all, every snapshot is sent incomplete (presence
   `unavailable`): the clients cannot be read, so the publisher is of no use there, but it
   shows no one away. Not known: whether such devices exist among those that run OpenWrt
   itself, and whether `iwinfo <ifname> assoclist` could stand in there.
   Check: `ubus list 'hostapd.*'`, `iwinfo` and `dump` on such a device.

6. **Derivatives.** GL.iNet 4.x, Turris OS and Teltonika RutOS are based on OpenWrt but not
   tested. Check: the installation of [docs/openwrt.md](../docs/openwrt.md#install) and `dump`.

7. **DHCP setups.** Leases are read from each dnsmasq section's `leasefile`, or from odhcpd
   when `odhcpd.maindhcp` is `1`. odhcpd as the main DHCP server is tested in the container
   only; several dnsmasq sections, each with its own `leasefile`, are not tested at all.
   Check: `dump` lists the clients that LuCI *Status → Overview → Active DHCP leases* shows.

8. **Small devices.** A run reads `ubus` and the leases and sends one POST every 15 seconds
   (MQTT 10). Not measured on a device with 64 MB of RAM or a slow CPU.
   Check: `time presence-publisher dump > /dev/null` (well under the interval).

9. **Older releases.** 22.03 and older are not tested (their `ubus` replies and
   `uclient-fetch` differ). Reports are welcome; support is not promised.
