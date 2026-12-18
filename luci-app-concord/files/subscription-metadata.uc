'use strict';

import { cursor } from 'uci';

const section = ARGV[0], success = ARGV[1], updated = ARGV[2];
const config = cursor('/etc/config', null, '');
// The journal token is authoritative only after it reaches the committed file.
if (!config?.load('/etc/config/concord'))
    exit(1);
if (success == 'token') {
    print(config.get('concord', section, 'update_transaction') ?? '', '\n');
    exit(0);
}
if (config.get('concord', section) != 'subscription')
    exit(1);

if (success == '1') {
    const fields = [ 'expire', 'upload', 'download', 'total', 'used', 'avaliable' ];
    const old = config.get_all('concord', section);
    for (let field in fields) {
        if (old[field] != null && !config.delete('concord', section, field))
            exit(1);
    }
    for (let i = 4; i < length(ARGV); i += 2) {
        if (!config.set('concord', section, ARGV[i], ARGV[i + 1]))
            exit(1);
    }
    if (!config.set('concord', section, 'update', updated) ||
        !config.set('concord', section, 'update_transaction', ARGV[3]))
        exit(1);
}

exit(config.set('concord', section, 'success', success) && config.commit('concord') ? 0 : 1);
