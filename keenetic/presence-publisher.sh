#!/opt/bin/sh
# Wi-Fi presence publisher for Keenetic with Entware: snapshot protocol version 1
# (docs/protocol.md). EXPERIMENTAL: written from public RCI dumps and documentation, not run on
# a Keenetic yet (docs/keenetic.md, section Not tested on a Keenetic).
#
# Every run reads the router's own RCI (the JSON form of its CLI, http://127.0.0.1:79/rci/):
# the access points with their SSID and switch (show rc interface), their bridges (show
# interface), the stations (show associations), the Wi-Fi System members (show mws member) and
# the registered and active clients (show ip hotspot). It builds one JSON snapshot with jq and
# sends it by HTTP POST with curl, or by MQTT with mosquitto_pub. Nothing on the router is
# changed.
#
# Usage: presence-publisher run    loop: one snapshot every <interval> seconds (the service)
#        presence-publisher once   build and send one snapshot
#        presence-publisher dump   print one snapshot to standard output, send nothing
#
# Configuration: /opt/etc/presence-publisher.conf (shell variables). The webhook address and the
# MQTT password are secrets: they are never logged or printed and never on a command line;
# curl reads the address from a file, mosquitto_pub the password.

# shellcheck disable=SC1090  # the configuration file
VERSION=0.1  # of this script; sent as "publisher", which diagnostics redact
CONF=${PRESENCE_PUBLISHER_CONF:-/opt/etc/presence-publisher.conf}
RUNDIR=${PRESENCE_PUBLISHER_RUNDIR:-/tmp/presence-publisher}  # RAM: a run writes files every few seconds
# The result of a run that cannot create or write a file in $RUNDIR, such as with a full /tmp.
# Such a run may not be able to keep its result in $RUNDIR/last either: it ends with exit code
# 3, and the service loop passes the result on to the next run in LAST.
FULL="$RUNDIR cannot be written"
LAST=''
RCI_TIMEOUT=3  # seconds per RCI request
# Entware first. PRESENCE_PUBLISHER_BIN: a folder of stand-ins that tests put before it.
PATH=${PRESENCE_PUBLISHER_BIN:+$PRESENCE_PUBLISHER_BIN:}/opt/bin:/opt/sbin:$PATH

log() {  # priority text; the text is always built by this script, never copied from an answer
	logger -t presence-publisher -p "daemon.$1" -- "$2" 2>/dev/null
}

die() {
	log err "$1"
	echo "presence-publisher: $1" >&2
	exit 1
}

