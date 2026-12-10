// 📅 Calendar and 👤 contacts of the webmail (2.38) – stored on the server via CalDAV/CardDAV (Radicale), the same data as in
// Thunderbird, iPhone, Android (DAVx⁵) or Outlook. Invitations go out as iMIP (text/calendar; method=REQUEST) – Outlook-compatible.
const PIM = { contacts: null, month: null, events: [], q: '', sel: null, cals: null, on: null };
const CAL_COLORS = ['#5ac8fa', '#ff9f0a', '#30d158', '#bf5af2', '#ff375f', '#ffd60a', '#64d2ff', '#ac8e68'];
const pimLoc = () => (window.N8Kit && N8Kit.locale ? N8Kit.locale() : 'de-DE');
const pad2 = n => String(n).padStart(2, '0');
const ymd = d => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
const hm = d => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
function isoLocal(dateStr, timeStr) {          // „2026-12-01“ + „19:00“ → 2026-12-01T19:00:00+01:00 (offset of the browser)
    const d = new Date(`${dateStr}T${timeStr || '00:00'}:00`);
    const o = -d.getTimezoneOffset(), s = o >= 0 ? '+' : '-';
    return `${dateStr}T${timeStr || '00:00'}:00${s}${pad2(Math.floor(Math.abs(o) / 60))}:${pad2(Math.abs(o) % 60)}`;
}
const evStart = e => e.allday ? new Date(e.start + 'T00:00:00') : new Date(e.start);
const evEnd = e => e.allday ? new Date(e.end + 'T00:00:00') : new Date(e.end);
function parseAddr(s) {                        // „Max Muster <max@x.de>“ → {name, email}
    const m = String(s || '').match(/^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$/);
    return m ? { name: m[1].trim(), email: m[2].trim() } : { name: '', email: String(s || '').trim() };
}
function splitAddrs(s) { return String(s || '').split(/[,;]/).map(x => parseAddr(x)).filter(a => /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(a.email)); }

async function pimContacts(force) {
    if (!PIM.contacts || force) {
        try { PIM.contacts = (await api('GET', '/api/mail/contacts')).items; } catch (e) { PIM.contacts = []; }
    }
    return PIM.contacts;
}

function wmPimRender(v) {
    if (v === 'cal') return calRender();
    return bookRender();
}
// 2.49: Outlook look – the ribbon and the left pane of calendar and contacts
async function pimCals(force) {
    if (!PIM.cals || force) {
        try { PIM.cals = (await api('GET', '/api/mail/calendars')).items; } catch (e) { PIM.cals = [{ ref: WM.me.ref, dav: '', name: WM.me.name, address: WM.me.address, type: 'own', rights: ['read', 'write', 'delete', 'manage'] }]; }
        PIM.cals.forEach((c, i) => c.color = CAL_COLORS[i % CAL_COLORS.length]);
        if (!PIM.on) { try { PIM.on = new Set(JSON.parse(localStorage.getItem('n8mail.cals') || 'null') || [PIM.cals[0].ref]); } catch (e) { PIM.on = new Set([PIM.cals[0].ref]); } }
        PIM.on = new Set([...PIM.on].filter(r => PIM.cals.some(c => c.ref === r)));
        if (!PIM.on.size) PIM.on.add(PIM.cals[0].ref);
    }
    return PIM.cals;
}
const calOf = ref => (PIM.cals || []).find(c => c.ref === ref) || (PIM.cals || [])[0] || {};
window.wmPimRibbon = function (v) {
    const b = (id, i, l, big) => `<button class="wm-rb ${big ? 'big' : ''}" id="${id}" title="${esc(wmT(l))}"><span class="i">${i}</span><span class="l">${esc(wmT(l))}</span></button>`;
    const tab = `<div class="wm-rtabs"><span class="on">${esc(wmHomeTab())}</span><span class="wm-rbox">${esc(wmT(v === 'cal' ? 'Calendar' : 'Contacts'))}</span><span class="grow"></span></div>`;
    if (v === 'cal') return tab + `<div class="wm-rgroups"><div class="wm-rg">${b('rbEvNew', '📅', 'New appointment', true)}</div>
        <div class="wm-rg">${b('rbToday', '🗓️', 'Today')}${b('rbPrev', '‹', 'Back')}${b('rbNext', '›', 'Next')}<span class="wm-rgl">${esc(wmT('Go to'))}</span></div>
        <div class="wm-rg">${b('rbCalShare', '🔑', 'Share calendar')}${b('rbSync', '🔗', 'Sync')}${b('rbIcs', '📤', 'ICS export')}<span class="wm-rgl">${esc(wmT('Share'))}</span></div></div>`;
    return tab + `<div class="wm-rgroups"><div class="wm-rg">${b('rbCtNew', '👤', 'New contact', true)}</div>
        <div class="wm-rg">${b('rbSync', '🔗', 'Sync')}<span class="wm-rgl">${esc(wmT('Share'))}</span></div></div>`;
};
window.wmPimRibbonBind = function (v) {
    if ($('rbSync')) $('rbSync').onclick = pimSync;
    if (v === 'cal') {
        $('rbEvNew').onclick = () => calEdit({});
        $('rbToday').onclick = () => { PIM.month = null; calRender(); };
        $('rbPrev').onclick = () => { const m = PIM.month || new Date(); PIM.month = new Date(m.getFullYear(), m.getMonth() - 1, 1); calRender(); };
        $('rbNext').onclick = () => { const m = PIM.month || new Date(); PIM.month = new Date(m.getFullYear(), m.getMonth() + 1, 1); calRender(); };
        $('rbCalShare').onclick = () => wmShareDialog('cal', WM.me.ref, WM.me.name + ' <' + WM.me.address + '>');
        $('rbIcs').onclick = () => { location.href = '/api/mail/calendar/export'; };
    } else $('rbCtNew').onclick = () => bookEdit({});
};
window.wmPimSide = function (v) {
    if (v !== 'cal') return `<div class="wm-boxg"><div class="wm-boxh open"><span class="tw">▾</span><span class="nm">${esc(wmT('My contacts'))}</span></div>
        <div class="wm-boxf"><button class="wm-folder active"><span>👤 ${esc(wmT('Contacts'))}</span>${PIM.contacts ? `<span class="cnt">${PIM.contacts.length}</span>` : ''}</button></div></div>`;
    const cals = PIM.cals || [];
    const row = c => `<label class="wm-cal" style="--c:${c.color}" data-ref="${esc(c.ref)}"><input type="checkbox" ${PIM.on && PIM.on.has(c.ref) ? 'checked' : ''}><i></i>
        <span translate="no">${c.type === 'own' ? esc(wmT('Calendar')) : esc(c.name)}</span>${c.type !== 'own' && !c.rights.includes('write') ? '<span class="dim" title="' + esc(wmT('read only')) + '">👁</span>' : ''}</label>`;
    const mine = cals.filter(c => c.type === 'own'), other = cals.filter(c => c.type !== 'own');
    return `<div class="wm-boxg"><div class="wm-boxh open"><span class="tw">▾</span><span class="nm">${esc(wmT('My calendars'))}</span></div><div class="wm-boxf">${mine.map(row).join('')}</div></div>
        ${other.length ? `<div class="wm-boxg"><div class="wm-boxh open"><span class="tw">▾</span><span class="nm">${esc(wmT('Shared calendars'))}</span></div><div class="wm-boxf">${other.map(row).join('')}</div></div>` : ''}`;
};
window.wmPimSideBind = async function (v) {
    if (v !== 'cal') return;
    if (!PIM.cals) { await pimCals(); renderWmFolders(); return; }
    document.querySelectorAll('.wm-cal').forEach(l => {
        l.querySelector('input').onchange = e => {
            e.target.checked ? PIM.on.add(l.dataset.ref) : PIM.on.delete(l.dataset.ref);
            if (!PIM.on.size) { PIM.on.add(l.dataset.ref); e.target.checked = true; }
            try { localStorage.setItem('n8mail.cals', JSON.stringify([...PIM.on])); } catch (x) { }
            calRender();
        };
        l.oncontextmenu = e => {
            e.preventDefault();
            const c = calOf(l.dataset.ref);
            N8Ctx.show(e.clientX, e.clientY, [
                { icon: '📅', label: 'New appointment', action: () => calEdit({ cal: c.ref }), hidden: !c.rights.includes('write') },
                { icon: '🔑', label: 'Share calendar …', action: () => wmShareDialog('cal', c.ref, `${c.name} <${c.address}>`), hidden: !(c.type === 'own' || c.rights.includes('manage') || WM.me.admin) },
                { icon: '🔗', label: 'CalDAV address', action: () => { navigator.clipboard && navigator.clipboard.writeText(c.caldav); toast('📋 ' + c.caldav); } },
            ]);
        };
    });
};

