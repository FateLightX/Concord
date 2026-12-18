#!/bin/sh
set -eu
umask 077
core_dir=${CONCORD_CORE_DIR:-/usr/libexec/concord}
store=${CONCORD_TSNET_DIR:-/etc/concord/tsnet}
service=${CONCORD_TSNET_INIT:-/etc/init.d/concord}
download_prefix=${CONCORD_TSNET_DOWNLOAD_PREFIX:-https://github.com/FateLightX/Concord/releases/download/}
state="$store/action"
pending="$store/pending-restart"
lock="$store/lock"

read_manifest() {
    IFS=' ' read -r tag cpu sha size extra < "$core_dir/tsnet-manifest" || return 1
    [ -z "$extra" ] || return 1
    printf '%s\n' "$tag" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+(-r[0-9]+)?$' || return 1
    case "$cpu" in aarch64|x86_64) ;; *) return 1 ;; esac
    [ "${#sha}" = 64 ] || return 1
    case "$sha" in *[!a-f0-9]*) return 1 ;; esac
    case "$size" in ''|*[!0-9]*) return 1 ;; esac
    [ "$size" -gt 0 ] && [ "$size" -le 67108864 ] || return 1
    asset="libconcord_tsnet-$cpu-$sha.so"
    library="$store/$asset"
}

available() { [ -r "$core_dir/tsnet-manifest" ] && read_manifest; }
installed() { [ -f "$library" ] && [ ! -L "$library" ] && [ -O "$library" ] && [ -s "$library" ]; }
enabled() { [ -f "$store/enabled" ]; }

verified() {
    [ "$(wc -c < "$1")" -eq "$size" ] &&
        printf '%s  %s\n' "$sha" "$1" | sha256sum -c - >/dev/null 2>&1
}

status() {
    local supported=false present=false on=false action_state=idle state_sha=''
    if available; then
        supported=true
        if [ -f "$state" ]; then
            IFS=' ' read -r state_sha action_state < "$state" || :
            if [ "$state_sha" != "$sha" ]; then action_state=idle; fi
        fi
        case "$action_state" in
            downloading|applying)
                if (exec 8<"$lock" && flock -n 8) 2>/dev/null; then
                    IFS=' ' read -r state_sha action_state < "$state" || :
                    case "$action_state" in downloading|applying) action_state=interrupted ;; esac
                fi
                ;;
            idle|download_failed|verification_failed|restart_failed|storage_failed|not_installed|upgrade_busy|insufficient_space) ;;
            *) action_state=idle ;;
        esac
        case "$action_state" in
            downloading|applying) ;;
            *)
                if installed; then
                    if verified "$library"; then
                        present=true
                    elif [ "$action_state" = idle ]; then
                        action_state=verification_failed
                    fi
                fi
                ;;
        esac
    fi
    if enabled; then on=true; fi
    printf '{"supported":%s,"installed":%s,"enabled":%s,"state":"%s"}\n' "$supported" "$present" "$on" "$action_state"
}

set_state() {
    printf '%s %s\n' "$sha" "$1" > "$state.next" && mv -f "$state.next" "$state"
}

service_pid() {
    ubus -t 3 call service list '{"name":"concord"}' 2>/dev/null |
        jsonfilter -e '@.concord.instances.concord.pid' 2>/dev/null || :
}

write_enabled() {
    case "$1" in
        enable) : > "$store/enabled.next" && mv -f "$store/enabled.next" "$store/enabled" ;;
        disable) rm -f "$store/enabled" ;;
    esac
}

