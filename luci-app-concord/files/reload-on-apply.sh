#!/bin/sh
set -eu

[ "$(uci -q get concord.config.enabled || :)" = 1 ] || exit 0

# A registered instance already receives config.change through its own trigger.
service=$(ubus -t 3 call service list '{"name":"concord","verbose":true}')
trigger=$(printf '%s' "$service" | jsonfilter -e '@.concord.triggers[0][0]' || :)
[ "$trigger" != config.change ] || exit 0

exec /etc/init.d/concord reload