// ---------------------------------------------------------------- 🔗 sync settings (CalDAV / CardDAV / ICS)
async function pimSync() {
    let d; try { d = await api('GET', '/api/mail/dav'); } catch (e) { return toast(e.message, true); }
    const paint = () => modal(`<h3>🔗 ${esc(wmT('Sync calendar & contacts'))}</h3>
        <p class="dim">${esc(wmT('Calendar and contacts are kept on this server. Programs and phones connect with CalDAV and CardDAV – user: your N8M user name or mail address, password: your N8M password.'))}</p>
        <div class="pim-urls">
            <span>🌐 ${esc(wmT('Server (automatic)'))}</span><code translate="no">${esc(d.base)}</code>
            <span>📅 CalDAV</span><code translate="no">${esc(d.caldav)}</code>
            <span>👤 CardDAV</span><code translate="no">${esc(d.carddav)}</code>
            <span>🔑 ${esc(wmT('User'))}</span><span><code translate="no">${esc(d.user)}</code> · <code translate="no">${esc(d.address)}</code></span></div>
        <details open><summary>📱 ${esc(wmT('Which program?'))}</summary><ul class="pim-tips">
            <li><b>Thunderbird</b> – ${esc(wmT('New calendar → On the network → enter the address – Thunderbird finds calendar and address book itself.'))}</li>
            <li><b>iPhone / iPad / Mac</b> – ${esc(wmT('Settings → Calendar → Accounts → Other → CalDAV account (and CardDAV account for contacts), server: your domain.'))}</li>
            <li><b>Android</b> – ${esc(wmT('the free app DAVx⁵ – „Login with URL and user name“, URL: the server address above.'))}</li>
            <li><b>Outlook</b> – ${esc(wmT('invitations from the webmail arrive in Outlook as real meeting requests with Accept/Decline. For the whole calendar: the add-in „CalDav Synchronizer“ (two-way) or the ICS link below (read only).'))}</li></ul></details>
        <h4>🔗 ${esc(wmT('ICS link (subscribe, read only)'))}</h4>
        <p class="dim">${esc(wmT('For Outlook („Add calendar → From internet“), Google Calendar or a website. Whoever knows the link sees your appointments – renew it if it got out.'))}</p>
        ${d.feed ? `<div><code translate="no" class="pim-feed">${esc(d.feed)}</code></div>` : `<div class="dim">${esc(wmT('No link yet.'))}</div>`}
        <div class="actions"><button class="btn" id="pfNew">🔗 ${esc(wmT(d.feed ? 'Renew link' : 'Create link'))}</button>${d.feed ? `<button class="btn" id="pfCopy">📋 ${esc(wmT('Copy'))}</button><button class="btn danger" id="pfOff">${esc(wmT('Switch off'))}</button>` : ''}
            <span class="grow"></span><button class="btn primary" data-click="closeModal">${esc(wmT('Close'))}</button></div>`, false, true);
    paint();
    const bind = () => {
        $('pfNew').onclick = async () => { d.feed = (await api('POST', '/api/mail/dav/feed', {})).feed; paint(); bind(); };
        if ($('pfOff')) $('pfOff').onclick = async () => { await api('POST', '/api/mail/dav/feed', { action: 'off' }); d.feed = ''; paint(); bind(); };
        if ($('pfCopy')) $('pfCopy').onclick = () => { navigator.clipboard && navigator.clipboard.writeText(d.feed); toast('📋 ' + wmT('Copied')); };
    };
    bind();
}

