'use strict';
'require baseclass';
'require uci';
'require fs';
'require rpc';
'require request';

const callStatus = rpc.declare({
    object: 'luci.concord', method: 'status', expect: { '': {} }
});
const callAction = rpc.declare({
    object: 'luci.concord', method: 'action', params: ['action'], expect: { '': {} }
});
const callConfigWarnings = rpc.declare({
    object: 'luci.concord', method: 'config_warnings', expect: { '': {} }
});
const callCnBypassStatus = rpc.declare({
    object: 'luci.concord', method: 'cn_bypass_status', expect: { '': {} }
});
const callCnBypassSchedule = rpc.declare({
    object: 'luci.concord', method: 'cn_bypass_schedule', params: ['time'], expect: { '': {} }
});
const callCheckUpdate = rpc.declare({
    object: 'luci.concord', method: 'check_update', expect: { '': {} }
});
const callUpgradeStatus = rpc.declare({
    object: 'luci.concord', method: 'upgrade_status', expect: { '': {} }
});
const callUpgradeApp = rpc.declare({
    object: 'luci.concord', method: 'upgrade_app', params: ['tag'], expect: { '': {} }
});
const callOverview = rpc.declare({
    object: 'luci.concord', method: 'overview', params: ['flags'], expect: { '': {} }
});
const callProfileStats = rpc.declare({
    object: 'luci.concord', method: 'profile_stats', expect: { '': {} }
});
const callYamlDefaults = rpc.declare({
    object: 'luci.concord', method: 'yaml_defaults', params: ['profile'], expect: { '': {} }
});
const callDeleteProfile = rpc.declare({
    object: 'luci.concord', method: 'delete_profile', params: ['name'], expect: { '': {} }
});
const callEditorWrite = rpc.declare({
    object: 'luci.concord', method: 'editor_write', params: ['op', 'id', 'path', 'data', 'offset'], expect: { '': {} }
});
const callConcordVersion = rpc.declare({
    object: 'luci.concord',
    method: 'version',
    expect: { '': {} }
});

const callConcordProfile = rpc.declare({
    object: 'luci.concord',
    method: 'profile',
    params: ['defaults'],
    expect: { '': {} }
});

const callConcordUpdateSubscription = rpc.declare({
    object: 'luci.concord',
    method: 'update_subscription',
    params: ['section_id'],
    expect: { '': {} }
});

const callConcordAPI = rpc.declare({
    object: 'luci.concord',
    method: 'api',
    params: ['method', 'path', 'query', 'body'],
    expect: { '': {} }
});

const callConcordGetIdentifiers = rpc.declare({
    object: 'luci.concord',
    method: 'get_identifiers',
    expect: { '': {} }
});

const callConcordDebug = rpc.declare({
    object: 'luci.concord',
    method: 'debug',
    expect: { '': {} }
});

const homeDir = '/etc/concord';
const profilesDir = `${homeDir}/profiles`;
const subscriptionsDir = `${homeDir}/subscriptions`;
const mixinFilePath = `${homeDir}/mixin.yaml`;
const runDir = `${homeDir}/run`;
const runProfilePath = `${runDir}/config.yaml`;
const providersDir = `${runDir}/core/providers`;
const ruleProvidersDir = `${providersDir}/rule`;
const proxyProvidersDir = `${providersDir}/proxy`;
const logDir = `/var/log/concord`;
const appLogPath = `${logDir}/app.log`;
const coreLogPath = `${logDir}/core.log`;
const debugLogPath = `${logDir}/debug.log`;
const nftDir = `${homeDir}/nftables`;

