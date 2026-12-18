# Both callers hold Concord's crontab lock before publishing.
concord_save_crontab() (
    local tab="$1" work="$2"
    if { [ ! -f "$tab" ] && [ ! -s "$work/next" ]; } ||
        cmp -s "$work/next" "$tab"; then
        return 0
    fi
    if [ -f "$tab" ]; then cp -p "$tab" "$work/previous" || return 1; fi
    trap '' HUP INT TERM
    mv -f "$work/next" "$tab" || return 1
    # BusyBox crond consumes usernames from this file at its next wake-up.
    if printf '%s\n' "${tab##*/}" >> "${tab%/*}/cron.update"; then
        return 0
    fi
    if [ -f "$work/previous" ]; then
        mv -f "$work/previous" "$tab" || return 1
    else
        rm -f "$tab" || return 1
    fi
    return 1
)

concord_service_crontab() (
    umask 077
    local tab=${CONCORD_CRONTAB:-/etc/crontabs/root} work
    exec 6>>"${CONCORD_CRON_LOCK:-/var/lock/concord-cron.lock}" || return 1
    flock -x 6 || return 1
    mkdir -p "${tab%/*}" || return 1
    work=$(mktemp -d "${tab%/*}/.concord-cron.XXXXXX") || return 1
    trap 'rm -rf "$work"' EXIT
    trap 'exit 1' HUP INT TERM
    : > "$work/next" || return 1
    if [ -f "$tab" ]; then
        sed '/#concord scheduled restart$/d; /#concord log scheduled clear$/d' "$tab" > "$work/next" || return 1
    fi
    if [ "${1:-0}" = 1 ] && [ -n "${2:-}" ]; then
        printf '%s /etc/init.d/concord scheduled_restart #concord scheduled restart\n' "$2" >> "$work/next" || return 1
    fi
    if [ "${3:-0}" = 1 ] && [ -n "${4:-}" ]; then
        printf '%s /etc/init.d/concord clear_logs #concord log scheduled clear\n' "$4" >> "$work/next" || return 1
    fi
    concord_save_crontab "$tab" "$work"
)
