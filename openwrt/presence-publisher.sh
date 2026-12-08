#!/bin/sh
# Wi-Fi presence publisher for stock OpenWrt: snapshot protocol version 1 (docs/protocol.md).
#
# Every run reads the access point interfaces (uci wireless, ubus network.wireless status),
# their authorized stations (ubus hostapd.<ifname> get_clients) and, where this router serves
# DHCP, the leases (dnsmasq lease files or odhcpd) and static host names (uci dhcp), builds
# one JSON snapshot with jshn and sends it by HTTP POST with the stock uclient-fetch, or by
# MQTT with mosquitto_pub when that package is installed. Nothing on the router is changed.
#
# Usage: presence-publisher run    loop: one snapshot every <interval> seconds (procd service)
#        presence-publisher once   build and send one snapshot
#        presence-publisher dump   print one snapshot to standard output, send nothing
#
# Configuration: /etc/config/presence_publisher (section 'main'). The webhook address and the
# MQTT password are secrets: they are never logged or printed, and the password never appears
# on a command line. uclient-fetch takes the address only as an argument, so it is visible in
# the process list for the few seconds a POST takes (docs/openwrt.md, section Secrets).

# shellcheck disable=SC1091,SC2154  # OpenWrt libraries; config_get and json_get_* set variables
VERSION=0.1  # of this script; sent as "publisher", which diagnostics redact
CONFIG=presence_publisher
RUNDIR=/var/run/presence-publisher
UBUS_TIMEOUT=2  # seconds per ubus call
CONFDIR=${UCI_CONFIG_DIR:-/etc/config}  # UCI_CONFIG_DIR is honoured by config_load too (tests)
H='[0-9a-fA-F][0-9a-fA-F]'
MAC_PATTERN="$H:$H:$H:$H:$H:$H"

. /lib/functions.sh
. /usr/share/libubox/jshn.sh

log() {  # priority text; the text is always built by this script, never copied from a reply
	logger -t presence-publisher -p "daemon.$1" -- "$2"
}

die() {
	log err "$1"
	echo "presence-publisher: $1" >&2
	exit 1
}

is_mac() {
	# shellcheck disable=SC2254  # a glob on purpose
	case "$1" in
		$MAC_PATTERN) return 0 ;;
	esac
	return 1
}

lower() {
	echo "$1" | tr 'A-F' 'a-f'
}

varname() {  # any text -> a shell variable name part
	echo "$1" | sed 's/[^A-Za-z0-9_]/_/g'
}