read_uptime() {  # sets NOW in centiseconds. On the router: since boot, from /proc/uptime, which is
	# monotonic, so a clock set at boot cannot stretch a sleep. Without /proc (tests only): wall-clock.
	local up rest
	if [ -r /proc/uptime ]; then
		read -r up rest < /proc/uptime
		NOW=$((${up%.*} * 100 + 1${up#*.} - 100))
	else
		# No /proc (tests on other systems). Hundredths from %N where date has it (GNU, current
		# macOS): whole seconds put every time limit of a run up to a second off, and the tests
		# would check other limits than a router keeps.
		up=$(date +%s.%N)
		rest=${up#*.}
		case $rest in
			[0-9][0-9]*) NOW=$((${up%.*} * 100 + 1${rest%"${rest#??}"} - 100)) ;;
			*) NOW=$((${up%.*} * 100)) ;;
		esac
	fi
}

uptime_cs() {
	read_uptime
	echo "$NOW"
}

# A run must end within <interval> seconds of its start, the snapshot states that (protocol 3.5;
# 7, rules 2 and 5). START is the run's start in centiseconds since boot. Collecting may take
# the first half of the interval: an RCI request may start while any of that half is left and
# gets what is left, rounded up to whole seconds, at most RCI_TIMEOUT. A request with nothing
# left is not made and counts as failed. The send gets what is left of the interval less half
# a second for ending the run, in whole seconds rounded down; less than one second: no send.
collect_seconds() {  # sets T: seconds a request may take now, 0 once the first half has passed
	read_uptime
	T=$((START + INTERVAL * 50 - NOW))
	if [ "$T" -gt 0 ]; then
		T=$(((T + 99) / 100))
		[ "$T" -gt "$RCI_TIMEOUT" ] && T=$RCI_TIMEOUT
	else
		T=0
	fi
}

is_number() {  # decimal, without a leading zero (which shell arithmetic reads as octal)
	case "$1" in
		''|*[!0-9]*|0?*) return 1 ;;
	esac
	return 0
}

has_line_break() {
	case "$1" in
		*"
"*) return 0 ;;
	esac
	return 1
}

load_config() {  # the configuration file, if it can be read; settings keep their defaults otherwise
	TRANSPORT=webhook INTERVAL='' HOSTS=1 RCI=http://127.0.0.1:79/rci WEBHOOK_URL=''
	SOURCE='' BASE_TOPIC='' BROKER='' PORT='' USERNAME='' PASSWORD='' CLIENT_ID=''
	TLS=0 CAFILE='' CAPATH='' CERTFILE='' KEYFILE=''
	local rc=1
	[ -r "$CONF" ] && . "$CONF" && rc=0
	if [ -z "$INTERVAL" ]; then
		INTERVAL=15
		[ "$TRANSPORT" = mqtt ] && INTERVAL=10
	fi
	return "$rc"
}

load_settings() {
	load_config || die "$CONF cannot be read"
	command -v curl >/dev/null || die "curl is missing (opkg install curl)"
	command -v jq >/dev/null || die "jq is missing (opkg install jq)"
	command -v flock >/dev/null || die "flock is missing (opkg install flock)"
	case "$RCI" in
		http://?*) ;;
		*) die "RCI must be an http:// address" ;;
	esac
	case "$TRANSPORT" in
		webhook)
			case "$WEBHOOK_URL" in
				http://?*|https://?*) ;;
				*) die "WEBHOOK_URL is not set or is not an http:// or https:// address" ;;
			esac
			# curl reads it from a config file as url = "...": a quote, a backslash or white
			# space would end or change it there.
			# shellcheck disable=SC1003  # a backslash in single quotes on purpose
			case "$WEBHOOK_URL" in
				*'"'*|*'\'*|*' '*|*"	"*) die "WEBHOOK_URL contains a quote, a backslash or white space" ;;
			esac
			has_line_break "$WEBHOOK_URL" && die "WEBHOOK_URL contains a line break"
			;;
		mqtt)
			echo "$SOURCE" | grep -qx '[A-Za-z0-9_-]\{1,\}' || die "SOURCE must consist of A-Z, a-z, 0-9, _ and -"
			echo "$BASE_TOPIC" | grep -qx '[A-Za-z0-9_/-]*[A-Za-z0-9_-]' || die "BASE_TOPIC must consist of A-Z, a-z, 0-9, _, - and /, not ending with /"
			[ -n "$BROKER" ] || die "BROKER is not set"
			command -v mosquitto_pub >/dev/null || die "TRANSPORT=mqtt needs mosquitto_pub (opkg install mosquitto-client-nossl, or -ssl for TLS)"
			# One option per line in the options file below: a line break would add an option.
			has_line_break "$BROKER$PORT$USERNAME$PASSWORD$CLIENT_ID$CAFILE$CAPATH$CERTFILE$KEYFILE" && die "an MQTT setting contains a line break"
			[ -z "$PASSWORD" ] || [ -n "$USERNAME" ] || die "PASSWORD needs USERNAME"
			if [ -n "$CERTFILE" ] && [ -z "$KEYFILE" ] || { [ -z "$CERTFILE" ] && [ -n "$KEYFILE" ]; }; then
				die "CERTFILE and KEYFILE go together"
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
					[ -z "$f" ] || [ -r "$f" ] || die "a TLS file (CAFILE, CERTFILE or KEYFILE) cannot be read"
				done
				[ -z "$CAPATH" ] || [ -d "$CAPATH" ] || die "CAPATH is not a directory"
			fi
			: "${PORT:=1883}"
			is_number "$PORT" || die "PORT must be a number"
			# Stable and one per source: a broker ACL can name it, and the log shows who published.
			: "${CLIENT_ID:=presence-$SOURCE}"
			;;
		*) die "TRANSPORT must be webhook or mqtt" ;;
	esac
	if ! is_number "$INTERVAL" || [ "$INTERVAL" -lt 5 ] || [ "$INTERVAL" -gt 300 ]; then
		die "INTERVAL must be a number of seconds from 5 to 300"
	fi
	umask 077
	{ mkdir -p "$RUNDIR" && chmod 700 "$RUNDIR"; } || die "$RUNDIR cannot be created"
}

