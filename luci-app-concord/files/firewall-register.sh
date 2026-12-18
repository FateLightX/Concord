#!/bin/sh
set -eu

[ -z "${IPKG_INSTROOT:-}" ] || exit 0
[ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
config_dir=${UCI_CONFIG_DIR:-/etc/config}
[ -f "$config_dir/firewall" ] || exit 0
cd "$config_dir"
exec 9<.
flock -x 9

CONCORD_UCI_DIR=$(pwd -P) CONCORD_REMOVE_FIREWALL=${CONCORD_REMOVE_FIREWALL:-0} ucode - <<'UCODE'
import { cursor, error } from 'uci';

const dir = getenv('CONCORD_UCI_DIR');
const config = cursor(dir, null, '');
const staged = cursor(dir, null, '');
// Check pending ownership too, but commit only changes made to the file on disk.
if (!config.load(dir + '/firewall') || !staged.load('firewall'))
    die('Concord: could not load the firewall configuration: ' + error() + '\n');

const saved = config.get_all('firewall', 'concord');
const pending = staged.get_all('firewall', 'concord');
const path = '/etc/concord/scripts/firewall_include.sh';
const remove = getenv('CONCORD_REMOVE_FIREWALL') == '1';
function owned(section) {
    return section?.['.type'] == 'include' && section.path == path;
}
function complete(section) {
    return owned(section) && section.type == 'script' && section.fw4_compatible == '1';
}

if ((saved && !owned(saved)) || (pending && !owned(pending))) {
    if (remove)
        exit(0);
    die('Concord: firewall.concord is already used by another configuration.\n');
}

if (remove) {
    if (!saved)
        exit(0);
    if (!config.delete('firewall', 'concord'))
        die('Concord: could not remove the firewall include: ' + error() + '\n');
} else {
    if (complete(saved))
        exit(0);
    if ((!saved && !config.set('firewall', 'concord', 'include')) ||
        !config.set('firewall', 'concord', 'type', 'script') ||
        !config.set('firewall', 'concord', 'path', path) ||
        !config.set('firewall', 'concord', 'fw4_compatible', '1'))
        die('Concord: could not prepare the firewall include: ' + error() + '\n');
}

if (!config.commit('firewall'))
    die('Concord: could not commit the firewall configuration: ' + error() + '\n');
UCODE