read_uptime() {  # sets NOW: centiseconds since boot; monotonic, a clock set at boot cannot stretch a sleep
	local up rest
	read -r up rest < /proc/uptime
	NOW=$((${up%.*} * 100 + 1${up#*.} - 100))
}

uptime_cs() {
	read_uptime
	echo "$NOW"
}

# A run must end within <interval> seconds of its start, the snapshot states that (protocol 3.5;
# 7, rules 2 and 5). START is the run's start in centiseconds since boot. Collecting may take
# the first half of the interval: a ubus call may start while any of that half is left and
# gets what is left, rounded up to whole seconds (ubus -t takes whole seconds), so the last
# call may end up to a second after the half. A call with nothing left is not made and counts
# as not read. The send gets what is left of the interval less half a second for ending the run,
# in whole seconds rounded down; less than one second: no send.
seconds_left() {  # centisecond mark -> whole seconds left until it, rounded down; 0 once it has passed
	local left
	read_uptime
	left=$((($1 - NOW) / 100))
	[ "$left" -gt 0 ] || left=0
	echo "$left"
}

collect_seconds() {  # sets T: seconds a ubus call may take now, 0 once the first half has passed
	read_uptime
	T=$((START + INTERVAL * 50 - NOW))
	if [ "$T" -gt 0 ]; then
		T=$(((T + 99) / 100))
		[ "$T" -gt "$UBUS_TIMEOUT" ] && T=$UBUS_TIMEOUT
	else
		T=0
	fi
}

ubus_call() {  # object method: its reply, or exit code 7 (timeout) when no time is left
	collect_seconds
	[ "$T" -gt 0 ] || return 7
	ubus -t "$T" call "$1" "$2" 2>/dev/null
}

load_settings() {
	config_load "$CONFIG" || die "$CONFDIR/$CONFIG cannot be read"
	config_get TRANSPORT main transport webhook
	config_get INTERVAL main interval
	config_get_bool HOSTS main hosts 1
	case "$TRANSPORT" in
		webhook)
			config_get URL main webhook_url
			case "$URL" in
				http://?*|https://?*) ;;
				*) die "webhook_url is not set or is not an http:// or https:// address" ;;
			esac
			: "${INTERVAL:=15}"
			;;
		mqtt)
			command -v mosquitto_pub >/dev/null || die "transport mqtt needs mosquitto_pub (package mosquitto-client-nossl or -ssl)"
			config_get SOURCE main source
			config_get BASE_TOPIC main base_topic
			config_get BROKER main broker
			config_get PORT main port
			config_get USERNAME main username
			config_get PASSWORD main password
			config_get CLIENT_ID main client_id
			config_get_bool TLS main tls 0
			config_get CAFILE main cafile
			config_get CAPATH main capath
			config_get CERTFILE main certfile
			config_get KEYFILE main keyfile
			[ -n "$BROKER" ] || die "broker is not set"
			echo "$SOURCE" | grep -qx '[A-Za-z0-9_-]\{1,\}' || die "source must consist of A-Z, a-z, 0-9, _ and -"
			echo "$BASE_TOPIC" | grep -qx '[A-Za-z0-9_/-]*[A-Za-z0-9_-]' || die "base_topic must consist of A-Z, a-z, 0-9, _, - and /, not ending with /"
			# One option per line in the options file below: a line break would add an option.
			case "$BROKER$PORT$USERNAME$PASSWORD$CLIENT_ID$CAFILE$CAPATH$CERTFILE$KEYFILE" in
				*"
"*) die "an mqtt option contains a line break" ;;
			esac
			[ -z "$PASSWORD" ] || [ -n "$USERNAME" ] || die "password needs username"
			if [ -n "$CERTFILE" ] && [ -z "$KEYFILE" ] || { [ -z "$CERTFILE" ] && [ -n "$KEYFILE" ]; }; then
				die "certfile and keyfile go together"
			fi
			# A CA or certificate means TLS. mosquitto_pub itself uses TLS with the system CAs on
			# port 8883, so that port means TLS too.
			if [ -n "$CAFILE$CAPATH$CERTFILE" ] || [ "$PORT" = 8883 ]; then
				TLS=1
			fi
			if [ "$TLS" = 1 ]; then
				: "${PORT:=8883}"
				mosquitto_pub --help 2>&1 | grep -q -- --cafile || die "TLS needs mosquitto-client-ssl instead of mosquitto-client-nossl"
				for f in "$CAFILE" "$CERTFILE" "$KEYFILE"; do
					[ -z "$f" ] || [ -r "$f" ] || die "a TLS file (cafile, certfile or keyfile) cannot be read"
				done
				[ -z "$CAPATH" ] || [ -d "$CAPATH" ] || die "capath is not a directory"
			fi
			: "${PORT:=1883}"
			case "$PORT" in
				''|*[!0-9]*) die "port must be a number" ;;
			esac
			# Stable and one per source: a broker ACL can name it, and the log shows who published.
			: "${CLIENT_ID:=presence-$SOURCE}"
			: "${INTERVAL:=10}"
			;;
		*) die "transport must be webhook or mqtt" ;;
	esac
	case "$INTERVAL" in
		''|*[!0-9]*) die "interval must be a number of seconds from 5 to 300" ;;
	esac
	if [ "$INTERVAL" -lt 5 ] || [ "$INTERVAL" -gt 300 ]; then
		die "interval must be a number of seconds from 5 to 300"
	fi
	umask 077
	{ mkdir -p "$RUNDIR" && chmod 700 "$RUNDIR"; } || die "$RUNDIR cannot be created"
	if [ "$TRANSPORT" = webhook ]; then
		# --header exists from OpenWrt 24.10 on; 23.05 sends application/x-www-form-urlencoded,
		# which the receiver accepts (protocol 4.2).
		HEADER=
		uclient-fetch --help 2>&1 | grep -q -- '--header' && HEADER=1
	fi
}

# --- Wi-Fi: interfaces and stations ---------------------------------------------------------