# --- Reading RCI ----------------------------------------------------------------------------

# An answer is used only when it is a JSON object or array without an error status: RCI
# reports a failed command as 200 with {"status": [{"status": "error", ...}]}, which read
# naively would be an empty station list. A status of one record as an object counts too.
VALID='(type == "object" or type == "array")
	and (if type == "object" and (.status | type) == "array" then all(.status[]; (type == "object" and .status == "error") | not)
		elif type == "object" and (.status | type) == "object" then .status.status != "error"
		elif type == "object" then .status != "error"
		else true end)'
# The shapes this script knows; any other answer counts as a failed read, never as "nothing
# there": {} or {"<key>": [...]} (one record may come as an object, none as null).
# shellcheck disable=SC2016  # a jq variable
LIST='type == "object" and (length == 0 or (((keys - ["status"]) == [$key]) and (.[$key] | type == "array" or type == "object" or type == "null")))'

one() {  # jq-test file [key]: true when the file holds one JSON value and the test holds for it
	# jq -e judges the last value of a file, --slurpfile hands the first to BUILD: a file of
	# two values must not pass.
	jq -s -e --arg key "${3:-}" "length == 1 and (.[0] | $1)" "$2" >/dev/null 2>&1
}

rci() {  # path file [key]: the answer in file; 0 read, 4 not found (404), 1 failed or no time left,
	# 2 the answer cannot be written (curl exit code 23, a full /tmp)
	local code
	rm -f "$2"
	collect_seconds
	[ "$T" -gt 0 ] || return 1
	# Never through a proxy from the environment: the RCI is on this router.
	# -q first: a .curlrc of the user (trace, verbose, another output) is never read.
	# 2: curl could not write the answer (exit code 23, as with a full /tmp), which is not a
	# failed read: the snapshot would blame the router.
	code=$(curl -q -s --noproxy '*' -m "$T" -o "$2" -w '%{http_code}' "$RCI/$1" 2>/dev/null) || { [ $? = 23 ] && return 2; return 1; }
	[ "$code" = 404 ] && return 4
	[ "$code" = 200 ] || return 1
	one "$VALID" "$2" || return 1
	case "$3" in
		'') ;;
		# The configuration of a router always has interfaces.
		config) one 'type == "object" and length > 0 and (has("status") | not)' "$2" || return 1 ;;
		object) one 'type == "object"' "$2" || return 1 ;;
		*) one "$LIST" "$2" "$3" || return 1 ;;
	esac
	return 0
}

read_all() {  # RCI answers into $WORK, their results into OK_*; 1: a file there cannot be written
	WORK=$RUNDIR/rci
	rm -rf "$WORK"
	mkdir -p "$WORK" || return 1
	# The configuration first: it holds the list of access points with their SSIDs, and with
	# them the Wi-Fi keys, which jq never copies. The file goes at the end of the run.
	rci show/rc/interface "$WORK/rc.json" config; OK_RC=$?
	rci show/associations "$WORK/associations.json" station; OK_ASSOC=$?
	# Not found: this router is not a Wi-Fi System controller (it has no members).
	rci show/mws/member "$WORK/mws.json"; OK_MWS=$?
	# The hosts also show extenders, which matters when show mws member was not found.
	rci show/ip/hotspot "$WORK/hotspot.json" host; OK_HOTSPOT=$?
	# Bridges only, for display: a failure here changes nothing else.
	rci show/interface "$WORK/interface.json" object; OK_IFACE=$?
	# A file here that could not be written (a full /tmp) ends the run: no snapshot is built.
	case " $OK_RC $OK_ASSOC $OK_MWS $OK_HOTSPOT $OK_IFACE " in
		*" 2 "*) return 1 ;;
	esac
	[ "$OK_IFACE" = 0 ] || echo null > "$WORK/interface.json" || return 1
	[ "$OK_RC" = 0 ] || echo null > "$WORK/rc.json" || return 1
	[ "$OK_ASSOC" = 0 ] || echo null > "$WORK/associations.json" || return 1
	[ "$OK_MWS" = 0 ] || echo null > "$WORK/mws.json" || return 1
	[ "$OK_HOTSPOT" = 0 ] || echo null > "$WORK/hotspot.json" || return 1
	return 0
}

