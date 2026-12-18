#!/bin/sh
set -eu

[ -z "${IPKG_INSTROOT:-}" ] || exit 0
[ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0

upgrade_pid=''
upgrade_status=0
if [ "${CONCORD_PACKAGE_UPGRADE:-0}" = 1 ]; then
    if ! upgrade_pid=$(/etc/concord/scripts/health.sh --record-upgrade); then
        upgrade_status=1
        echo 'Unable to check whether Concord needs a restart after upgrade.' >&2
    fi
fi

/etc/concord/scripts/first-boot.sh
/etc/concord/scripts/firewall-register.sh
/etc/concord/scripts/cn-bypass.sh migrate ||
    echo 'Could not migrate the mainland IP update schedule. Re-save it in LuCI.' >&2
/etc/init.d/concord enable
if [ -x /etc/init.d/ucitrack ] && ubus -t 2 list service | grep -qx service; then
    /etc/init.d/ucitrack reload
fi
if [ -n "$upgrade_pid" ] && ! /etc/init.d/concord reload after-upgrade "$upgrade_pid"; then
    upgrade_status=1
    echo 'Concord could not restart after upgrade. Check the service logs.' >&2
fi
rm -f /tmp/luci-indexcache /tmp/luci-indexcache.*
rm -rf /tmp/luci-modulecache/

# An offline image or router with rpcd disabled loads the installed module at boot.
if ! ubus -t 2 list session 2>/dev/null | grep -qx session; then
    exit "$upgrade_status"
fi

wait_for_luci() {
    for attempt in 1 2 3 4 5; do
        if ubus -t 2 call luci.concord version >/dev/null 2>&1 &&
            ubus -t 2 -v list luci.concord | grep -q '"get_identifiers"'; then
            return 0
        fi
        sleep 1
    done
    return 1
}

/etc/init.d/rpcd reload 2>/dev/null || :
if wait_for_luci; then
    exit "$upgrade_status"
fi

/etc/init.d/rpcd restart
if ! wait_for_luci; then
    echo "Concord was installed, but LuCI could not register its RPC module." >&2
    exit 1
fi
exit "$upgrade_status"
