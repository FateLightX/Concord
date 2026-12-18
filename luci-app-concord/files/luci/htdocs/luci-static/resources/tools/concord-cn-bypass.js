'use strict';
'require baseclass';
'require tools.concord as concord';

return baseclass.extend({
    render: function() {
        const example = '23 5 * * *';
        const ipv4 = E('a', { target: '_blank', rel: 'noopener noreferrer' });
        const ipv6 = E('a', { target: '_blank', rel: 'noopener noreferrer' });
        const toggle = E('input', {
            type: 'checkbox', disabled: '', change: updateControls
        });
        const cron = E('input', {
            type: 'text', value: example, placeholder: example,
            maxlength: '256', spellcheck: 'false', autocomplete: 'off', disabled: '',
            'aria-label': _('Cron expression (router local time)')
        });
        const save = E('button', {
            type: 'button', class: 'btn cbi-button cbi-button-action',
            disabled: '', click: apply
        }, _('Save update schedule'));
        const status = E('div', { role: 'status', 'aria-live': 'polite' });
        let loaded = false;
        let busy = false;

        function updateControls() {
            toggle.disabled = save.disabled = !loaded || busy;
            cron.disabled = toggle.disabled || !toggle.checked;
        }

        function show(result) {
            if (!result.ok) throw new Error();
            // The backend supplies a fixed HTTPS address from the updater.
            for (const link of [ipv4, ipv6]) {
                link.href = result.source;
                link.textContent = result.source;
            }
            const schedule = result.cron || '';
            toggle.checked = !!schedule;
            if (schedule) cron.value = schedule;
            loaded = true;
            updateControls();
        }

        async function apply() {
            const expression = cron.value.replace(/^[ \t]+|[ \t]+$/g, '');
            if (toggle.checked && !/^[A-Za-z0-9*,\/-]+(?:[ \t]+[A-Za-z0-9*,\/-]+){4}$/.test(expression)) {
                status.textContent = _('Enter a five-field Cron expression.');
                return;
            }
            busy = true;
            updateControls();
            try {
                show(await concord.cnBypassSchedule(toggle.checked ? expression : 'off'));
                status.textContent = _('Update schedule saved.');
            } catch (_) {
                status.textContent = _('Could not save the update schedule.');
            } finally {
                busy = false;
                updateControls();
            }
        }

        concord.cnBypassStatus().then(show).catch(function() {
            status.textContent = _('Could not read the mainland IP update settings.');
        });
        return E('div', { style: 'margin:12px 0;overflow-wrap:anywhere' }, [
            E('div', {}, [E('strong', {}, _('CNIP (IPv4) source')), ' ', ipv4]),
            E('div', {}, [E('strong', {}, _('CNIPv6 (IPv6) source')), ' ', ipv6]),
            E('div', { style: 'display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:12px' }, [
                E('label', {}, [toggle, ' ', E('span', {}, _('Scheduled Mainland IP Updates'))]),
                E('label', {}, [
                    E('span', {}, _('Cron expression (router local time)')), cron
                ]),
                save
            ]),
            status
        ]);
    }
});