# --- Snapshot -------------------------------------------------------------------------------

# One jq program turns the answers into the snapshot. jq of Entware has no regular
# expressions (it is built without oniguruma), so nothing here uses test, match or sub.
# shellcheck disable=SC2016  # jq variables, not shell ones
BUILD='
# One record may come as an object instead of an array of one; anything else counts as a
# record of the wrong type.
def list: if type == "array" then . elif . == null then [] else [.] end;
def text: if type == "string" and . != "" then . else null end;
def hex: explode | all(.[]; (. >= 48 and . <= 57) or (. >= 97 and . <= 102));
def mac: if type == "string"
	then (ascii_downcase | split("-") | join(":")) as $m
		| if ($m | split(":")) as $p | ($p | length) == 6 and all($p[]; length == 2 and hex) then $m else null end
	else null end;
def isap: split("/") as $p | ($p | length) == 2 and ($p[0] | startswith("WifiMaster")) and ($p[1] | startswith("AccessPoint"));
def band: if startswith("WifiMaster0/") then "2.4 GHz" elif startswith("WifiMaster1/") then "5 GHz" else null end;
# authenticated is true in RCI JSON, "yes" or "1" in CLI text; a station without it is kept.
def authenticated: if . == null or . == true or . == "yes" or . == "1" or . == 1 then true
	elif . == false or . == "no" or . == "0" or . == 0 then false else true end;

