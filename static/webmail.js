/* N8M-Groupware – ✉️ N8 Mail webmail: the mailbox of the logged-in user and the mailboxes shared with them.
 * 2.49: Outlook look – app bar (Mail · Calendar · Contacts), ribbon, folder tree with every mailbox, list grouped by date,
 * reading pane. Shared mailboxes and „Send as“ / „Send on behalf of“ come from the permissions (mailshare.py).
 * HTML mails open in a sandboxed frame without scripts; remote images only on request.
 * Uses the helpers of app.js: api, $, esc, toast, modal, S. */
'use strict';

const WM = { me: null, box: '', folder: 'INBOX', page: 0, q: '', filter: 'all', list: null, sel: null, msg: null, checked: new Set(), timer: null,
    trees: {}, open: {} };
const wmT = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);
const wmHomeTab = () => { const t = wmT('Home tab'); return t === 'Home tab' ? 'Home' : t; };   // Outlook: „Start“ in German
const FOLDER_ICON = { inbox: '📥', drafts: '📝', sent: '📤', junk: '🚫', trash: '🗑️', '': '📁' };
const FOLDER_NAME = { inbox: 'Inbox', drafts: 'Drafts', sent: 'Sent', junk: 'Junk', trash: 'Trash' };
const WM_N8M = () => document.body.dataset.app === 'n8m';     // ✉️ 2.68: running as N8M (own web client, /n8m)
const WM_RIGHT = { read: 'Read', write: 'Change', delete: 'Delete', send_as: 'Send as', send_on_behalf: 'Send on behalf', manage: 'Manage permissions' };