// ---------------------------------------------------------------- 👤 contacts
async function bookRender() {
    const el = $('wmPim');
    if (!PIM.contacts) el.innerHTML = '<div class="wm-empty">…</div>';
    await pimContacts();
    el.innerHTML = `<div class="pim-book">
        <div class="pim-blist"><div class="wm-tools"><input type="search" id="pbQ" placeholder="🔎 ${esc(wmT('Search contacts'))}" value="${esc(PIM.q)}">
            <button class="btn small primary" id="pbNew" title="${esc(wmT('New contact'))}">➕</button></div>
            <div id="pbItems" class="pim-items"></div>
            <div class="pim-bfoot"><label class="btn small">📥 ${esc(wmT('Import'))}<input type="file" id="pbImp" accept=".vcf,text/vcard" hidden></label>
                <a class="btn small" href="/api/mail/contacts/export">📤 ${esc(wmT('Export'))}</a><button class="btn small" id="pbSync">🔗 ${esc(wmT('Sync'))}</button></div></div>
        <div class="pim-bdetail" id="pbDetail"></div></div>`;
    const list = () => {
        const q = PIM.q.toLowerCase();
        const items = PIM.contacts.filter(c => !q || [c.name, c.org, c.callsign, ...c.emails, ...c.phones].join(' ').toLowerCase().includes(q));
        let last = '';
        $('pbItems').innerHTML = items.length ? items.map(c => {
            const L = (c.name || c.emails[0] || '?')[0].toUpperCase(), head = L !== last ? `<div class="pim-letter">${esc(L)}</div>` : ''; last = L;
            return `${head}<div class="pim-item ${PIM.sel === c.uid ? 'active' : ''}" data-u="${esc(c.uid)}"><span class="pim-av">${esc(L)}</span>
                <span><b translate="no">${esc(c.name || c.emails[0])}</b>${c.callsign ? ` <span class="badge" translate="no">${esc(c.callsign)}</span>` : ''}<br><span class="dim" translate="no">${esc(c.emails[0] || c.phones[0] || c.org || '')}</span></span></div>`;
        }).join('') : `<div class="wm-empty">👤 ${esc(wmT(q ? 'Nothing found' : 'No contacts yet'))}</div>`;
        $('pbItems').querySelectorAll('[data-u]').forEach(it => {
            it.onclick = () => { PIM.sel = it.dataset.u; list(); bookShow(); };
            it.oncontextmenu = e => { e.preventDefault(); PIM.sel = it.dataset.u; list(); bookShow(); bookCtx(e, PIM.contacts.find(c => c.uid === it.dataset.u)); };
        });
    };
    let t; $('pbQ').oninput = e => { clearTimeout(t); t = setTimeout(() => { PIM.q = e.target.value.trim(); list(); }, 200); };
    $('pbNew').onclick = () => bookEdit({});
    $('pbSync').onclick = pimSync;
    $('pbImp').onchange = async e => {
        const f = e.target.files[0]; if (!f) return;
        try { const r = await api('POST', '/api/mail/contacts/import', { text: await f.text() }); toast('📥 ' + r.message); await pimContacts(true); bookRender(); }
        catch (x) { toast(x.message, true); }
    };
    PIM.bookList = list;
    list(); bookShow();
}
function bookCtx(e, c) {
    if (!c || !window.N8Ctx) return;
    N8Ctx.show(e.clientX, e.clientY, [
        { icon: '✉️', label: 'Write mail', action: () => wmCompose(null, { to: pimAddr(c) }), disabled: !c.emails.length },
        { icon: '📅', label: 'Invite to an appointment', action: () => calEdit({ attendees: c.emails.slice(0, 1).map(m => ({ email: m, name: c.name })) }), disabled: !c.emails.length },
        { sep: true }, { icon: '✏️', label: 'Edit', action: () => bookEdit(c) }, { icon: '🗑️', label: 'Delete', action: () => bookDelete(c) }]);
}
const pimAddr = (c, mail) => { const m = mail || c.emails[0] || ''; return c.name ? `${c.name.replace(/[",<>]/g, '')} <${m}>` : m; };
function bookShow() {
    const c = (PIM.contacts || []).find(x => x.uid === PIM.sel), el = $('pbDetail');
    if (!el) return;
    if (!c) { el.innerHTML = `<div class="wm-empty">👤 ${esc(wmT('Choose a contact'))}</div>`; return; }
    const row = (icon, label, v) => v ? `<div class="row"><span>${icon} ${esc(wmT(label))}</span><span translate="no">${v}</span></div>` : '';
    el.innerHTML = `<div class="pim-card"><span class="pim-av big">${esc((c.name || c.emails[0] || '?')[0].toUpperCase())}</span>
        <div><h2 translate="no">${esc(c.name || c.emails[0])}</h2><div class="dim" translate="no">${esc([c.org, c.callsign].filter(Boolean).join(' · '))}</div></div></div>
        <div class="actions pim-acts"><button class="btn primary" id="pcMail" ${c.emails.length ? '' : 'disabled'}>✉️ ${esc(wmT('Write mail'))}</button>
            <button class="btn" id="pcInv" ${c.emails.length ? '' : 'disabled'}>📅 ${esc(wmT('Invite'))}</button><button class="btn" id="pcEdit">✏️ ${esc(wmT('Edit'))}</button><button class="btn danger" id="pcDel">🗑️</button></div>
        <div class="kv">${c.emails.map(m => row('✉️', 'E-mail', `<a href="#" data-m="${esc(m)}">${esc(m)}</a>`)).join('')}
            ${c.phones.map(p => row('📞', 'Phone', `<a href="tel:${esc(p.replace(/[^0-9+]/g, ''))}">${esc(p)}</a>`)).join('')}
            ${row('📻', 'Callsign', esc(c.callsign))}${row('🏢', 'Organisation', esc(c.org))}${row('🏠', 'Address', esc(c.address))}
            ${row('🎂', 'Birthday', c.birthday ? esc(new Date(c.birthday + 'T00:00:00').toLocaleDateString(pimLoc())) : '')}
            ${row('🔗', 'Website', c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${esc(c.url)}</a>` : '')}
            ${row('📝', 'Note', esc(c.note).replace(/\n/g, '<br>'))}</div>`;
    $('pcMail').onclick = () => wmCompose(null, { to: pimAddr(c) });
    $('pcInv').onclick = () => calEdit({ attendees: [{ email: c.emails[0], name: c.name }] });
    $('pcEdit').onclick = () => bookEdit(c);
    $('pcDel').onclick = () => bookDelete(c);
    el.querySelectorAll('[data-m]').forEach(a => a.onclick = e => { e.preventDefault(); wmCompose(null, { to: pimAddr(c, a.dataset.m) }); });
}
async function bookDelete(c) {
    if (!confirm(wmT('Delete this contact?') + '\n' + (c.name || c.emails[0]))) return;
    try { await api('DELETE', '/api/mail/contacts/' + encodeURIComponent(c.uid)); PIM.sel = null; await pimContacts(true); if (WM.view === 'book') bookRender(); }
    catch (e) { toast(e.message, true); }
}
function bookEdit(c) {
    const f = (id, label, v, type, extra) => `<div class="row"><label for="${id}">${esc(wmT(label))}</label><input type="${type || 'text'}" id="${id}" value="${esc(v || '')}" ${extra || ''}></div>`;
    modal(`<h3>${c.uid ? '✏️ ' + esc(wmT('Edit contact')) : '➕ ' + esc(wmT('New contact'))}</h3><form class="wm-compose pim-form" data-submit="">
        ${f('ceGiven', 'First name', c.given)}${f('ceFamily', 'Last name', c.family)}${f('ceName', 'Display name', c.name, 'text', `placeholder="${esc(wmT('(from first and last name)'))}"`)}
        ${f('ceMail', 'E-mail', (c.emails || []).join(', '), 'text', 'placeholder="name@example.org, …" translate="no"')}
        ${f('cePhone', 'Phone', (c.phones || []).join(', '))}${f('ceCall', 'Callsign', c.callsign, 'text', 'style="text-transform:uppercase"')}
        ${f('ceOrg', 'Organisation', c.org)}${f('ceAdr', 'Address', c.address)}${f('ceBday', 'Birthday', c.birthday, 'date')}${f('ceUrl', 'Website', c.url, 'url')}
        <div class="row"><label for="ceNote">${esc(wmT('Note'))}</label><textarea id="ceNote" rows="3">${esc(c.note || '')}</textarea></div>
        <div class="actions"><span class="grow"></span><button type="button" class="btn" data-click="closeModal">${esc(wmT('Cancel'))}</button><button type="button" class="btn primary" id="ceSave">💾 ${esc(wmT('Save'))}</button></div></form>`, false, true);
    $('ceSave').onclick = async () => {
        const list = id => $(id).value.split(/[,;]/).map(x => x.trim()).filter(Boolean);
        try {
            const r = await api('POST', '/api/mail/contacts', { uid: c.uid || null, given: $('ceGiven').value, family: $('ceFamily').value, name: $('ceName').value,
                emails: list('ceMail'), phones: list('cePhone'), callsign: $('ceCall').value, org: $('ceOrg').value, address: $('ceAdr').value,
                birthday: $('ceBday').value, url: $('ceUrl').value, note: $('ceNote').value });
            closeModal(); toast('💾 ' + wmT('Saved')); PIM.sel = r.item.uid; await pimContacts(true); if (WM.view === 'book') bookRender();
        } catch (e) { toast(e.message, true); }
    };
    $('ceGiven').focus();
}
// from the mail list / a message: „Add sender to contacts“
window.wmAddContact = async function (from) {
    const a = parseAddr(from), cs = await pimContacts();
    const old = cs.find(c => c.emails.some(m => m.toLowerCase() === a.email.toLowerCase()));
    if (old) return bookEdit(old);
    const parts = a.name.split(/\s+/);
    bookEdit({ name: a.name, given: parts.length > 1 ? parts.slice(0, -1).join(' ') : a.name, family: parts.length > 1 ? parts[parts.length - 1] : '', emails: [a.email] });
};
// recipients: suggestions from the contacts while typing (To, Cc, Bcc and the attendees of an appointment)
window.wmContactsAutocomplete = function (input) {
    if (!input || input.dataset.ac) return;
    input.dataset.ac = '1';
    const box = document.createElement('div'); box.className = 'pim-ac'; box.hidden = true;
    input.parentNode.style.position = 'relative'; input.parentNode.appendChild(box);
    let items = [], idx = 0;
    const token = () => { const v = input.value, i = Math.max(v.lastIndexOf(','), v.lastIndexOf(';')); return { pre: v.slice(0, i + 1), q: v.slice(i + 1).trim() }; };
    const pick = i => {
        const it = items[i]; if (!it) return;
        const { pre } = token(); input.value = (pre ? pre.trimEnd() + ' ' : '') + it.v + ', '; box.hidden = true; input.focus();
        input.dispatchEvent(new Event('change'));
    };
    const paint = () => {
        box.innerHTML = items.map((it, i) => `<div class="pim-aci ${i === idx ? 'active' : ''}" data-i="${i}" translate="no"><b>${esc(it.name)}</b> <span class="dim">${esc(it.email)}</span></div>`).join('');
        box.hidden = !items.length;
        box.querySelectorAll('[data-i]').forEach(x => x.onmousedown = e => { e.preventDefault(); pick(+x.dataset.i); });
    };
    input.addEventListener('input', async () => {
        const { q } = token(); const cs = await pimContacts();
        if (q.length < 1) { items = []; return paint(); }
        const ql = q.toLowerCase();
        items = [];
        cs.forEach(c => c.emails.forEach(m => { if ([c.name, m, c.callsign, c.org].join(' ').toLowerCase().includes(ql)) items.push({ name: c.name || m, email: m, v: pimAddr(c, m) }); }));
        items = items.slice(0, 8); idx = 0; paint();
    });
    input.addEventListener('keydown', e => {
        if (box.hidden) return;
        if (e.key === 'ArrowDown') { idx = (idx + 1) % items.length; paint(); e.preventDefault(); }
        else if (e.key === 'ArrowUp') { idx = (idx - 1 + items.length) % items.length; paint(); e.preventDefault(); }
        else if (e.key === 'Enter' || e.key === 'Tab') { if (items.length) { pick(idx); e.preventDefault(); } }
        else if (e.key === 'Escape') { box.hidden = true; e.stopPropagation(); }
    });
    input.addEventListener('blur', () => setTimeout(() => { box.hidden = true; }, 150));
};

// ---------------------------------------------------------------- 📅 calendar (month view + agenda)
async function calRender() {
    const el = $('wmPim');
    if (!PIM.month) { const n = new Date(); PIM.month = new Date(n.getFullYear(), n.getMonth(), 1); }
    const m0 = PIM.month, first = new Date(m0); first.setDate(1 - ((m0.getDay() + 6) % 7));
    const last = new Date(first); last.setDate(first.getDate() + 42);
    el.innerHTML = `<div class="pim-cal"><div class="pim-chead">
            <button class="btn small" id="pcPrev">‹</button><button class="btn small" id="pcToday">${esc(wmT('Today'))}</button><button class="btn small" id="pcNext">›</button>
            <h2>${esc(m0.toLocaleDateString(pimLoc(), { month: 'long', year: 'numeric' }))}</h2><span class="grow"></span></div>
        <div class="pim-cbody"><div class="pim-grid" id="pcGrid"></div><aside class="pim-agenda" id="pcAgenda"></aside></div></div>`;
    $('pcPrev').onclick = () => { PIM.month = new Date(m0.getFullYear(), m0.getMonth() - 1, 1); calRender(); };
    $('pcNext').onclick = () => { PIM.month = new Date(m0.getFullYear(), m0.getMonth() + 1, 1); calRender(); };
    $('pcToday').onclick = () => { PIM.month = null; calRender(); };
    try {
        await pimCals();
        const on = PIM.cals.filter(c => PIM.on.has(c.ref));
        const parts = await Promise.all(on.map(c => api('GET', `/api/mail/calendar?start=${encodeURIComponent(first.toISOString())}&end=${encodeURIComponent(last.toISOString())}${c.type === 'own' ? '' : '&cal=' + encodeURIComponent(c.ref)}`)
            .then(r => r.items.map(e => ({ ...e, cal: c.ref, color: c.color }))).catch(() => [])));
        PIM.events = parts.flat().sort((a, b) => evStart(a) - evStart(b));
    }
    catch (e) { $('pcGrid').innerHTML = `<div class="notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    const days = [...Array(7)].map((_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(pimLoc(), { weekday: 'short' }));
    const today = ymd(new Date());
    let h = days.map(d => `<div class="pim-dow">${esc(d)}</div>`).join('');
    for (let i = 0; i < 42; i++) {
        const d = new Date(first); d.setDate(first.getDate() + i);
        const d0 = new Date(d), d1 = new Date(d); d1.setDate(d.getDate() + 1);
        const evs = PIM.events.filter(e => evStart(e) < d1 && evEnd(e) > d0);
        h += `<div class="pim-day ${d.getMonth() !== m0.getMonth() ? 'other' : ''} ${ymd(d) === today ? 'today' : ''}" data-d="${ymd(d)}"><div class="pim-dn">${d.getDate()}</div>
            ${evs.slice(0, 4).map(e => `<div class="pim-ev ${e.allday ? 'allday' : ''} ${e.organizer && !calMine(e) ? 'invited' : ''}" style="--c:${e.color || 'var(--accent)'}" data-e="${esc(e.uid)}" data-c="${esc(e.cal || '')}" data-i="${esc(e.instance || '')}" title="${esc(e.summary)}" translate="no">
                ${e.allday ? '' : `<b>${esc(hm(evStart(e)))}</b> `}${esc(e.summary)}</div>`).join('')}
            ${evs.length > 4 ? `<div class="pim-more dim">+${evs.length - 4}</div>` : ''}</div>`;
    }
    $('pcGrid').innerHTML = h;
    const byUid = (uid, cal) => PIM.events.find(e => e.uid === uid && (!cal || e.cal === cal));
    $('pcGrid').querySelectorAll('.pim-day').forEach(c => {
        c.ondblclick = e => { if (!e.target.closest('.pim-ev')) calEdit({ date: c.dataset.d }); };
        c.onclick = e => { if (!e.target.closest('.pim-ev') && e.detail === 1) calAgenda(c.dataset.d); };
        c.oncontextmenu = e => {
            e.preventDefault();
            const ev = e.target.closest('.pim-ev');
            if (ev) return calCtx(e, byUid(ev.dataset.e, ev.dataset.c));
            N8Ctx.show(e.clientX, e.clientY, [{ icon: '➕', label: 'New appointment', action: () => calEdit({ date: c.dataset.d }) },
                { icon: '🌅', label: 'New all-day appointment', action: () => calEdit({ date: c.dataset.d, allday: true }) }]);
        };
    });
    $('pcGrid').querySelectorAll('.pim-ev').forEach(x => x.onclick = () => calEdit(byUid(x.dataset.e, x.dataset.c)));
    calAgenda();
}
function calMine(e) {
    const c = e && e.cal ? calOf(e.cal) : null;
    const mine = [WM.me.address, ...(WM.me.aliases || []), ...(c && c.type !== 'own' ? [c.address] : [])].map(x => x.toLowerCase());
    return !e.organizer || mine.includes(e.organizer.email.toLowerCase());
}
const calCan = (e, r) => { const c = calOf(e && e.cal); return !c.rights || c.rights.includes(r); };
const calQ = e => e && e.cal && calOf(e.cal).type !== 'own' ? '?cal=' + encodeURIComponent(e.cal) : '';
function calWhen(e) {
    const s = evStart(e), z = evEnd(e), o = { weekday: 'short', day: 'numeric', month: 'short' };
    if (e.allday) { const z1 = new Date(z); z1.setDate(z.getDate() - 1); return s.toLocaleDateString(pimLoc(), o) + (ymd(z1) !== ymd(s) ? ' – ' + z1.toLocaleDateString(pimLoc(), o) : '') + ' · ' + wmT('all day'); }
    return s.toLocaleDateString(pimLoc(), o) + ' ' + hm(s) + ' – ' + (ymd(s) !== ymd(z) ? z.toLocaleDateString(pimLoc(), o) + ' ' : '') + hm(z);
}
function calAgenda(day) {
    const el = $('pcAgenda'); if (!el) return;
    let evs, title;
    if (day) { const d0 = new Date(day + 'T00:00:00'), d1 = new Date(d0); d1.setDate(d0.getDate() + 1); evs = PIM.events.filter(e => evStart(e) < d1 && evEnd(e) > d0); title = d0.toLocaleDateString(pimLoc(), { weekday: 'long', day: 'numeric', month: 'long' }); }
    else { const now = new Date(); evs = PIM.events.filter(e => evEnd(e) > now).slice(0, 12); title = wmT('Next appointments'); }
    el.innerHTML = `<h4>${esc(title)}</h4>${evs.length ? evs.map(e => `<div class="pim-aitem" style="--c:${e.color || 'var(--accent)'}" data-e="${esc(e.uid)}" data-c="${esc(e.cal || '')}"><div class="dim">${esc(calWhen(e))}</div><b translate="no">${esc(e.summary)}</b>
        ${e.location ? `<div class="dim" translate="no">📍 ${esc(e.location)}</div>` : ''}${e.attendees.length ? `<div class="dim">👥 ${e.attendees.length} · ${e.attendees.filter(a => a.partstat === 'ACCEPTED').length} ✓</div>` : ''}</div>`).join('')
        : `<div class="dim">${esc(wmT('No appointments'))}</div>`}${day ? `<button class="btn small" id="paNew">➕ ${esc(wmT('Appointment'))}</button>` : ''}`;
    const find = x => PIM.events.find(e => e.uid === x.dataset.e && (!x.dataset.c || e.cal === x.dataset.c));
    el.querySelectorAll('[data-e]').forEach(x => { x.onclick = () => calEdit(find(x)); x.oncontextmenu = ev => { ev.preventDefault(); calCtx(ev, find(x)); }; });
    if ($('paNew')) $('paNew').onclick = () => calEdit({ date: day });
}
function calCtx(e, ev) {
    if (!ev) return;
    const others = ev.attendees.filter(a => a.email.toLowerCase() !== WM.me.address.toLowerCase());
    N8Ctx.show(e.clientX, e.clientY, [
        { icon: '✏️', label: calMine(ev) ? 'Edit' : 'Details', action: () => calEdit(ev) },
        { icon: '✉️', label: 'Write mail to the attendees', action: () => wmCompose(null, { to: [...(ev.organizer && !calMine(ev) ? [ev.organizer] : []), ...others].map(a => a.name ? `${a.name} <${a.email}>` : a.email).join(', '), subject: ev.summary }), disabled: !others.length && calMine(ev) },
        { icon: '📋', label: 'Duplicate', action: () => calEdit({ ...ev, uid: null, organizer: null, attendees: ev.attendees.map(a => ({ ...a, partstat: 'NEEDS-ACTION' })) }), hidden: !calMine(ev) || !calCan(ev, 'write') },
        { sep: true }, { icon: '🗑️', label: 'Delete', action: () => calDelete(ev), hidden: !calCan(ev, 'delete') }]);
}
async function calDelete(ev) {
    const inv = calMine(ev) && ev.attendees.length;
    if (!confirm(wmT(inv ? 'Delete this appointment and send a cancellation to the attendees?' : 'Delete this appointment?') + '\n' + ev.summary)) return;
    try { await api('DELETE', '/api/mail/calendar/' + encodeURIComponent(ev.uid) + calQ(ev)); closeModal(); toast('🗑️ ' + wmT('Deleted')); if (WM.view === 'cal') calRender(); }
    catch (e) { toast(e.message, true); }
}
const PARTSTAT = { 'ACCEPTED': '✅', 'DECLINED': '❌', 'TENTATIVE': '❔', 'NEEDS-ACTION': '⏳', 'DELEGATED': '↪' };
function calEdit(ev) {
    ev = ev || {};
    const writable = (PIM.cals || []).filter(c => c.rights.includes('write'));
    const mine = calMine(ev), ro = (ev.uid && !mine) || (ev.uid && !calCan(ev, 'write'));
    const target = ev.cal || (writable[0] || {}).ref || '';
    const now = new Date(); now.setMinutes(0, 0, 0); now.setHours(now.getHours() + 1);
    const s = ev.start ? evStart(ev) : (ev.date ? new Date(ev.date + 'T' + hm(now)) : now);
    const z = ev.end ? evEnd(ev) : new Date(s.getTime() + 3600000);
    if (ev.allday && ev.end) z.setDate(z.getDate() - 1);
    const att = (ev.attendees || []).filter(a => a.email.toLowerCase() !== WM.me.address.toLowerCase() || !mine);
    const R = { '': 'Never', daily: 'Every day', weekly: 'Every week', monthly: 'Every month', yearly: 'Every year' };
    const REM = { 0: 'None', 5: '5 minutes before', 15: '15 minutes before', 30: '30 minutes before', 60: '1 hour before', 120: '2 hours before', 1440: '1 day before', 10080: '1 week before' };
    modal(`<h3>📅 ${esc(wmT(ro ? 'Invitation' : ev.uid ? 'Edit appointment' : 'New appointment'))}</h3>
        <form class="wm-compose pim-form" data-submit="" ${ro ? 'inert' : ''}>
        ${!ev.uid && writable.length > 1 ? `<div class="row"><label for="evCal">${esc(wmT('Calendar'))}</label><select id="evCal">${writable.map(c => `<option value="${esc(c.ref)}" ${c.ref === target ? 'selected' : ''}>${esc(c.type === 'own' ? wmT('My calendar') : c.name)}</option>`).join('')}</select></div>`
            : ev.cal && calOf(ev.cal).type !== 'own' ? `<div class="row"><label>${esc(wmT('Calendar'))}</label><span translate="no">👥 ${esc(calOf(ev.cal).name)}</span></div>` : ''}
        <div class="row"><label for="evT">${esc(wmT('Title'))}</label><input type="text" id="evT" value="${esc(ev.summary || '')}" translate="no"></div>
        <div class="row"><label></label><label class="chk"><input type="checkbox" id="evAll" ${ev.allday ? 'checked' : ''}> ${esc(wmT('All day'))}</label></div>
        <div class="row"><label for="evSd">${esc(wmT('From'))}</label><span class="pim-dt"><input type="date" id="evSd" value="${ymd(s)}"><input type="time" id="evSt" value="${hm(s)}"></span></div>
        <div class="row"><label for="evEd">${esc(wmT('Until'))}</label><span class="pim-dt"><input type="date" id="evEd" value="${ymd(z)}"><input type="time" id="evEt" value="${hm(z)}"></span></div>
        <div class="row"><label for="evL">${esc(wmT('Location'))}</label><input type="text" id="evL" value="${esc(ev.location || '')}" translate="no"></div>
        <div class="row"><label for="evR">${esc(wmT('Repeat'))}</label><span class="pim-dt"><select id="evR">${Object.entries(R).map(([k, v]) => `<option value="${k}" ${k === (ev.repeat || '') ? 'selected' : ''}>${esc(wmT(v))}</option>`).join('')}</select>
            <label class="dim" id="evUl">${esc(wmT('until'))} <input type="date" id="evU" value="${esc(ev.until || '')}"></label></span></div>
        <div class="row"><label for="evRem">${esc(wmT('Reminder'))}</label><select id="evRem">${Object.entries(REM).map(([k, v]) => `<option value="${k}" ${+k === +(ev.reminder || 0) ? 'selected' : ''}>${esc(wmT(v))}</option>`).join('')}</select></div>
        ${ro ? `<div class="row"><label>${esc(wmT('Organizer'))}</label><span translate="no">${esc(ev.organizer.name || '')} &lt;${esc(ev.organizer.email)}&gt;</span></div>` : ''}
        <div class="row"><label for="evA">👥 ${esc(wmT('Attendees'))}</label><input type="text" id="evA" value="${esc(att.map(a => a.name ? `${a.name} <${a.email}>` : a.email).join(', '))}" placeholder="name@example.org, …" translate="no" autocomplete="off"></div>
        ${att.length && ev.uid ? `<div class="row"><label></label><div class="pim-att">${att.map(a => `<span class="badge" title="${esc(a.partstat)}" translate="no">${PARTSTAT[a.partstat] || '⏳'} ${esc(a.name || a.email)}</span>`).join(' ')}</div></div>` : ''}
        <div class="row"><label for="evD">${esc(wmT('Description'))}</label><textarea id="evD" rows="4" translate="no">${esc(ev.description || '')}</textarea></div>
        </form>
        <div class="actions">${ev.uid && calCan(ev, 'delete') ? `<button class="btn danger" id="evDel">🗑️ ${esc(wmT('Delete'))}</button>` : ''}
            ${ro ? '' : `<label class="chk dim"><input type="checkbox" id="evNot" checked> ${esc(wmT('Send invitations (Outlook-compatible)'))}</label>`}<span class="grow"></span>
            <button type="button" class="btn" data-click="closeModal">${esc(wmT(ro ? 'Close' : 'Cancel'))}</button>${ro ? '' : `<button type="button" class="btn primary" id="evSave">💾 ${esc(wmT('Save'))}</button>`}</div>`, false, true);
    const sync = () => { $('evSt').hidden = $('evEt').hidden = $('evAll').checked; $('evUl').hidden = !$('evR').value; };
    $('evAll').onchange = sync; $('evR').onchange = sync; sync();
    $('evSd').onchange = () => { if ($('evEd').value < $('evSd').value) $('evEd').value = $('evSd').value; };
    if (window.wmContactsAutocomplete) wmContactsAutocomplete($('evA'));
    if ($('evDel')) $('evDel').onclick = () => calDelete(ev);
    if (ro) return;
    $('evSave').onclick = async e => {
        const all = $('evAll').checked;
        let end = $('evEd').value;
        if (all) { const d = new Date(end + 'T00:00:00'); d.setDate(d.getDate() + 1); end = ymd(d); }
        const old = Object.fromEntries((ev.attendees || []).map(a => [a.email.toLowerCase(), a.partstat]));
        const body = { event: { uid: ev.uid || null, summary: $('evT').value, allday: all,
            start: all ? $('evSd').value : isoLocal($('evSd').value, $('evSt').value), end: all ? end : isoLocal($('evEd').value, $('evEt').value),
            location: $('evL').value, description: $('evD').value, repeat: $('evR').value, until: $('evR').value ? $('evU').value : '', reminder: +$('evRem').value,
            attendees: splitAddrs($('evA').value).map(a => ({ ...a, partstat: old[a.email.toLowerCase()] || 'NEEDS-ACTION' })) }, notify: $('evNot').checked };
        const cal = $('evCal') ? $('evCal').value : target;
        if (cal && calOf(cal).type !== 'own') body.cal = cal;
        e.target.disabled = true;
        try { const r = await api('POST', '/api/mail/calendar', body); closeModal(); toast('📅 ' + r.message); if (WM.view === 'cal') calRender(); }
        catch (x) { toast(x.message, true); e.target.disabled = false; }
    };
    $('evT').focus();
}

