'use strict';
'require baseclass';
'require uci';

function subscriptionSectionName() {
    let id;
    do {
        const random = crypto.getRandomValues(new Uint8Array(12));
        id = 'sub_' + Array.from(random, (byte) => byte.toString(16).padStart(2, '0')).join('');
    } while (uci.get('concord', id) != null);
    return id;
}

function formatShortStamp(raw, full) {
    if (!raw) return '';
    const value = String(raw).trim();
    const numeric = Number(value);
    const zoned = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:?\d{2})$/.test(value);
    const date = zoned ? new Date(value) : (numeric > 1000000000
        ? new Date(numeric * (numeric < 10000000000 ? 1000 : 1)) : null);
    if (date && Number.isFinite(date.getTime())) {
        const pad = (part) => String(part).padStart(2, '0');
        const short = pad(date.getMonth() + 1) + '-' + pad(date.getDate()) + ' ' +
            pad(date.getHours()) + ':' + pad(date.getMinutes());
        return full ? date.getFullYear() + '-' + short + ':' + pad(date.getSeconds()) : short;
    }
    const match = value.match(/(\d{4})[-/](\d{2})[-/](\d{2})[ T](\d{2}:\d{2})/);
    if (!full && match) return match[2] + '-' + match[3] + ' ' + match[4];
    return value;
}

function loadTailscalePanel(panel) {
    return L.require('tools.concord-tailscale').then(function (tailscale) {
        if (panel.isConnected) panel.replaceChildren(tailscale.render());
    }).catch(function () {
        panel.textContent = _('Could not load Tailscale settings. Reload the page to retry.');
    });
}

return baseclass.extend({
    subscriptionSectionName: subscriptionSectionName,
    formatShortStamp: formatShortStamp,
    loadTailscalePanel: loadTailscalePanel
});