$rc[0] as $rc | $assoc[0] as $assoc | $mws[0] as $mws | $iface[0] as $iface | $hotspot[0] as $hotspot
| (if $rc | type == "object" then $rc else {} end) as $conf
| [$conf | to_entries[] | select(.key | isap)] as $aps
# An access point without an SSID cannot be listed (protocol 3.2, rule 2).
| [$aps[] | select(.value | type == "object") | select(.value.ssid | text)
	| .key as $id | (.key | split("/")[0]) as $radio
	| {id: .key, ssid: .value.ssid}
	+ {name: (((.value.description | text) // ($id | split("/")[1])) + (($id | band) as $b | if $b then " (" + $b + ")" else "" end))}
	# "up" is true on an access point that is switched on and missing on one that is off;
	# the radio (WifiMaster<N>) has its own. Read wrong, this gives enabled false, never a
	# false not_home.
	+ (if .value.up == true and ($conf[$radio] | if type == "object" then .up == true else true end)
		then {} else {enabled: false} end)
	+ (($iface | if type == "object" then .[$id] else null end) | if type == "object" then (.group | text) else null end
		| if . then {bridge: .} else {} end)
] as $interfaces
| [$interfaces[].id] as $ids
| ($assoc | if type == "object" then .station | list else [] end) as $rows
# Every station that is not left out must be attached; a record of the wrong type, a MAC that
# cannot be read or an access point that is not listed makes the snapshot incomplete
# (protocol 3.3, rule 2).
| [$rows[] | select(type != "object" or (.authenticated | authenticated))] as $joined
| [$joined[] | select(type == "object") | {mac: (.mac | mac), interface: .ap}
	| select(.mac != null and (.interface as $a | any($ids[]; . == $a)))] as $stations
# A Wi-Fi System controller sees only its own radios: the clients of its extenders are not in
# show associations. Its members, a host that is the backhaul of one or a host on one make
# the snapshot incomplete, never a false not_home.
# The format of the member list is not known: only an empty list counts as no members.
| ($mws | . != null and . != [] and . != {} and . != {member: []} and . != {member: null}) as $members
| ($hotspot | if type == "object" then .host | list else [] end) as $hosts
# mws-backhaul is a boolean in RCI; any other value than false counts as a sign too.
| any($hosts[]; type == "object" and ((has("mws-backhaul") and .["mws-backhaul"] != false) or has("mws"))) as $mesh
# Without a member list (not found), the hosts are the only sign of extenders: they must be read.
# A router without show ip hotspot (404, an access point or extender) is no controller either.
| ($ok_hotspot and all($hosts[]; type == "object" and has("mac"))) as $hosts_read
| ($ok_rc and $ok_assoc and ($ok_mws or $mws_absent) and ($members | not) and ($mesh | not)
	and ($ok_mws or $hosts_read or $hotspot_absent)
	and ($stations | length) == ($joined | length)) as $complete
| {version: 1, interval: $interval, publisher: $publisher}
# Wi-Fi is left out only when both lists were read, neither has anything and there is no sign
# of extenders.
+ (if ($ok_rc and $ok_assoc) and ($aps | length) == 0 and ($rows | length) == 0 and ($members | not) and ($mesh | not)
	and ($ok_mws or $mws_absent) and ($ok_mws or $hosts_read or $hotspot_absent) then {}
	else {complete: $complete, interfaces: $interfaces, stations: $stations} end)
+ (if $hosts_on and $ok_hotspot then
	[$hosts[] | select(type == "object") | {mac: (.mac | mac), h: .} | select(.mac != null)
		# Registered clients, online or not, and active ones; not every client ever seen.
		| select(.h.registered == true or .h.active == true)
		| (.h.hostname | text) as $hostname | (.h.name | text) as $name
		| {mac}
		# An offline client keeps "0.0.0.0" (protocol 3.4, rule 3: no address when offline).
		+ (if .h.active == true and (.h.ip | text) and .h.ip != "0.0.0.0" then {ip: .h.ip} else {} end)
		+ (if $hostname then {hostname: $hostname} else {} end)
		# The owner'"'"'s name for a registered client; one that only repeats the host name is
		# left out (protocol 3.4, rule 2).
		+ (if $name and $name != $hostname then {label: $name} else {} end)]
	| if length > 0 then {hosts: .} else {} end
	else {} end)
'

snapshot() {  # one snapshot into SNAPSHOT; 1 jq failed (its exit code in JQ_RC), 2 a file in $RUNDIR cannot be written
	local hosts_on=false
	[ "$HOSTS" = 1 ] && hosts_on=true
	if ! read_all; then
		rm -rf "$WORK"  # an answer cut short may hold the Wi-Fi keys
		return 2
	fi
	# Into a variable, not a file: jq's exit code does not tell an output it could not write (a
	# full /tmp) from its other failures. The caller writes the file.
	SNAPSHOT=$(jq -n -c --argjson interval "$INTERVAL" --arg publisher "keenetic $VERSION" \
		--argjson ok_rc "$([ "$OK_RC" = 0 ] && echo true || echo false)" \
		--argjson ok_assoc "$([ "$OK_ASSOC" = 0 ] && echo true || echo false)" \
		--argjson ok_mws "$([ "$OK_MWS" = 0 ] && echo true || echo false)" \
		--argjson mws_absent "$([ "$OK_MWS" = 4 ] && echo true || echo false)" \
		--argjson ok_hotspot "$([ "$OK_HOTSPOT" = 0 ] && echo true || echo false)" \
		--argjson hotspot_absent "$([ "$OK_HOTSPOT" = 4 ] && echo true || echo false)" \
		--argjson hosts_on "$hosts_on" \
		--slurpfile rc "$WORK/rc.json" --slurpfile assoc "$WORK/associations.json" \
		--slurpfile mws "$WORK/mws.json" --slurpfile iface "$WORK/interface.json" \
		--slurpfile hotspot "$WORK/hotspot.json" "$BUILD")
	JQ_RC=$?
	rm -rf "$WORK"
	[ "$JQ_RC" = 0 ] || return 1
}

# --- Sending --------------------------------------------------------------------------------

limited() {  # seconds command...: end the command if it is still running after that time
	local seconds="$1" rc
	shift
	"$@" &
	LIMITED_PID=$!
	# The watchdog keeps neither the output (a command substitution would wait for it) nor the lock.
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
	# LAST (see FULL) only when the file says nothing: a write that failed on a full /tmp leaves it
	# empty or unreadable, never an older result, and a result there may be newer than LAST, from a
	# 'once' between two runs of the loop.
	[ -n "$last" ] || last=$LAST
	[ "$last" = "$2" ] && return 0
	echo "$2" > "$RUNDIR/last"
	log "$1" "$2"
}

full() {  # a file in $RUNDIR cannot be created or written; the caller ends the run with 3
	# One text for every file: a /tmp that is nearly full may fail a different one each run.
	report err "$FULL"
}

write_file() {  # name: standard input into $RUNDIR/name, written under another name and renamed
	if ! cat > "$RUNDIR/$1.$$" || ! mv -f "$RUNDIR/$1.$$" "$RUNDIR/$1"; then
		rm -f "$RUNDIR/$1.$$"
		full
		return 1
	fi
}

write_options() {  # the sender's settings file, from this process's settings
	# Written by every run under the lock, never by load_settings: 'once' with a changed
	# configuration must not leave the service loop sending with the settings of 'once'.
	if [ "$TRANSPORT" = webhook ]; then
		# curl reads the address from this file: it is never on a command line.
		rm -f "$RUNDIR/mosquitto_pub"
		echo "url = \"$WEBHOOK_URL\"" | write_file curl.conf
		return
	fi
	# mosquitto_pub reads default options from $XDG_CONFIG_HOME/mosquitto_pub, one per line
	# ("option value", the value is the rest of the line): the password stays off the command
	# line. TLS without CAFILE or CAPATH trusts the system CAs.
	rm -f "$RUNDIR/curl.conf"
	{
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
	} | write_file mosquitto_pub
}

send() {  # file
	local rc err code
	# Up to half a second before the end of the interval, in whole seconds rounded down; less
	# than one second left: no send (protocol 7, rules 2 and 5).
	read_uptime
	SEND_TIMEOUT=$(((START + INTERVAL * 100 - 50 - NOW) / 100))
	if [ "$SEND_TIMEOUT" -lt 1 ]; then
		report warning "$TRANSPORT: no time was left to send in this interval"
		return 1
	fi
	if [ "$TRANSPORT" = webhook ]; then
		# Emptied here: the redirection below failing would end the send with a curl exit code
		# that curl never gave.
		true 2>/dev/null > "$RUNDIR/code" || { full; return 3; }
		# --data-binary sends Content-Length and the bytes as they are.
		# -q first: a .curlrc of the user (trace, verbose) could put the address into the code.
		limited "$SEND_TIMEOUT" curl -q -s -K "$RUNDIR/curl.conf" -m "$SEND_TIMEOUT" \
			-H 'Content-Type: application/json' --data-binary "@$1" \
			-o /dev/null -w '%{http_code}' > "$RUNDIR/code" 2>/dev/null
		rc=$?
		code=$(head -c 3 "$RUNDIR/code" 2>/dev/null | tr -cd 0-9)
		if [ "$rc" = 0 ] && [ "$code" = 200 ]; then
			rm -f "$RUNDIR/code"
			report info "webhook: snapshots are accepted"
			return 0
		fi
		# curl's own messages name the host; only fixed texts are logged.
		case "$rc" in
			# The body is not logged: it may repeat the address (a proxy's error page). Home
			# Assistant logs its reason for a 400 itself.
			0)
				case "$code" in
					[1-9][0-9][0-9]) err="HTTP error $code" ;;
					# No number: the file is empty when curl could not write it (a full /tmp) or it
					# could not be read back, or it holds 000.
					*) err="no HTTP status received" ;;
				esac
				;;
			6) err="the host name cannot be resolved" ;;
			7) err="Connection refused" ;;
			28|137) err="no answer in $SEND_TIMEOUT seconds" ;;
			35|51|53|58|59|60|77|83|90|91) err="TLS failed (curl exit code $rc)" ;;
			*) err="send failed (curl exit code $rc)" ;;
		esac
		rm -f "$RUNDIR/code"
		report warning "webhook: $err"
		return 1
	fi
	XDG_CONFIG_HOME=$RUNDIR
	export XDG_CONFIG_HOME
	true 2>/dev/null > "$RUNDIR/error" || { full; return 3; }  # as the code file above
	# QoS 1, never retained (no -r), a clean session (no -c): nothing is queued (protocol 4.1 and
	# 7, rule 4). Broker, port, client id, credentials and TLS come from the options file.
	# MQTT 5: a broker that refuses the message (its ACL denies the topic) says so in the PUBACK;
	# mosquitto_pub then prints "Warning: Publish 1 failed: <reason>" and still exits with 0.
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
	# kept. A failed TLS handshake shows only as "Error: Protocol error".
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
	# command: a lock file that cannot be created would otherwise end the shell, without a word.
	{ command exec 9> "$RUNDIR/lock"; } 2>/dev/null || { full; return 3; }
	# A lock that fails (not one that is busy: flock waits) and a jq that fails are logged like a
	# failed send, once per change: otherwise the run would end with 1 and nothing in the log.
	flock 9 || { report err "the lock $RUNDIR/lock cannot be taken"; return 1; }
	[ -n "$START" ] || START=$(uptime_cs)
	snapshot
	case $? in
		2) full; return 3 ;;
		1) report err "the snapshot cannot be built (jq exit code $JQ_RC)"; return 1 ;;
	esac
	printf '%s\n' "$SNAPSHOT" | write_file snapshot.json || return 3
	write_options || return 3
	send "$RUNDIR/snapshot.json"
}

