'use strict';
'require form';
'require view';
'require uci';
'require poll';
'require tools.concord as concord';

function renderStatus(running) {
    return updateStatus(E('input', { id: 'core_status', style: 'border: unset; font-style: italic; font-weight: bold;', readonly: '' }), running);
}

function updateStatus(element, running) {
    if (element) {
        element.title = '';
        if (running.state === 'upgrade-checking') {
            element.style.color = '';
            element.value = _('Checking service after update...');
        } else if (running.running && running.state === 'ready') {
            element.style.color = 'green';
            element.value = _('Running');
        } else if (running.running === false) {
            element.style.color = 'red';
            element.value = _('Not Running');
        } else {
            element.style.color = '';
            if (running.state === 'upgrade-restart-required') {
                element.value = _('Update installed. Restart the service to apply it.');
                element.title = element.value;
            } else if (running.state === 'rules-pending') {
                element.value = _('Rule sets pending') + ' (' + running.pending + ')';
                element.title = _('Check the core log if rule sets remain unavailable.');
            } else if (running.state === 'listener-unavailable') {
                element.value = _('A core listener failed to start. Check the core log.');
            } else if (running.running) {
                element.value = _('Core API unavailable');
            } else {
                element.value = _('Status unavailable');
            }
        }
    }
    return element;
}