// ---------------------------------------------------------------- ✉️ an invitation in a mail (iMIP: REQUEST / REPLY / CANCEL)
window.wmInviteCard = function (m) {
    const el = $('wmInvite'); if (!el || !WM.me.dav) return;
    const inv = m.invite, ev = inv.event, folder = WM.folder;
    const mine = [WM.me.address, ...(WM.me.aliases || [])].map(x => x.toLowerCase());
    const fromMe = ev.organizer && mine.includes(ev.organizer.email.toLowerCase());
    const me = ev.attendees.find(a => mine.includes(a.email.toLowerCase()));
    const head = { REQUEST: '📅 ' + wmT('Invitation'), CANCEL: '🚫 ' + wmT('Appointment cancelled'), REPLY: '📨 ' + wmT('Answer to your invitation'), PUBLISH: '📅 ' + wmT('Appointment') }[inv.method] || '📅';
    let btns = '';
    if ((inv.method === 'REQUEST' || inv.method === 'PUBLISH') && !fromMe)
        btns = `<button class="btn small primary" data-ps="ACCEPTED">✅ ${esc(wmT('Accept'))}</button><button class="btn small" data-ps="TENTATIVE">❔ ${esc(wmT('Tentative'))}</button><button class="btn small danger" data-ps="DECLINED">❌ ${esc(wmT('Decline'))}</button>`;
    else if (inv.method === 'CANCEL' && !fromMe) btns = `<button class="btn small" data-ps="REMOVE">🗑️ ${esc(wmT('Remove from calendar'))}</button>`;
    else if (inv.method === 'REPLY') btns = `<button class="btn small" data-ps="APPLY">📅 ${esc(wmT('Show in calendar'))}</button>`;
    const replier = inv.method === 'REPLY' ? ev.attendees[0] : null;
    el.innerHTML = `<div class="pim-invite ${inv.method.toLowerCase()}"><div class="pim-ihead">${esc(head)}</div>
        <div class="pim-ibody"><b translate="no">${esc(ev.summary)}</b><div>🕒 ${esc(calWhen(ev))}${ev.repeat ? ' · 🔁' : ''}</div>
            ${ev.location ? `<div translate="no">📍 ${esc(ev.location)}</div>` : ''}
            ${ev.organizer ? `<div class="dim" translate="no">👤 ${esc(ev.organizer.name || ev.organizer.email)}${ev.attendees.length ? ' · 👥 ' + ev.attendees.length : ''}</div>` : ''}
            ${replier ? `<div>${PARTSTAT[replier.partstat] || ''} <b translate="no">${esc(replier.name || replier.email)}</b> – ${esc(wmT({ ACCEPTED: 'accepted', DECLINED: 'declined', TENTATIVE: 'tentative' }[replier.partstat] || replier.partstat))}</div>` : ''}
            ${me && me.partstat !== 'NEEDS-ACTION' && inv.method === 'REQUEST' ? `<div class="dim">${PARTSTAT[me.partstat]} ${esc(wmT('Your answer'))}</div>` : ''}</div>
        <div class="pim-ibtns">${btns}</div></div>`;
    el.querySelectorAll('[data-ps]').forEach(b => b.onclick = async () => {
        const ps = b.dataset.ps;
        el.querySelectorAll('button').forEach(x => x.disabled = true);
        try {
            const r = await api('POST', '/api/mail/invite', { folder, uid: m.uid, partstat: ['REMOVE', 'APPLY'].includes(ps) ? '' : ps });
            toast('📅 ' + r.message);
            if (ps === 'APPLY') { PIM.month = new Date(evStart(ev).getFullYear(), evStart(ev).getMonth(), 1); wmView('cal'); }
        } catch (e) { toast(e.message, true); }
        el.querySelectorAll('button').forEach(x => x.disabled = false);
    });
};