radio_cb() {  # wifi-device section: its disabled flag and band, for enabled and name
	local cfg="$1" v disabled band hwmode text
	v=$(varname "$cfg")
	config_get_bool disabled "$cfg" disabled 0
	config_get band "$cfg" band
	config_get hwmode "$cfg" hwmode
	case "$band:$hwmode" in
		2g:*|:11b|:11g|:11ng) text='2.4 GHz' ;;
		5g:*|:11a|:11na|:11ac) text='5 GHz' ;;
		6g:*) text='6 GHz' ;;
		60g:*|:11ad) text='60 GHz' ;;
		*) text= ;;
	esac
	eval "radio_disabled_$v=\$disabled; radio_band_$v=\$text"
	RADIOS="$RADIOS $cfg"
}

iface_cb() {  # wifi-iface section, in configuration order
	IFACES="$IFACES $1"
}

read_wireless_status() {  # ubus network.wireless status -> ifname_*, known_*
	local out radio v idx sec ifn
	out=$(ubus_call network.wireless status) || return 1
	json_load "$out" 2>/dev/null || return 1
	json_get_keys radios
	for radio in $radios; do
		json_select "$radio" || continue
		v=$(varname "$radio")
		if json_select interfaces; then
			json_get_keys idx
			for i in $idx; do
				json_select "$i" || continue
				sec='' ifn=''
				json_get_var sec section
				json_get_var ifn ifname
				sec=$(varname "$sec")
				eval "known_${v}__$sec=1; ifname_${v}__$sec=\$ifn"
				json_select ..
			done
			json_select ..
		fi
		json_select ..
	done
	json_cleanup
	return 0
}

add_interface() {  # id ssid name enabled running(1, 0 or empty: unknown) bridge
	NIF=$((NIF + 1))
	eval "if_id_$NIF=\$1; if_ssid_$NIF=\$2; if_name_$NIF=\$3; if_enabled_$NIF=\$4; if_running_$NIF=\$5; if_bridge_$NIF=\$6"
}

add_station() {  # mac interface-id
	NST=$((NST + 1))
	eval "st_mac_$NST=\$1; st_if_$NST=\$2"
}

read_clients() {  # ifname [interface id]: authorized stations; with no id, only count them
	local out keys k mac auth found=0
	out=$(ubus_call "hostapd.$1" get_clients) || return 1
	json_load "$out" 2>/dev/null || return 1
	if json_select clients; then
		json_get_keys keys
		for k in $keys; do
			json_select "$k" || continue
			auth=
			json_get_var auth authorized
			json_select ..
			# 'authorized' is set after association and, on a protected network, the key
			# handshake; 'auth' comes before association (protocol 3.3, rule 3).
			[ "$auth" = 1 ] || continue
			mac=$(echo "$k" | tr '_A-F' ':a-f')  # jshn turns the ':' of a key into '_'
			is_mac "$mac" || continue
			found=1
			[ -n "$2" ] && add_station "$mac" "$2"
		done
	fi
	json_cleanup
	[ -z "$2" ] && [ "$found" = 1 ] && return 2
	return 0
}

