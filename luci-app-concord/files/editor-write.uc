// Editor transactions are owned by the LuCI session and published by one rename.
const editor_writes = {};
let editor_serial = 0;
const editor_expiry = 300;
const editor_stage = "/etc/concord/.editor-staging";

function editor_target(path) {
    if (type(path) != 'string' || index(path, '\0') >= 0)
        return null;
    if (path != '/etc/concord/mixin.yaml' &&
        !match(path, /^\/etc\/concord\/(profiles|subscriptions)\/[^/]+\.(yaml|yml)$/) &&
        !match(path, /^\/etc\/concord\/run\/core\/providers\/(rule|proxy)\/[^/]+$/))
        return null;
    const dir = dirname(path);
    const name = basename(path);
    if (name == '.' || name == '..' || match(name, /^\.concord-edit-/) || realpath(dir) != dir)
        return null;
    const st = lstat(path);
    return !st || st.type == 'file' ? path : null;
}

function discard_editor_write(id) {
    const edit = editor_writes[id];
    unlink(edit.temp);
    delete editor_writes[id];
}

function publish_editor_write(edit) {
    const subscriptions = '/etc/concord/subscriptions/';
    let guard = null;
    if (index(edit.target, subscriptions) == 0) {
        guard = open(subscriptions + '.update.lock', 'a', 0600);
        if (!guard || !guard.lock('xn') || lstat(subscriptions + '.update.pending')) {
            if (guard) guard.close();
            return false;
        }
    }
    const staged = lstat(edit.temp);
    const previous = lstat(edit.target);
    let published = false;
    if (staged?.type == 'file' && staged.size == edit.offset && editor_target(edit.path) == edit.target) {
        if (edit.create) {
            published = !previous && system(['/bin/ln', '-T', edit.temp, edit.target]) == 0;
            if (published) unlink(edit.temp);
        } else {
            published = (!previous || (chown(edit.temp, previous.uid, previous.gid) &&
                chmod(edit.temp, previous.mode & 0777))) && rename(edit.temp, edit.target);
        }
    }
    if (guard) guard.close();
    return published;
}

function apply_editor_write(args, sid) {
    const now = time();
    for (let id in keys(editor_writes))
        if (editor_writes[id].expires <= now) discard_editor_write(id);

    if (args.op == 'begin' || args.op == 'create') {
        const target = editor_target(args.path);
        if (!target) return { ok: false };
        const create = args.op == 'create';
        if (create && lstat(target)) return { ok: false, exists: true };
        mkdir(editor_stage, 0700);
        if (lstat(editor_stage)?.type != 'directory' || realpath(editor_stage) != editor_stage)
            return { ok: false };
        for (let name in lsdir(editor_stage, /^\.concord-edit-[0-9]+-[0-9]+$/) || []) {
            const stale = editor_stage + '/' + name;
            const st = lstat(stale);
            if (st?.type == 'file' && st.mtime <= now - editor_expiry)
                unlink(stale);
        }
        const id = sprintf('%d-%d', now, ++editor_serial);
        const temp = editor_stage + '/.concord-edit-' + id;
        const file = open(temp, 'wx', 0600);
        if (!file) return { ok: false };
        file.close();
        editor_writes[id] = { sid, target, temp, create, path: args.path, expires: now + editor_expiry, offset: 0 };
        return { ok: true, id };
    }

    const id = args.id;
    if (type(id) != 'string' || !match(id, /^[0-9]+-[0-9]+$/))
        return { ok: false };
    const edit = editor_writes[id];
    if (edit?.sid != sid) return { ok: false };
    if (args.op == 'abort') {
        discard_editor_write(id);
        return { ok: true };
    }
    if (args.op == 'append' && args.offset === edit.offset && type(args.data) == 'string') {
        const size = length(args.data);
        const staged = lstat(edit.temp);
        const file = size > 0 && staged?.type == 'file' && staged.size == edit.offset ? open(edit.temp, 'a') : null;
        if (file) {
            const written = file.write(args.data);
            file.close();
            if (written == size && lstat(edit.temp)?.size == edit.offset + size) {
                edit.offset += size;
                edit.expires = now + editor_expiry;
                return { ok: true };
            }
        }
    } else if (args.op == 'commit' && args.offset === edit.offset && publish_editor_write(edit)) {
        delete editor_writes[id];
        return { ok: true };
    }
    const exists = args.op == 'commit' && edit.create && !!lstat(edit.target);
    discard_editor_write(id);
    return { ok: false, exists };
}

function editor_write(req) {
    const args = req.args;
    const sid = args?.ubus_rpc_session;
    if (type(sid) != 'string' || !match(sid, /^[a-f0-9]{32}$/))
        return { ok: false };

    const beginning = args.op == 'begin' || args.op == 'create';
    if (!beginning && args.op != 'commit')
        return apply_editor_write(args, sid);

    const edit = editor_writes[args.id];
    const path = beginning ? args.path : (edit?.sid == sid ? edit.path : null);
    if (type(path) != 'string' || !editor_target(path))
        return { ok: false };

    // The same rpcd process serves session.access, so let its event loop dispatch it.
    const bus = connect();
    if (!bus) return { ok: false };
    return bus.defer('session', 'access', {
        ubus_rpc_session: sid, scope: 'file', object: path, function: 'write'
    }, function(status, response) {
        if (status == 0 && response?.access) {
            req.reply(apply_editor_write(args, sid));
        } else {
            if (args.op == 'commit' && editor_writes[args.id]?.sid == sid)
                discard_editor_write(args.id);
            req.reply({ ok: false });
        }
    }) ?? { ok: false };
}
