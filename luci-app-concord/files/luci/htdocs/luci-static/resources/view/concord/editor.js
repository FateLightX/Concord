'use strict';
'require form';
'require view';
'require uci';
'require fs';
'require tools.concord as concord';

return view.extend({
    load: function () {
        return Promise.all([
            uci.load('concord'),
            concord.listProfiles(),
            concord.listRuleProviders(),
            concord.listProxyProviders(),
        ]);
    },
    render: function (data) {
        const subscriptions = uci.sections('concord', 'subscription');
        const profiles = data[1];
        const ruleProviders = data[2];
        const proxyProviders = data[3];

        let m, s, o;

        m = new form.Map('concord');

        s = m.section(form.NamedSection, 'editor', 'editor', _('Editor'));

        o = s.option(form.ListValue, '_file', _('Choose File'));
        o.optional = true;

        for (const profile of profiles) {
            o.value(concord.profilesDir + '/' + profile.name, _('File:') + profile.name);
        };

        for (const subscription of subscriptions) {
            o.value(concord.subscriptionsDir + '/' + subscription['.name'] + '.yaml', _('Subscription:') + subscription.name);
        };

        for (const ruleProvider of ruleProviders) {
            o.value(concord.ruleProvidersDir + '/' + ruleProvider.name, _('Rule Provider:') + ruleProvider.name);
        };

        for (const proxyProvider of proxyProviders) {
            o.value(concord.proxyProvidersDir + '/' + proxyProvider.name, _('Proxy Provider:') + proxyProvider.name);
        };

        o.value(concord.mixinFilePath, _('File for Mixin'));
        o.value(concord.runProfilePath, _('Profile for Startup') + ' (' + _('Read only') + ')');

        o.write = function (section_id, formvalue) {
            return true;
        };
        const picker = o;
        let loadedPath = null;
        let loadVersion = 0;
        o.onchange = function (event, section_id, value) {
            const version = ++loadVersion;
            loadedPath = null;
            const editor = m.lookupOption('_file_content', section_id)[0];
            const field = m.findElement('id', editor.cbid(section_id));
            const textarea = field && (field.matches('textarea') ? field : field.querySelector('textarea'));
            if (textarea) textarea.readOnly = true;
            return fs.read_direct(value).then(function (content) {
                if (version !== loadVersion || picker.formvalue(section_id) !== value) return;
                editor.getUIElement(section_id).setValue(content);
                if (textarea) textarea.readOnly = value === concord.runProfilePath;
                loadedPath = value;
            }, function () {
                if (version !== loadVersion || picker.formvalue(section_id) !== value) return;
                editor.getUIElement(section_id).setValue(_('Could not read the selected file. Reload the page to retry.'));
            });
        };

        o = s.option(form.TextValue, '_file_content',);
        o.rows = 25;
        o.wrap = false;
        o.write = function (section_id, formvalue) {
            const path = m.lookupOption('_file', section_id)[0].formvalue(section_id);
            if (!path || path === concord.runProfilePath) return;
            if (path !== loadedPath) throw new Error(_('Wait for the selected file to load.'));
            return concord.writefile(path, formvalue);
        };
        o.remove = function (section_id) {
            const path = m.lookupOption('_file', section_id)[0].formvalue(section_id);
            if (!path || path === concord.runProfilePath) return;
            if (path !== loadedPath) throw new Error(_('Wait for the selected file to load.'));
            return concord.writefile(path);
        };

        return m.render().then(async function (node) {
            const path = picker.formvalue('editor');
            if (path) await picker.onchange(null, 'editor', path);
            return node;
        });
    },
    handleSaveApply: function (ev, mode) {
        return this.handleSave(ev).finally(function () {
            return mode === '0' ? concord.reload() : concord.restart();
        });
    },
    handleReset: null
});