function wmDate(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000), now = new Date();
    const de = N8Kit.locale();
    if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(de, { hour: '2-digit', minute: '2-digit' });
    if (now - d < 6 * 864e5) return d.toLocaleDateString(de, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
    return d.toLocaleDateString(de, { day: '2-digit', month: '2-digit', year: '2-digit' });
}
function wmGroup(ts) {                       // Outlook: Today · Yesterday · This week · Last week · This month · Older
    if (!ts) return 'Older';
    const d = new Date(ts * 1000), t0 = new Date(); t0.setHours(0, 0, 0, 0);
    const day = 864e5, wk = new Date(t0); wk.setDate(t0.getDate() - ((t0.getDay() + 6) % 7));
    if (d >= t0) return 'Today';
    if (d >= t0 - day) return 'Yesterday';
    if (d >= wk) return 'This week';
    if (d >= wk - 7 * day) return 'Last week';
    if (d.getMonth() === t0.getMonth() && d.getFullYear() === t0.getFullYear()) return 'Earlier this month';
    return 'Older';
}
function wmInitials(name, addr) {
    const s = String(name || addr || '?').replace(/[<>"]/g, '').trim();
    const p = s.split(/[\s.@_-]+/).filter(Boolean);
    return ((p[0] || '?')[0] + (p.length > 1 ? p[1][0] : '')).toUpperCase();
}
function wmHue(s) { let h = 0; for (const c of String(s || '')) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
function wmAvatar(name, addr, cls) { return `<span class="wm-av ${cls || ''}" style="--h:${wmHue(addr || name)}" aria-hidden="true">${esc(wmInitials(name, addr))}</span>`; }
function wmSize(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : n > 1024 ? Math.round(n / 1024) + ' KB' : n + ' B'; }
function wmFolderLabel(f) { return f.role && FOLDER_NAME[f.role] ? wmT(FOLDER_NAME[f.role]) : f.label || f.name; }
// 📂 2.68: „Inbox / Clubs / DARC“ – the readable path of a folder in the tree
function wmPath(f, fl) { fl = fl || wmFolders(); const out = []; let x = f, n = 0; while (x && n++ < 30) { out.unshift(wmFolderLabel(x)); x = x.parent ? fl.find(y => y.name === x.parent) : null; } return out.join(' / '); }
// the mailbox that is open: '' = own; its folders and rights
const wmAddr = () => WM.box || WM.me.address;
const wmBoxInfo = () => (WM.me.boxes || []).find(b => b.address === wmAddr()) || { address: WM.me.address, name: WM.me.name, rights: Object.keys(WM_RIGHT), type: 'own' };
const wmCan = r => (wmBoxInfo().rights || []).includes(r);
const wmFolders = () => (WM.trees[wmAddr()] || {}).folders || (WM.box ? [] : WM.me.folders);
const wmRole = () => (wmFolders().find(f => f.name === WM.folder) || {}).role;
const wmQ = () => WM.box ? `&box=${encodeURIComponent(WM.box)}` : '';

async function loadWebmail() {
    const el = $('wm');
    if (!WM.me) el.innerHTML = '<div class="tile dim">loading …</div>';
    try { WM.me = await api('GET', '/api/mail/me'); }
    catch (e) { el.innerHTML = `<div class="tile notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    WM.trees[WM.me.address] = { folders: WM.me.folders, quota: WM.me.quota };
    if (WM.box && !(WM.me.boxes || []).some(b => b.address === WM.box)) { WM.box = ''; WM.folder = 'INBOX'; }
    if (!(WM.me.address in WM.open)) WM.open[WM.me.address] = true;
    renderWmShell();
    await wmLoadList();
    clearInterval(WM.timer);
    WM.timer = setInterval(() => { if (S.tab === 'mail' && !document.hidden) wmRefresh(); }, 30000);
}
async function wmRefresh() {
    try {
        WM.me = await api('GET', '/api/mail/me');
        WM.trees[WM.me.address] = { folders: WM.me.folders, quota: WM.me.quota };
        await Promise.all(Object.keys(WM.open).filter(a => WM.open[a] && a !== WM.me.address).map(a => wmLoadTree(a, true)));
        renderWmFolders(); await wmLoadList(true);
    } catch (e) { }
}
async function wmLoadTree(addr, quiet) {
    try { const r = await api('GET', `/api/mail/folders?box=${encodeURIComponent(addr)}`); WM.trees[addr] = r; }
    catch (e) { if (!quiet) toast(e.message, true); WM.trees[addr] = { folders: [], error: e.message }; }
}

// ---------------------------------------------------------------- the shell: app bar | ribbon | folders | list | reading pane
function renderWmShell() {
    const me = WM.me;
    $('wm').innerHTML = `
    <nav class="wm-rail" aria-label="N8 Mail">
        <img class="wm-rail-logo" src="/static/n8logos/groupware-mini.svg" alt="N8M-Groupware" title="N8M-Groupware">
        <button class="wm-app" data-v="mail" title="${esc(wmT('Mail'))}"><span>✉️</span><small>${esc(wmT('Mail'))}</small></button>
        ${me.dav ? `<button class="wm-app" data-v="cal" title="${esc(wmT('Calendar'))}"><span>📅</span><small>${esc(wmT('Calendar'))}</small></button>
        <button class="wm-app" data-v="book" title="${esc(wmT('Contacts'))}"><span>👤</span><small>${esc(wmT('Contacts'))}</small></button>` : ''}
        <span class="grow"></span>
        ${WM_N8M() ? '' : `<a class="wm-app" href="/n8m" target="_blank" rel="noopener" title="${esc(wmT('Open N8M – N8-Mail as a web client of its own'))}"><span>🪟</span><small>N8M</small></a>`}
        <button class="wm-app" id="wmDevBtn" title="${esc(wmT('Phone & Outlook'))}"><span>📱</span><small>${esc(wmT('Devices'))}</small></button>
        <button class="wm-app" id="wmOofBtn" title="${esc(wmT('Automatic replies'))}"><span>🏖️</span><small>${esc(wmT('Away'))}</small></button>
        <button class="wm-app" id="wmRulesBtn" title="${esc(wmT('Rules'))}"><span>📋</span><small>${esc(wmT('Rules'))}</small></button>
        <button class="wm-app" id="wmSigBtn" title="${esc(wmT('Signatures'))}"><span>✍️</span><small>${esc(wmT('Signatures'))}</small></button>
    </nav>
    <div class="wm-ribbon" id="wmRibbon"></div>
    <aside class="wm-side" id="wmSide">
        <div class="wm-oofbar" id="wmOofBar" hidden></div>
        <nav id="wmFolders" class="wm-tree"></nav>
        <div class="wm-quota" id="wmQuota"></div>
        <details class="wm-help"><summary>📱 ${esc(wmT('Mail program'))}</summary>
            <div class="dim">IMAP <code>${esc(me.server.host)}</code> 993 SSL/TLS<br>SMTP <code>${esc(me.server.host)}</code> 465 SSL/TLS · 587 STARTTLS<br>${esc(wmT('User: your address · password: your N8M password'))}</div></details>
    </aside>
    <section class="wm-list">
        <div class="wm-lhead"><div class="wm-ltitle" id="wmLTitle"></div>
            <div class="wm-lfilter" role="tablist"><button data-f="all">${esc(wmT('All'))}</button><button data-f="unseen">${esc(wmT('Unread'))}</button><button data-f="flagged">⭐</button></div></div>
        <div class="wm-bulk" id="wmBulk" hidden></div>
        <div id="wmItems" class="wm-items"></div>
        <div class="wm-pager" id="wmPager"></div>
    </section>
    <section class="wm-read" id="wmRead"></section>
    <section class="wm-pim" id="wmPim" hidden></section>`;
    $('wm').querySelectorAll('.wm-app[data-v]').forEach(b => b.onclick = () => wmView(b.dataset.v));
    $('wmSigBtn').onclick = () => wmSigManager();
    $('wmOofBtn').onclick = () => wmOof();
    $('wmRulesBtn').onclick = () => wmRules();
    wmOofBar();
    $('wmDevBtn').onclick = () => wmDevices();
    $('wm').querySelectorAll('.wm-lfilter [data-f]').forEach(b => b.onclick = () => { WM.filter = b.dataset.f; renderWmList(); });
    renderWmFolders();
    wmShowEmpty();
    wmView(WM.view || 'mail', true);
}
// ✉️ / 📅 / 👤 – the three apps of N8 Mail; calendar and contacts live in webmail-pim.js
function wmView(v, first) {
    if (!WM.me.dav || !window.wmPimRender) v = 'mail';
    WM.view = v;
    const el = $('wm');
    el.classList.toggle('pim', v !== 'mail');
    el.dataset.view = v;
    el.querySelectorAll('.wm-app[data-v]').forEach(b => b.classList.toggle('active', b.dataset.v === v));
    $('wmPim').hidden = v === 'mail';
    renderWmRibbon();
    if (v !== 'mail') { renderWmFolders(); wmPimRender(v); } else { renderWmFolders(); if (!first) wmLoadList(true); }
}

// ---------------------------------------------------------------- 🎀 ribbon (like Outlook: tab „Start“ with groups)
function wmRibbonBtn(id, icon, label, big, disabled, title) {
    return `<button class="wm-rb ${big ? 'big' : ''}" id="${id}" ${disabled ? 'disabled' : ''} title="${esc(wmT(title || label))}"><span class="i">${icon}</span><span class="l">${esc(wmT(label))}</span></button>`;
}
function renderWmRibbon() {
    const r = $('wmRibbon'); if (!r) return;
    if (WM.view && WM.view !== 'mail') { r.innerHTML = window.wmPimRibbon ? wmPimRibbon(WM.view) : ''; if (window.wmPimRibbonBind) wmPimRibbonBind(WM.view); return; }
    const sel = WM.checked.size ? [...WM.checked] : WM.sel ? [WM.sel] : [];
    const none = !sel.length, one = sel.length === 1 && WM.msg && WM.msg.uid === sel[0];
    const junk = wmRole() === 'junk';
    const shareRef = wmBoxInfo().ref || WM.me.ref;
    r.innerHTML = `<div class="wm-rtabs"><span class="on">${esc(wmHomeTab())}</span><span class="wm-rbox" translate="no">${WM.box ? '👥 ' + esc(wmBoxInfo().name) + ' · ' : ''}${esc(wmAddr())}</span>
            <span class="grow"></span><label class="wm-search">🔎<input type="search" id="wmSearch" placeholder="${esc(wmT('Search'))}" value="${esc(WM.q)}"></label></div>
        <div class="wm-rgroups">
            <div class="wm-rg">${wmRibbonBtn('rbNew', '✏️', 'New mail', true)}</div>
            <div class="wm-rg">${wmRibbonBtn('rbDel', '🗑️', 'Delete', false, none || !wmCan('delete'))}${wmRibbonBtn('rbJunk', junk ? '📥' : '🚫', junk ? 'Not spam' : 'Junk', false, none || !wmCan('delete'))}
                ${wmRibbonBtn('rbMove', '📁', 'Move', false, none || !wmCan('delete'))}<span class="wm-rgl">${esc(wmT('Delete'))}</span></div>
            <div class="wm-rg">${wmRibbonBtn('rbReply', '↩', 'Reply', false, !one)}${wmRibbonBtn('rbAll', '↩↩', 'Reply all', false, !one)}${wmRibbonBtn('rbFwd', '↪', 'Forward', false, !one)}<span class="wm-rgl">${esc(wmT('Respond'))}</span></div>
            <div class="wm-rg">${wmRibbonBtn('rbRead', '✉️', 'Read / Unread', false, none || !wmCan('write'))}${wmRibbonBtn('rbFlag', '⭐', 'Flag', false, none || !wmCan('write'))}<span class="wm-rgl">${esc(wmT('Tags'))}</span></div>
            <div class="wm-rg">${wmRibbonBtn('rbShare', '🔑', 'Permissions', false, !shareRef || !(WM.box ? wmCan('manage') || WM.me.admin : true), 'Who may open this mailbox')}
                ${wmRibbonBtn('rbReload', '🔄', 'Refresh')}<span class="wm-rgl">${esc(wmT('Mailbox'))}</span></div>
        </div>`;
    const pick = () => WM.checked.size ? [...WM.checked] : WM.sel ? [WM.sel] : [];
    $('rbNew').onclick = () => wmCompose();
    $('rbDel').onclick = () => wmAct('delete', pick());
    $('rbJunk').onclick = () => wmAct(junk ? 'inbox' : 'spam', pick());
    $('rbMove').onclick = e => { const b = e.currentTarget.getBoundingClientRect(); wmMoveMenu(b.left, b.bottom, pick()); };
    $('rbReply').onclick = () => wmCompose('reply'); $('rbAll').onclick = () => wmCompose('all'); $('rbFwd').onclick = () => wmCompose('fwd');
    $('rbRead').onclick = () => { const u = pick(), it = (WM.list.items || []).find(x => x.uid === u[0]); wmAct(it && it.seen ? 'unseen' : 'seen', u); };
    $('rbFlag').onclick = () => { const u = pick(), it = (WM.list.items || []).find(x => x.uid === u[0]); wmAct(it && it.flagged ? 'unflag' : 'flag', u); };
    $('rbShare').onclick = () => wmShareDialog('box', shareRef, wmBoxInfo().name + ' <' + wmAddr() + '>');
    $('rbReload').onclick = () => wmRefresh();
    let t; $('wmSearch').oninput = e => { clearTimeout(t); t = setTimeout(() => { WM.q = e.target.value.trim(); WM.page = 0; wmLoadList(); }, 400); };
}

// ---------------------------------------------------------------- 📂 folder tree: own mailbox, then shared mailboxes
// 2.68: a real tree like Exchange – own folders on the top level next to the inbox, sub-folders anywhere; create, rename,
// move (also by drag & drop), delete (into „Deleted items“), empty, mark all as read; drop messages on a folder to move them.
const wmFKey = (a, n) => a + '\u0001' + n;
function wmFolderRows(b, fl) {
    const closed = WM.fclosed, rows = [];
    const hidden = new Set();
    for (const f of fl) {
        if (f.parent && (hidden.has(f.parent) || closed.has(wmFKey(b.address, f.parent)))) { hidden.add(f.name); continue; }
        const open = !closed.has(wmFKey(b.address, f.name));
        if (WM.fedit && WM.fedit.mode === 'rename' && WM.fedit.box === b.address && WM.fedit.folder === f.name) { rows.push(wmFolderInput(f.depth || 0)); continue; }
        rows.push(`<div class="wm-frow" style="--d:${f.depth || 0}">${f.children ? `<button class="wm-ftw" data-tw="${esc(f.name)}" data-b="${esc(b.address)}" aria-label="${esc(wmT(open ? 'Collapse' : 'Expand'))}" aria-expanded="${open}">${open ? '▾' : '▸'}</button>` : '<span class="wm-ftw"></span>'}
            <button class="wm-folder ${b.address === wmAddr() && f.name === WM.folder ? 'active' : ''} ${f.noselect ? 'nosel' : ''}" data-b="${esc(b.address)}" data-f="${esc(f.name)}" draggable="${f.role ? 'false' : 'true'}" title="${esc(wmPath(f, fl))}">
            <span class="wm-fname"><span class="wm-fic" aria-hidden="true">${FOLDER_ICON[f.role] || '📁'}</span><span class="wm-flbl" ${f.role ? '' : 'translate="no"'}>${esc(wmFolderLabel(f))}</span></span>${f.unseen ? `<span class="cnt">${f.unseen}</span>` : f.role === 'drafts' && f.total ? `<span class="cnt dim">[${f.total}]</span>` : ''}</button></div>`);
        if (WM.fedit && WM.fedit.mode === 'create' && WM.fedit.box === b.address && WM.fedit.after === f.name) rows.push(wmFolderInput(WM.fedit.depth));
    }
    return rows;
}
function wmFolderInput(depth) {
    const e = WM.fedit;
    return `<div class="wm-frow wm-fnew" style="--d:${depth}"><span class="wm-ftw"></span><span class="wm-fic" aria-hidden="true">📁</span>
        <input id="wmFIn" class="wm-fin" maxlength="80" value="${esc(e.value || '')}" placeholder="${esc(wmT(e.mode === 'rename' ? 'New name' : 'Folder name'))}" aria-label="${esc(wmT('Folder name'))}"></div>`;
}
function renderWmFolders() {
    const el = $('wmFolders'); if (!el) return;
    if (WM.view && WM.view !== 'mail') { el.innerHTML = window.wmPimSide ? wmPimSide(WM.view) : ''; if (window.wmPimSideBind) wmPimSideBind(WM.view); $('wmQuota').innerHTML = ''; return; }
    WM.fclosed = WM.fclosed || new Set();
    const boxes = (WM.me.boxes && WM.me.boxes.length) ? WM.me.boxes : [{ address: WM.me.address, name: WM.me.name, type: 'own', rights: Object.keys(WM_RIGHT), ref: WM.me.ref }];
    el.innerHTML = boxes.map(b => {
        const open = !!WM.open[b.address], tree = WM.trees[b.address];
        const unseen = tree && tree.folders ? (tree.folders.find(f => f.role === 'inbox') || {}).unseen || 0 : 0;
        const canNew = (b.rights || []).includes('write');
        const head = `<div class="wm-boxhw"><button class="wm-boxh ${open ? 'open' : ''}" data-box="${esc(b.address)}" title="${esc(b.address)}">
            <span class="tw">${open ? '▾' : '▸'}</span><span class="nm" translate="no">${b.type === 'own' ? esc(b.name || b.address) : (b.type === 'shared' ? '👥 ' : '👤 ') + esc(b.name)}</span>
            ${!open && unseen ? `<span class="badge">${unseen}</span>` : ''}${b.type !== 'own' && !(b.rights || []).includes('read') ? '<span class="dim" title="' + esc(wmT('Send only')) + '">📤</span>' : ''}</button>
            ${open && canNew && (b.rights || []).includes('read') ? `<button class="wm-fadd" data-newtop="${esc(b.address)}" title="${esc(wmT('New folder'))}" aria-label="${esc(wmT('New folder'))}">＋</button>` : ''}</div>`;
        if (!open || !(b.rights || []).includes('read')) return `<div class="wm-boxg">${head}</div>`;
        const fl = tree ? tree.folders || [] : [];
        const top = WM.fedit && WM.fedit.mode === 'create' && WM.fedit.box === b.address && WM.fedit.after === '' ? wmFolderInput(0) : '';
        return `<div class="wm-boxg">${head}<div class="wm-boxf" data-box="${esc(b.address)}">${tree ? (fl.length ? wmFolderRows(b, fl).join('') + top
            : `<div class="dim wm-tree-err">${esc(tree.error || wmT('No folders'))}</div>`) : '<div class="dim wm-tree-err">…</div>'}
            ${tree && fl.length && canNew ? `<button class="wm-fnewlink" data-newtop="${esc(b.address)}">＋ ${esc(wmT('New folder'))}</button>` : ''}</div></div>`;
    }).join('');
    el.querySelectorAll('.wm-boxh').forEach(h => {
        h.onclick = async () => {
            const a = h.dataset.box; WM.open[a] = !WM.open[a];
            if (WM.open[a] && !WM.trees[a]) { renderWmFolders(); await wmLoadTree(a); }
            renderWmFolders();
        };
        h.oncontextmenu = e => wmBoxContext(e, h.dataset.box);
    });
    el.querySelectorAll('[data-tw]').forEach(t => t.onclick = e => {
        e.stopPropagation(); const k = wmFKey(t.dataset.b, t.dataset.tw);
        WM.fclosed.has(k) ? WM.fclosed.delete(k) : WM.fclosed.add(k); renderWmFolders();
    });
    el.querySelectorAll('[data-newtop]').forEach(t => t.onclick = () => wmFolderEdit(t.dataset.newtop, 'create', ''));
    el.querySelectorAll('.wm-folder[data-f]').forEach(b => {
        b.onclick = () => {
            if (b.classList.contains('nosel')) return;
            const a = b.dataset.b === WM.me.address ? '' : b.dataset.b;
            WM.box = a; WM.folder = b.dataset.f; WM.page = 0; WM.sel = null; WM.msg = null; WM.checked.clear();
            renderWmFolders(); renderWmRibbon(); wmLoadList(); wmShowEmpty();
            document.body.classList.remove('n8m-nav');
        };
        b.oncontextmenu = e => wmFolderContext(e, b.dataset.b, b.dataset.f);
        // drag & drop: a folder onto a folder (move it there), messages onto a folder (move them there)
        b.ondragstart = e => { e.dataTransfer.setData('application/x-n8-folder', JSON.stringify({ box: b.dataset.b, name: b.dataset.f })); e.dataTransfer.effectAllowed = 'move'; };
        b.ondragover = e => { const t = e.dataTransfer.types; if (t.includes('application/x-n8-folder') || t.includes('application/x-n8-mail')) { e.preventDefault(); b.classList.add('drop'); } };
        b.ondragleave = () => b.classList.remove('drop');
        b.ondrop = e => { e.preventDefault(); b.classList.remove('drop'); wmDrop(e, b.dataset.b, b.dataset.f); };
    });
    el.querySelectorAll('.wm-boxh').forEach(h => {           // a folder dropped on the mailbox name → top level
        h.ondragover = e => { if (e.dataTransfer.types.includes('application/x-n8-folder')) { e.preventDefault(); h.classList.add('drop'); } };
        h.ondragleave = () => h.classList.remove('drop');
        h.ondrop = e => { e.preventDefault(); h.classList.remove('drop'); wmDrop(e, h.dataset.box, ''); };
    });
    const inp = $('wmFIn');
    if (inp) {
        inp.focus(); inp.select();
        let done = false;
        const finish = async ok => { if (done) return; done = true; const v = inp.value.trim(); const e = WM.fedit; WM.fedit = null;
            if (!ok || !v || (e.mode === 'rename' && v === e.value)) return renderWmFolders();
            await wmFolderAct(e.box, e.mode === 'rename' ? { action: 'rename', folder: e.folder, name: v } : { action: 'create', parent: e.parent, name: v }); };
        inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); finish(true); } if (e.key === 'Escape') { e.preventDefault(); finish(false); } };
        inp.onblur = () => finish(true);
    }
    const q = (WM.trees[wmAddr()] || {}).quota;
    $('wmQuota').innerHTML = q ? `<div class="wm-qbar"><i style="width:${Math.min(100, q.used_kb / q.limit_kb * 100).toFixed(1)}%"></i></div>
        <div class="dim">${(q.used_kb / 1024).toFixed(1)} / ${(q.limit_kb / 1024).toFixed(0)} MB${WM.box ? ' · ' + esc(wmBoxInfo().name) : ''}</div>` : '';
}
const wmTreeOf = addr => ((WM.trees[addr] || {}).folders || []);
const wmBoxOf = addr => (WM.me.boxes || []).find(x => x.address === addr) || { address: addr, rights: Object.keys(WM_RIGHT), type: 'own' };
// inline editor in the tree (like Outlook on the web): mode create (parent "" = top level) or rename
function wmFolderEdit(addr, mode, folder) {
    const f = wmTreeOf(addr).find(x => x.name === folder);
    WM.open[addr] = true;
    if (mode === 'create') {
        if (folder) WM.fclosed.delete(wmFKey(addr, folder));       // the new folder shows right under its parent
        WM.fedit = { box: addr, mode, parent: folder, after: folder, depth: f ? (f.depth || 0) + 1 : 0, value: '' };
    } else WM.fedit = { box: addr, mode, folder, depth: f ? f.depth || 0 : 0, value: f ? f.label : '' };
    renderWmFolders();
}
function wmIsUnder(fl, f, anc) { let p = f.parent; while (p) { if (p === anc) return true; p = (fl.find(x => x.name === p) || {}).parent; } return false; }
async function wmFolderAct(addr, body) {
    const box = addr === WM.me.address ? '' : addr;
    try {
        const r = await api('POST', '/api/mail/folder', { box, ...body });
        WM.trees[addr] = { ...(WM.trees[addr] || {}), folders: r.folders };
        if (!box) WM.me.folders = r.folders;
        if (wmAddr() === addr && r.old && (WM.folder === r.old || WM.folder.startsWith(r.old + (r.folders.find(f => f.sep) || { sep: '.' }).sep))) {
            WM.folder = r.result === 'deleted' ? 'INBOX' : r.name + WM.folder.slice(r.old.length);
        }
        const msg = { create: 'Folder created', rename: 'Folder renamed', move: 'Folder moved', delete: r.result === 'deleted' ? 'Folder deleted' : 'Folder moved to Deleted items',
            empty: 'Folder emptied', read_all: 'All marked as read' }[body.action];
        if (msg) toast(wmT(msg));
        renderWmFolders(); renderWmRibbon(); if (wmAddr() === addr) wmLoadList(true);
        return r;
    } catch (e) { toast(e.message, true); renderWmFolders(); }
}
async function wmDrop(e, addr, target) {
    const dt = e.dataTransfer;
    const f = dt.getData('application/x-n8-folder');
    if (f) {
        const src = JSON.parse(f);
        if (src.box !== addr || src.name === target) return;
        const fl = wmTreeOf(addr), s = fl.find(x => x.name === src.name);
        if (!s || s.parent === target || (target && wmIsUnder(fl, fl.find(x => x.name === target) || {}, src.name))) return;
        return wmFolderAct(addr, { action: 'move', folder: src.name, parent: target });
    }
    const m = dt.getData('application/x-n8-mail');
    if (m && target) {
        const src = JSON.parse(m);
        if ((src.box || WM.me.address) !== addr || src.folder === target) return toast(wmT('Messages can only be moved within one mailbox'), true);
        try { await api('POST', '/api/mail/act', { box: src.box, folder: src.folder, uids: src.uids, action: 'move', to: target });
            WM.checked.clear(); if (src.uids.includes(WM.sel)) { WM.sel = null; wmShowEmpty(); } wmRefresh(); } catch (x) { toast(x.message, true); }
    }
}
async function wmFolderDelete(addr, f) {
    const inTrash = f.parent && wmTreeOf(addr).some(x => x.role === 'trash' && (f.name.startsWith(x.name + (f.sep || '.'))));
    const q = inTrash ? wmT('Delete the folder „{n}“ and everything in it for good?') : wmT('Move the folder „{n}“ and everything in it to Deleted items?');
    if (!confirm(q.replace('{n}', f.label))) return;
    wmFolderAct(addr, { action: 'delete', folder: f.name });
}
function wmFolderContext(e, addr, name) {
    e.preventDefault();
    const fl = wmTreeOf(addr), f = fl.find(x => x.name === name); if (!f) return;
    const r = wmBoxOf(addr).rights || [], w = r.includes('write'), del = r.includes('delete');
    const own = !f.role;
    const targets = [{ name: '', label: wmT('Top level'), icon: '⤒' }, ...fl.filter(x => x.name !== name && x.name !== f.parent && !wmIsUnder(fl, x, name) && !x.noselect)
        .map(x => ({ name: x.name, label: wmPath(x, fl), icon: FOLDER_ICON[x.role] || '📁' }))].filter(x => x.name !== f.parent);
    N8Ctx.show(e.clientX, e.clientY, [
        { icon: '📁', label: 'New subfolder', action: () => wmFolderEdit(addr, 'create', name), hidden: !w },
        { icon: '✏️', label: 'Rename', action: () => wmFolderEdit(addr, 'rename', name), hidden: !own || !(w && del) },
        { icon: '↗', label: 'Move', hidden: !own || !(w && del), sub: targets.map(t => ({ icon: t.icon, label: t.label, action: () => wmFolderAct(addr, { action: 'move', folder: name, parent: t.name }) })) },
        { sep: true },
        { icon: '✓', label: 'Mark all as read', action: () => wmFolderAct(addr, { action: 'read_all', folder: name }), hidden: !w || !f.unseen },
        { icon: '🧹', label: f.role === 'trash' || f.role === 'junk' ? 'Empty folder' : 'Empty folder (to Deleted items)', hidden: !del || (!f.total && !(f.role === 'trash' && f.children)),
            action: () => { if (confirm(wmT(f.role === 'trash' || f.role === 'junk' ? 'Delete everything in this folder for good?' : 'Move all messages of this folder to Deleted items?'))) wmFolderAct(addr, { action: 'empty', folder: name }); } },
        { sep: true },
        { icon: '🗑️', label: 'Delete folder', action: () => wmFolderDelete(addr, f), hidden: !own || !del },
    ]);
}
function wmBoxContext(e, addr) {
    e.preventDefault();
    const b = (WM.me.boxes || []).find(x => x.address === addr) || { address: addr, ref: WM.me.ref, type: 'own', rights: Object.keys(WM_RIGHT), name: WM.me.name };
    const canShare = b.type === 'own' || (b.rights || []).includes('manage') || WM.me.admin;
    N8Ctx.show(e.clientX, e.clientY, [
        { icon: '✏️', label: 'New mail from this mailbox', action: () => wmCompose(null, { from: addr }), hidden: !WM.me.send.some(s => s.address === addr) },
        { icon: '📁', label: 'New folder', action: () => wmFolderEdit(addr, 'create', ''), hidden: !(b.rights || []).includes('write') || !(b.rights || []).includes('read') },
        { icon: '🔑', label: 'Permissions …', action: () => wmShareDialog('box', b.ref, `${b.name} <${b.address}>`), hidden: !canShare },
        { icon: '📅', label: 'Share calendar …', action: () => wmShareDialog('cal', b.ref, `${b.name} <${b.address}>`), hidden: !canShare || !WM.me.dav },
        { icon: '🔄', label: 'Refresh', action: async () => { await wmLoadTree(addr); renderWmFolders(); } },
    ]);
}

// ---------------------------------------------------------------- 📋 the list of messages
function wmShowEmpty() {
    const r = $('wmRead'); if (!r) return;
    r.innerHTML = `<div class="wm-empty wm-brand"><img src="/static/n8logos/groupware-logo.svg" alt="N8M-Groupware" class="wm-banner">
        <div>✉️ ${esc(wmT('Choose a message'))}</div><div class="dim">${esc(wmT('Nothing is selected'))}</div></div>`;
    $('wm').classList.remove('reading');
}
async function wmLoadList(quiet) {
    try { WM.list = await api('GET', `/api/mail/list?folder=${encodeURIComponent(WM.folder)}&page=${WM.page}&q=${encodeURIComponent(WM.q)}${wmQ()}`); }
    catch (e) { if (!quiet) $('wmItems').innerHTML = `<div class="notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    renderWmList();
}
function renderWmList() {
    const L = WM.list; if (!L || !$('wmItems')) return;
    const sent = ['sent', 'drafts'].includes(wmRole());
    const f = wmFolders().find(x => x.name === WM.folder) || { name: WM.folder, role: '' };
    $('wmLTitle').innerHTML = `<b>${esc(wmFolderLabel(f))}</b>${WM.box ? ` <span class="dim" translate="no">· ${esc(wmBoxInfo().name)}</span>` : ''}`;
    $('wm').querySelectorAll('.wm-lfilter [data-f]').forEach(b => b.classList.toggle('on', b.dataset.f === WM.filter));
    const items = L.items.filter(m => WM.filter === 'unseen' ? !m.seen : WM.filter === 'flagged' ? m.flagged : true);
    let last = '', h = '';
    for (const m of items) {
        const g = wmGroup(m.date);
        if (g !== last) { h += `<div class="wm-grp">${esc(wmT(g))}</div>`; last = g; }
        const who = sent ? (m.to[0] || '') : (m.from.name || m.from.address);
        h += `<div class="wm-item ${m.seen ? '' : 'unseen'} ${WM.sel === m.uid ? 'active' : ''} ${m.flagged ? 'flagged' : ''}" data-uid="${m.uid}" tabindex="0" draggable="true">
            <label class="wm-avck">${wmAvatar(sent ? who : m.from.name, sent ? who : m.from.address)}<input type="checkbox" class="wm-ck" data-uid="${m.uid}" ${WM.checked.has(m.uid) ? 'checked' : ''} aria-label="${esc(wmT('Select'))}"></label>
            <div class="wm-who" translate="no">${esc(who)}</div>
            <div class="wm-when">${m.attachment ? '📎 ' : ''}${esc(wmDate(m.date))}</div>
            <div class="wm-subj" translate="no">${m.answered ? '<span class="wm-ans">↩</span> ' : ''}${esc(m.subject)}</div>
            <div class="wm-flags">${m.flagged ? '🚩' : ''}</div>
            ${m.preview ? `<div class="wm-prev" translate="no">${esc(m.preview)}</div>` : ''}</div>`;
    }
    $('wmItems').innerHTML = h || `<div class="wm-empty">📭 ${esc(wmT(WM.q ? 'Nothing found' : WM.filter !== 'all' ? 'Nothing here' : 'No messages'))}</div>`;
    const pages = Math.ceil(L.total / L.per);
    $('wmPager').innerHTML = pages > 1 ? `<button class="btn small" ${WM.page ? '' : 'disabled'} data-p="-1">‹</button><span class="dim">${WM.page + 1} / ${pages} · ${L.total}</span><button class="btn small" ${WM.page + 1 < pages ? '' : 'disabled'} data-p="1">›</button>`
        : `<span class="dim">${L.total} ${esc(wmT('messages'))}</span>`;
    $('wmPager').querySelectorAll('[data-p]').forEach(b => b.onclick = () => { WM.page += +b.dataset.p; wmLoadList(); });
    $('wmItems').querySelectorAll('.wm-item').forEach(it => {
        it.onclick = e => { if (e.target.closest('.wm-avck')) return; wmOpen(+it.dataset.uid); };
        it.onkeydown = e => { if (e.key === 'Enter') wmOpen(+it.dataset.uid); if (e.key === 'Delete' && wmCan('delete')) wmAct('delete', [+it.dataset.uid]); };
        it.oncontextmenu = e => wmListContext(e, +it.dataset.uid);
        it.ondragstart = e => {                          // 📂 2.68: drag messages onto a folder of the tree
            const u = +it.dataset.uid, uids = WM.checked.has(u) ? [...WM.checked] : [u];
            e.dataTransfer.setData('application/x-n8-mail', JSON.stringify({ box: WM.box, folder: WM.folder, uids }));
            e.dataTransfer.effectAllowed = 'move';
        };
    });
    $('wmItems').querySelectorAll('.wm-ck').forEach(c => c.onchange = () => { c.checked ? WM.checked.add(+c.dataset.uid) : WM.checked.delete(+c.dataset.uid); renderWmBulk(); renderWmRibbon(); });
    $('wmItems').classList.toggle('checking', WM.checked.size > 0);
    renderWmBulk();
}
function renderWmBulk() {
    const n = WM.checked.size, b = $('wmBulk');
    b.hidden = !n;
    $('wmItems').classList.toggle('checking', n > 0);
    if (!n) return;
    b.innerHTML = `<span>${n} ${esc(wmT('selected'))}</span><button class="btn small" data-a="clear">✕</button>`;
    b.querySelector('[data-a="clear"]').onclick = () => { WM.checked.clear(); renderWmList(); renderWmRibbon(); };
}
async function wmAct(action, uids) {
    if (!uids || !uids.length) return;
    try {
        await api('POST', '/api/mail/act', { box: WM.box, folder: WM.folder, uids, action });
        WM.checked.clear();
        if (['delete', 'spam', 'inbox'].includes(action) && uids.includes(WM.sel)) { WM.sel = null; WM.msg = null; wmShowEmpty(); }
        await wmRefresh(); renderWmRibbon();
    } catch (e) { toast(e.message, true); }
}
function wmMoveMenu(x, y, uids) {
    if (!uids.length) return;
    N8Ctx.show(x, y, wmFolders().filter(f => f.name !== WM.folder && !f.noselect).map(f => ({ icon: FOLDER_ICON[f.role] || '📁', label: wmPath(f),
        action: async () => { try { await api('POST', '/api/mail/act', { box: WM.box, folder: WM.folder, uids, action: 'move', to: f.name }); WM.checked.clear(); if (uids.includes(WM.sel)) { WM.sel = null; wmShowEmpty(); } wmRefresh(); } catch (e) { toast(e.message, true); } } })));
}

// ---------------------------------------------------------------- 📖 reading pane
async function wmOpen(uid) {
    WM.sel = uid; renderWmList();
    $('wm').classList.add('reading');
    $('wmRead').innerHTML = '<div class="wm-empty">…</div>';
    let m; try { m = await api('GET', `/api/mail/msg?folder=${encodeURIComponent(WM.folder)}&uid=${uid}${wmQ()}`); } catch (e) { $('wmRead').innerHTML = `<div class="notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    WM.msg = m;
    renderWmRibbon();
    const chk = Object.entries(m.checks || {}).filter(([, v]) => v).map(([k, v]) => `<span class="badge ${v === 'pass' ? 'ok' : v === 'none' ? '' : 'err'}">${k.toUpperCase()} ${esc(v)}</span>`).join(' ');
    const fp = (window.parseAddr ? parseAddr(m.from) : { name: m.from, email: '' });
    const q = `folder=${encodeURIComponent(WM.folder)}&uid=${m.uid}${wmQ()}`;
    $('wmRead').innerHTML = `
        <div class="wm-rtop"><button class="btn small wm-back" id="wmBack">← ${esc(wmT('Back'))}</button><h2 class="wm-h" translate="no">${esc(m.subject || '(no subject)')}</h2></div>
        <div class="wm-card">
            <div class="wm-meta" translate="no">${wmAvatar(fp.name, fp.email, 'big')}<div class="wm-mtext"><div><b>${esc(fp.name || fp.email)}</b> ${fp.name ? `<span class="dim">&lt;${esc(fp.email)}&gt;</span>` : ''}</div>
                <div class="dim">${esc(wmT('to'))} ${esc(m.to)}${m.cc ? ' · cc ' + esc(m.cc) : ''}</div>
                <div class="dim">${m.date ? esc(new Date(m.date * 1000).toLocaleString(N8Kit.locale(), { weekday: 'short', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })) : ''} ${chk}${m.spam ? ' <span class="badge warn">Spam</span>' : ''}</div></div>
                <div class="wm-ricons"><button class="wm-ib" id="wmReply" title="${esc(wmT('Reply'))}">↩</button><button class="wm-ib" id="wmReplyAll" title="${esc(wmT('Reply all'))}">↩↩</button>
                    <button class="wm-ib" id="wmFwd" title="${esc(wmT('Forward'))}">↪</button><button class="wm-ib" id="wmMore" title="${esc(wmT('More'))}">⋯</button></div></div>
            <div id="wmInvite"></div>
            ${m.attachments.length ? `<div class="wm-atts">${m.attachments.map(a => `<a class="wm-att" href="/api/mail/att?${q}&part=${a.part}" translate="no"><span>📎</span><span><b>${esc(a.name)}</b><small class="dim">${wmSize(a.size)}</small></span></a>`).join('')}</div>` : ''}
            ${m.html ? `<div class="wm-htmlbar"><button class="btn small" id="wmText">📝 Text</button><button class="btn small" id="wmHtml">🌐 HTML</button><button class="btn small" id="wmImg" hidden>🖼️ ${esc(wmT('Load images'))}</button></div>` : ''}
            <div class="wm-body" id="wmBody"></div></div>`;
    const showText = () => { $('wmBody').innerHTML = `<pre class="wm-text" translate="no">${esc(m.text || '')}</pre>`; if ($('wmImg')) $('wmImg').hidden = true; };
    const showHtml = images => {
        $('wmBody').innerHTML = `<iframe class="wm-frame" sandbox="allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer"
            src="/api/mail/html?${q}&images=${images ? 1 : 0}"></iframe>`;
        if ($('wmImg')) $('wmImg').hidden = images;
    };
    if (m.html) { $('wmText').onclick = showText; $('wmHtml').onclick = () => showHtml(false); $('wmImg').onclick = () => showHtml(true); showHtml(false); } else showText();
    $('wmBack').onclick = () => { WM.sel = null; WM.msg = null; wmShowEmpty(); renderWmList(); renderWmRibbon(); };
    $('wmReply').onclick = () => wmCompose('reply'); $('wmReplyAll').onclick = () => wmCompose('all'); $('wmFwd').onclick = () => wmCompose('fwd');
    $('wmMore').onclick = e => { const b = e.currentTarget.getBoundingClientRect(); wmListContext({ preventDefault() { }, clientX: b.left, clientY: b.bottom }, uid); };
    if (m.invite && window.wmInviteCard && !WM.box) wmInviteCard(m);
    if (!WM.list.items.find(x => x.uid === uid)?.seen && wmCan('write')) setTimeout(wmRefresh, 400);
}

// ---------------------------------------------------------------- 🔑 permissions (mailbox or calendar) – like Outlook's „Permissions“ dialog
async function wmShareDialog(kind, ref, title) {
    let d; try { d = await api('GET', `/api/mail/shares?kind=${kind}&ref=${encodeURIComponent(ref)}`); } catch (e) { return toast(e.message, true); }
    const lvl = rights => { const p = d.presets.find(p => p.rights.length === rights.filter(r => d.rights.includes(r) && !r.startsWith('send')).length && p.rights.every(r => rights.includes(r))); return p ? p.id : 'custom'; };
    const draw = () => {
        const taken = new Set(d.grants.map(g => g.grantee));
        const cands = [{ grantee: '*', label: wmT('All users') }, ...d.groups, ...d.people].filter(c => !taken.has(c.grantee));
        modal(`<h3>🔑 ${esc(wmT(kind === 'cal' ? 'Calendar permissions' : 'Mailbox permissions'))}</h3>
            <div class="subt" translate="no">${esc(title)}</div>
            <div class="wm-perm">${d.grants.length ? `<table class="tbl"><thead><tr><th>${esc(wmT('Person or group'))}</th><th>${esc(wmT('Permission level'))}</th>${d.rights.map(r => `<th class="c">${esc(wmT(WM_RIGHT[r]))}</th>`).join('')}<th></th></tr></thead>
                <tbody>${d.grants.map(g => `<tr data-g="${esc(g.grantee)}"><td translate="no">${g.grantee === '*' ? '🌐 ' + esc(wmT('All users')) : esc(g.label)}</td>
                    <td><select class="wm-plvl">${d.presets.map(p => `<option value="${p.id}" ${lvl(g.rights) === p.id ? 'selected' : ''}>${esc(wmT(p.label))}</option>`).join('')}<option value="custom" ${lvl(g.rights) === 'custom' ? 'selected' : ''}>${esc(wmT('Custom'))}</option></select></td>
                    ${d.rights.map(r => `<td class="c"><input type="checkbox" data-r="${r}" ${g.rights.includes(r) ? 'checked' : ''} aria-label="${esc(wmT(WM_RIGHT[r]))}"></td>`).join('')}
                    <td><button class="btn small danger" data-del title="${esc(wmT('Remove'))}">🗑</button></td></tr>`).join('')}</tbody></table>`
                : `<div class="dim">${esc(wmT(kind === 'cal' ? 'Nobody else sees this calendar yet.' : 'Nobody else has access to this mailbox yet.'))}</div>`}</div>
            <form class="wm-padd" data-submit=""><select id="wpWho">${cands.map(c => `<option value="${esc(c.grantee)}">${esc(c.label)}${c.address ? ' · ' + esc(c.address) : ''}</option>`).join('')}</select>
                <select id="wpLvl">${d.presets.map(p => `<option value="${p.id}">${esc(wmT(p.label))}</option>`).join('')}</select><button class="btn primary" id="wpAdd" ${cands.length ? '' : 'disabled'}>＋ ${esc(wmT('Add'))}</button></form>
            <div class="dim wm-phelp">${esc(wmT(kind === 'cal' ? 'Reviewer: sees the appointments · Editor: also creates, changes and deletes · Owner: also gives permissions. CalDAV programs show shared calendars under their own address.'
                : 'Reviewer: reads · Author: also marks and files · Editor: also deletes · Full access: also gives permissions. „Send as“ and „Send on behalf“ let someone write from this address.'))}</div>
            <div class="actions"><span class="grow"></span><button class="btn primary" data-click="closeModal">${esc(wmT('Done'))}</button></div>`, false, true);
        const save = async (grantee, rights) => {
            try { const r = await api('POST', '/api/mail/shares', { kind, ref, grantee, rights }); d.grants = r.grants; toast('🔑 ' + wmT(r.message)); draw(); }
            catch (e) { toast(e.message, true); draw(); }
        };
        document.querySelectorAll('.wm-perm tr[data-g]').forEach(tr => {
            const g = tr.dataset.g, cur = () => [...tr.querySelectorAll('[data-r]')].filter(x => x.checked).map(x => x.dataset.r);
            tr.querySelectorAll('[data-r]').forEach(x => x.onchange = () => save(g, cur()));
            tr.querySelector('.wm-plvl').onchange = e => { const p = d.presets.find(p => p.id === e.target.value); if (p) save(g, [...p.rights, ...cur().filter(r => r.startsWith('send'))]); };
            tr.querySelector('[data-del]').onclick = () => save(g, []);
        });
        if ($('wpAdd')) $('wpAdd').onclick = () => save($('wpWho').value, d.presets.find(p => p.id === $('wpLvl').value).rights);
    };
    draw();
}
window.wmShareDialog = wmShareDialog;
function wmQuoteHtml(m) {
    const head = `${esc(wmT('On'))} ${m.date ? esc(new Date(m.date * 1000).toLocaleString(N8Kit.locale())) : ''}, ${esc(m.from)}:`;
    return `<div><br></div><div>${head}</div><blockquote style="margin: 0 0 0 6px; padding-left: 10px; border-left: 3px solid #9aa4b6; color: #555">${esc(m.text || '').replace(/\n/g, '<br>')}</blockquote>`;
}
// ✍️ 2.38: signatures – kept on the server; the admins' server signature is offered to everybody
async function wmSigs() { try { WM.sigs = await api('GET', '/api/mail/signatures'); } catch (e) { WM.sigs = { items: [], server: '', force: false }; } return WM.sigs; }
function wmSigOptions(sel) {
    const S_ = WM.sigs || { items: [] };
    return `<option value="">${esc(wmT('No signature'))}</option>` + S_.items.map(x => `<option value="${x.id}" ${String(sel) === String(x.id) ? 'selected' : ''}>${esc(x.name)}</option>`).join('')
        + (S_.server && !S_.force ? `<option value="server" ${sel === 'server' ? 'selected' : ''}>🏢 ${esc(wmT('Server signature'))}</option>` : '');
}
function wmSigHtml(v) {
    if (!v) return '';
    if (v === 'server') return WM.sigs.server;
    const x = (WM.sigs.items || []).find(i => String(i.id) === String(v));
    return x ? x.html : '';
}
async function wmCompose(kind, preset) {
    const m = WM.msg;
    preset = preset || {};
    let to = preset.to || '', cc = '', subject = preset.subject || '', body = '', irt = '', refs = '';
    if (kind && m) {
        const re = s => /^(re|aw|antw):/i.test(s) ? s : 'Re: ' + s;
        if (kind === 'fwd') {
            subject = /^(fwd?|wg):/i.test(m.subject) ? m.subject : 'Fwd: ' + m.subject;
            body = `<div><br></div><div>-------- ${esc(wmT('Forwarded message'))} --------</div><div>From: ${esc(m.from)}<br>To: ${esc(m.to)}<br>Subject: ${esc(m.subject)}</div><div><br></div><div>${esc(m.text || '').replace(/\n/g, '<br>')}</div>`;
        } else {
            to = m.reply_to || m.from; subject = re(m.subject || ''); body = wmQuoteHtml(m); irt = m.message_id; refs = m.references;
            if (kind === 'all') cc = [m.to, m.cc].filter(Boolean).join(', ').split(',').map(x => x.trim()).filter(x => x && !x.toLowerCase().includes(wmAddr())).join(', ');
        }
    }
    await wmSigs();
    const defSig = ((WM.sigs.items || []).find(i => kind && kind !== 'fwd' ? i.def_reply : i.def_new) || {}).id || '';
    const atts = [];
    // 2.49: own address and aliases, shared mailboxes with „Send as“ or „Send on behalf“ – the open mailbox first
    const sendOpts = (WM.me.send && WM.me.send.length) ? WM.me.send : [WM.me.address, ...(WM.me.aliases || [])].map(a => ({ address: a, mode: 'own', name: WM.me.name }));
    const want = preset.from || (WM.box && sendOpts.some(o => o.address === WM.box) ? WM.box : WM.me.address);
    const MODE = { as: 'Send as', behalf: 'on behalf of' };
    modal(`<h3>✏️ ${esc(wmT(kind === 'fwd' ? 'Forward' : kind ? 'Reply' : 'New message'))}</h3>
        <form id="wmForm" class="wm-compose" data-submit="">
            <div class="row"><label for="wcFrom">${esc(wmT('From'))}</label><select id="wcFrom" translate="no">${sendOpts.map(o => `<option value="${esc(o.address)}" ${o.address === want ? 'selected' : ''}>${esc(o.mode === 'behalf' ? WM.me.name + ' – ' + wmT('on behalf of') + ' ' + o.name : o.name)} &lt;${esc(o.address)}&gt;${o.mode === 'as' ? ' · ' + esc(wmT(MODE.as)) : ''}</option>`).join('')}</select></div>
            <div class="row"><label for="wcTo">${esc(wmT('To'))}</label><input type="text" id="wcTo" value="${esc(to)}" placeholder="name@example.org, …" translate="no" autocomplete="off"></div>
            <div class="row"><label for="wcCc">Cc</label><input type="text" id="wcCc" value="${esc(cc)}" translate="no" autocomplete="off"></div>
            <div class="row"><label for="wcBcc">Bcc</label><input type="text" id="wcBcc" translate="no" autocomplete="off"></div>
            <div class="row"><label for="wcSubj">${esc(wmT('Subject'))}</label><input type="text" id="wcSubj" value="${esc(subject)}" translate="no"></div>
            <div id="wcEd"></div>
            <div class="wm-catts" id="wcAtts"></div>
            <div class="actions"><label class="btn">📎 ${esc(wmT('Attach'))}<input type="file" id="wcFile" multiple hidden></label>
                <label class="wm-sigsel">✍️ <select id="wcSig">${wmSigOptions(defSig)}</select></label>${WM.sigs.force ? `<span class="dim" title="${esc(wmT('Added by the server'))}">🏢 ${esc(wmT('+ server signature'))}</span>` : ''}<span class="grow"></span>
                <button type="button" class="btn" data-click="closeModal">${esc(wmT('Cancel'))}</button><button type="button" class="btn primary" id="wcSend">📤 ${esc(wmT('Send'))}</button></div>
        </form>`, false, true);
    const ed = N8Editor.create($('wcEd'), {
        html: body, minHeight: 280, placeholder: wmT('Your message …'),
        upload: async f => ({ src: await newsShrinkMail(f), alt: f.name }),          // pictures go along inline (cid:) – made small in the browser
        // 🗂️ admins: logos and pictures of the gallery – as PNG, so every mail program shows them (no SVG in mails)
        gallery: S.me && ['admin', 'superadmin'].includes(S.me.role) && window.N8Gallery
            ? async () => { const r = await N8Gallery.pick(); return r && { src: await N8Gallery.asDataUrl(r.src, r.item && r.item.kind === 'logo' ? 1200 : 800), alt: r.alt }; } : null,
    });
    // the signature sits in its own block at the end (or above the quote of a reply) and is swapped when another is chosen
    let sigNode = null;
    const setSig = v => {
        if (sigNode) sigNode.remove();
        sigNode = null;
        const h = wmSigHtml(v); if (!h) return;
        sigNode = document.createElement('div'); sigNode.className = 'wm-sig'; sigNode.innerHTML = '<div><br></div><div>-- </div>' + h;
        const q = ed.el.querySelector('blockquote');
        if (q && kind && kind !== 'fwd') ed.el.insertBefore(sigNode, q.previousElementSibling || q); else ed.el.appendChild(sigNode);
    };
    setSig(defSig);
    $('wcSig').onchange = e => setSig(e.target.value);
    const paintAtts = () => { $('wcAtts').innerHTML = atts.map((a, i) => `<span class="badge">📎 ${esc(a.name)} · ${wmSize(a.size)} <a href="#" data-i="${i}">✕</a></span>`).join(' ');
        $('wcAtts').querySelectorAll('[data-i]').forEach(x => x.onclick = e => { e.preventDefault(); atts.splice(+x.dataset.i, 1); paintAtts(); }); };
    $('wcFile').onchange = async e => {
        for (const f of e.target.files) {
            if (atts.reduce((s, a) => s + a.size, 0) + f.size > 20 * 1048576) { toast(wmT('Attachments larger than 20 MB.'), true); break; }
            const data = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(String(fr.result).split(',')[1]); fr.readAsDataURL(f); });
            atts.push({ name: f.name, type: f.type || 'application/octet-stream', size: f.size, data });
        }
        e.target.value = ''; paintAtts();
    };
    if (window.wmContactsAutocomplete) ['wcTo', 'wcCc', 'wcBcc'].forEach(id => wmContactsAutocomplete($(id)));
    $('wcSend').onclick = async e => {
        e.target.disabled = true;
        try {
            const r = await api('POST', '/api/mail/send', { from: $('wcFrom').value, to: $('wcTo').value, cc: $('wcCc').value, bcc: $('wcBcc').value, subject: $('wcSubj').value,
                html: ed.html(), text: ed.text(), in_reply_to: irt, references: refs, attachments: atts, ics: preset.ics || null,
                reply_folder: kind && kind !== 'fwd' ? WM.folder : '', reply_uid: kind && kind !== 'fwd' && m ? m.uid : 0, reply_box: wmAddr() });
            closeModal(); toast('📤 ' + (r.message || 'Sent')); wmRefresh();
        } catch (x) { toast(x.message, true); e.target.disabled = false; }
    };
    if (to) ed.focus('start'); else $('wcTo').focus();
}
// pictures for the mail: made smaller in the browser (like the news, max. 1600 px) – as data URL, the server sends them inline
function newsShrinkMail(file) {
    if (window.newsShrink) return newsShrink(file);
    return new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(file); });
}
// ✍️ manage the signatures (Webmail → ✍️ Signatures)
async function wmSigManager() {
    await wmSigs();
    let cur = null, ed = null;
    const draw = () => {
        const L = WM.sigs.items || [];
        modal(`<h3>✍️ ${esc(wmT('Signatures'))}</h3>
            <div class="wm-sigm"><div class="wm-sigl">${L.map(x => `<button class="wm-sigi ${cur && cur.id === x.id ? 'on' : ''}" data-id="${x.id}"><b>${esc(x.name)}</b>
                    <small>${x.def_new ? esc(wmT('new mails')) : ''}${x.def_new && x.def_reply ? ' · ' : ''}${x.def_reply ? esc(wmT('replies')) : ''}</small></button>`).join('')}
                <button class="btn small" id="sgNew">＋ ${esc(wmT('New signature'))}</button>
                ${WM.sigs.server ? `<div class="wm-sigsrv"><div class="dim">🏢 ${esc(wmT('Server signature'))}${WM.sigs.force ? ' · ' + esc(wmT('always added')) : ''}</div><div class="wm-sigprev">${WM.sigs.server}</div></div>` : ''}</div>
            <div class="wm-sige">${cur ? `<div class="row"><label for="sgName">${esc(wmT('Name'))}</label><input type="text" id="sgName" maxlength="60" value="${esc(cur.name || '')}"></div>
                <div id="sgEd"></div>
                <div class="news-flags"><label class="switch-row"><label class="switch"><input type="checkbox" id="sgNewDef" ${cur.def_new ? 'checked' : ''}><span></span></label> ${esc(wmT('Default for new mails'))}</label>
                    <label class="switch-row"><label class="switch"><input type="checkbox" id="sgRepDef" ${cur.def_reply ? 'checked' : ''}><span></span></label> ${esc(wmT('Default for replies and forwards'))}</label></div>
                <div class="actions">${cur.id ? `<button class="btn danger" id="sgDel">🗑</button>` : ''}<span class="grow"></span>${WM.sigs.server ? `<button class="btn" id="sgFromSrv">🏢 ${esc(wmT('Start from the server signature'))}</button>` : ''}<button class="btn primary" id="sgSave">💾 ${esc(wmT('Save'))}</button></div>`
                : `<div class="dim" style="padding:20px">${esc(wmT('Choose a signature or create a new one. Signatures are kept on the server – they are the same on every device.'))}</div>`}</div></div>
            <div class="actions"><button class="btn" data-click="closeModal">${esc(wmT('Close'))}</button></div>`, false, true);
        document.querySelectorAll('.wm-sigi').forEach(b => b.onclick = () => { cur = L.find(x => x.id === +b.dataset.id); draw(); });
        $('sgNew').onclick = () => { cur = { name: '', html: '', def_new: !L.length, def_reply: !L.length }; draw(); };
        if (!cur) return;
        ed = N8Editor.create($('sgEd'), { html: cur.html, minHeight: 160, upload: async f => ({ src: await newsShrinkMail(f), alt: f.name }) });
        if ($('sgFromSrv')) $('sgFromSrv').onclick = () => ed.setHtml(WM.sigs.server);
        $('sgSave').onclick = async () => {
            try { const r = await api('POST', '/api/mail/signatures', { id: cur.id, name: $('sgName').value, html: ed.html(), def_new: $('sgNewDef').checked, def_reply: $('sgRepDef').checked });
                await wmSigs(); cur = WM.sigs.items.find(x => x.id === r.item.id); toast('💾'); draw(); } catch (e) { toast(e.message, true); }
        };
        if ($('sgDel')) $('sgDel').onclick = async () => { try { await api('DELETE', `/api/mail/signatures/${cur.id}`); await wmSigs(); cur = null; draw(); } catch (e) { toast(e.message, true); } };
    };
    draw();
}
// 🏖️ 2.55: automatic replies like Exchange – the mail server answers (Sieve), also when no program is open
const wmDt = ts => { if (!ts) return ''; const d = new Date(ts * 1000), z = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`; };
async function wmOofBar() {
    const bar = $('wmOofBar'); if (!bar) return;
    let o; try { o = await api('GET', '/api/mail/oof'); } catch (e) { return; }
    bar.hidden = !o.active;
    bar.innerHTML = o.active ? `🏖️ <b>${esc(wmT('Automatic replies are on'))}</b>${o.state === 2 ? ` <span class="dim">${esc(wmT('until'))} ${esc(new Date(o.end * 1000).toLocaleString())}</span>` : ''}
        <button class="btn small" id="wmOofOff">${esc(wmT('Switch off'))}</button>` : '';
    if (o.active) $('wmOofOff').onclick = async () => { try { await api('POST', '/api/mail/oof', { state: 0 }); toast('🏖️ ' + wmT('Automatic replies are off')); wmOofBar(); } catch (e) { toast(e.message, true); } };
}
async function wmOof() {
    let o; try { o = await api('GET', '/api/mail/oof'); } catch (e) { return toast(e.message, true); }
    const now = Date.now() / 1000;
    modal(`<h3>🏖️ ${esc(wmT('Automatic replies'))}</h3>
        <p class="dim">${esc(wmT('Like Exchange: the mail server answers every sender once a day – also when Outlook, phone and webmail are closed. Phones and Outlook (ActiveSync) show and change the same setting.'))}</p>
        ${o.live ? '' : `<div class="notice-box">⚠️ ${esc(wmT('The mail server of this machine is not switched on – the setting is kept and works as soon as it runs'))}</div>`}
        <div class="wm-oof">
            <label class="switch-row"><input type="radio" name="oofSt" value="0" ${o.state === 0 ? 'checked' : ''}> ${esc(wmT('Do not send automatic replies'))}</label>
            <label class="switch-row"><input type="radio" name="oofSt" value="1" ${o.state === 1 ? 'checked' : ''}> ${esc(wmT('Send automatic replies'))}</label>
            <label class="switch-row"><input type="radio" name="oofSt" value="2" ${o.state === 2 ? 'checked' : ''}> ${esc(wmT('Only send during this time range'))}</label>
            <div class="row wm-oof-span"><label>${esc(wmT('Start time'))}</label><input type="datetime-local" id="oofStart" value="${esc(wmDt(o.start || now))}">
                <label>${esc(wmT('End time'))}</label><input type="datetime-local" id="oofEnd" value="${esc(wmDt(o.end || now + 7 * 86400))}"></div>
            <div class="row"><label for="oofSubj">${esc(wmT('Subject'))}</label><input type="text" id="oofSubj" maxlength="200" placeholder="${esc(wmT('Automatic reply'))}" value="${esc(o.subject || '')}"></div>
            <h4>🏢 ${esc(wmT('Inside my organization'))}</h4>
            <textarea id="oofInt" rows="5" maxlength="4000" placeholder="${esc(wmT('Reply to senders of our own mail domains'))}">${esc(o.internal || '')}</textarea>
            <h4>🌍 ${esc(wmT('Outside my organization'))}</h4>
            <select id="oofMode"><option value="0">${esc(wmT('No automatic replies outside'))}</option><option value="1">${esc(wmT('Only to my contacts'))}</option><option value="2">${esc(wmT('To everybody outside'))}</option></select>
            <textarea id="oofExt" rows="5" maxlength="4000" placeholder="${esc(wmT('Reply to everybody else'))}">${esc(o.external || '')}</textarea>
        </div>
        <div class="actions"><button class="btn" data-click="closeModal">${esc(wmT('Cancel'))}</button><button class="btn primary" id="oofSave">💾 ${esc(wmT('Save'))}</button></div>`, false, true);
    $('oofMode').value = String(o.external_mode);
    const sync = () => { const st = document.querySelector('input[name=oofSt]:checked').value;
        document.querySelector('.wm-oof-span').classList.toggle('off', st !== '2'); $('oofExt').disabled = $('oofMode').value === '0'; };
    document.querySelectorAll('input[name=oofSt]').forEach(r => r.onchange = sync); $('oofMode').onchange = sync; sync();
    $('oofSave').onclick = async () => {
        const ts = id => $(id).value ? new Date($(id).value).getTime() / 1000 : 0;
        try { await api('POST', '/api/mail/oof', { state: +document.querySelector('input[name=oofSt]:checked').value, start: ts('oofStart'), end: ts('oofEnd'),
                subject: $('oofSubj').value, internal: $('oofInt').value, external: $('oofExt').value, external_mode: +$('oofMode').value });
            closeModal(); toast('🏖️ ' + wmT('Saved')); wmOofBar(); } catch (e) { toast(e.message, true); }
    };
}
// 📋 2.55: rules like Outlook – run by the mail server for every mail that arrives
const WM_RF = { from: 'From', to: 'To', cc: 'Cc', tocc: 'To or Cc', subject: 'Subject', header: 'Header', body: 'Message text', size: 'Size over (KB)' };
const WM_RO = { contains: 'contains', not_contains: 'does not contain', is: 'is', starts: 'starts with', ends: 'ends with' };
const WM_RA = { move: 'Move to folder', copy: 'Copy to folder', read: 'Mark as read', flag: 'Star', forward: 'Forward to', redirect: 'Redirect to',
    delete: 'Delete (to Trash)', discard: 'Delete for good' };
async function wmRules() {
    let d; try { d = await api('GET', '/api/mail/rules'); } catch (e) { return toast(e.message, true); }
    let L = d.items.map(r => JSON.parse(JSON.stringify(r))), cur = L.length ? 0 : -1;
    const folders = wmFolders().map(f => f.name);
    const flabel = n => { const f = wmFolders().find(x => x.name === n); return f ? wmPath(f) : n; };
    const fopts = v => [...new Set([...folders, ...(v ? [v] : [])])].map(n => `<option value="${esc(n)}" ${n === v ? 'selected' : ''}>${esc(flabel(n))}</option>`).join('');
    const opts = (o, v) => Object.entries(o).map(([k, t]) => `<option value="${k}" ${k === v ? 'selected' : ''}>${esc(wmT(t))}</option>`).join('');
    const cond = (c, i) => `<div class="wm-rc" data-i="${i}"><select class="rcF">${opts(WM_RF, c.field)}</select>
        <input type="text" class="rcH" placeholder="X-Header" value="${esc(c.header || '')}" ${c.field === 'header' ? '' : 'hidden'}>
        <select class="rcO" ${c.field === 'size' ? 'hidden' : ''}>${opts(WM_RO, c.op)}</select>
        <input type="text" class="rcV" value="${esc(c.value || '')}" placeholder="${esc(wmT('Value'))}"><button class="btn small rcX" title="${esc(wmT('Remove'))}">✕</button></div>`;
    const act = (a, i) => `<div class="wm-ra" data-i="${i}"><select class="raT">${opts(WM_RA, a.type)}</select>
        ${a.type === 'move' || a.type === 'copy' ? `<select class="raA">${fopts(a.arg)}</select>`
          : a.type === 'forward' || a.type === 'redirect' ? `<input type="email" class="raA" placeholder="name@example.org" value="${esc(a.arg || '')}">` : ''}
        <button class="btn small raX" title="${esc(wmT('Remove'))}">✕</button></div>`;
    const read = () => { if (cur < 0) return; const r = L[cur];
        r.name = $('rlName').value; r.enabled = $('rlOn').checked; r.stop = $('rlStop').checked; r.match = $('rlMatch').value;
        r.conditions = [...document.querySelectorAll('.wm-rc')].map(x => ({ field: x.querySelector('.rcF').value, header: x.querySelector('.rcH').value,
            op: x.querySelector('.rcF').value === 'size' ? 'over' : x.querySelector('.rcO').value, value: x.querySelector('.rcV').value }));
        r.actions = [...document.querySelectorAll('.wm-ra')].map(x => ({ type: x.querySelector('.raT').value, arg: x.querySelector('.raA') ? x.querySelector('.raA').value : '' })); };
    const draw = () => {
        const r = L[cur];
        modal(`<h3>📋 ${esc(wmT('Rules'))}</h3>
            <p class="dim">${esc(wmT('Like Outlook – but the mail server runs them for every mail that arrives, also when no program is open. From top to bottom; „Stop“ ends the list for this mail.'))}</p>
            ${d.live ? '' : `<div class="notice-box">⚠️ ${esc(wmT('The mail server of this machine is not switched on – the rules are kept and work as soon as it runs'))}</div>`}
            <div class="wm-sigm wm-rules"><div class="wm-sigl">${L.map((x, i) => `<button class="wm-sigi ${i === cur ? 'on' : ''} ${x.enabled ? '' : 'dim'}" data-i="${i}"><b>${esc(x.name || wmT('Rule'))}</b>
                    <small>${x.enabled ? '' : esc(wmT('off'))}</small></button>`).join('')}
                <button class="btn small" id="rlNew">＋ ${esc(wmT('New rule'))}</button></div>
            <div class="wm-sige">${r ? `<div class="row"><label for="rlName">${esc(wmT('Name'))}</label><input type="text" id="rlName" maxlength="80" value="${esc(r.name || '')}"></div>
                <h4>${esc(wmT('When a mail arrives and'))} <select id="rlMatch"><option value="all" ${r.match !== 'any' ? 'selected' : ''}>${esc(wmT('all conditions'))}</option><option value="any" ${r.match === 'any' ? 'selected' : ''}>${esc(wmT('one of the conditions'))}</option></select> ${esc(wmT('apply'))}</h4>
                <div id="rlConds">${r.conditions.map(cond).join('') || `<div class="dim">${esc(wmT('No condition: the rule applies to every mail'))}</div>`}</div>
                <button class="btn small" id="rlAddC">＋ ${esc(wmT('Condition'))}</button>
                <h4>${esc(wmT('Do the following'))}</h4>
                <div id="rlActs">${r.actions.map(act).join('')}</div>
                <button class="btn small" id="rlAddA">＋ ${esc(wmT('Action'))}</button>
                <div class="news-flags"><label class="switch-row"><label class="switch"><input type="checkbox" id="rlOn" ${r.enabled ? 'checked' : ''}><span></span></label> ${esc(wmT('Rule switched on'))}</label>
                    <label class="switch-row"><label class="switch"><input type="checkbox" id="rlStop" ${r.stop ? 'checked' : ''}><span></span></label> ${esc(wmT('Stop processing more rules'))}</label></div>
                <div class="actions"><button class="btn danger" id="rlDel">🗑</button><button class="btn" id="rlUp" ${cur ? '' : 'disabled'}>⬆️</button><button class="btn" id="rlDown" ${cur < L.length - 1 ? '' : 'disabled'}>⬇️</button></div>`
                : `<div class="dim" style="padding:20px">${esc(wmT('No rules yet – „New rule“ creates one.'))}</div>`}</div></div>
            <div class="actions"><button class="btn" data-click="closeModal">${esc(wmT('Cancel'))}</button><button class="btn primary" id="rlSave">💾 ${esc(wmT('Save'))}</button></div>`, false, true);
        document.querySelectorAll('.wm-rules .wm-sigi').forEach(b => b.onclick = () => { read(); cur = +b.dataset.i; draw(); });
        $('rlNew').onclick = () => { read(); L.push({ name: wmT('New rule'), enabled: true, match: 'all', stop: false, conditions: [{ field: 'from', op: 'contains', value: '' }], actions: [{ type: 'move', arg: folders.find(n => n !== 'INBOX') || 'INBOX' }] }); cur = L.length - 1; draw(); };
        $('rlSave').onclick = async () => { read();
            try { const r2 = await api('PUT', '/api/mail/rules', { items: L }); L = r2.items; closeModal(); toast('📋 ' + wmT('Saved')); } catch (e) { toast(e.message, true); } };
        if (!r) return;
        $('rlAddC').onclick = () => { read(); r.conditions.push({ field: 'subject', op: 'contains', value: '' }); draw(); };
        $('rlAddA').onclick = () => { read(); r.actions.push({ type: 'read' }); draw(); };
        document.querySelectorAll('.rcX').forEach(b => b.onclick = () => { read(); r.conditions.splice(+b.parentNode.dataset.i, 1); draw(); });
        document.querySelectorAll('.raX').forEach(b => b.onclick = () => { read(); r.actions.splice(+b.parentNode.dataset.i, 1); draw(); });
        document.querySelectorAll('.rcF, .raT').forEach(x => x.onchange = () => { read(); draw(); });
        $('rlDel').onclick = () => { L.splice(cur, 1); cur = Math.min(cur, L.length - 1); draw(); };
        $('rlUp').onclick = () => { read(); [L[cur - 1], L[cur]] = [L[cur], L[cur - 1]]; cur--; draw(); };
        $('rlDown').onclick = () => { read(); [L[cur + 1], L[cur]] = [L[cur], L[cur + 1]]; cur++; draw(); };
    };
    draw();
}
// 🖱️ right click in the list of messages
function wmListContext(e, uid) {
    e.preventDefault();
    const it = WM.list.items.find(x => x.uid === uid) || {};
    const uids = WM.checked.size && WM.checked.has(uid) ? [...WM.checked] : [uid];
    const role = wmRole(), w = wmCan('write'), del = wmCan('delete');
    const open = async k => { await wmOpen(uid); if (k) wmCompose(k); };
    N8Ctx.show(e.clientX, e.clientY, [
        { icon: '📖', label: 'Open', action: () => wmOpen(uid), hidden: uids.length > 1 },
        { icon: '↩', label: 'Reply', action: () => open('reply'), hidden: uids.length > 1 },
        { icon: '↩↩', label: 'Reply all', action: () => open('all'), hidden: uids.length > 1 },
        { icon: '↪', label: 'Forward', action: () => open('fwd'), hidden: uids.length > 1 },
        { sep: true },
        it.seen ? { icon: '●', label: 'Mark as unread', action: () => wmAct('unseen', uids), hidden: !w } : { icon: '✓', label: 'Mark as read', action: () => wmAct('seen', uids), hidden: !w },
        it.flagged ? { icon: '☆', label: 'Remove star', action: () => wmAct('unflag', uids), hidden: !w } : { icon: '⭐', label: 'Star', action: () => wmAct('flag', uids), hidden: !w },
        { icon: '📁', label: 'Move to', hidden: !(w && del), sub: wmFolders().filter(f => f.name !== WM.folder && !f.noselect).map(f => ({ icon: FOLDER_ICON[f.role] || '📁', label: wmPath(f),
            action: async () => { try { await api('POST', '/api/mail/act', { box: WM.box, folder: WM.folder, uids, action: 'move', to: f.name }); WM.checked.clear(); if (uids.includes(WM.sel)) { WM.sel = null; wmShowEmpty(); } wmRefresh(); } catch (x) { toast(x.message, true); } } })) },
        role === 'junk' ? { icon: '📥', label: 'Not spam', action: () => wmAct('inbox', uids), hidden: !(w && del) } : { icon: '🚫', label: 'Spam', action: () => wmAct('spam', uids), hidden: !(w && del) },
        { sep: true },
        window.wmAddContact && !it.sent ? { icon: '👤', label: 'Add sender to contacts', action: () => wmAddContact(it.from), hidden: uids.length > 1 } : null,
        { icon: '🗑️', label: role === 'trash' ? 'Delete for good' : 'Delete', action: () => wmAct('delete', uids), hidden: !del },
    ]);
}
window.loadWebmail = loadWebmail;

// ---------------------------------------------------------------- 📱 phone & Outlook: ActiveSync, Autodiscover, own devices (2.52)
async function wmDevices() {
    let d; try { d = await api('GET', '/api/mail/devices'); } catch (e) { return toast(e.message, true); }
    const name = x => esc(x.friendly || x.model || x.device_type || x.device_id);
    modal(`<h3>📱 ${esc(wmT('Phone & Outlook'))}</h3>
        ${d.activesync ? `<p class="dim">${esc(wmT('Add the account as „Exchange“ – mail, calendar and contacts stay in sync both ways. Address and dashboard password are enough, the server is found by itself.'))}</p>
        <div class="pim-urls">
            <span>✉️ ${esc(wmT('E-mail'))}</span><code translate="no">${esc(d.address)}</code>
            <span>🌐 ${esc(wmT('Server'))}</span><code translate="no">${esc(d.server)}</code>
            <span>🔑 ${esc(wmT('User'))}</span><span><code translate="no">${esc(d.address)}</code> · <code translate="no">${esc(d.user)}</code></span>
            <span>🔒 ${esc(wmT('Password'))}</span><span>${esc(wmT('your N8M password'))}</span></div>
        <details open><summary>📱 ${esc(wmT('Which device?'))}</summary><ul class="pim-tips">
            <li><b>iPhone / iPad</b> – ${esc(wmT('Settings → Apps → Mail → Mail Accounts → Add Account → Microsoft Exchange. Or install the profile below.'))}</li>
            <li><b>Android</b> – ${esc(wmT('Gmail app: Add account → Exchange and Microsoft 365. Samsung Email, Nine, Outlook: „Exchange“ / „ActiveSync“.'))}</li>
            <li><b>Outlook</b> – ${esc(wmT('Outlook for Windows and Mac finds IMAP and SMTP by itself through Autodiscover; Windows Mail and Outlook mobile use ActiveSync.'))}</li>
            <li><b>Thunderbird</b> – ${esc(wmT('enter address and password – Autoconfig fills in IMAP and SMTP; calendar and contacts over CalDAV/CardDAV (🔗 Sync in the calendar).'))}</li>
            ${d.ews ? `<li><b>EWS</b> – ${esc(wmT('Programs with an „Exchange (EWS)“ account (Outlook for Mac, MailCraft …): mail, folders, automatic replies and rules at'))} <code translate="no">${esc(d.ews)}</code></li>` : ''}</ul></details>
        <div class="actions" style="justify-content:flex-start"><a class="btn" href="/api/mail/mobileconfig?type=eas">⬇ ${esc(wmT('iPhone profile (ActiveSync)'))}</a><a class="btn" href="/api/mail/mobileconfig?type=imap">⬇ ${esc(wmT('iPhone profile (IMAP + CalDAV)'))}</a></div>`
        : `<p class="dim">${esc(wmT('ActiveSync is switched off on this server – use IMAP/SMTP and CalDAV/CardDAV.'))}</p>`}
        <h4>📱 ${esc(wmT('My devices'))}</h4>
        ${d.items.length ? `<table class="tbl"><tbody>${d.items.map(x => `<tr><td><b translate="no">${name(x)}</b><div class="dim" translate="no">${esc(x.os || x.device_type)}</div></td>
            <td class="dim">${esc(wmT('last seen'))} ${esc(new Date(x.last_seen * 1000).toLocaleString(N8Kit.locale()))}${x.blocked ? ' · ⛔ ' + esc(wmT('blocked')) : ''}</td>
            <td><button class="btn small danger" data-devrm="${x.id}" title="${esc(wmT('Remove'))}">🗑</button></td></tr>`).join('')}</tbody></table>`
        : `<div class="dim">${esc(wmT('No device yet.'))}</div>`}
        <div class="actions"><span class="grow"></span><button class="btn primary" data-click="closeModal">${esc(wmT('Close'))}</button></div>`, false, true);
    document.querySelectorAll('[data-devrm]').forEach(b => b.onclick = async () => {
        if (!confirm(wmT('Remove this device? It sets itself up again at its next sync – change your password if it was lost.'))) return;
        try { await api('DELETE', `/api/mail/devices/${b.dataset.devrm}`); closeModal(); wmDevices(); } catch (e) { toast(e.message, true); }
    });
}