end_run() {  # TERM to a run of the service loop: end its sender, then the run
	[ -n "$LIMITED_PID" ] && kill -KILL "$LIMITED_PID" 2>/dev/null
	[ -n "$LIMITED_WATCH" ] && kill "$LIMITED_WATCH" 2>/dev/null
	rm -rf "$RUNDIR/rci"  # the configuration answer holds the Wi-Fi keys
	exit 143
}

stop() {  # TERM or INT to the service loop
	# The init script signals this shell only. The run (or sleep) it waits for is ended first
	# and waited for, so that it cannot overlap the first run of a new instance.
	if [ -n "$CHILD" ]; then
		kill "$CHILD" 2>/dev/null
		wait "$CHILD"
	fi
	rm -f "$RUNDIR/curl.conf" "$RUNDIR/mosquitto_pub"
	exit 0
}

case "$1" in
	dump)
		load_config
		umask 077
		{ mkdir -p "$RUNDIR" && chmod 700 "$RUNDIR"; } || die "$RUNDIR cannot be created"
		START=$(uptime_cs)
		# Its own folder: a dump never touches the files of a run of the service.
		RUNDIR=$RUNDIR/dump.$$
		mkdir "$RUNDIR" || die "$RUNDIR cannot be created"
		trap 'rm -rf "$RUNDIR"; exit 130' INT
		trap 'rm -rf "$RUNDIR"; exit 143' TERM
		trap 'rm -rf "$RUNDIR"; exit 129' HUP
		snapshot
		rc=$?
		rm -rf "$RUNDIR"
		[ "$rc" = 2 ] && die "$FULL"  # not the folder of this dump, which is gone
		[ "$rc" = 0 ] || die "the snapshot cannot be built (jq exit code $JQ_RC)"
		printf '%s\n' "$SNAPSHOT"
		;;
	once)
		load_settings
		# The configuration answer holds the Wi-Fi keys: it goes with an interrupted run too.
		trap 'rm -rf "$RUNDIR/rci"; exit 143' TERM
		trap 'rm -rf "$RUNDIR/rci"; exit 130' INT
		trap 'rm -rf "$RUNDIR/rci"; exit 129' HUP
		START=''
		run_once || exit 1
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
			# A subshell per run: nothing read in one run leaks into the next.
			( trap end_run TERM; run_once ) &
			CHILD=$!
			wait "$CHILD"
			# 3: the run's result was FULL, which it may not have been able to keep in $RUNDIR/last.
			# The next run compares with LAST when that file says nothing: no line every run while
			# /tmp stays full, and a line once a run gets further.
			if [ $? = 3 ]; then LAST=$FULL; else LAST=''; fi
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
