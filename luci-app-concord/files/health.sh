#!/bin/sh
set -eu

unavailable() {
    printf '%s\n' '{"state":"runtime-unavailable"}'
    exit
}

runtime=${CONCORD_RUNTIME:-/var/run/concord}
restart_marker=$runtime/upgrade-restart
socket=$runtime/health/status.sock

listener_health() {
    curl --noproxy '*' --silent --fail --max-time 1 --unix-socket "$socket" "http://localhost/health${1:-}"
}

if [ "${1:-}" = --wait-proxy ]; then
    dns4=$2 dns6=$3 tun=${4:-0}
    activation_health() {
        curl --noproxy '*' --silent --fail --max-time 1 --unix-socket "$socket" --get \
            --data-urlencode activation=1 \
            --data-urlencode "proxy4=${CONCORD_PROXY4:-0}" \
            --data-urlencode "proxy6=${CONCORD_PROXY6:-0}" \
            --data-urlencode "redirPort=${CONCORD_REDIR_PORT:-}" \
            --data-urlencode "redirName=${CONCORD_REDIR_NAME:-}" \
            --data-urlencode "tproxyPort=${CONCORD_TPROXY_PORT:-}" \
            --data-urlencode "tproxyName=${CONCORD_TPROXY_NAME:-}" \
            --data-urlencode "tproxyTcp=${CONCORD_TPROXY_TCP:-0}" \
            --data-urlencode "tproxyUdp=${CONCORD_TPROXY_UDP:-0}" \
            http://localhost/health
    }
    attempt=1
    while [ "$attempt" -le 30 ]; do
        if state=$(activation_health) &&
            [ "$(printf '%s' "$state" | jsonfilter -e '@.currentProfile')" = true ] &&
            { [ "$tun" != 1 ] || [ "$(printf '%s' "$state" | jsonfilter -e '@.tunReady')" = true ]; } &&
            { [ "$dns4" != 1 ] || [ "$(printf '%s' "$state" | jsonfilter -e '@.dnsRedirectV4')" = true ]; } &&
            { [ "$dns6" != 1 ] || [ "$(printf '%s' "$state" | jsonfilter -e '@.dnsRedirectV6')" = true ]; } &&
            { [ -z "${CONCORD_REDIR_PORT:-}" ] || [ "$(printf '%s' "$state" | jsonfilter -e '@.redirectReady')" = true ]; } &&
            { [ -z "${CONCORD_TPROXY_PORT:-}" ] || [ "$(printf '%s' "$state" | jsonfilter -e '@.tproxyReady')" = true ]; }; then
            printf '%s' "$state" | jsonfilter -e '@.fakeIp6Range'
            exit $?
        fi
        [ "$attempt" = 30 ] || sleep 1
        attempt=$((attempt + 1))
    done
    exit 1
fi

process_identity() {
    case "$1" in ''|*[!0-9]*) return 1;; esac
    # Strip the command name, which can contain spaces and parentheses.
    start=$(awk '{sub(/^.*\) /, ""); if (NF >= 20) print $20}' "/proc/$1/stat" 2>/dev/null)
    case "$start" in ''|*[!0-9]*) return 1;; esac
    printf '%s:%s\n' "$1" "$start"
}

if [ "${1:-}" = --record-upgrade ]; then
    service=$(ubus -t 3 call service list '{"name":"concord"}') || exit 1
    instance='@.concord.instances.concord'
    if [ "$(printf '%s' "$service" | jsonfilter -e "$instance.running")" = true ]; then
        pid=$(printf '%s' "$service" | jsonfilter -e "$instance.pid")
        identity=$(process_identity "$pid") || exit 0
        umask 077
        mkdir -p "$runtime"
        temp=$(mktemp "$runtime/upgrade-restart.XXXXXX")
        trap 'rm -f "$temp"' EXIT
        printf '%s\n' "$identity" > "$temp"
        mv -f "$temp" "$restart_marker"
        printf '%s\n' "$pid"
    fi
    exit 0
fi

if [ -r "$restart_marker" ] &&
    identity=$(process_identity "${1:-}") &&
    [ "$identity" = "$(cat "$restart_marker")" ]; then
    printf '%s\n' '{"state":"upgrade-restart-required"}'
    exit 0
fi

listeners=$(listener_health) || unavailable
case "$(printf '%s' "$listeners" | jsonfilter -e '@.serviceFault')" in
    true) printf '%s\n' '{"state":"listener-unavailable"}'; exit ;;
    false) ;;
    *) unavailable ;;
esac
providers=$(curl --noproxy '*' --silent --fail --max-time 2 --unix-socket "$socket" \
    http://localhost/providers/rules) || unavailable
printf '%s' "$providers" | jsonfilter -e '@.providers' >/dev/null || unavailable
pending=$(printf '%s' "$providers" | jsonfilter -e '@.providers.*.updatedAt' |
    awk '/^0001-01-01/ { n++ } END { print n+0 }')
if [ "$pending" -gt 0 ]; then
    printf '{"state":"rules-pending","pending":%s}\n' "$pending"
else
    printf '%s\n' '{"state":"ready"}'
fi