return view.extend({
    load: function () {
        return Promise.all([
            uci.load('concord'),
            concord.version(),
            concord.status(),
            concord.listProfiles(),
            concord.configWarnings(),
            concord.upgradeStatus ? concord.upgradeStatus() : Promise.resolve({ state: 'idle' })
        ]);
    },
    render: function (data) {
        const subscriptions = uci.sections('concord', 'subscription');
        const appVersion = data[1].app ?? '';
        const coreVersion = data[1].core ?? '';
        const running = data[2];
        const profiles = data[3];
        const warningBox = E('div', { class: 'alert-message warning', hidden: '' });
        const updateBox = E('div', { class: 'alert-message notice', hidden: '' });
        let previousReport;
        let upgradeActive = false;
        let upgradeSeenAt = null;
        let previousUpgrade;
        function showWarnings(report) {
            const serialized = JSON.stringify(report);
            if (serialized === previousReport)
                return;
            previousReport = serialized;
            if (report?.error) {
                warningBox.replaceChildren(E('strong', {}, _('Concord configuration was rejected')),
                    E('div', {}, report.error));
                warningBox.hidden = false;
                return;
            }
            const warnings = report?.warnings ?? [];
            const items = warnings.map(warning => E('li', {},
                [warning.path, warning.code, warning.message].filter(Boolean).join(' · ')));
            const total = report?.total ?? warnings.length;
            const title = _('Concord configuration warnings') + (report?.truncated ? '' : ' (' + total + ')');
            const content = [E('strong', {}, title), E('ul', {}, items)];
            if (report?.truncated || total > warnings.length)
                content.push(E('div', {}, _('See the core log for the full warning report.')));
            warningBox.replaceChildren(...content);
            warningBox.hidden = warnings.length === 0 && !report?.truncated;
        }
        function setUpdateBox(kind, ...content) {
            updateBox.className = 'alert-message ' + kind;
            updateBox.replaceChildren(...content);
            updateBox.hidden = false;
        }
        function dismissUpdateBox() {
            updateBox.hidden = true;
            previousUpgrade = undefined;
        }
        function formatSize(bytes) {
            const size = Number(bytes);
            return size > 0 ? (size / 1048576).toFixed(2) + ' MiB' : '';
        }
        function phaseLabel(state) {
            if (state?.phase === 'starting') return _('Starting upgrade...');
            if (state?.phase === 'checking') return _('Checking release metadata...');
            if (state?.phase === 'downloading') return _('Downloading package and checksums...');
            if (state?.phase === 'verifying') return _('Verifying SHA256 checksum...');
            if (state?.phase === 'installing') return _('Installing package...');
            return state?.message || _('Starting upgrade...');
        }
        function showUpgradeState(state) {
            if (!state || state.state === 'idle')
                return;
            if (state.state === 'running')
                upgradeSeenAt = Date.now();
            const serialized = JSON.stringify(state);
            if (serialized === previousUpgrade)
                return;
            previousUpgrade = serialized;
            if (state.state === 'running') {
                upgradeActive = true;
                const detail = [
                    state.current && state.latest ? state.current + ' → ' + state.latest : (state.tag || ''),
                    state.asset
                ].filter(Boolean).join(' · ');
                const nodes = [E('strong', {}, phaseLabel(state))];
                if (detail)
                    nodes.push(E('div', {}, detail));
                setUpdateBox('notice', ...nodes);
                return;
            }
            upgradeActive = false;
            upgradeSeenAt = state.state === 'done' && state.phase === 'completed' ? Date.now() : null;
            if (state.state === 'done') {
                const version = state.current || state.latest || '';
                const title = state.phase === 'up_to_date' ? _('Already up to date') : _('Upgrade completed');
                setUpdateBox('success',
                    E('strong', {}, title + (version ? ' (' + version + ')' : '')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', {
                            type: 'button',
                            class: 'btn cbi-button cbi-button-action',
                            click: function () {
                                if (typeof window !== 'undefined' && window.location && window.location.reload)
                                    window.location.reload();
                            }
                        }, _('Reload Page')),
                        ' ',
                        E('button', {
                            type: 'button',
                            class: 'btn cbi-button',
                            click: dismissUpdateBox
                        }, _('Dismiss'))
                    ])
                );
                return;
            }
            if (state.state === 'error' || state.ok === false) {
                const msg = state.message || state.error || _('Upgrade failed');
                setUpdateBox('warning',
                    E('strong', {}, _('Upgrade failed')),
                    E('div', {}, msg),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
            }
        }
        function startUpgrade(tag) {
            previousUpgrade = undefined;
            upgradeActive = true;
            upgradeSeenAt = Date.now();
            setUpdateBox('notice', E('strong', {}, _('Starting upgrade...')));
            return concord.upgradeApp(tag).then(function (result) {
                if (result?.ok === false) {
                    showUpgradeState({ state: 'error', message: result.error || _('Failed to start upgrade') });
                } else {
                    showUpgradeState(result);
                }
            });
        }
        function showCheckResult(info) {
            previousUpgrade = undefined;
            if (!info || !info.ok) {
                setUpdateBox('warning',
                    E('strong', {}, _('Update check failed')),
                    E('div', {}, info?.error || _('Update check failed')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
                return;
            }
            if (!info.has_update) {
                const cur = info.current || appVersion || info.latest || '';
                setUpdateBox('notice',
                    E('strong', {}, _('Already up to date') + (cur ? ' (' + cur + ')' : '')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
                return;
            }
            const meta = [
                (info.current || appVersion) + ' → ' + info.latest,
                info.arch,
                formatSize(info.size)
            ].filter(Boolean).join(' · ');
            const actions = [
                E('button', {
                    type: 'button',
                    class: 'btn cbi-button cbi-button-positive',
                    click: function () { return startUpgrade(info.tag); }
                }, _('Upgrade App and Core'))
            ];
            if (info.html_url) {
                actions.push(' ', E('a', {
                    class: 'btn cbi-button',
                    href: info.html_url,
                    target: '_blank',
                    rel: 'noopener noreferrer'
                }, _('View Release')));
            }
            actions.push(' ', E('button', {
                type: 'button',
                class: 'btn cbi-button',
                click: dismissUpdateBox
            }, _('Dismiss')));
            setUpdateBox('notice',
                E('strong', {}, _('App and Concord core update available')),
                E('div', {}, meta),
                E('div', { style: 'margin-top: 6px;' }, actions)
            );
        }
        showWarnings(data[4]);
        if (data[5]?.state === 'running')
            showUpgradeState(data[5]);

        let m, s, o;

        m = new form.Map('concord', _('Concord'), `${_('Transparent Proxy with Mihomo on OpenWrt.').replace('Mihomo', 'Concord')} <a href="https://github.com/FateLightX/Concord/releases/latest" target="_blank">${_('How To Use')}</a>`);

        s = m.section(form.TableSection, 'status', _('Status'));
        s.anonymous = true;

        o = s.option(form.Value, '_app_version', _('App Version'));
        o.readonly = true;
        o.load = function () {
            return appVersion;
        };
        o.write = function () { };

        o = s.option(form.Value, '_core_version', _('Core Version'));
        o.readonly = true;
        o.load = function () {
            return coreVersion;
        };
        o.write = function () { };

        o = s.option(form.DummyValue, '_core_status', _('Core Status'));
        o.cfgvalue = function () {
            return renderStatus(concord.statusDuringUpgrade(running, upgradeSeenAt));
        };
        poll.add(function () {
            const tasks = [concord.status(), concord.configWarnings()];
            if (upgradeActive && concord.upgradeStatus)
                tasks.push(concord.upgradeStatus());
            return Promise.all(tasks).then(function ([running, report, upgrade]) {
                showWarnings(report);
                if (upgrade)
                    showUpgradeState(upgrade);
                running = concord.statusDuringUpgrade(running, upgradeSeenAt);
                updateStatus(document.getElementById('core_status'), running);
            });
        });

        o = s.option(form.Button, 'reload');
        o.inputstyle = 'action';
        o.inputtitle = _('Reload Service');
        o.onclick = function () {
            return concord.reload().finally(() => concord.configWarnings().then(showWarnings));
        };

        o = s.option(form.Button, 'restart');
        o.inputstyle = 'negative';
        o.inputtitle = _('Restart Service');
        o.onclick = function () {
            return concord.restart().finally(() => concord.configWarnings().then(showWarnings));
        };

        o = s.option(form.Button, 'update_dashboard');
        o.inputstyle = 'positive';
        o.inputtitle = _('Update Dashboard');
        o.onclick = function () {
            return concord.updateDashboard();
        };

        o = s.option(form.Button, 'open_dashboard');
        o.inputtitle = _('Open Dashboard');
        o.onclick = function () {
            return concord.openDashboard();
        };

        o = s.option(form.Button, 'check_update');
        o.inputstyle = 'action';
        o.inputtitle = _('Check App & Concord Core Update');
        o.onclick = function () {
            if (upgradeActive)
                return concord.upgradeStatus().then(showUpgradeState);
            setUpdateBox('notice', E('strong', {}, _('Checking for updates...')));
            return concord.checkUpdate().then(showCheckResult);
        };

        s = m.section(form.NamedSection, 'config', 'config', _('App Config'));

        o = s.option(form.Flag, 'enabled', _('Enable'));
        o.rmempty = false;

        o = s.option(form.ListValue, 'profile', _('Choose Profile'));
        o.optional = true;

        for (const profile of profiles) {
            o.value('file:' + profile.name, _('File:') + profile.name);
        };

        for (const subscription of subscriptions) {
            o.value('subscription:' + subscription['.name'], _('Subscription:') + subscription.name);
        };

        o = s.option(form.Value, 'start_delay', _('Start Delay'));
        o.datatype = 'uinteger';
        o.placeholder = _('Start Immidiately');

        o = s.option(form.Flag, 'scheduled_restart', _('Scheduled Restart'));
        o.rmempty = false;

        o = s.option(form.Value, 'scheduled_restart_cron', _('Scheduled Restart Cron'));
        o.retain = true;
        o.rmempty = false;
        o.depends('scheduled_restart', '1');

        o = s.option(form.Flag, 'core_only', _('Core Only'));
        o.rmempty = false;

        s = m.section(form.NamedSection, 'procd', 'procd', _('procd Config'));

        s.tab('general', _('General Config'));

        o = s.taboption('general', form.Flag, 'force_restart', _('Always Full Restart'));
        o.description = _('Default reloads automatically choose hot reload, atomic nftables update, or full restart. Enable this to always perform a full restart on every reload.');
        o.rmempty = false;

        s.tab('rlimit', _('RLIMIT Config'));

        o = s.taboption('rlimit', form.Value, 'rlimit_nproc_soft', _('Number of Processes Soft Limit'));
        o.datatype = 'uinteger';

        o = s.taboption('rlimit', form.Value, 'rlimit_nproc_hard', _('Number of Processes Hard Limit'));
        o.datatype = 'uinteger';

        o = s.taboption('rlimit', form.Value, 'rlimit_address_space_soft', _('Address Space Size Soft Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_address_space_hard', _('Address Space Size Hard Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_data_soft', _('Heap Size Soft Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_data_hard', _('Heap Size Hard Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_stack_soft', _('Stack Size Soft Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_stack_hard', _('Stack Size Hard Limit'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('rlimit', form.Value, 'rlimit_nofile_soft', _('Number of Open Files Soft Limit'));
        o.datatype = 'uinteger';

        o = s.taboption('rlimit', form.Value, 'rlimit_nofile_hard', _('Number of Open Files Hard Limit'));
        o.datatype = 'uinteger';

        return Promise.resolve(m.render()).then(node => [warningBox, updateBox, node]);
    }
});
