#!/bin/sh
set -eu
umask 077
core_dir=${CONCORD_CORE_DIR:-/usr/libexec/concord}
runtime=${CONCORD_RUNTIME:-/var/run/concord}
if [ "${1:-}" = -v ]; then
    printf 'Concord %s\n' "$(cat "$core_dir/core-version")"
    exit
fi
revision=$(cat "$core_dir/core-revision")
matches_revision() {
    printf '%s  %s\n' "$revision" "$1" | sha256sum -c - >/dev/null 2>&1
}
core_bin="$core_dir/concord"
if [ -e "$core_bin" ]; then
    if [ ! -x "$core_bin" ] || ! matches_revision "$core_bin"; then
        echo 'Installed Concord executable failed verification.' >&2
        exit 1
    fi
else
    core_bin="$runtime/concord"
    mkdir -p "$runtime"
    exec 9>"$runtime/core.lock"
    flock -x 9
    if [ ! -x "$core_bin" ] || ! matches_revision "$core_bin"; then
        tmp=$(mktemp "$runtime/core.XXXXXX")
        if gzip -dc "$core_dir/concord.gz" > "$tmp" && matches_revision "$tmp" && chmod 700 "$tmp"; then
            mv -f "$tmp" "$core_bin"
        else
            rm -f "$tmp"
            exit 1
        fi
    fi
    flock -u 9
    exec 9>&-
fi

[ "${1:-}" = -d ] && [ "$#" -ge 2 ] || exit 2
run=$2
shift 2
profile="$run/config.yaml"
core_home="$run/core"
core_profile="$core_home/config.yaml"
controller_profile="$run/controller.json"

seed_geodata() {
    local home="$1" seed_dir target_name expected actual temp
    seed_dir=${CONCORD_GEODATA_DIR:-/usr/share/concord/geodata}
    [ -d "$seed_dir" ] || return 0
    mkdir -p "$home" || return 1
    for target_name in GeoSite.dat geoip.metadb ASN.mmdb; do
        [ -s "$home/$target_name" ] && continue
        [ -s "$seed_dir/$target_name" ] || return 1
        expected=$(awk -v f="$target_name" '$2 == f { print $1; exit }' "$seed_dir/SHA256SUMS")
        [ "${#expected}" = 64 ] || return 1
        case "$expected" in *[!a-fA-F0-9]*) return 1 ;; esac
        actual=$(sha256sum "$seed_dir/$target_name" | awk '{ print $1 }')
        [ "$actual" = "$expected" ] || return 1
        temp=$(mktemp "$home/.geodata.XXXXXX") || return 1
        if cp "$seed_dir/$target_name" "$temp" &&
            [ "$(sha256sum "$temp" | awk '{ print $1 }')" = "$expected" ]; then
            chmod 600 "$temp" && mv -f "$temp" "$home/$target_name" || {
                rm -f "$temp"
                return 1
            }
        else
            rm -f "$temp"
            return 1
        fi
    done
}

