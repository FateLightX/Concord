import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, readdir, readlink } from 'node:fs/promises';

const root = process.argv[2];
const resources = root + '/www/luci-static/resources';
const dashboardDir = root + '/usr/share/concord/dashboard';
const dashboardIndex = await readFile(dashboardDir + '/index.html', 'utf8');
const dashboardScript = dashboardIndex.match(/src="\.\/(assets\/index-[^"]+\.js)"/)?.[1];
assert.ok(dashboardScript, 'Zashboard index must link to its application bundle');
assert.ok((await readFile(dashboardDir + '/' + dashboardScript)).length > 0);
assert.equal(await readlink(root + '/etc/concord/run/dashboard/current'), 'bundled');
const dashboardPatches = JSON.parse(await readFile(root + '/usr/share/concord/dashboard-patches.json', 'utf8'));
const dashboardScripts = await Promise.all((await readdir(dashboardDir + '/assets'))
    .filter((name) => name.endsWith('.js'))
    .map((name) => readFile(dashboardDir + '/assets/' + name, 'utf8')));
assert.ok(dashboardPatches.length > 0);
for (const [, replacement] of dashboardPatches)
    assert.equal(dashboardScripts.filter((source) => source.includes(replacement)).length, 1,
        'each Concord adapter must land in exactly one Zashboard chunk');
const geodataManifest = JSON.parse(await readFile(root + '/usr/share/concord/dashboard/geodata/manifest.json', 'utf8'));
for (const sourceName of ['GeoLite2-Country.mmdb', 'GeoLite2-ASN.mmdb', 'dbip-city-lite.mmdb.gz']) {
    const file = geodataManifest.files[sourceName]?.bundled_name;
    assert.ok(file, 'Zashboard manifest must identify ' + sourceName);
    const bytes = await readFile(root + '/usr/share/concord/dashboard/geodata/' + file);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), geodataManifest.files[sourceName].sha256);
}
assert.match((await readFile(root + '/usr/share/concord/dashboard-version', 'utf8')).trim(), /^v\d+\.\d+\.\d+$/);
console.log('PASS latest bundled Zashboard, local GeoIP datasets and Concord adapters');
const menu = JSON.parse(await readFile(root + '/usr/share/luci/menu.d/luci-app-concord.json'));
const acl = JSON.parse(await readFile(root + '/usr/share/rpcd/acl.d/luci-app-concord.json'));
const packageConfig = await readFile(root + '/etc/config/concord', 'utf8');
assert.doesNotMatch(packageConfig, /nikki/i);
assert.match(packageConfig, /option 'tun_device' 'concord'/);
assert.match(packageConfig, /option 'cgroup_name' 'concord'/);
assert.match(packageConfig, /https:\/\/github\.com\/Starfie1d1272\/zashboard\/releases\/latest\/download\/dist-no-fonts\.zip/);
assert.match(packageConfig, /option 'geox_auto_update' '1'/);
assert.match(packageConfig, /option 'geox_update_interval' '24'/);
assert.equal(menu['admin/services/concord'].title, 'Concord');
assert.deepEqual(menu['admin/services/concord/config'].action, { type: 'view', path: 'concord/app' });
const coreDir = root + '/usr/libexec/concord';
const coreManifest = JSON.parse(await readFile(coreDir + '/core-manifest.json', 'utf8'));
assert.equal(coreManifest.version, (await readFile(coreDir + '/core-version', 'utf8')).trim());
assert.equal(coreManifest.sha256, (await readFile(coreDir + '/core-revision', 'utf8')).trim());
if (coreManifest.source_revision === null)
    assert.equal(coreManifest.source_release.repository, 'user-7392/nikki-concord');
else
    assert.match(coreManifest.source_revision, /^[a-f0-9]{40}$/);