install_library() (
    local temp free
    free=$(df -k "$store" | awk 'NR == 2 { print $4 }')
    case "$free" in ''|*[!0-9]*) set_state storage_failed; return 1 ;; esac
    if [ "$free" -lt "$(( (size + 1023) / 1024 + 1024 ))" ]; then
        set_state insufficient_space
        return 1
    fi
    temp=$(mktemp "$store/.download.XXXXXX") || { set_state storage_failed; return 1; }
    trap 'rm -f "$temp"' EXIT
    if ! curl --silent --show-error --fail --location --proto '=https' --proto-redir '=https' \
        --connect-timeout 10 --max-time 120 --max-filesize "$size" \
        "$download_prefix$tag/$asset" -o "$temp"; then
        set_state download_failed
        return 1
    fi
    if ! verified "$temp"; then
        set_state verification_failed
        return 1
    fi
    if enabled && "$service" running concord; then
        # Remember the restart before publishing, so Retry also recovers an interrupted apply.
        if ! { printf '%s\n' "$sha" > "$pending.next" && mv -f "$pending.next" "$pending"; }; then
            set_state storage_failed
            return 1
        fi
    fi
    if ! mv -f "$temp" "$library"; then
        set_state storage_failed
        return 1
    fi
)

download() {
    local pending_sha='' old old_sha
    if ! { installed && verified "$library"; }; then
        install_library || return 1
    fi
    if [ -f "$pending" ]; then
        IFS= read -r pending_sha < "$pending" || :
        if [ "$pending_sha" = "$sha" ] && enabled; then
            local action=start
            if "$service" running concord; then action=restart; fi
            if ! "$service" "$action"; then
                set_state restart_failed
                return 1
            fi
        fi
        rm -f "$pending" || { set_state storage_failed; return 1; }
    fi
    for old in "$store"/libconcord_tsnet-"$cpu"-*.so; do
        [ "$old" != "$library" ] && [ -f "$old" ] && [ ! -L "$old" ] || continue
        old_sha=${old##*/libconcord_tsnet-$cpu-}
        old_sha=${old_sha%.so}
        case "$old_sha" in *[!a-f0-9]*) continue ;; esac
        [ "${#old_sha}" != 64 ] || rm -f "$old" || :
    done
}

apply_setting() {
    local previous=disable old_pid=''
    if enabled; then previous=enable; fi
    [ "$1" != "$previous" ] || return 0
    if [ "$1" = enable ] && ! { installed && verified "$library"; }; then
        set_state not_installed
        return 1
    fi
    if "$service" running concord; then
        old_pid=$(service_pid)
        case "$old_pid" in ''|*[!0-9]*) set_state restart_failed; return 1 ;; esac
    fi
    if ! write_enabled "$1"; then
        set_state storage_failed
        return 1
    fi
    if [ -n "$old_pid" ] && ! "$service" restart; then
        write_enabled "$previous" || { set_state storage_failed; return 1; }
        if [ "$(service_pid)" != "$old_pid" ]; then
            if "$service" running concord; then
                "$service" restart || :
            else
                "$service" start || :
            fi
        fi
        set_state restart_failed
        return 1
    fi
}

start_action() {
    available || { status; return; }
    mkdir -p "$store" || { printf '{"state":"storage_failed"}\n'; return; }
    exec 9>>"$lock" || { printf '{"state":"storage_failed"}\n'; return; }
    if flock -n 9; then
        local next=applying old_temp
        if ! { exec 7>>"${CONCORD_UPGRADE_LOCK:-/tmp/concord-upgrade.lock}.flock" && flock -n 7; }; then
            set_state upgrade_busy || :
            status
            return
        fi
        if [ "$1" = download ]; then next=downloading; fi
        for old_temp in "$store"/.download.??????; do
            [ ! -f "$old_temp" ] || rm -f "$old_temp"
        done
        if ! set_state "$next"; then
            printf '{"state":"storage_failed"}\n'
            return
        fi
        "$0" worker "$1" "$sha" </dev/null >/dev/null 2>&1 &
    fi
    exec 9>&-
    status
}

case "${1:-status}" in
    status) status ;;
    path) enabled && available && installed && verified "$library" && printf '%s\n' "$library" ;;
    download|enable|disable) start_action "$1" ;;
    worker)
        trap '' HUP
        available && [ "$sha" = "$3" ] || exit 1
        case "$2" in
            download) download || exit 1 ;;
            enable|disable) apply_setting "$2" || exit 1 ;;
            *) exit 2 ;;
        esac
        set_state idle
        ;;
    *) exit 2 ;;
esac