if [ "${1:-}" = --prepare ]; then
    [ "$#" -le 2 ] || exit 2
    profile=${2:-$profile}
    mkdir -p "$core_home/providers/rule" "$core_home/providers/proxy"
    seed_geodata "${CONCORD_PUBLISHED_RUN:-$run}/core" || { echo 'Could not seed verified Concord GeoX data.' >&2; exit 1; }
    config=$(mktemp "$run/core-config.XXXXXX")
    controller=$(mktemp "$run/controller.XXXXXX")
    trap 'rm -f "$config" "$controller"' EXIT
    CONCORD_RUN="${CONCORD_PUBLISHED_RUN:-$run}" \
        CONCORD_DASHBOARD_ROOT="${CONCORD_DASHBOARD_ROOT:-/usr/share/concord/dashboard}" yq -M -o=json '{
        "Listen": (."external-controller" // ""),
        "TLSListen": (."external-controller-tls" // ""),
        "Certificate": (.tls.certificate // ""),
        "Key": (.tls."private-key" // ""),
        "Secret": (.secret // ""),
        "DashboardURL": (."external-ui-url" // ""),
        "DashboardName": (."external-ui-name" // ""),
        "DashboardRoot": strenv(CONCORD_DASHBOARD_ROOT),
        "Home": strenv(CONCORD_RUN),
        "StoreSelected": (.profile."store-selected" // false)
    }' "$profile" > "$controller"
    yq -M '
        del(."external-ui", ."external-ui-url", ."external-ui-name", ."external-controller-tls", .tun."auto-redirect")
        | del(."nikkic-proxy-tcp-ipv6-prefer")
    ' "$profile" > "$config"
    if [ "${CONCORD_PROXY_TCP_IPV6_PREFER:-0}" = 1 ]; then
        yq -M -i '."nikkic-proxy-tcp-ipv6-prefer" = true' "$config"
    fi
    if [ -n "$(jsonfilter -i "$controller" -e '@.TLSListen')" ]; then
        yq -M -i 'del(.tls.certificate, .tls."private-key")' "$config"
    fi
    has_tun=$(yq -M -r 'has("tun")' "$config")
    if [ "$has_tun" = true ]; then
        yq -M -i '.tun."auto-route" = false' "$config"
    fi
    if [ "${CONCORD_PARALLEL:-0}" = 1 ]; then
        yq -M -i 'del(.tun, ."redir-port", ."tproxy-port")' "$config"
        if [ "$(yq -M -r 'has("listeners") and (.listeners | tag == "!!seq")' "$config")" = true ]; then
            yq -M -i '.listeners |= map(select(.type != "redir" and .type != "tproxy" and .type != "tun"))' "$config"
        fi
        listen=$(yq -M -r '.dns.listen // ""' "$config")
        case "$listen" in
            '[::]:'*|0.0.0.0:*|:*)
                CONCORD_DNS_LISTEN="127.0.0.1:${listen##*:}" yq -M -i '.dns.listen = strenv(CONCORD_DNS_LISTEN)' "$config"
                ;;
        esac
    fi
    if ! controller_error=$("$core_bin" --check-openwrt-controller "$controller" 2>&1); then
        printf '%s\n' "$controller_error" >&2
        CONCORD_CONFIG_ERROR="$controller_error" yq -n -o=json '{"error": strenv(CONCORD_CONFIG_ERROR)}' > "$run/config-check.json"
        exit 1
    fi
    check_status=0
    check_home="${CONCORD_PUBLISHED_RUN:-$run}/core"
    "$core_bin" -t -c "$config" --home "$check_home" > "$run/config-check.json" || check_status=$?
    if [ "$check_status" = 0 ]; then
        dns_warning=$(yq -M -r '
            (.dns.enable == true) and ((.dns.fallback | length) > 0) and
            ((.dns."fallback-filter".geoip == null) or
                (.dns."fallback-filter".geoip == true and .dns."fallback-filter"."geoip-code" == null))
        ' "$config")
        if [ "$dns_warning" = true ]; then
            yq -p=json -o=json -I=0 -i '.warnings += [{
                "level": "warning", "code": "mihomo_default_differs", "path": "dns.fallback-filter",
                "message": "Set geoip and geoip-code explicitly. Mihomo defaults to geoip: true and geoip-code: CN. Concord needs a working MMDB to use this filter."
            }]' "$run/config-check.json"
        fi
    fi
    cat "$run/config-check.json"
    [ "$check_status" = 0 ] || exit "$check_status"
    mv -f "$config" "$core_profile"
    mv -f "$controller" "$controller_profile"
    exit
fi
# The core owns its working config under core/. Reloads read the published snapshot.
if [ -r "$run/.profile/core/config.yaml" ]; then
    core_profile="$run/.profile/core/config.yaml"
fi
seed_geodata "$core_home" || { echo 'Could not seed verified Concord GeoX data.' >&2; exit 1; }
if [ "${1:-}" = -t ]; then
    exec "$core_bin" -t -c "$core_profile" --home "$core_home"
fi
[ "$#" = 0 ] || exit 2
set -- run -d "$core_home" -c "$core_profile"
if [ -r "$controller_profile" ] &&
    [ "$(jsonfilter -i "$controller_profile" -e '@.StoreSelected')" = true ]; then
    set -- "$@" --selections-file "$run/selections.json"
fi
if [ "$core_bin" != "$runtime/concord" ]; then
    rm -f "$runtime/concord"
fi
export CONCORD_TSNET_EXPLICIT=1
unset CONCORD_TSNET_LIB CONCORD_TSNET_PRELOADED
# These names are part of the upstream core binary interface.
export NIKKIC_CONTROLLER_CONFIG="$controller_profile"
mkdir -p "$runtime/health"
chmod 700 "$runtime/health"
export NIKKIC_STATUS_SOCKET="$runtime/health/status.sock"
if [ -f "${CONCORD_TSNET_DIR:-/etc/concord/tsnet}/enabled" ] &&
    tsnet_lib=$("$(dirname "$0")/tailscale.sh" path); then
    export CONCORD_TSNET_LIB="$tsnet_lib" CONCORD_TSNET_PRELOADED=1
    LD_PRELOAD="$tsnet_lib" exec "$core_bin" "$@"
fi
exec "$core_bin" "$@"