return baseclass.extend({
    homeDir: homeDir,
    profilesDir: profilesDir,
    subscriptionsDir: subscriptionsDir,
    mixinFilePath: mixinFilePath,
    runDir: runDir,
    runProfilePath: runProfilePath,
    ruleProvidersDir: ruleProvidersDir,
    proxyProvidersDir: proxyProvidersDir,
    appLogPath: appLogPath,
    coreLogPath: coreLogPath,
    debugLogPath: debugLogPath,

    overview: function(flags) {
        return L.resolveDefault(callOverview(flags || ''), { status: { running: null }, warnings: {} });
    },
    configWarnings: function() {
        return L.resolveDefault(callConfigWarnings(), {});
    },
    profileStats: function() {
        return L.resolveDefault(callProfileStats(), { files: {}, active_smart: '' });
    },
    yamlDefaults: function(profile) {
        return L.resolveDefault(callYamlDefaults(profile || ''), {});
    },
    deleteProfile: function(name) {
        return L.resolveDefault(callDeleteProfile(name || ''), { ok: false });
    },
    cnBypassStatus: function() {
        return callCnBypassStatus();
    },
    cnBypassSchedule: function(time) {
        return callCnBypassSchedule(time);
    },
    checkUpdate: function() {
        return L.resolveDefault(callCheckUpdate(), { ok: false, error: _('Update check failed') });
    },
    upgradeStatus: function() {
        return L.resolveDefault(callUpgradeStatus(), { state: 'idle' });
    },
    statusDuringUpgrade: function(status, upgradeSeenAt) {
        if (upgradeSeenAt !== null && Date.now() - upgradeSeenAt < 15_000 &&
            (status.running == null || status.state === 'rules-pending' || status.state === 'runtime-unavailable'))
            return { ...status, state: 'upgrade-checking' };
        return status;
    },
    upgradeApp: function(tag) {
        return L.resolveDefault(callUpgradeApp(tag || ''), { state: 'error', message: _('Failed to start upgrade') });
    },
    status: async function() {
        try {
            const result = await callStatus();
            return typeof result?.running === 'boolean' ? result : { running: null };
        } catch (error) {
            return { running: null };
        }
    },
    action: async function(action) {
        if (!(await callAction(action)).ok)
            throw new Error(_('Service action failed'));
    },
    reload: function() {
        return this.action('reload');
    },
    restart: function() {
        return this.action('restart');
    },
    writefile: async function(path, data, create) {
        const started = await callEditorWrite(create ? 'create' : 'begin', '', path, '', 0);
        if (started.exists) throw new Error(_('A profile with this filename already exists.'));
        if (!started.ok || !started.id) throw new Error(_('Could not start saving the file'));
        const id = started.id;
        try {
            const bytes = new TextEncoder().encode(data == null ? '' : String(data));
            const decoder = new TextDecoder();
            const chunkSize = 8 * 1024;
            let offset = 0;
            for (let start = 0; start < bytes.length; start += chunkSize) {
                const end = Math.min(start + chunkSize, bytes.length);
                const chunk = decoder.decode(bytes.subarray(start, end), { stream: end < bytes.length });
                if (!chunk) continue;
                const result = await callEditorWrite('append', id, '', chunk, offset);
                if (!result.ok) throw new Error(_('Could not save the file'));
                offset += new TextEncoder().encode(chunk).length;
            }
            const result = await callEditorWrite('commit', id, '', '', offset);
            if (result.exists) throw new Error(_('A profile with this filename already exists.'));
            if (!result.ok) throw new Error(_('Could not publish the saved file'));
        } catch (error) {
            await callEditorWrite('abort', id, '', '', 0).catch(function () {});
            throw error;
        }
    },

    version: function () {
        return L.resolveDefault(callConcordVersion(), {});
    },

    profile: function (defaults) {
        return callConcordProfile(defaults);
    },

    updateSubscription: function (section_id) {
        return callConcordUpdateSubscription(section_id);
    },

    updateDashboard: function () {
        return callConcordAPI('POST', '/upgrade/ui').then(function(result) {
            if (result.status !== 'success')
                throw new Error(result.message || _('Dashboard update failed'));
            return result;
        });
    },

    openDashboard: async function () {
        const profile = await callConcordProfile({
            'external-ui-name': null,
            'external-controller': null,
            'external-controller-tls': null,
            'secret': null
        });
        const uiName = profile['external-ui-name'];
        const apiListen = profile['external-controller'];
        const apiTLSListen = profile['external-controller-tls'];
        const apiSecret = profile['secret'] ?? '';
        if (!apiListen && !apiTLSListen) {
            return Promise.reject('API has not been configured');
        }

        let protocol;
        let port;
        if (apiTLSListen) {
            protocol = 'https';
            port = apiTLSListen.substring(apiTLSListen.lastIndexOf(':') + 1);
        } else {
            protocol = 'http';
            port = apiListen.substring(apiListen.lastIndexOf(':') + 1);
        }

        const params = {
            host: window.location.hostname,
            hostname: window.location.hostname,
            port: port,
            secret: apiSecret
        };
        const query = new URLSearchParams(params).toString();
        let url;
        if (uiName) {
            url = `${protocol}://${window.location.hostname}:${port}/ui/${encodeURIComponent(uiName)}/?${query}`;
        } else {
            url = `${protocol}://${window.location.hostname}:${port}/ui/?${query}`;
        }

        setTimeout(function () { window.open(url, '_blank') }, 0);

        return Promise.resolve();
    },

    getIdentifiers: function () {
        return callConcordGetIdentifiers();
    },

    listProfiles: function () {
        return L.resolveDefault(fs.list(this.profilesDir), []);
    },

    listRuleProviders: function () {
        return L.resolveDefault(fs.list(this.ruleProvidersDir), []);
    },

    listProxyProviders: function () {
        return L.resolveDefault(fs.list(this.proxyProvidersDir), []);
    },

    getAppLog: function () {
        return L.resolveDefault(fs.read_direct(this.appLogPath));
    },

    getCoreLog: function () {
        return L.resolveDefault(fs.read_direct(this.coreLogPath));
    },

    clearAppLog: function () {
        return this.action('clear-app-log');
    },

    clearCoreLog: function () {
        return this.action('clear-core-log');
    },

    debug: function () {
        return callConcordDebug();
    },
})