const coreGeoManifest = JSON.parse(await readFile(root + '/usr/share/concord/geodata/manifest.json', 'utf8'));
assert.ok((await readFile(root + '/usr/share/concord/geodata/LICENSE-MetaCubeX-GPL-3.0')).length > 0);
assert.ok((await readFile(root + '/usr/share/concord/geodata/THIRD_PARTY_NOTICES.md')).length > 0);
for (const [file, target] of Object.entries({ 'geosite.dat': 'GeoSite.dat', 'geoip.metadb': 'geoip.metadb', 'GeoLite2-ASN.mmdb': 'ASN.mmdb' })) {
    const bytes = await readFile(root + '/usr/share/concord/geodata/' + target);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), coreGeoManifest.files[target].sha256);
}
const appUpgradeScript = await readFile(root + '/etc/concord/scripts/upgrade.sh', 'utf8');
assert.match(appUpgradeScript, /luci-app-concord/);
assert.doesNotMatch(appUpgradeScript, /luci-app-nikki-concord/);
assert.match(await readFile(resources + '/view/concord/app.js', 'utf8'), /Check App & Concord Core Update/);
assert.match(await readFile(root + '/etc/concord/scripts/core.sh', 'utf8'), /seed_geodata/);
await assert.rejects(readFile(root + '/usr/share/ucode/luci/template/concord/config.ut'), { code: 'ENOENT' });
await assert.rejects(readFile(resources + '/view/concord/classic/app.js'), { code: 'ENOENT' });
await assert.rejects(readFile(resources + '/concord/concord.css'), { code: 'ENOENT' });
await assert.rejects(readFile(resources + '/tools/concord-qr.js'), { code: 'ENOENT' });
console.log('PASS Concord opens the native LuCI page and omits the alternate interface');
assert.deepEqual(acl['luci-app-concord'].read.uci, ['concord']);
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('config_warnings'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('check_update'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('upgrade_status'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('overview'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('profile_stats'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('yaml_defaults'));
assert.ok(acl['luci-app-concord'].write.ubus['luci.concord'].includes('upgrade_app'));
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('tailscale_status'));
assert.ok(acl['luci-app-concord'].write.ubus['luci.concord'].includes('tailscale_action'));
assert.ok(!acl['luci-app-concord'].read.ubus['luci.concord'].includes('tailscale_action'));
assert.ok(acl['luci-app-concord'].write.ubus['luci.concord'].includes('delete_profile'));
assert.equal(acl['luci-app-concord'].write.ubus.rc, undefined);
for (const section of ['app', 'profile', 'mixin', 'proxy', 'editor', 'log']) {
    const source = await readFile(resources + '/view/concord/' + section + '.js', 'utf8');
    assert.match(source, /^'require view';$/m, section + ' must import the LuCI View class');
    assert.match(source, /return view\.extend\(/, section + ' must extend View');
    assert.match(source, /require tools\.concord/);
    assert.doesNotMatch(source, /[\x27\x22]nikki[\x27\x22]/);
    assert.doesNotMatch(source, /concord_ui_mode|Switch to Modern UI|Switch to Classic UI/);
    new Function(source);
}
for (const toolFile of ['concord.js', 'concord-helpers.js', 'concord-cn-bypass.js', 'concord-tailscale.js']) {
    const toolSrc = await readFile(resources + '/tools/' + toolFile, 'utf8');
    assert.doesNotMatch(toolSrc, /[\x27\x22]nikki[\x27\x22]/);
    new Function(toolSrc);
}

const actions = [];
const upgradeStarts = [];
let opened;
let readStatus = () => ({ running: true, state: 'ready' });
let warningReport = {
    warnings: [{ path: 'geodata-mode', code: 'not_applied', message: 'This setting is ignored' }],
    total: 1,
};
let updateInfo = {
    ok: true,
    arch: 'aarch64_cortex-a53',
    current: '0.1.0-r24',
    latest: '0.1.0-r25',
    tag: 'v0.1.0-r25',
    has_update: true,
    asset: 'luci-app-concord-0.1.0-r25.apk',
    size: 4718592,
    html_url: 'https://github.com/FateLightX/Concord/releases/tag/v0.1.0-r25',
};
let upgradeState = { state: 'idle', current: '0.1.0-r24' };
let dashboardName = 'panel';
const rpc = {
    declare({ object, method }) {
        assert.ok(['luci.concord', 'file'].includes(object), object);
        return async (...args) => {
            if (method === 'status')
                return readStatus();
            if (method === 'config_warnings')
                return warningReport;
            if (method === 'check_update')
                return updateInfo;
            if (method === 'upgrade_status')
                return upgradeState;
            if (method === 'upgrade_app') {
                upgradeStarts.push(args[0]);
                upgradeState = {
                    state: 'running',
                    phase: 'starting',
                    message: 'Starting upgrade...',
                    current: '0.1.0-r24',
                    tag: args[0],
                    pid: 4321,
                };
                return upgradeState;
            }
            if (method === 'action') {
                actions.push(args[0]);
                return { ok: true };
            }
            if (method === 'api') {
                assert.deepEqual(args, ['POST', '/upgrade/ui']);
                return { status: 'success' };
            }
            if (method === 'profile')
                return { 'external-controller': '[::]:19090', 'external-ui-name': dashboardName, secret: 'fixture' };
            if (method === 'overview')
                return { status: readStatus(), warnings: warningReport, version: { app: '0.1.0-r24', core: '0.1.0' }, stats: { files: {}, active_smart: 'smart-lgbm' }, upgrade: upgradeState };
            if (method === 'profile_stats')
                return { files: { 'subscription:s1': { nodes: 12, rulesets: 3, smart: 'smart-lgbm' } }, active_smart: 'smart-lgbm' };
            if (method === 'yaml_defaults')
                return { mode: 'rule', mixed_port: '7890', tun_mtu: '9000' };
            if (method === 'delete_profile')
                return { ok: true };
        };
    },
};
const browser = {
    location: { hostname: 'router.lan' },
    open: (url) => { opened = new URL(url); },
};
const source = await readFile(resources + '/tools/concord.js', 'utf8');
const luci = { resolveDefault: (promise) => Promise.resolve(promise).catch(() => undefined) };
const app = new Function('baseclass', 'rpc', 'window', 'setTimeout', '_', 'L', source)(
    { extend: (x) => x }, rpc, browser, (callback) => callback(), (message) => message, luci
);
await app.action('start');
await app.reload();
await app.restart();
await app.action('stop');
assert.deepEqual(actions, ['start', 'reload', 'restart', 'stop']);
await app.clearAppLog();
await app.clearCoreLog();
assert.deepEqual(actions.slice(-2), ['clear-app-log', 'clear-core-log']);
assert.equal((await app.updateDashboard()).status, 'success');
assert.equal((await app.checkUpdate()).tag, 'v0.1.0-r25');
assert.equal((await app.upgradeStatus()).state, 'idle');
assert.equal((await app.overview('vsu')).stats.active_smart, 'smart-lgbm');
assert.equal((await app.profileStats()).active_smart, 'smart-lgbm');
assert.equal((await app.yamlDefaults('subscription:s1')).mixed_port, '7890');
assert.equal((await app.deleteProfile('demo.yaml')).ok, true);
await app.openDashboard();
assert.equal(opened.origin, 'http://router.lan:19090');
assert.equal(opened.pathname, '/ui/panel/');
assert.equal(opened.searchParams.get('secret'), 'fixture');
dashboardName = '面板 A';
await app.openDashboard();
assert.equal(opened.pathname, '/ui/%E9%9D%A2%E6%9D%BF%20A/');
assert.equal(opened.searchParams.get('secret'), 'fixture');
console.log('PASS independent LuCI menu, ACL, dashboard link and action wiring');

let collision = 'create';
const editorRequests = [];
const writeTool = new Function('baseclass', 'rpc', '_', source)(
    { extend: (x) => x }, {
        declare: () => async (op) => {
            editorRequests.push(op);
            return op === collision ? { ok: false, exists: true } : { ok: true, id: '123-1' };
        },
    }, (message) => message
);
await assert.rejects(writeTool.writefile('/profile.yaml', 'new', true), /already exists/);
assert.deepEqual(editorRequests.splice(0), ['create']);
collision = 'commit';
await assert.rejects(writeTool.writefile('/profile.yaml', 'new', true), /already exists/);
assert.deepEqual(editorRequests.splice(0), ['create', 'append', 'commit', 'abort']);
collision = '';
await writeTool.writefile('/profile.yaml', 'edit');
assert.deepEqual(editorRequests.splice(0), ['begin', 'append', 'commit']);
console.log('PASS LuCI upload uses create-only transactions and reports filename collisions');

console.log('PASS Concord LuCI log view source was syntax-checked');

const viewSource = await readFile(resources + '/view/concord/app.js', 'utf8');
const statusElement = { style: {}, value: '' };
let initialStatus;
let pollStatus;
let statusColumns;
let reloadAction;
let checkUpdateAction;
let appTitle;
function field() {
    return { depends() {}, value() {} };
}
function section(type) {
    return {
        tab() {},
        taboption: field,
        option(_type, name) {
            const item = field();
            if (type === 'status')
                statusColumns.push(name);
            if (name === '_core_status')
                initialStatus = item;
            if (name === 'reload')
                reloadAction = item;
            if (name === 'check_update')
                checkUpdateAction = item;
            return item;
        },
    };
}
const view = new Function('view', 'form', 'uci', 'poll', 'concord', 'E', 'document', '_', 'L', viewSource)(
    { extend: (x) => x },
    { Map: class {
        constructor(_config, title) { appTitle = title; }
        section(_sectionType, type) {
            if (type === 'status')
                statusColumns = [];
            return section(type);
        }
        render() {}
    } },
    { load() {}, sections: () => [] },
    { add: (callback) => { pollStatus = callback; } },
    { status: () => app.status(), version: async () => ({ app: '0.1.0-r24' }), listProfiles: async () => [],
        configWarnings: () => app.configWarnings(), reload: () => app.reload(),
        checkUpdate: () => app.checkUpdate(), upgradeStatus: () => app.upgradeStatus(),
        statusDuringUpgrade: (...args) => app.statusDuringUpgrade?.(...args) ?? args[0],
        upgradeApp: (tag) => app.upgradeApp(tag) },
    (tag, attrs, children) => ({
        tag, style: {}, value: '', children, className: attrs?.class || '',
        click: attrs?.click, hidden: attrs?.hidden !== undefined,
        replaceChildren(...nodes) { this.children = nodes; },
    }),
    { getElementById: () => statusElement },
    (message) => message,
    luci
);
const [warningBox, updateBox] = await view.render(await view.load());
assert.equal(appTitle, 'Concord');
assert.equal(warningBox.hidden, false);
assert.equal(updateBox.hidden, true);
assert.equal(warningBox.children[0].children, 'Concord configuration warnings (1)');
assert.equal(warningBox.children[1].children[0].children, 'geodata-mode · not_applied · This setting is ignored');
warningReport = { warnings: [], total: 0 };
await reloadAction.onclick();
assert.equal(warningBox.hidden, true);
warningReport = { error: 'rule-providers.test.path: path is outside the home directory' };
await pollStatus();
assert.equal(warningBox.hidden, false);
assert.equal(warningBox.children[1].children, warningReport.error);
warningReport = {};
assert.deepEqual(statusColumns, [
    '_app_version', '_core_version', '_core_status',
    'reload', 'restart', 'update_dashboard', 'open_dashboard', 'check_update',
]);
await checkUpdateAction.onclick();
assert.equal(updateBox.hidden, false);
assert.equal(updateBox.children[0].children, 'App and Concord core update available');
assert.match(updateBox.children[1].children, /0\.1\.0-r24 → 0\.1\.0-r25/);
const upgradeBtn = updateBox.children[2].children.find((node) => node?.children === 'Upgrade App and Core');
assert.ok(upgradeBtn?.click);
await upgradeBtn.click();
assert.deepEqual(upgradeStarts, ['v0.1.0-r25']);
assert.equal(updateBox.children[0].children, 'Starting upgrade...');
upgradeState = {
    state: 'running',
    phase: 'downloading',
    current: '0.1.0-r24',
    latest: '0.1.0-r25',
    asset: 'luci-app-concord-0.1.0-r25.apk',
};
await pollStatus();
assert.equal(updateBox.children[0].children, 'Downloading package and checksums...');
readStatus = () => { throw new Error('Temporary RPC failure'); };
await pollStatus();
assert.equal(statusElement.value, 'Checking service after update...');
assert.equal(updateBox.children[0].children, 'Downloading package and checksums...');
upgradeState = {
    state: 'done',
    phase: 'completed',
    current: '0.1.0-r25',
    latest: '0.1.0-r25',
};
readStatus = () => ({ running: true, state: 'rules-pending', pending: 2 });
const realNow = Date.now;
let now = realNow();
Date.now = () => now;
await pollStatus();
assert.equal(updateBox.children[0].children, 'Upgrade completed (0.1.0-r25)');
assert.equal(statusElement.value, 'Checking service after update...');
readStatus = () => ({ running: true, state: 'listener-unavailable' });
await pollStatus();
assert.equal(statusElement.value, 'A core listener failed to start. Check the core log.');
readStatus = () => ({ running: true, state: 'rules-pending', pending: 2 });
now += 30_000;
await pollStatus();
assert.equal(statusElement.value, 'Rule sets pending (2)');
readStatus = () => ({ running: true, state: 'ready' });
const dismissBtn = updateBox.children[1].children.find((node) => node?.children === 'Dismiss');
assert.ok(dismissBtn?.click);
dismissBtn.click();
assert.equal(updateBox.hidden, true);
upgradeState = { state: 'idle', current: '0.1.0-r25' };
console.log('PASS LuCI update check, upgrade trigger, live polling and dismissal');
assert.equal(initialStatus.cfgvalue().value, 'Running');
await pollStatus();
assert.equal(statusElement.value, 'Running');

readStatus = () => { throw new Error('Temporary RPC failure'); };
await pollStatus();
assert.equal(statusElement.value, 'Status unavailable');
view.render(await view.load());
assert.equal(initialStatus.cfgvalue().value, 'Status unavailable');

readStatus = () => ({ running: false });
await pollStatus();
assert.equal(statusElement.value, 'Not Running');

readStatus = () => ({});
await pollStatus();
assert.equal(statusElement.value, 'Status unavailable');

readStatus = () => ({ running: true, state: 'rules-pending', pending: 2 });
await pollStatus();
assert.equal(statusElement.value, 'Rule sets pending (2)');
assert.equal(statusElement.style.color, '');

readStatus = () => ({ running: true, state: 'runtime-unavailable' });
await pollStatus();
assert.equal(statusElement.value, 'Core API unavailable');

readStatus = () => ({ running: true, state: 'upgrade-restart-required' });
await pollStatus();
assert.equal(statusElement.value, 'Update installed. Restart the service to apply it.');
view.render(await view.load());
assert.equal(initialStatus.cfgvalue().value, statusElement.value);

readStatus = () => ({ running: true, state: 'ready' });
await pollStatus();
assert.equal(statusElement.value, 'Running');
Date.now = realNow;
console.log('PASS service state distinguishes running, stopped and unavailable, on page load and refresh');

// Verify the native views omit options Concord ignores and include the installed controls.
const nativeMixinSrc = await readFile(resources + '/view/concord/mixin.js', 'utf8');
for (const ignored of ['api_tls_ech_key', 'tun_gso_max_size', 'geoip_format', 'geodata_loader', 'geoip_dat_url', 'tun_stack'])
    assert.doesNotMatch(nativeMixinSrc, new RegExp(ignored));
const nativeAppSrc = await readFile(resources + '/view/concord/app.js', 'utf8');
for (const ignored of ['test_profile', 'environment_variable', 'env_go_max_procs', 'env_go_mem_limit',
    'env_safe_paths', 'env_disable_loopback_detector', 'env_disable_quic_go_gso',
    'env_disable_quic_go_ecn', 'env_skip_system_ipv6_check'])
    assert.doesNotMatch(nativeAppSrc, new RegExp(ignored));
assert.doesNotMatch(nativeAppSrc, /Modern UI|Classic UI|concord_ui_mode/);
const nativeProfileSrc = await readFile(resources + '/view/concord/profile.js', 'utf8');
assert.match(nativeProfileSrc, /addSubscription\.call\(this,\s*ev,\s*concordHelpers\.subscriptionSectionName\(\)\)/);
assert.match(nativeProfileSrc, /form\.DummyValue,\s*'update'/);
assert.match(nativeProfileSrc, /concordHelpers\.formatShortStamp\(uci\.get\('concord',\s*section_id,\s*'update'\),\s*true\)/);
console.log('PASS native LuCI views expose Concord-compatible options and profile controls');
const tsnetSrc = await readFile(resources + '/tools/concord-tailscale.js', 'utf8');
let state = { supported: true, installed: false, enabled: false, state: 'idle' };
const tsActions = [];
const tsNodes = [];
let scheduled;
const tailscale = new Function('baseclass', 'concord', 'E', '_', 'setTimeout', 'clearTimeout', tsnetSrc)(
    { extend: (x) => x },
    {
        tailscaleStatus: async () => state,
        tailscaleAction: async (action) => {
            tsActions.push(action);
            if (action === 'download') return { ...state, state: 'downloading' };
            state = { ...state, enabled: action === 'enable' };
            return state;
        }
    },
    (tag, attrs, children) => {
        const node = { tag, attrs, children, isConnected: true };
        tsNodes.push(node);
        return node;
    },
    (message) => message,
    (callback) => { scheduled = callback; },
    () => { scheduled = null; }
);
const tsRow = tailscale.render();
assert.match(tsRow.attrs.style, /display:flex.*flex-wrap:wrap/);
assert.deepEqual(tsRow.children.map((n) => n.tag), ['button', 'label', 'span', 'span']);
await Promise.resolve();
const tsToggle = tsNodes.find((n) => n.attrs?.type === 'checkbox');
const tsDownload = tsNodes.find((n) => n.tag === 'button');
assert.equal(tsToggle.disabled, true);
assert.equal(tsDownload.disabled, false);
assert.match(tsDownload.attrs.class, /cbi-button/);
await tsDownload.attrs.click();
assert.equal(tsDownload.disabled, true);
state = { ...state, installed: true };
scheduled();
await Promise.resolve();
assert.equal(tsToggle.disabled, false);
tsToggle.checked = true;
await tsToggle.attrs.change();
tsToggle.checked = false;
await tsToggle.attrs.change();
assert.deepEqual(tsActions, ['download', 'enable', 'disable']);
console.log('PASS Concord LuCI downloads, polls, enables, and disables Tailscale');

const proxySource = await readFile(resources + '/view/concord/proxy.js', 'utf8');
assert.match(proxySource, /s\.tab\('misc'[^]*s\.tab\('tailscale',\s*_\('Tailscale'\)\)/);
assert.match(proxySource, /s\.taboption\('tailscale',\s*form\.DummyValue,\s*'_tailscale'[^]*cbi-tab-active[^]*loadTailscalePanel\(panel\)/);
assert.match(proxySource, /s\.taboption\('bypass',\s*form\.DummyValue,\s*'_cn_bypass_sources'/);
assert.match(proxySource, /return cnBypass\.render\(\)/);
assert.doesNotMatch(proxySource, /modern|classic|nk-/i);
assert.ok(acl['luci-app-concord'].read.ubus['luci.concord'].includes('cn_bypass_status'));
assert.ok(acl['luci-app-concord'].write.ubus['luci.concord'].includes('cn_bypass_schedule'));
assert.ok(!acl['luci-app-concord'].read.ubus['luci.concord'].includes('cn_bypass_schedule'));
const cnBypassSrc = await readFile(resources + '/tools/concord-cn-bypass.js', 'utf8');
const cnNodes = [];
const cnSchedules = [];
const cnSource = 'https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geoip/cn.list';
const cnBypass = new Function('baseclass', 'concord', 'E', '_', cnBypassSrc)(
    { extend: (options) => options },
    {
        cnBypassStatus: async () => ({ ok: true, cron: '23 5 * * *', source: cnSource }),
        cnBypassSchedule: async (cron) => {
            cnSchedules.push(cron);
            return { ok: true, cron: cron === 'off' ? '' : cron, source: cnSource };
        }
    },
    (tag, attrs, children) => {
        const node = { tag, attrs, children };
        cnNodes.push(node);
        return node;
    },
    (message) => message
);
const cnRoot = cnBypass.render();
await Promise.resolve();
assert.deepEqual(cnNodes.filter((n) => n.tag === 'a').map((n) => n.href), [cnSource, cnSource]);
const cnToggle = cnNodes.find((n) => n.attrs?.type === 'checkbox');
const cnCron = cnNodes.find((n) => n.attrs?.type === 'text');
const cnSave = cnNodes.find((n) => n.tag === 'button');
assert.equal(cnToggle.checked, true);
assert.equal(cnCron.value, '23 5 * * *');
assert.equal(cnToggle.attrs.class, undefined);
assert.equal(cnCron.attrs.class, undefined);
assert.match(cnSave.attrs.class, /cbi-button/);
cnCron.value = '25:00';
await cnSave.attrs.click();
assert.deepEqual(cnSchedules, []);
cnCron.value = ' 7 3 * * Mon,Fri ';
await cnSave.attrs.click();
cnToggle.checked = false;
cnToggle.attrs.change();
assert.equal(cnCron.disabled, true);
await cnSave.attrs.click();
assert.deepEqual(cnSchedules, ['7 3 * * Mon,Fri', 'off']);
assert.equal(cnRoot.children.length, 4);
assert.doesNotMatch(cnBypassSrc, /modern|nk-/i);
console.log('PASS native Proxy Config schedules Mainland IP list updates');

const helperSrc = await readFile(resources + '/tools/concord-helpers.js', 'utf8');
assert.doesNotMatch(helperSrc, /modern|classic|concord_ui_mode|createShell/i);
let randomByte = 0;
const helper = new Function('baseclass', 'uci', 'L', '_', 'crypto', helperSrc)(
    { extend: (value) => value },
    { get: () => null },
    { require: async (name) => {
        assert.equal(name, 'tools.concord-tailscale');
        return { render: () => 'native Tailscale panel' };
    } },
    (value) => value,
    { getRandomValues: (bytes) => { bytes.fill(++randomByte); return bytes; } }
);
const firstSubscriptionId = helper.subscriptionSectionName();
assert.match(firstSubscriptionId, /^sub_[a-f0-9]{24}$/);
assert.notEqual(helper.subscriptionSectionName(), firstSubscriptionId);
const nativeProfile = await readFile(resources + '/view/concord/profile.js', 'utf8');
assert.match(nativeProfile, /addSubscription\.call\(this,\s*ev,\s*concordHelpers\.subscriptionSectionName\(\)\)/);
assert.match(nativeProfile, /concordHelpers\.formatShortStamp\(uci\.get\('concord',\s*section_id,\s*'update'\),\s*true\)/);
const previousTz = process.env.TZ;
try {
    process.env.TZ = 'Asia/Shanghai';
    assert.equal(helper.formatShortStamp('2026-12-02T16:12:50Z'), '12-03 00:12');
    assert.equal(helper.formatShortStamp('2026-12-02T16:12:50Z', true), '2026-12-03 00:12:50');
    assert.equal(helper.formatShortStamp('2026-12-02 16:12:50', true), '2026-12-02 16:12:50');
    process.env.TZ = 'UTC';
    assert.equal(helper.formatShortStamp('2026-12-02T16:12:50Z'), '12-02 16:12');
} finally {
    if (previousTz == null) delete process.env.TZ;
    else process.env.TZ = previousTz;
}
const loadedPanels = [];
await helper.loadTailscalePanel({ isConnected: true, replaceChildren: (node) => loadedPanels.push(node) });
assert.deepEqual(loadedPanels, ['native Tailscale panel']);
console.log('PASS shared native LuCI helpers format subscriptions and load Tailscale');

// Native LuCI views retain the standard footer actions.
for (const section of ['app', 'profile', 'mixin', 'proxy', 'editor', 'log']) {
    const source = await readFile(resources + '/view/concord/' + section + '.js', 'utf8');
    assert.doesNotMatch(source, /handleSave\s*=\s*null|handleReset\s*=\s*null/);
    if (section !== 'editor') assert.doesNotMatch(source, /handleSaveApply\s*=\s*function/);
}
function recordEditorRead(reads, errors, path) {
    return new Promise((resolve, reject) => {
        reads.set(path, resolve);
        errors.set(path, reject);
    });
}
function defaultOnReadError(promise, fallback) {
    return promise.then((value) => value, () => fallback);
}
const flushEditorRead = () => new Promise(setImmediate);
const classicOptions = new Map();
const classicEditorReads = new Map();
const classicReadErrors = new Map();
const classicWrites = [];
const classicEditorTextarea = { matches: () => true };
let classicPath = '/mixin';
let classicText;
const classicEditorSource = await readFile(resources + '/view/concord/editor.js', 'utf8');
const classicEditor = new Function('form', 'view', 'uci', 'fs', 'concord', '_', 'L', classicEditorSource)(
    {
        Map: class {
            section() {
                return { option: (_type, name) => {
                    const option = {
                        value() {}, formvalue: () => classicPath, cbid: () => 'textarea',
                        getUIElement: () => ({ setValue: (text) => { classicText = text; } })
                    };
                    classicOptions.set(name, option);
                    return option;
                } };
            }
            lookupOption(name) { return [classicOptions.get(name)]; }
            findElement() { return classicEditorTextarea; }
            async render() { return {}; }
        }
    },
    { extend: (view) => view }, { sections: () => [] },
    { read_direct: (path) => recordEditorRead(classicEditorReads, classicReadErrors, path) },
    { mixinFilePath: '/mixin', runProfilePath: '/startup', profilesDir: '',
        writefile: (...args) => classicWrites.push(args) },
    (s) => s, { resolveDefault: defaultOnReadError },
);
const renderingClassic = classicEditor.render([null, [{ name: 'profile-a.yaml' }], [], []]);
await Promise.resolve();
classicEditorReads.get('/mixin')('mixin');
await renderingClassic;
assert.equal(classicText, 'mixin');
const classicPicker = classicOptions.get('_file');
const classicField = classicOptions.get('_file_content');
classicPath = '/profile-a.yaml';
const readingClassic = classicPicker.onchange(null, 'editor', classicPath);
assert.throws(() => classicField.write('editor', 'old mixin text'), /selected file to load/);
classicEditorReads.get(classicPath)('profile a');
await readingClassic;
classicField.write('editor', 'edited profile a');
assert.deepEqual(classicWrites, [['/profile-a.yaml', 'edited profile a']]);
classicPath = '/startup';
const readingStartup = classicPicker.onchange(null, 'editor', classicPath);
classicEditorReads.get(classicPath)('generated profile');
await readingStartup;
assert.equal(classicEditorTextarea.readOnly, true);
classicField.write('editor', 'ignored');
classicField.remove('editor');
assert.equal(classicWrites.length, 1);
console.log('PASS native editor guards file switches and keeps the generated profile read only');
classicPath = '/profile-a.yaml';
const failedClassicRead = classicPicker.onchange(null, 'editor', classicPath);
classicReadErrors.get(classicPath)(new Error('Read RPC timed out'));
await failedClassicRead;
assert.equal(classicEditorTextarea.readOnly, true, 'an unread file stays read-only');
assert.match(classicText, /Could not read the selected file/);
assert.throws(() => classicField.write('editor', 'mode: global'), /selected file to load/);
assert.equal(classicWrites.length, 1);
const oldClassicRead = classicPicker.onchange(null, 'editor', classicPath);
const failOldClassicRead = classicReadErrors.get(classicPath);
const retryClassicRead = classicPicker.onchange(null, 'editor', classicPath);
classicEditorReads.get(classicPath)('');
await retryClassicRead;
failOldClassicRead(new Error('Older read timed out'));
await oldClassicRead;
assert.equal(classicEditorTextarea.readOnly, false, 'a stale error cannot disable the retried file');
assert.equal(classicText, '');
classicField.write('editor', 'mode: global');
assert.deepEqual(classicWrites.at(-1), ['/profile-a.yaml', 'mode: global']);
console.log('PASS native editor blocks writes after a read error and can retry');


// Verify native mixin view populates Unmodified placeholders from active YAML and Concord defaults
const classicMixinOpts = new Map();
const classicMixinWidgets = new Map();
let resolveClassicYaml;
const classicYaml = new Promise((resolve) => { resolveClassicYaml = resolve; });
const makeOpt = (name) => {
    const input = { placeholder: '' };
    classicMixinWidgets.set(name, input);
    const o = {
        option: name,
        keylist: [],
        vallist: [],
        subsection: { option: () => ({ depends() {}, value() {} }) },
        depends() {},
        value(k, v) { this.keylist.push(k); this.vallist.push(v ?? k); },
        renderWidget() {
            input.placeholder = this.placeholder;
            return { querySelector: (selector) => selector === 'input[placeholder]' ? input : null };
        },
    };
    classicMixinOpts.set(name, o);
    return o;
};
const classicMixinView = new Function('form', 'view', 'uci', 'fs', 'network', 'poll', 'widgets', 'concord', '_', nativeMixinSrc)(
    {
        Map: class {
            section() {
                const sec = {
                    children: [],
                    tab() {},
                    taboption(_t, _type, name) {
                        const o = makeOpt(name);
                        sec.children.push(o);
                        return o;
                    },
                };
                return sec;
            }
            render() {
                for (const opt of classicMixinOpts.values()) opt.renderWidget();
                return 'rendered';
            }
        },
        NamedSection: 'NamedSection',
        ListValue: 'ListValue',
        Value: 'Value',
        Flag: 'Flag',
        DynamicList: 'DynamicList',
        SectionValue: 'SectionValue',
        TableSection: 'TableSection',
        GridSection: 'GridSection',
        FileUpload: 'FileUpload',
    },
    { extend: (x) => x },
    { load: async () => {}, get: (_c, _s, k) => (k === 'profile' ? 'subscription:s1' : '') },
    {},
    { getNetworks: async () => [] },
    {},
    {},
    {
        ruleProvidersDir: '/etc/concord/run/core/providers/rule',
        yamlDefaults: (prof) => {
            assert.equal(prof, 'subscription:s1');
            return classicYaml;
        },
    },
    (s) => s
);
const beforeYaml = new Promise((resolve) => setImmediate(resolve, 'YAML was required'));
const classicMixinData = await Promise.race([classicMixinView.load(), beforeYaml]);
assert.notEqual(classicMixinData, 'YAML was required', 'classic mixin load must finish before YAML metadata');
assert.equal(await classicMixinView.render(classicMixinData), 'rendered');
const classicMixedPort = classicMixinWidgets.get('mixed_port');
classicMixedPort.value = '12345';
resolveClassicYaml({
    mode: 'global', unify_delay: '1', mixed_port: '17890',
    tun_congestion_controller: 'bbr', api_secret: 'top-secret-value',
});
await new Promise((resolve) => setImmediate(resolve));
assert.equal(classicMixedPort.placeholder, 'Unmodified (YAML: 17890)');
assert.equal(classicMixedPort.value, '12345', 'late metadata cannot replace an edited value');
assert.equal(classicMixinOpts.get('mode').placeholder, 'Unmodified (YAML: Global Mode)');
assert.equal(classicMixinOpts.get('unify_delay').placeholder, 'Unmodified (YAML: Enable)');
assert.equal(classicMixinOpts.get('mixed_port').placeholder, 'Unmodified (YAML: 17890)');
assert.equal(classicMixinOpts.get('tun_congestion_controller').placeholder, 'Unmodified (YAML: BBR)');
assert.equal(classicMixinOpts.get('api_secret').placeholder, 'Unmodified (YAML: Configured)');
assert.doesNotMatch(classicMixinOpts.get('api_secret').placeholder, /top-secret-value/);
assert.equal(classicMixinOpts.get('tcp_keep_alive_idle').placeholder, 'Unmodified (Default: 600)');
assert.equal(classicMixinOpts.get('tun_mtu').placeholder, 'Unmodified (Default: 9000)');
assert.equal(classicMixinOpts.get('outbound_interface').placeholder, 'Unmodified');

console.log('PASS native LuCI defaults, Concord-ignored option cleanup, YAML defaults, and Save/Apply/Reset');
