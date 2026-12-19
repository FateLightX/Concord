#!/bin/sh
set -eu
umask 077
config_dir=${UCI_CONFIG_DIR:-/etc/config}
[ -f "$config_dir/concord" ] || exit 0
cd "$config_dir"
exec 9<.
flock -x 9

CONCORD_UCI_DIR=$(pwd -P) ucode - <<'UCODE'
import { open } from 'fs';
import { cursor, error } from 'uci';

const dir = getenv('CONCORD_UCI_DIR');
const config = cursor(dir, null, '');
// An absolute filename keeps this commit out of the shared UCI delta files.
if (!config.load(dir + '/concord'))
    die('Concord: could not read the saved configuration: ' + error() + '\n');
const anonymous = [], counts = {};
config.foreach('concord', null, function(section) {
    const id = section['.name'];
    counts[id] = (counts[id] ?? 0) + 1;
    if (section['.type'] == 'subscription' && section['.anonymous'])
        push(anonymous, id);
});

// Preserve the selected profile, cached YAML and pending transaction keys.
for (let id in anonymous) {
    if (counts[id] != 1 || !config.rename('concord', id, id))
        die('Concord: could not fix the subscription section ID.\n');
}

const previousDashboard = config.get('concord', 'mixin', 'ui_url');
const migrateDashboard = index([
    'https://github.com/Starfie1d1272/zashboard/releases/latest/download/dist-no-fonts.zip',
    'https://github.com/Zephyruso/zashboard/releases/latest/download/dist-cdn-fonts.zip',
    'https://github.com/Zephyruso/zashboard/releases/latest/download/dist.zip',
], previousDashboard) >= 0;
if (migrateDashboard && !config.set('concord', 'mixin', 'ui_url',
    'https://github.com/Starfie1d1272/zashboard/releases/latest/download/dist.zip'))
    die('Concord: could not migrate the Zashboard URL: ' + error() + '\n');

const initialize = config.get('concord', 'config', 'init') == '1';
if (initialize) {
    const random = open('/dev/urandom', 'r');
    const bytes = random?.read(56);
    if (length(bytes) != 56)
        die('Concord: could not generate initialization credentials.\n');
    random.close();

    if (!config.set('concord', 'mixin', 'api_secret', hexenc(substr(bytes, 0, 32))) ||
        !config.set('concord', '@authentication[0]', 'password', hexenc(substr(bytes, 32, 24))) ||
        !config.delete('concord', 'config', 'init'))
        die('Concord: could not initialize credentials: ' + error() + '\n');
}
if ((initialize || migrateDashboard || length(anonymous)) && !config.commit('concord'))
    die('Concord: could not commit initialization: ' + error() + '\n');
UCODE