collect_wifi() {  # sets WIFI (0: no Wi-Fi), COMPLETE, the interface and station lists
	local plain cfg name k id dev v sec ssid mode disabled enabled running ifn st rc out
	local bridge text devices ndev listed objects setup gone noobj T
	WIFI=0 COMPLETE=1 NIF=0 NST=0 RADIOS='' IFACES=''
	[ -e "$CONFDIR/wireless" ] || return 0
	if ! config_load wireless; then
		WIFI=1 COMPLETE=0
		return 0
	fi
	config_foreach radio_cb wifi-device
	[ -n "$RADIOS" ] || return 0
	WIFI=1
	config_foreach iface_cb wifi-iface
	# The id of an interface is the name of its uci section, which exists in every state. An
	# unnamed section is called @wifi-iface[N] by uci show and by netifd on 23.05 and 24.10;
	# config_load and netifd on 25.12 call it cfgXXXXXX, a name that changes with the section's
	# content (the disabled flag included), so the id uses @wifi-iface[N]. Both lists are in
	# configuration order.
	plain=$(uci -q ${UCI_CONFIG_DIR:+-c "$UCI_CONFIG_DIR"} show wireless | sed -n 's/^wireless\.\([^.=]*\)=wifi-iface$/\1/p')
	STATUS_OK=1
	read_wireless_status || STATUS_OK=0
	[ "$STATUS_OK" = 1 ] || COMPLETE=0
	listed=' '
	setup=0
	noobj=''
	k=0
	for cfg in $IFACES; do
		k=$((k + 1))
		name=$(echo "$plain" | sed -n "${k}p")
		[ -n "$name" ] || name=$cfg
		config_get mode "$cfg" mode ap
		[ -n "$mode" ] || mode=ap
		# Client, mesh, monitor and ad-hoc interfaces and their stations are left out silently.
		[ "$mode" = ap ] || continue
		config_get ssid "$cfg" ssid
		config_get_bool disabled "$cfg" disabled 0
		config_get devices "$cfg" device
		ndev=0
		for dev in $devices; do ndev=$((ndev + 1)); done
		for dev in $devices; do
			v=$(varname "$dev")
			# One section on several radios gives one interface per radio.
			id=$name
			[ "$ndev" -gt 1 ] && id="$name/$dev"
			eval "enabled=\$radio_disabled_$v"
			[ -n "$enabled" ] || continue  # no such wifi-device section
			if [ "$disabled" = 1 ] || [ "$enabled" = 1 ]; then enabled=0; else enabled=1; fi
			eval "text=\$radio_band_$v"
			text="$dev${text:+ ($text)}"
			if [ "$enabled" = 0 ]; then
				# Switched off by the owner: listed with enabled false, nobody is expected on it.
				[ -n "$ssid" ] && add_interface "$id" "$ssid" "$text" 0 "" ""
				continue
			fi
			if [ "$STATUS_OK" = 0 ]; then
				# State unknown: listed without running; the snapshot is already incomplete.
				[ -n "$ssid" ] && add_interface "$id" "$ssid" "$text" 1 "" ""
				continue
			fi
			ifn=
			sec=$(varname "$name")
			eval "known=\$known_${v}__$sec"
			if [ -z "$known" ]; then
				sec=$(varname "$cfg")
				eval "known=\$known_${v}__$sec"
			fi
			[ -n "$known" ] && eval "ifn=\$ifname_${v}__$sec"
			running=0 bridge='' gone=''
			if [ -n "$ifn" ]; then
				setup=1
				[ -n "$ssid" ] && listed="$listed$ifn "
				out=$(ubus_call "hostapd.$ifn" get_status)
				rc=$?
				if [ "$rc" = 0 ]; then
					st=
					json_load "$out" 2>/dev/null && json_get_var st status
					json_cleanup
					# hostapd states: ENABLED serves clients; DFS (channel check), ACS,
					# HT_SCAN, COUNTRY_UPDATE, NO_IR, DISABLED and UNINITIALIZED do not.
					[ "$st" = ENABLED ] && running=1
					if [ -n "$ssid" ]; then
						read_clients "$ifn" "$id" || COMPLETE=0
					fi
				elif [ "$rc" = 4 ]; then
					# No hostapd object. hostapd registers hostapd.<ifname> for each BSS it has
					# set up, and it is what serves the clients of an access point. Without one
					# the BSS cannot serve clients now (a DFS check, a radio being set up, torn
					# down or reloaded, a BSS hostapd failed to start) and has no station list:
					# not running, and not a failed read (protocol 3.2, rule 7). netifd's state
					# would add nothing: judging by netifd's source code, it gives the ifname from
					# the radio's setup to its teardown and shows the radio up during a DFS check.
					# This holds only while hostapd is on ubus at all, which is checked below.
					gone=1
				else
					# A failed read is not "not running" (protocol 3.2, rule 7).
					running='' COMPLETE=0
				fi
				if [ -L "/sys/class/net/$ifn/master" ]; then
					bridge=$(readlink "/sys/class/net/$ifn/master")
					bridge=${bridge##*/}
				fi
			fi
			# Without an SSID an interface cannot be listed; a client on it makes the
			# snapshot incomplete through the check of unlisted hostapd objects below.
			[ -n "$ssid" ] || continue
			add_interface "$id" "$ssid" "$text" 1 "$running" "$bridge"
			[ -n "$gone" ] && noobj="$noobj $NIF"
		done
	done
	[ "$STATUS_OK" = 1 ] || return 0
	# A station on an access point BSS that is not listed (an empty SSID, a BSS that netifd does
	# not manage) cannot be attached to an interface: the snapshot is incomplete (protocol 3.3,
	# rule 2). A list that cannot be read leaves such a station unchecked: incomplete as well.
	# ubus list has no timeout of its own (-t applies to calls), hence limited.
	rc=7 objects=
	collect_seconds
	[ "$T" -gt 0 ] && { objects=$(limited "$T" ubus list 'hostapd.*' 2>/dev/null); rc=$?; }
	# 4: no object matches, a router without running access points.
	[ "$rc" = 0 ] || [ "$rc" = 4 ] || COMPLETE=0
	# netifd has set up an access point, yet the list shows no hostapd object, or could not be
	# read: perhaps a vendor driver that serves clients without hostapd over ubus. Then a missing
	# object proves nothing about its BSS: the station list cannot be read (incomplete), and
	# whether the BSS runs is unknown, not false (protocol 3.2, rule 7). (One BSS without an
	# object while others have one is a radio waiting out a DFS check, or a BSS not up yet.)
	if [ "$setup" = 1 ] && [ -z "$objects" ]; then
		COMPLETE=0
		for k in $noobj; do eval "if_running_$k="; done
	fi
	for out in $objects; do
		ifn=${out#hostapd.}
		case "$listed" in
			*" $ifn "*) continue ;;
		esac
		# hostapd of 25.12 also registers hostapd.<port> for wired 802.1X (driver "wired"):
		# its clients are wired, not stations (protocol 3.3, rule 1).
		if out=$(ubus_call "hostapd.$ifn" get_status); then
			st=
			json_load "$out" 2>/dev/null && json_get_var st driver
			json_cleanup
			[ "$st" = wired ] && continue
		fi
		read_clients "$ifn" || COMPLETE=0
	done
	return 0
}

# --- DHCP: hosts --------------------------------------------------------------------------

host_cb() {  # static host: its name is the owner's label for each of its MAC addresses
	local cfg="$1" name mac m enable
	config_get_bool enable "$cfg" enable 1
	[ "$enable" = 1 ] || return 0
	config_get name "$cfg" name
	config_get mac "$cfg" mac
	[ -n "$name" ] && [ -n "$mac" ] || return 0
	for m in $(lower "$mac"); do
		is_mac "$m" || continue
		eval "label_${m//:/}=\$name"
		STATIC="$STATIC $m"
	done
}

dnsmasq_cb() {
	local file
	config_get file "$1" leasefile /tmp/dhcp.leases
	[ -n "$file" ] || return 0
	case " $LEASEFILES " in
		*" $file "*) ;;
		*) LEASEFILES="$LEASEFILES $file" ;;
	esac
}

