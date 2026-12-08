#!/bin/sh
# Test stand-in for /bin/ubus inside an OpenWrt rootfs container, which has no ubusd.
# Answers from files in $UBUS_STUB (default /stub):
#   call <object> <method>  ->  <object>.<method>.json; <object>.<method>.rc sets the exit code
#                               (4 NOT_FOUND, 7 TIMEOUT as in ubus); no file -> exit 4;
#                               <object>.<method>.hang: no answer, exit 7 after the -t seconds
#   list <pattern>          ->  list.txt, one object per line; list.rc sets the exit code
#   delay (a file)          ->  every call and list first takes that many centiseconds (a busy
#                               wait: a slow router that does answer)
# Every call is appended to calls.log with its -t value, so a test can check what was asked.
dir=${UBUS_STUB:-/stub}
timeout=30
while [ $# -gt 0 ]; do
	case "$1" in
		-t) timeout=$2; shift 2 ;;
		-s) shift 2 ;;
		-S|-v) shift ;;
		*) break ;;
	esac
done
echo "$* (-t $timeout)" >> "$dir/calls.log"
if [ -e "$dir/delay" ]; then
	read -r up rest < /proc/uptime
	end=$((${up%.*}${up#*.} + $(cat "$dir/delay")))
	while read -r up rest < /proc/uptime && [ "${up%.*}${up#*.}" -lt "$end" ]; do :; done
fi
case "$1" in
	call)
		f="$dir/$2.$3"
		if [ -e "$f.hang" ]; then
			sleep "$timeout"
			echo "Command failed: Request timed out" >&2
			exit 7
		fi
		if [ -e "$f.rc" ]; then
			rc=$(cat "$f.rc")
			[ "$rc" = 7 ] && echo "Command failed: Request timed out" >&2
			exit "$rc"
		fi
		[ -e "$f.json" ] || { echo "Command failed: Not found" >&2; exit 4; }
		cat "$f.json"
		;;
	list)
		[ -e "$dir/list.rc" ] && exit "$(cat "$dir/list.rc")"
		[ -e "$dir/list.txt" ] && cat "$dir/list.txt"
		;;
	*) exit 2 ;;
esac
exit 0
