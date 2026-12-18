#!/bin/sh

# The core recreates the TUN device when restarted/reloaded or respawned by procd.
# The kernel removes routes bound to the device when it disappears, so restore them.

[ "$ACTION" = "add" ] || exit 0

. "$IPKG_INSTROOT/lib/functions.sh"
. "$IPKG_INSTROOT/etc/concord/scripts/include.sh"

[ -f "$STARTED_FLAG_PATH" ] &&
	[ -f "$TEMP_DIR/hijack-owned" ] &&
	[ -f "$TEMP_DIR/tun-device" ] &&
	[ -f "$TEMP_DIR/hijack-entries" ] || exit 0

tun_device=$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)
[ -n "$tun_device" ] && [ "$INTERFACE" = "$tun_device" ] || exit 0

has_tun_route() {
	local kind family route_type device table
	while IFS="$(printf '\t')" read -r kind family route_type device table; do
		case "$kind:$family:$route_type" in
			route:-4:unicast|route:-6:unicast)
				if [ "$device" = "$tun_device" ] && [ -n "$table" ]; then
					return 0
				fi
				;;
		esac
	done < "$TEMP_DIR/hijack-entries"
	return 1
}

has_tun_route 2>/dev/null || exit 0

has_tun_rule() {
	local kind family pref mark table value mask rules
	while IFS="$(printf '\t')" read -r kind family pref mark table; do
		[ "$kind" = rule ] && [ "$family" = "$1" ] && [ "$table" = "$2" ] || continue
		value=$(printf '%#x' "${mark%/*}") && mask=$(printf '%#x' "${mark#*/}") || continue
		[ "$mask" = 0xffffffff ] || value="$value/$mask"
		rules=$(ip "$family" rule show pref "$pref" fwmark "$mark" table "$table" 2>/dev/null) || continue
		printf '%s\n' "$rules" | awk -v pref="$pref" -v mark="$value" '
			NF == 7 && $1 == pref ":" && $2 == "from" && $3 == "all" &&
				$4 == "fwmark" && $5 == mark && $6 == "lookup" { found = 1 }
			END { exit !found }
		' && return 0
	done < "$TEMP_DIR/hijack-entries"
	return 1
}

config_load concord
config_get tun_timeout "proxy" "tun_timeout" 30
config_get tun_interval "proxy" "tun_interval" 1
tun_timeout=$(printf '%s' "$tun_timeout" | sed 's/^0*//')
tun_timeout=${tun_timeout:-0}
tun_interval=$(printf '%s' "$tun_interval" | sed 's/^0*//')
case "$tun_timeout" in
	''|*[!0-9]*) tun_timeout=30 ;;
esac
[ "$tun_timeout" -ge 0 ] 2>/dev/null || tun_timeout=30
case "$tun_interval" in
	''|*[!0-9]*) tun_interval=1 ;;
esac
[ "$tun_interval" -gt 0 ] 2>/dev/null || tun_interval=1

(
	while :; do
		[ -f "$STARTED_FLAG_PATH" ] &&
			[ -f "$TEMP_DIR/hijack-owned" ] &&
			[ -f "$TEMP_DIR/hijack-entries" ] &&
			[ "$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)" = "$tun_device" ] || exit 0
		if ip -j link show dev "$tun_device" 2>/dev/null | jsonfilter -q -e "@[@['flags'][@='UP']]" > /dev/null 2>&1; then
			exec 9>>"$TEMP_DIR/fw4-include.lock" || exit 1
			flock -x 9 || exit 1
			[ -f "$STARTED_FLAG_PATH" ] &&
				[ -f "$TEMP_DIR/hijack-owned" ] &&
				[ -f "$TEMP_DIR/hijack-entries" ] &&
				[ "$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)" = "$tun_device" ] || exit 0
			restored=0
			failed=0
			while IFS="$(printf '\t')" read -r kind family route_type device table; do
				case "$kind:$family:$route_type" in
					route:-4:unicast|route:-6:unicast)
						[ "$device" = "$tun_device" ] && [ -n "$table" ] || continue
						has_tun_rule "$family" "$table" || continue
						# Shared tables may have acquired a default while the device was gone.
						if ! defaults=$(LC_ALL=C ip "$family" route show table "$table" exact default 2>&1); then
							case "$defaults" in
								*"FIB table does not exist"*|*"No such file or directory"*) defaults= ;;
								*) failed=1; continue ;;
							esac
						fi
						[ -z "$defaults" ] || continue
						if ip "$family" route add unicast default dev "$tun_device" table "$table" > /dev/null 2>&1; then
							restored=1
						else
							failed=1
						fi
						;;
				esac
			done < "$TEMP_DIR/hijack-entries"
			if [ "$failed" = 1 ]; then
				log "Proxy" "TUN device is recreated, failed to restore routes."
			elif [ "$restored" = 1 ]; then
				log "Proxy" "TUN device is recreated, routes restored."
			fi
			exit 0
		fi
		[ "$tun_timeout" -gt 0 ] || break
		wait_interval="$tun_interval"
		[ "$wait_interval" -le "$tun_timeout" ] || wait_interval="$tun_timeout"
		sleep "$wait_interval" || exit 1
		tun_timeout=$((tun_timeout - wait_interval))
	done
	if [ -f "$STARTED_FLAG_PATH" ] &&
		[ -f "$TEMP_DIR/hijack-owned" ] &&
		[ "$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)" = "$tun_device" ]; then
		log "Proxy" "Timeout, TUN device is not online, routes not restored."
	fi
) < /dev/null > /dev/null 2>&1 &

exit 0