add_host() {  # mac ip hostname: the static name, if any, replaces the host name as label
	local m="$1" key label
	key=${m//:/}
	eval "[ -z \"\$seen_$key\" ]" || return 0
	eval "seen_$key=1; label=\$label_$key"
	NH=$((NH + 1))
	if [ -n "$label" ]; then
		# dnsmasq shows a static host's name instead of the one the client sent: that name is
		# the label, and the host name is left out (protocol 3.4, rule 2).
		eval "h_mac_$NH=\$m; h_ip_$NH=\$2; h_hostname_$NH=; h_label_$NH=\$label"
	else
		eval "h_mac_$NH=\$m; h_ip_$NH=\$2; h_hostname_$NH=\$3; h_label_$NH="
	fi
}

collect_hosts() {  # sets HOSTS_OK (0: leave hosts out) and the host list
	local file expiry mac ip name rest maindhcp out dev devs idx m
	HOSTS_OK=1 NH=0 STATIC='' LEASEFILES=''
	[ -e "$CONFDIR/dhcp" ] || { HOSTS_OK=0; return 0; }
	config_load dhcp || { HOSTS_OK=0; return 0; }
	config_foreach host_cb host
	config_get maindhcp odhcpd maindhcp 0
	if [ "$maindhcp" = 1 ]; then
		# odhcpd serves DHCPv4: its leases come from ubus, MAC addresses without colons.
		out=$(ubus_call dhcp ipv4leases) || { HOSTS_OK=0; return 0; }
		json_load "$out" 2>/dev/null || { HOSTS_OK=0; return 0; }
		if json_select device; then
			json_get_keys devs
			for dev in $devs; do
				json_select "$dev" || continue
				if json_select leases; then
					json_get_keys idx
					for i in $idx; do
						json_select "$i" || continue
						mac='' ip='' name=''
						json_get_var mac mac
						json_get_var ip address
						json_get_var name hostname
						json_select ..
						mac=$(lower "$mac" | sed 's/^\(..\)\(..\)\(..\)\(..\)\(..\)\(..\)$/\1:\2:\3:\4:\5:\6/')
						is_mac "$mac" && add_host "$mac" "$ip" "$name"
					done
					json_select ..
				fi
				json_select ..
			done
		fi
		json_cleanup
	else
		config_foreach dnsmasq_cb dnsmasq
		for file in $LEASEFILES; do
			[ -e "$file" ] || continue
			[ -r "$file" ] || { HOSTS_OK=0; return 0; }
			# dnsmasq lease line: expiry MAC IP host-name client-id; '*' means no host name.
			# IPv6 lines carry an IAID instead of a MAC and are skipped.
			# shellcheck disable=SC2034  # expiry and rest are read only to skip them
			while read -r expiry mac ip name rest; do
				mac=$(lower "$mac")
				is_mac "$mac" || continue
				[ "$name" = '*' ] && name=
				add_host "$mac" "$ip" "$name"
			done < "$file"
		done
	fi
	# A host the owner named on the router is sent without a lease too (protocol 3.4, rule 3).
	for m in $STATIC; do
		add_host "$m" "" ""
	done
	[ "$NH" -gt 0 ] || HOSTS_OK=0
	return 0
}

# --- Snapshot -------------------------------------------------------------------------------

add_text() {  # a display field with no value is left out, never sent empty
	[ -n "$2" ] && json_add_string "$1" "$2"
}

snapshot() {  # print one snapshot
	local i v
	collect_wifi
	HOSTS_OK=0
	[ "$HOSTS" = 1 ] && collect_hosts
	json_init
	json_add_int version 1
	json_add_int interval "$INTERVAL"
	json_add_string publisher "openwrt $VERSION"
	if [ "$WIFI" = 1 ]; then
		json_add_boolean complete "$COMPLETE"
		json_add_array interfaces
		i=0
		while [ "$i" -lt "$NIF" ]; do
			i=$((i + 1))
			json_add_object
			eval "json_add_string id \"\$if_id_$i\"; json_add_string ssid \"\$if_ssid_$i\""
			eval "add_text name \"\$if_name_$i\""
			eval "v=\$if_enabled_$i"
			[ "$v" = 0 ] && json_add_boolean enabled 0
			eval "v=\$if_running_$i"
			[ "$v" = 0 ] && json_add_boolean running 0
			eval "add_text bridge \"\$if_bridge_$i\""
			json_close_object
		done
		json_close_array
		json_add_array stations
		i=0
		while [ "$i" -lt "$NST" ]; do
			i=$((i + 1))
			json_add_object
			eval "json_add_string mac \"\$st_mac_$i\"; json_add_string interface \"\$st_if_$i\""
			json_close_object
		done
		json_close_array
	fi
	if [ "$HOSTS_OK" = 1 ]; then
		json_add_array hosts
		i=0
		while [ "$i" -lt "$NH" ]; do
			i=$((i + 1))
			json_add_object
			eval "json_add_string mac \"\$h_mac_$i\""
			eval "add_text ip \"\$h_ip_$i\"; add_text hostname \"\$h_hostname_$i\"; add_text label \"\$h_label_$i\""
			json_close_object
		done
		json_close_array
	fi
	json_dump
}

# --- Sending --------------------------------------------------------------------------------

limited() {  # seconds command...: end the command if it is still running after that time
	local seconds="$1" rc
	shift
	"$@" &
	LIMITED_PID=$!
	# SIGKILL: uclient-fetch ends with exit code 0 on SIGTERM, which would read as sent. The
	# watchdog keeps neither the output (a command substitution would wait for it) nor the lock.
	( sleep "$seconds"; kill -KILL "$LIMITED_PID" 2>/dev/null ) > /dev/null 9>&- &
	LIMITED_WATCH=$!
	wait "$LIMITED_PID"
	rc=$?
	kill "$LIMITED_WATCH" 2>/dev/null
	LIMITED_PID='' LIMITED_WATCH=''
	return "$rc"
}

report() {  # log a change of the send result only, so a dead receiver does not flood the log
	local last
	last=$(cat "$RUNDIR/last" 2>/dev/null)
	[ "$last" = "$2" ] && return 0
	echo "$2" > "$RUNDIR/last"
	log "$1" "$2"
}

write_options() {  # mosquitto_pub's options file, from this process's settings
	# mosquitto_pub reads default options from $XDG_CONFIG_HOME/mosquitto_pub, one per line
	# ("option value", the value is the rest of the line): the password stays off the command
	# line. Written by every run under the lock, never by load_settings: 'once' with settings
	# committed but not reloaded must not leave the service loop publishing its own topic with
	# the broker and credentials of 'once'. Written under another name and renamed, so a sender
	# that outlived its run never reads half a file. TLS without cafile or capath trusts the
	# system CAs (ca-bundle).
	if ! {
		echo "-h $BROKER"
		echo "-p $PORT"
		echo "-i $CLIENT_ID"
		[ -z "$USERNAME" ] || echo "-u $USERNAME"
		[ -z "$PASSWORD" ] || echo "-P $PASSWORD"
		if [ "$TLS" = 1 ]; then
			[ -z "$CAFILE" ] || echo "--cafile $CAFILE"
			[ -z "$CAPATH" ] || echo "--capath $CAPATH"
			[ -n "$CAFILE$CAPATH" ] || echo "--tls-use-os-certs"
			[ -z "$CERTFILE" ] || printf '%s\n' "--cert $CERTFILE" "--key $KEYFILE"
		fi
	} > "$RUNDIR/mosquitto_pub.$$" || ! mv -f "$RUNDIR/mosquitto_pub.$$" "$RUNDIR/mosquitto_pub"; then
		rm -f "$RUNDIR/mosquitto_pub.$$"
		report err "mqtt: $RUNDIR/mosquitto_pub cannot be written"
		return 1
	fi
}

send() {  # file
	local rc err
	SEND_TIMEOUT=$(seconds_left $((START + INTERVAL * 100 - 50)))
	if [ "$SEND_TIMEOUT" -lt 1 ]; then
		report warning "$TRANSPORT: no time was left to send in this interval"
		return 1
	fi
	if [ "$TRANSPORT" = webhook ]; then
		set -- -T "$SEND_TIMEOUT" -O /dev/null --post-file="$1"
		[ -n "$HEADER" ] && set -- "$@" --header='Content-Type: application/json'
		limited "$SEND_TIMEOUT" uclient-fetch "$@" "$URL" 2> "$RUNDIR/error"
		rc=$?
		# uclient-fetch prints the address ("Downloading '...'"): only fixed patterns are kept,
		# and the file goes at once. It does not keep the body of an error answer, so the
		# receiver's reason for a 400 is in Home Assistant only (its log and diagnostics).
		err=$(grep -o -e 'HTTP error [0-9]*' -e 'Connection error: [A-Za-z ]*' -e '[A-Za-z ]*timed out' \
			-e 'Failed to [a-z ]*' "$RUNDIR/error" | head -n 1)
		rm -f "$RUNDIR/error"
		if [ "$rc" = 0 ]; then
			report info "webhook: snapshots are accepted"
			return 0
		fi
		[ "$rc" -gt 128 ] && err="no answer in $SEND_TIMEOUT seconds"
		report warning "webhook: ${err:-send failed (exit code $rc)}"
		return 1
	fi
	XDG_CONFIG_HOME=$RUNDIR
	export XDG_CONFIG_HOME
	# QoS 1, never retained (no -r), a clean session (no -c): nothing is queued (protocol 4.1 and
	# 7, rule 4). Broker, port, client id, credentials and TLS come from the options file.
	# MQTT 5: a broker that refuses the message (its ACL denies the topic) says so in the PUBACK,
	# where MQTT 3.1.1 acknowledges it like any other. mosquitto_pub then prints "Warning:
	# Publish 1 failed: <reason>" and still exits with 0.
	limited "$SEND_TIMEOUT" mosquitto_pub -V mqttv5 -q 1 \
		-t "$BASE_TOPIC/sources/$SOURCE" -f "$1" > /dev/null 2> "$RUNDIR/error"
	rc=$?
	if [ "$rc" = 0 ]; then
		if ! grep -q 'Publish [0-9]* failed' "$RUNDIR/error"; then
			rm -f "$RUNDIR/error"
			report info "mqtt: snapshots are published"
			return 0
		fi
		err=$(sed -n 's/.*Publish [0-9]* failed: \([A-Za-z ]*[a-z]\).*/\1/p' "$RUNDIR/error" | head -n 1)
		rm -f "$RUNDIR/error"
		report warning "mqtt: the broker refused the message (${err:-no reason given})"
		return 1
	fi
	# mosquitto_pub's messages are fixed texts (a CONNACK reason, strerror); only those parts are
	# kept. A failed TLS handshake (an untrusted certificate, a name that does not match the
	# broker, no TLS on that port) shows only as "Error: Protocol error".
	err=$(sed -n -e 's/.*\(Connection error: [A-Za-z :]*[a-z]\).*/\1/p' -e 's/.*\(Error: [A-Za-z ]*[a-z]\).*/\1/p' \
		-e 's/.*Unable to connect (\([A-Za-z ]*[a-z]\).*/Unable to connect: \1/p' "$RUNDIR/error" | head -n 1)
	rm -f "$RUNDIR/error"
	[ "$TLS" = 1 ] && [ "$err" = "Error: Protocol error" ] && err="TLS handshake failed ($err)"
	# Over MQTT 5 the exit code of a refused connection is the CONNACK reason code (135 for Not
	# authorized, 137 for Server busy), so 137 means SIGKILL from limited only without a message.
	[ "$rc" = 137 ] && [ -z "$err" ] && err="no answer in $SEND_TIMEOUT seconds"
	report warning "mqtt: ${err:-publish failed (exit code $rc)}"
	return 1
}

run_once() {
	# Never two runs at once (protocol 7, rule 5), also with 'once' while the service runs. The
	# lock goes with the last process that holds the descriptor, a sender included.
	exec 9> "$RUNDIR/lock"
	flock 9 || return 1
	[ -n "$START" ] || START=$(uptime_cs)
	snapshot > "$RUNDIR/snapshot.json" || return 1
	if [ "$TRANSPORT" = mqtt ]; then
		write_options || return 1
	fi
	send "$RUNDIR/snapshot.json"
}

end_run() {  # TERM to a run of the service loop: end its sender, then the run
	[ -n "$LIMITED_PID" ] && kill -KILL "$LIMITED_PID" 2>/dev/null
	[ -n "$LIMITED_WATCH" ] && kill "$LIMITED_WATCH" 2>/dev/null
	exit 143
}

stop() {  # TERM or INT to the service loop
	# procd signals this shell only. The run (or sleep) it waits for is ended first and waited
	# for, so that it cannot overlap the first run of a new instance.
	if [ -n "$CHILD" ]; then
		kill "$CHILD" 2>/dev/null
		wait "$CHILD"
	fi
	exit 0
}

case "$1" in
	dump)
		INTERVAL=
		config_load "$CONFIG" 2>/dev/null && config_get INTERVAL main interval
		config_get transport main transport webhook
		[ -n "$INTERVAL" ] || { [ "$transport" = mqtt ] && INTERVAL=10 || INTERVAL=15; }
		config_get_bool HOSTS main hosts 1
		START=$(uptime_cs)
		snapshot
		;;
	once)
		load_settings
		START=''
		run_once
		;;
	run)
		load_settings
		log info "started: $TRANSPORT every $INTERVAL seconds"
		rm -f "$RUNDIR/last"
		CHILD=''
		# ash runs a trap while it waits, not while a command runs in the foreground: the run
		# and the sleep go to the background and are waited for.
		trap stop TERM INT
		while :; do
			START=$(uptime_cs)
			# A subshell per run: nothing read in one run (uci values, jshn state) leaks into
			# the next.
			( trap end_run TERM; run_once ) &
			CHILD=$!
			wait "$CHILD"
			# Whole seconds, rounded down: the next run starts within <interval> seconds.
			left=$(((START + INTERVAL * 100 - $(uptime_cs)) / 100))
			[ "$left" -gt "$INTERVAL" ] && left=$INTERVAL
			if [ "$left" -gt 0 ]; then
				sleep "$left" &
				CHILD=$!
				wait "$CHILD"
			fi
			CHILD=''
		done
		;;
	*)
		echo "usage: $0 run|once|dump" >&2
		exit 2
		;;
esac
