#!/bin/sh
# Run the real background handler with an isolated journal and no host networking.
set -eu
handler=${1:-files/hotplug-net.sh}
IPKG_INSTROOT=$(mktemp -d)
export IPKG_INSTROOT ACTION=add INTERFACE=tun0
trap 'rm -rf "$IPKG_INSTROOT"' EXIT
mkdir -p "$IPKG_INSTROOT/lib" "$IPKG_INSTROOT/etc/concord/scripts"
touch "$IPKG_INSTROOT/lib/functions.sh" "$IPKG_INSTROOT/started.flag" "$IPKG_INSTROOT/hijack-owned"
echo tun0 > "$IPKG_INSTROOT/tun-device"
cat > "$IPKG_INSTROOT/etc/concord/scripts/include.sh" <<'MOCK'
TEMP_DIR=$IPKG_INSTROOT
STARTED_FLAG_PATH=$TEMP_DIR/started.flag
config_load() { :; }
config_get() { tun_timeout=$timeout; tun_interval=$interval; }
log() { echo "$2" >> "$TEMP_DIR/log"; }
flock() { :; }
sleep() { echo "wait $1" >> "$TEMP_DIR/events"; touch "$TEMP_DIR/up"; }
jsonfilter() { grep -q UP; }
ip() {
	case "$2 $3" in
		"link show")
			echo check >> "$TEMP_DIR/events"
			[ -f "$TEMP_DIR/up" ] && echo UP ;;
		"rule show")
			[ "$*" = "$family rule show pref 1025 fwmark 0x81/0xFF table 81" ] || return 1
			echo "$rule" ;;
		"route show")
			[ "$*" = "$family route show table 81 exact default" ] || return 1
			case "$existing" in
				Error:*) echo "$existing" >&2; return 2 ;;
			esac
			echo "$existing" ;;
		*) echo "$*" >> "$TEMP_DIR/events" ;;
	esac
}
MOCK

check() {
	export family=$1 timeout=$2 interval=$3 rule=$4 existing=$5
	printf 'route\t%s\tunicast\ttun0\t81\nrule\t%s\t1025\t0x81/0xFF\t81\n' "$family" "$family" > "$IPKG_INSTROOT/hijack-entries"
	rm -f "$IPKG_INSTROOT/up" "$IPKG_INSTROOT/log"
	[ "$6" = down ] || touch "$IPKG_INSTROOT/up"
	: > "$IPKG_INSTROOT/events"
	sh -c 'trap "wait" EXIT; . "$1"' sh "$handler"
	actual=$(tr '\n' ' ' < "$IPKG_INSTROOT/events")
	[ "$actual" = "$7 " ] || { echo "FAIL $8: $actual" >&2; exit 1; }
	echo "PASS $8"
}

own='1025: from all fwmark 0x81/0xff lookup 81'
add='route add unicast default dev tun0 table 81'
check -4 1 1 "$own" '' down "check wait 1 check -4 $add" 'UP at deadline'
check -6 2 5 "$own" '' down "check wait 2 check -6 $add" 'IPv6 and capped sleep'
check -4 0 1 "$own" '' down check 'zero timeout checks only once'
grep -q Timeout "$IPKG_INSTROOT/log"
check -4 0 1 "$own" '' up "check -4 $add" 'zero timeout still restores an online device'
check -4 1 1 '999: from all fwmark 0x81/0xff lookup 81' '' up check 'foreign priority'
check -4 1 1 '1025: from all fwmark 0x80/0xff lookup 81' '' up check 'foreign mark'
check -4 1 1 "$own" 'default dev wan' up check 'preserve foreign default'
check -4 1 1 "$own" 'default dev tun0' up check 'idempotent duplicate event'
check -4 1 1 "$own" 'Error: ipv4: FIB table does not exist.' up "check -4 $add" 'recreate missing table'
check -4 1 1 "$own" 'Error: Permission denied' up check 'do not modify an unreadable table'
