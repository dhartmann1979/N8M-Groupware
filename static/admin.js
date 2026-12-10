/* N8M-Groupware 1.0 – ⚙️ Admin-Center. No build step, no external libraries.
 * Frame, helpers (api, $, esc, toast, modal, confirmBox, fieldHtml, formValues, fmtDate, S, showAdmin, showTab …) and the panes
 * that are not mail-specific. The mail panes come from mail-admin.js, 2FA from admin-mfa.js, the database assistant from
 * dbcrypt.js, „Security & login“ from account-security.js – the same files as in the N8-Portal (adn-frn-server). */
'use strict';

const $ = id => document.getElementById(id);
const S = { info: null, me: null, tab: 'admin', admin: { tab: 'home', sections: [] } };

// ---------------------------------------------------------------- helpers (as in app.js of the portal)
function esc(v) { return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
async function api(method, url, body) {
    const opt = { method, credentials: 'same-origin', headers: { 'X-N8': '1' } };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    const r = await fetch(url, opt);
    let j = {};
    try { j = await r.json(); } catch (e) { }
    if (r.status === 401 && S.me) { S.me = null; boot(); }
    if (!r.ok) { const err = new Error(j.error || r.statusText); err.status = r.status; throw err; }
    return j;
}
function fmtDur(s, short) {
    s = Math.max(0, Math.round(s || 0));
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d) return `${d} d ${h} h`;
    if (h) return `${h} h ${m} min`;
    return short ? `${m} min` : `${m} min ${s % 60} s`;
}
function fmtTime(ts) { return new Date(ts * 1000).toLocaleTimeString(N8Kit.locale(), { hour: '2-digit', minute: '2-digit', second: '2-digit' }); }
function fmtDate(ts) { return ts ? new Date(ts * 1000).toLocaleString(N8Kit.locale(), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '–'; }
function fmtBytes(b) { if (b == null) return '–'; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++; } return `${b.toFixed(b < 10 && i ? 1 : 0)} ${u[i]}`; }
function num(n) { return Number(n || 0).toLocaleString(N8Kit.locale()); }
function toast(msg, bad) {
    const t = document.createElement('div');
    t.className = 'chip ' + (bad ? 'bad' : 'ok');
    t.setAttribute('role', bad ? 'alert' : 'status');
    t.style.cssText = 'position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:4000;box-shadow:0 10px 30px rgba(0,0,0,.4);max-width:90vw;white-space:normal';
    t.textContent = msg; document.body.appendChild(t); setTimeout(() => t.remove(), bad ? 6000 : 3200);
}
function isAdmin() { return S.me && (S.me.role === 'admin' || S.me.role === 'superadmin'); }
function modal(html, locked, wide) {
    $('modalRoot').innerHTML = `<div class="overlay" id="ov"><div class="modal ${wide ? 'wide' : ''}">${html}</div></div>`;
    if (!locked) $('ov').addEventListener('click', e => { if (e.target.id === 'ov') closeModal(); });
    if (locked) $('ov').dataset.locked = '1';
}
function closeModal() { $('modalRoot').innerHTML = ''; }
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('ov')?.dataset.locked) closeModal(); });
function confirmBox(text, okLabel, cls) {
    return new Promise(res => {
        modal(`<h2>${esc(text.title)}</h2><p class="dim">${text.body}</p>
            <div class="actions"><button class="btn" id="cNo">Abbrechen</button><button class="btn ${cls || 'primary'}" id="cYes">${esc(okLabel)}</button></div>`);
        $('cNo').onclick = () => { closeModal(); res(false); };
        $('cYes').onclick = () => { closeModal(); res(true); };
    });
}
function fieldHtml(f) {
    const lbl = `<label for="f_${f.key}">${esc(f.label)}</label>`;
    const help = f.help ? `<div class="help">${esc(f.help)}</div>` : '';
    let input;
    if (f.kind === 'bool') input = `<label class="switch"><input type="checkbox" id="f_${f.key}" name="${f.key}" ${f.value ? 'checked' : ''}><span></span></label>`;
    else if (f.kind === 'choice') input = `<select id="f_${f.key}" name="${f.key}">${f.choices.map(c => `<option value="${esc(c[0])}" ${String(c[0]) === String(f.value ?? '') ? 'selected' : ''}>${esc(c[1])}</option>`).join('')}</select>`;
    else if (f.kind === 'longtext') return `<div class="row wide">${lbl}<textarea id="f_${f.key}" name="${f.key}" spellcheck="false" style="min-height:70px">${esc(f.value)}</textarea>${help}</div>`;
    else if (f.kind === 'password') input = `<div class="pw-wrap"><input type="password" id="f_${f.key}" name="${f.key}" value="${esc(f.value)}" autocomplete="new-password"><button type="button" class="btn small" data-click="pwEyeClear" data-args="[&quot;@this&quot;]">👁</button></div>`;
    else if (f.kind === 'int' && f.choices && f.choices.length) {
        const opts = f.choices.some(c => String(c[0]) === String(f.value)) ? f.choices : [[f.value, `${f.value} (eigener Wert)`], ...f.choices];
        input = `<select id="f_${f.key}" name="${f.key}">${opts.map(c => `<option value="${esc(c[0])}" ${String(c[0]) === String(f.value ?? '') ? 'selected' : ''}>${esc(c[1])}</option>`).join('')}</select>`;
    }
    else if (f.kind === 'int') input = `<input type="number" id="f_${f.key}" name="${f.key}" value="${esc(f.value ?? '')}" ${f.min != null ? `min="${f.min}"` : ''} ${f.max != null ? `max="${f.max}"` : ''}>`;
    else input = `<input type="text" id="f_${f.key}" name="${f.key}" value="${esc(f.value ?? '')}">`;
    return `<div class="row">${lbl}${input}${help}</div>`;
}
function formValues(form) { const v = {}; form.querySelectorAll('[name]').forEach(i => { if (i.dataset.skip) return; v[i.name] = i.type === 'checkbox' ? i.checked : i.value; }); return v; }
function pwEyeClear(btn) { const i = btn.previousElementSibling; i.type = i.type === 'password' ? 'text' : 'password'; if (i.value === '••••••••') i.value = ''; }
function copyToast(t) { if (navigator.clipboard) navigator.clipboard.writeText(t); toast('Kopiert'); }
function adminModalDone() { closeModal(); showAdmin(S.admin.tab); }
function showTab(tab, sub) { if (tab === 'mail') { location.href = '/n8m'; return; } showAdmin(sub || S.admin.tab); }

// ---------------------------------------------------------------- login, header, user menu
function openLogin() {
    N8Kit.login.open({
        logo: '/static/n8logos/groupware.svg', title: 'N8M-Groupware',
        subtitle: 'Admin-Center – mit Benutzername oder Mailadresse anmelden.',
        remember: 'Angemeldet bleiben (30 Tage)', closable: false,
        submit: async v => afterLogin(await N8Auth.login(v, '/static/n8logos/groupware.svg')),
        passkey: N8Auth.supported() ? async o => afterLogin(await N8Auth.passkeyLogin(o)) : null,
        autofill: N8Auth.supported() ? async rem => { const u = await N8Auth.autofill(rem); if (u) { afterLogin(u); return true; } return false; } : null,
    });
}
function afterLogin(user) { S.me = user; closeModal(); if (N8Kit.login.close) N8Kit.login.close(); setTimeout(boot, 0); }
async function logout() { try { await api('POST', '/api/auth/logout', {}); } catch (e) { } location.hash = ''; location.reload(); }
function openAccount() {
    modal(`<h2>🔑 Mein Konto</h2>
        <form data-submit="saveAccount" data-args="[&quot;@this&quot;]">
            <div class="row"><label>Benutzername</label><input type="text" name="username" value="${esc(S.me.username)}" autocomplete="username"></div>
            <div class="row"><label>Aktuelles Passwort</label><input type="password" name="old" required autocomplete="current-password"></div>
            <div class="row"><label>Neues Passwort (min. 10)</label><input type="password" name="new" required minlength="10" autocomplete="new-password"></div>
            <div class="row"><label>Wiederholen</label><input type="password" name="rep" required minlength="10" autocomplete="new-password"></div>
            <div class="err" id="accErr"></div>
            <div class="actions"><button type="button" class="btn" data-click="closeModal">Abbrechen</button><button class="btn primary">Speichern</button></div>
        </form>`);
}
async function saveAccount(f) {
    if (f.new.value !== f.rep.value) { $('accErr').textContent = 'Die neuen Passwörter sind verschieden.'; return; }
    try { await api('POST', '/api/auth/password', { old: f.old.value, new: f.new.value, username: f.username.value.trim() }); closeModal(); toast('Gespeichert. Bitte neu anmelden.'); setTimeout(() => location.reload(), 1200); }
    catch (e) { $('accErr').textContent = e.message; }
}
function renderUser() {
    const ROLE = { superadmin: 'Superadmin', admin: 'Admin', user: 'Benutzer' };
    N8Kit.userMenu($('userArea'), S.me && { name: S.me.display_name || S.me.username, role: S.me.role, sub: S.me.display_name ? S.me.username : '' }, {
        btnClass: S.me ? 'btn' : 'btn primary', loginLabel: 'Anmelden', logoutLabel: 'Abmelden', roleLabel: S.me && (ROLE[S.me.role] || S.me.role),
        onLogin: () => openLogin(), onLogout: logout,
        items: [
            { icon: '🔑', label: 'Mein Konto', onClick: openAccount },
            { icon: '🛡️', label: 'Sicherheit & Anmeldung', onClick: () => window.openSecurity && openSecurity() },
            { icon: '✉️', label: 'N8M (Mail, Kalender, Kontakte)', onClick: () => { location.href = '/n8m'; }, hidden: !(S.info && S.info.mail), sep: true },
        ],
    });
}
function renderHeader() {
    const i = S.info || {};
    $('title').textContent = i.title || 'N8M-Groupware';
    $('subtitle').textContent = ['Admin-Center', i.demo ? 'Demo' : ''].filter(Boolean).join(' · ');
    document.title = (i.title || 'N8M-Groupware') + ' · Admin-Center';
    $('setupBanner').classList.toggle('hidden', !i.setup_needed);
    $('ver').textContent = `N8M-Groupware ${i.version || ''}`;
    $('chipVersion').textContent = `N8M-Groupware ${i.version || ''}`;
    $('footerYear').textContent = new Date().getFullYear();
}
async function renderStrip() {
    if (!isAdmin()) return;
    let v; try { v = await api('GET', '/api/admin/system'); } catch (e) { return; }
    const st = v.mail || {}, on = !!st.configured;
    const set = (id, txt, cls) => { const el = $(id); el.textContent = txt; el.className = 'n8-ss' + (cls ? ' ' + cls : ''); };
    set('chipMail', on ? '✉️ Mailserver eingerichtet' : '✉️ Mailserver noch nicht eingerichtet', on ? 'ok' : 'warn');
    set('chipBoxes', `📬 ${num(v.counts.users)} Benutzer · ${num(v.counts.mail_shared)} freigegeben`);
    set('chipDevices', `📱 ${num(v.counts.eas_devices)} Geräte`);
}

// ---------------------------------------------------------------- admin navigation (N8 Kit tree, as in every N8 system)
const ADMIN_PANES = ['home', 'settings', 'system', 'import', 'logs', 'sys', 'mailsrv', 'mailboxes', 'mailshared', 'maileas', 'maildmarc', 'maildns',
    'maildomains', 'dbcrypt', 'legal', 'mfa', 'emergency', 'portal'];
function adminGroups() {
    const G = N8Kit.nav.GROUPS, sa = S.me && S.me.role === 'superadmin';
    return [
        { id: 'start', label: '🏠 Start', items: [{ id: 'home', label: '🏠 Übersicht' }] },
        { id: 'email', label: '✉️ E-Mail', items: [{ id: 'mailsrv', label: '📮 Mailserver' }, { id: 'mailboxes', label: '📬 Postfächer & Aliase' },
            { id: 'mailshared', label: '👥 Freigegebene Postfächer' }, { id: 'maileas', label: '📱 ActiveSync, EWS & Autodiscover' },
            { id: 'maildmarc', label: '🛡️ DMARC & BIMI' }, { id: 'maildns', label: '🧾 DNS-Vorlagen' }] },
        { id: 'zugang', label: G.zugang, items: [{ id: 'users', label: '👥 Benutzer' }, { id: 'mfa', label: '🛡️ 2FA & Anmeldung' }, { id: 'emergency', label: '🆘 Notzugang' },
            { id: 'sessions', label: '🔑 Sitzungen' }, { id: 'audit', label: '📜 Protokoll' }] },
        { id: 'netz', label: G.netz, items: [{ id: 'ports', label: '🔌 Ports' }, { id: 'domains', label: '🔒 Domains & HTTPS' }, { id: 'maildomains', label: '✉️ Mail-Domains' }] },
        { id: 'einst', label: '⚙️ Einstellungen', items: [{ id: 'settings', label: '⚙️ Allgemein', children: (S.admin.sections || []).map(sec => ({ id: 'settings:' + sec.id, label: sec.title })) },
            { id: 'portal', label: '📰 N8-Portal' },
            { id: 'legal', label: '⚖️ Impressum & Datenschutz', ...(S.legalWarn ? { badge: '!', badgeClass: 'warn' } : {}) }] },
        { id: 'system', label: G.system, items: [{ id: 'system', label: '🖥️ Server & Daten' }, { id: 'logs', label: '📜 Ereignisse & Journal' },
            ...N8Kit.nav.SYS_ITEMS.map(([id, label]) => ({ id, label, ...(id === 'sys-crashes' && S.crashNew ? { badge: String(S.crashNew), badgeClass: 'bad' } : {}) })),
            { id: 'backup', label: '💾 Backup', hidden: !sa }, { id: 'import', label: '📦 Umzug aus dem Portal', hidden: !sa },
            { id: 'dbcrypt', label: '🔐 Datenbank-Verschlüsselung', ...(S.dbcOff ? { badge: '!', badgeClass: 'warn' } : {}) }] },
    ];
}
function showAdmin(a) {
    const [base, sub] = String(a || '').split(':');
    if (!adminGroups().some(g => g.items.some(i => i.id === base))) a = 'home';
    S.admin.tab = a;
    const nav = () => N8Kit.nav.tree($('adminNav'), adminGroups(), { active: a, key: 'n8m-admin', onSelect: showAdmin });
    history.replaceState(null, '', '#admin/' + a);
    nav();
    const KIT = { users: 'access', sessions: 'access', audit: 'access', ports: 'net', domains: 'net' };
    const b2 = String(a).split(':')[0];
    const pane = b2.startsWith('sys-') || KIT[b2] ? 'sys' : b2 === 'backup' ? 'system' : (ADMIN_PANES.includes(b2) ? b2 : 'home');
    ADMIN_PANES.forEach(x => $('admin-' + x).classList.toggle('hidden', x !== pane));
    if (KIT[b2] === 'access') {          // 👥 users & access – the same in every N8 system
        const el = $('admin-sys'); el.className = 'tab-pane-inner';
        N8Kit.access.view(el, b2, { req: api, me: S.me || {}, fields: ['display_name'], intro: 'Wer sich anmelden darf. Jeder Benutzer hat ein Postfach, Kalender und Kontakte. Admins verwalten zusätzlich Mailserver, Domains und Einstellungen im Admin-Center.', toast: (m, bad) => toast(m, bad),
            roles: [{ id: 'superadmin', label: 'Superadmin', assign: 'none' }, { id: 'admin', label: 'Admin', assign: 'superadmin' }, { id: 'user', label: 'Benutzer', assign: 'all' }],
            note: 'Jeder Benutzer bekommt ein Postfach <name>@<erste Mail-Domain> – Mail-Passwort = Anmeldepasswort. Admins verwalten Mailserver, Postfächer und Benutzer. Der Superadmin entsteht bei der Installation (sudo n8m set-superadmin NAME).',
            columns: [{ label: '2FA', html: u => u.mfa && u.mfa.active ? `<span class="n8-role n8-role-user" title="${esc([u.mfa.totp ? 'Authenticator-App' : '', u.mfa.passkeys ? u.mfa.passkeys + ' Passkey(s)' : '', u.mfa.mail_pw_off ? 'Passwort für Mailprogramme gesperrt' : ''].filter(Boolean).join(' · '))}">🛡️ ${u.mfa.totp ? '📱' : ''}${u.mfa.passkeys ? '🔑' : ''}${u.mfa.mail_pw_off ? ' ✉️🔒' : ''}</span>` : '<span class="dim">–</span>' }],
            actions: u => u.mfa && u.mfa.active && (u.role !== 'admin' || (S.me || {}).role === 'superadmin') && (u.role !== 'superadmin' || (S.me || {}).role === 'superadmin')
                ? [{ label: '2FA zurücksetzen', run: (x, reload) => adminMfaReset(x.id, x.username).then(reload) }] : [] });
        return;
    }
    if (KIT[b2] === 'net') { const el = $('admin-sys'); el.className = 'tab-pane-inner'; N8Kit.net.view(el, b2, { req: api, toast: (m, bad) => toast(m, bad) }); return; }
    if (pane === 'sys') { loadSysView(b2.slice(4)); return; }
    ({ home: loadHome, settings: loadSettings, system: loadSystem, import: loadImport, logs: loadLogs, mailsrv: loadMailSrv, mailboxes: loadMailboxes,
       mailshared: loadMailShared, maileas: loadMailEas, maildmarc: loadMailDmarc, maildns: loadMailDns, maildomains: loadMailDomains,
       dbcrypt: loadDbcryptAdmin, legal: loadLegalAdmin, mfa: loadMfaAdmin, emergency: loadEmergency, portal: loadPortalFeed })[pane]()
        .then(() => {
            if (pane === 'system') {
                [...$('admin-system').children].forEach(c => { c.hidden = b2 === 'backup' ? c.id !== 'backupTiles' : c.id === 'backupTiles'; });
                return;
            }
            if (pane !== 'settings') return;
            nav();
            document.querySelectorAll('#admin-settings form[data-sec]').forEach(f => { f.hidden = !!sub && f.dataset.sec !== sub; });
        })
        .catch(e => $('admin-' + pane).innerHTML = `<div class="tile"><div class="notice-box">⚠️ ${esc(e.message)}</div></div>`);
}

// ---------------------------------------------------------------- System views of N8 Kit (update, services, permissions, keep-alive, crashes)
function updState(r) {
    const gh = (r && r.github) || {}, loc = gh.local || {}, lat = gh.latest || {};
    const cur = `${loc.version ? 'v' + loc.version : '?'}${loc.short ? ' · ' + loc.short : ''}`;
    const latest = lat.commit ? `${gh.remote_version ? 'v' + gh.remote_version + ' · ' : ''}${String(lat.commit).slice(0, 7)}` : '';
    const notes = (gh.commits || []).length ? '<ul>' + gh.commits.slice(0, 10).map(c => `<li><span class="mono">${esc(c.short)}</span> ${esc(c.message)}</li>`).join('') + '</ul>' : '';
    return { available: !!(gh.ok && gh.update && lat.commit), current: cur, latest, notes, checked: r && r.checked,
             can_install: !!gh.can_upgrade, error: gh.ok === false ? (gh.error || 'Prüfung fehlgeschlagen') : '', result: (r && r.result) || null,
             reason: gh.hint ? esc(gh.hint) : '', extra: [['Repository', `${esc(gh.repo || '')} · ${esc(gh.branch || '')}`]] };
}
function loadSysView(name) {
    N8Kit.sys.view($('admin-sys'), name, {
        req: api, console: 'sudo /opt/n8m-groupware/scripts/n8-admin.sh',
        onAck: () => { S.crashNew = 0; showAdmin(S.admin.tab); },
        update: {
            load: async force => updState(force ? await api('POST', '/api/admin/updates/check', {}) : await api('GET', '/api/admin/updates')),
            install: async () => api('POST', '/api/admin/updates/upgrade', { target: 'github' }),
            version: async () => { const r = await fetch('/api/info', { cache: 'no-store', credentials: 'same-origin' }); const b = (await r.json()).build || {}; return `v${b.version || '?'} · ${b.commit || ''}`; },
        },
    });
}
async function checkCrashes(force) {
    if (!isAdmin()) return;
    const d = await N8Kit.sys.crashPopup({ req: api, force, open: () => showAdmin('sys-crashes'), onAck: () => { S.crashNew = 0; showAdmin(S.admin.tab); } });
    const n = d ? d.unacked || 0 : 0;
    if (n !== (S.crashNew || 0)) { S.crashNew = n; showAdmin(S.admin.tab); }
}
async function checkUpdateBanner() {
    if (!isAdmin()) return;
    try { const r = await api('GET', '/api/admin/updates'); N8Kit.update.banner($('updateBanner'), updState(r), { app: 'n8m', onInstall: () => showAdmin('sys-update'), onDetails: () => showAdmin('sys-update') }); } catch (e) { }
}

// ---------------------------------------------------------------- 🏠 overview
async function loadHome() {
    const [v, m] = await Promise.all([api('GET', '/api/admin/system'), api('GET', '/api/admin/mail').catch(() => null)]);
    const st = v.mail || {}, svc = st.services || {};
    const warn = m ? (m.warnings || []) : [];
    const step = (ok, title, txt, go) => `<div class="n8m-step ${ok ? 'ok' : ''}"><b>${ok ? '✅' : '⬜'} ${esc(title)}</b><div class="dim">${txt}</div>${go ? `<button class="btn small" data-click="showAdmin" ${ACT(go)}>Öffnen →</button>` : ''}</div>`;
    $('admin-home').innerHTML = `<div class="grid g2">
        <div class="tile"><h3>✉️ N8M-Groupware</h3><div class="subt">Mail, Kalender und Kontakte für alle Benutzer – im Browser mit N8M (wie Outlook im Web),
            auf dem Telefon mit Exchange ActiveSync, in Outlook für Mac mit EWS, in Thunderbird & Co. mit IMAP, SMTP, CalDAV und CardDAV.</div>
            <div class="kv" style="margin-top:10px">
            <div class="k">Version</div><div class="v">${esc(v.app_version)}${v.demo ? ' (Demo)' : ''}${v.packaged ? ' · 📦 aus der Paketquelle' : ''} · läuft seit ${fmtDur(v.uptime, true)}</div>
            <div class="k">Mailserver</div><div class="v">${st.configured ? '<span class="pill ok">eingerichtet</span>' : '<span class="pill warn">noch nicht eingerichtet</span>'}
                ${Object.entries(svc).map(([k, s]) => `<span class="badge ${s === 'active' ? 'ok' : 'warn'}">${esc(k)} · ${esc(s)}</span>`).join(' ')}</div>
            <div class="k">Mail-Domains</div><div class="v">${m && m.domains.length ? m.domains.map(d => `<span class="mono">${esc(d)}</span>`).join(', ') : '–'}</div>
            <div class="k">Benutzer</div><div class="v">${num(v.counts.users)} · ${num(v.counts.mail_aliases)} Aliase · ${num(v.counts.mail_shared)} freigegebene Postfächer</div>
            <div class="k">Geräte</div><div class="v">${num(v.counts.eas_devices)} Telefone/Tablets (ActiveSync)</div>
            <div class="k">Datenbank</div><div class="v">${fmtBytes(v.db_size)} · ${v.dbcrypt && v.dbcrypt.encrypted ? '🔐 verschlüsselt' : '🔓 nicht verschlüsselt'}</div></div>
            <div class="actions" style="justify-content:flex-start"><a class="btn primary" href="/n8m" style="text-decoration:none;color:#fff">✉️ N8M öffnen</a></div></div>
        <div class="tile"><h3>🧭 Einrichtung in 5 Schritten</h3>
            ${step(!!(m && m.domains.length), '1 · Mail-Domain eintragen', 'Unter 🌐 Netz → ✉️ Mail-Domains, z. B. example.org.', 'maildomains')}
            ${step(!!(m && (m.cert_names || []).length && !warn.some(w => w.includes('HTTPS'))), '2 · HTTPS mit Let\'s Encrypt', 'Domain und Zertifikat unter 🌐 Netz → 🔒 Domains & HTTPS – der Mailserver nutzt dasselbe Zertifikat.', 'domains')}
            ${step(!!st.configured, '3 · Mailserver installieren', 'Postfix, Dovecot und Rspamd – ein Knopf unter ✉️ E-Mail → 📮 Mailserver.', 'mailsrv')}
            ${step(false, '4 · DNS-Einträge setzen', 'MX, SPF, DKIM, DMARC, Autodiscover – fertige Vorlagen unter 🧾 DNS-Vorlagen.', 'maildns')}
            ${step(v.counts.users > 1, '5 · Benutzer anlegen', 'Jeder Benutzer hat sein Postfach. Wer aus dem N8-Portal kommt: 📦 Umzug aus dem Portal.', 'users')}</div>
        ${warn.length ? `<div class="tile" style="grid-column:1/-1"><h3>⚠️ Hinweise</h3>${warn.map(w => `<div class="notice-box">⚠️ ${esc(w)}</div>`).join('')}</div>` : ''}
        </div>`;
}

// ---------------------------------------------------------------- ⚙️ settings
async function loadSettings() {
    const d = await api('GET', '/api/admin/settings');
    S.admin.sections = d.sections.filter(x => !['https', 'mail', 'web', 'feed'].includes(x.id));
    $('admin-settings').innerHTML = `<div class="tiles">${S.admin.sections.map(sec => `
        <form class="tile" data-sec="${esc(sec.id)}" data-submit="saveSettings" data-args="[&quot;@this&quot;]"><h3>${esc(sec.title)}</h3><div class="subt">${esc(sec.subtitle)}</div>
            <div class="form-grid">${sec.fields.map(fieldHtml).join('')}</div>
            <div class="actions"><button class="btn primary">Speichern</button></div></form>`).join('')}</div>`;
}
async function saveSettings(form) {
    try { const r = await api('POST', '/api/admin/settings', { changes: formValues(form) }); toast(r.changed.length ? 'Gespeichert' : 'Nichts geändert'); }
    catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- 🖥️ server & data, 🧹 maintenance, 💾 backup
async function loadSystem() {
    const d = await api('GET', '/api/admin/system'), i = d.info;
    const memUsed = i.mem_total ? (i.mem_total - i.mem_available) : null;
    const sa = S.me.role === 'superadmin';
    $('admin-system').innerHTML = `<div class="grid g2">
        <div class="tile"><h3>✉️ N8M-Groupware</h3><div class="kv" style="margin-top:10px">
            <div class="k">Version</div><div class="v">${esc(d.app_version)}${d.demo ? ' (Demo)' : ''}${d.packaged ? ' · 📦 Paket' : ''}</div>
            <div class="k">Läuft seit</div><div class="v">${fmtDur(d.uptime, true)}</div>
            <div class="k">Benutzer</div><div class="v">${num(d.counts.users)}</div><div class="k">Aliase</div><div class="v">${num(d.counts.mail_aliases)}</div>
            <div class="k">Freigegebene Postfächer</div><div class="v">${num(d.counts.mail_shared)}</div><div class="k">Gruppen</div><div class="v">${num(d.counts.mail_groups)}</div>
            <div class="k">Regeln</div><div class="v">${num(d.counts.mail_rules)}</div><div class="k">Geräte</div><div class="v">${num(d.counts.eas_devices)}</div>
            <div class="k">App-Passwörter</div><div class="v">${num(d.counts.mail_app_passwords)}</div>
            <div class="k">Datenbank</div><div class="v">${fmtBytes(d.db_size)} <span class="dim mono" style="font-size:11px">${esc(d.data_dir)}</span></div>
            <div class="k">Verschlüsselung</div><div class="v">${d.dbcrypt && d.dbcrypt.encrypted ? `🔐 SQLCipher · <span class="mono">${esc(d.dbcrypt.fingerprint || '')}</span>` : `<span class="cl-bad">🔓 nicht verschlüsselt</span> <button class="btn small" data-click="showAdmin" data-args="[&quot;dbcrypt&quot;]">🧭 Assistent</button>`}</div></div>
            <div class="actions"><button class="btn" data-click="restartApp">♻️ N8M-Groupware neu starten</button></div></div>
        <div class="tile" id="dbmaintTile"><h3>🧹 Datenbank-Wartung</h3><div class="empty">Lädt …</div></div>
        <div class="tile"><h3>🖥️ Rechner</h3><div class="kv" style="margin-top:10px">
            <div class="k">Host</div><div class="v">${esc(i.hostname)} · ${esc((i.ips || []).join(', '))}</div><div class="k">System</div><div class="v">${esc(i.os)}</div>
            <div class="k">Last</div><div class="v">${i.load.join(' · ')} (${i.cpus} Kerne)</div>
            <div class="k">Speicher</div><div class="v">${fmtBytes(memUsed)} von ${fmtBytes(i.mem_total)}</div>
            <div class="k">Platte</div><div class="v">${fmtBytes(i.disk_total - i.disk_free)} von ${fmtBytes(i.disk_total)}</div>
            <div class="k">Betriebszeit</div><div class="v">${fmtDur(i.uptime, true)}</div></div>
            ${sa ? '<div class="actions"><button class="btn" data-click="power" data-args="[&quot;reboot&quot;]">🔄 Neu starten</button><button class="btn danger" data-click="power" data-args="[&quot;poweroff&quot;]">⏻ Ausschalten</button></div>' : ''}</div>
        </div>
        ${sa ? '<div class="grid g2" style="margin-top:14px" id="backupTiles"><div class="tile"><div class="empty">Lädt …</div></div></div>' : ''}`;
    if (sa) loadBackups();
    loadDbMaint();
}
async function restartApp() {
    if (!await confirmBox({ title: 'N8M-Groupware neu starten?', body: 'Der Webdienst startet in wenigen Sekunden neu. Mailserver, IMAP und SMTP laufen weiter.' }, 'Neu starten')) return;
    try { await api('POST', '/api/admin/restart', {}); toast('Startet neu …'); setTimeout(() => location.reload(), 5000); } catch (e) { toast(e.message, true); }
}
async function power(what) {
    if (!await confirmBox({ title: what === 'reboot' ? 'Rechner neu starten?' : 'Rechner ausschalten?', body: 'Mail wird in der Zeit nicht angenommen; andere Server versuchen es später noch einmal.' }, what === 'reboot' ? 'Neu starten' : 'Ausschalten', 'danger')) return;
    try { await api('POST', '/api/admin/power', { action: what }); toast('OK'); } catch (e) { toast(e.message, true); }
}
const DBM_DAYS = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];
const DBM_MODE = { vacuum: 'volles VACUUM', incremental: 'inkrementelles VACUUM', none: 'ohne VACUUM' };
function dbmResult(r) {
    if (!r) return '<span class="dim">noch nicht</span>';
    return `${fmtDate(r.time)} · ${r.ok ? `<span class="pill ok">ok</span> ${esc(DBM_MODE[r.mode] || r.mode || '')} · ${fmtBytes(r.freed_bytes || 0)} frei · ${(r.duration || 0).toFixed(1)} s`
        : `<span class="pill bad">Fehler</span> <span class="dim">${esc(r.error || '')}</span>`}`;
}
async function loadDbMaint() {
    const el = $('dbmaintTile'); if (!el) return;
    let d; try { d = await api('GET', '/api/admin/dbmaint'); } catch (e) { el.innerHTML = `<h3>🧹 Datenbank-Wartung</h3><div class="notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    const i = d.info, l = d.last, free = i.pages ? Math.round(100 * i.free_pages / i.pages) : 0;
    el.innerHTML = `<h3>🧹 Datenbank-Wartung</h3>
        <div class="subt">Einmal pro Woche wird die Datenbank geprüft, geschrumpft (freier Platz geht an die Platte zurück) und optimiert – auch verschlüsselt. Abgelaufene Anmeldungen und OAuth-Codes fliegen raus.</div>
        <div class="kv" style="margin-top:10px">
            <div class="k">Automatisch</div><div class="v">${d.on ? `<span class="pill ok">an</span> jeden ${esc(DBM_DAYS[d.weekday])} · ${String(d.hour).padStart(2, '0')}:00` : '<span class="pill">aus</span>'}</div>
            <div class="k">Nächster Lauf</div><div class="v">${d.running ? '<span class="pill warn">läuft …</span>' : d.next ? fmtDate(d.next) : '–'}</div>
            <div class="k">Letzter Lauf</div><div class="v">${dbmResult(l)}</div>
            <div class="k">Datenbankdatei</div><div class="v">${fmtBytes(i.db_bytes)} · WAL ${fmtBytes(i.wal_bytes)}</div>
            <div class="k">Frei darin</div><div class="v">${fmtBytes(i.free_bytes)} (${free} %)</div>
            <div class="k">SQLite</div><div class="v">${esc(i.sqlite)}${d.encrypted ? ' · 🔐 SQLCipher' : ''} · N8 DB-Wartung ${esc(d.version)}</div></div>
        <div class="actions"><button class="btn primary" data-click="runDbMaint" data-args="[false, &quot;@this&quot;]">🧹 Jetzt optimieren</button>
            <button class="btn" data-click="runDbMaint" data-args="[true, &quot;@this&quot;]">🗜️ Volles VACUUM</button></div>`;
}
async function runDbMaint(vacuum, btn) {
    if (vacuum && !await confirmBox({ title: 'Volles VACUUM?', body: 'Die Datenbank wird neu geschrieben. Solange (Sekunden bis Minuten) wartet N8M-Groupware.' }, 'Starten')) return;
    if (btn) btn.disabled = true;
    try { const r = await api('POST', '/api/admin/dbmaint/run', { vacuum }); if (r.ok) toast(`🧹 Optimiert – ${fmtBytes(r.result.freed_bytes || 0)} frei`); else toast(r.result.error, true); }
    catch (e) { toast(e.message, true); }
    loadDbMaint();
}
async function loadBackups(manifest) {
    const el = $('backupTiles'); if (!el) return;
    let d; try { d = await api('GET', '/api/admin/backups'); } catch (e) { el.innerHTML = `<div class="tile"><div class="notice-box">⚠️ ${esc(e.message)}</div></div>`; return; }
    const lr = d.last_restore;
    el.innerHTML = `<form class="tile" data-submit="createBackup" data-args="[&quot;@this&quot;]"><h3>💾 Backup</h3>
        <div class="subt">Alles in einer verschlüsselten Datei (.n8mbak): Einstellungen, Benutzer, Aliase, freigegebene Postfächer, Rechte, Regeln,
        Abwesenheit, 2FA und App-Passwörter, Kalender und Adressbücher. Die Mails selbst (/var/mail/n8mail) und die DKIM-Schlüssel gehören in die Systemsicherung.
        Passwort gut aufheben – ohne lässt sich das Backup nicht öffnen.</div>
        <div class="row"><label>Passwort für das Backup (min. 10 Zeichen)</label><input type="password" name="pw" minlength="${d.min_password}" required autocomplete="new-password"></div>
        <div class="row"><label>Wiederholen</label><input type="password" name="pw2" required autocomplete="new-password"></div>
        <div class="actions"><button class="btn primary">💾 Backup erstellen</button></div>
        ${d.backups.length ? `<div class="tbl-wrap" style="margin-top:10px"><table class="tbl"><thead><tr><th>Backup</th><th class="num">Größe</th><th></th></tr></thead><tbody>
            ${d.backups.map(b => `<tr><td>${fmtDate(b.created)}<br><span class="dim mono" style="font-size:11px">${esc(b.name)}</span></td><td class="num">${fmtBytes(b.size)}</td>
            <td class="num"><a class="btn small" style="text-decoration:none" href="/api/admin/backups/${encodeURIComponent(b.name)}" download>⬇️ Laden</a> <button type="button" class="btn small danger" data-click="deleteBackup" ${ACT(b.name)}>✕</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Noch keine Backups.</div>'}</form>
      <form class="tile" data-submit="restoreBackup" data-args="[&quot;@this&quot;]"><h3>♻️ Wiederherstellen</h3>
        <div class="subt">Ersetzt Datenbank, Kalender und Mail-Einstellungen durch das Backup. N8M-Groupware startet neu und spielt es ein; der bisherige Stand bleibt in before-restore-… im Datenordner. Danach mit den Konten aus dem Backup anmelden.</div>
        ${lr ? `<div class="notice-box">${lr.ok ? '✅ Letzte Wiederherstellung' : '⚠️ Letzte Wiederherstellung fehlgeschlagen'}: ${fmtDate(lr.applied)} · <span class="mono">${esc(lr.ok ? ((lr.manifest || {}).host || '') + ' ' + ((lr.manifest || {}).version || '') : lr.error || '')}</span></div>` : ''}
        <div class="row"><label>Backup-Datei (.n8mbak)</label><input type="file" name="file" accept=".n8mbak"></div>
        <div class="row"><label>Passwort des Backups</label><input type="password" name="pw" autocomplete="off"></div>
        <div id="restoreInfo">${manifest ? restoreInfo(manifest) : ''}</div>
        ${manifest ? '<div class="row"><label>Zur Bestätigung RESTORE eintippen</label><input type="text" name="confirm" autocomplete="off"></div>' : ''}
        <div class="actions"><button type="button" class="btn" data-click="checkRestore" data-args="[&quot;@form&quot;]">🔍 Prüfen</button>${manifest ? '<button class="btn danger">♻️ Jetzt wiederherstellen</button>' : ''}</div></form>`;
}
function restoreInfo(m) {
    const c = m.counts || {};
    return `<div class="kv" style="margin:8px 0"><div class="k">Backup</div><div class="v"><span class="mono">${esc([m.title, m.host, m.created_by].filter(Boolean).join(' · '))}</span> · ${fmtDate(m.created)}</div>
        <div class="k">Version</div><div class="v">N8M-Groupware ${esc(m.version || '')}</div>
        <div class="k">Benutzer</div><div class="v">${num(c.users)}</div><div class="k">Aliase</div><div class="v">${num(c.aliases)}</div>
        <div class="k">Freigegeben</div><div class="v">${num(c.shared)}</div><div class="k">Geräte</div><div class="v">${num(c.devices)}</div></div>`;
}
async function createBackup(f) {
    if (f.pw.value !== f.pw2.value) { toast('Die Passwörter sind verschieden.', true); return; }
    const b = f.querySelector('button.primary'); b.disabled = true;
    try { const r = await api('POST', '/api/admin/backups', { password: f.pw.value }); toast('Backup erstellt'); await loadBackups(); location.href = '/api/admin/backups/' + encodeURIComponent(r.name); }
    catch (e) { toast(e.message, true); } finally { b.disabled = false; }
}
async function deleteBackup(name) {
    if (!await confirmBox({ title: 'Dieses Backup löschen?', body: esc(name) }, 'Löschen', 'danger')) return;
    try { await api('DELETE', '/api/admin/backups/' + encodeURIComponent(name)); loadBackups(); } catch (e) { toast(e.message, true); }
}
async function uploadFile(url, file) {
    const r = await fetch(url, { method: 'POST', body: file, credentials: 'same-origin', headers: { 'X-N8': '1', 'Content-Type': 'application/octet-stream' } });
    if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || j.detail || 'Hochladen fehlgeschlagen'); }
}
async function checkRestore(f) {
    const file = f.file.files[0];
    try {
        if (file) await uploadFile('/api/admin/restore/upload', file);
        const pw = f.pw.value;
        const d = await api('POST', '/api/admin/restore/check', { password: pw });
        await loadBackups(d.manifest);
        $('backupTiles').querySelectorAll('form')[1].pw.value = pw;
    } catch (e) { toast(e.message, true); }
}
async function restoreBackup(f) {
    if (!await confirmBox({ title: 'Backup jetzt wiederherstellen?', body: 'N8M-Groupware startet neu und ersetzt alle Daten durch das Backup.' }, 'Wiederherstellen', 'danger')) return;
    try { await api('POST', '/api/admin/restore', { password: f.pw.value, confirmation: (f.confirm || {}).value || '' }); toast('Wird eingespielt – N8M-Groupware startet neu …'); setTimeout(() => location.reload(), 6000); }
    catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- 📦 Umzug aus dem N8-Portal (portalimport.py)
async function loadImport(preview) {
    const d = await api('GET', '/api/admin/portal-import');
    const last = d.last, p = preview;
    const t = p ? p.counts : {};
    $('admin-import').innerHTML = `<div class="grid g2">
      <form class="tile" data-submit="importCheck" data-args="[&quot;@this&quot;]"><h3>📦 Umzug aus dem N8-Portal</h3>
        <div class="subt">Bis adn-frn-server 2.79 steckte N8-Mail im Portal. Ein Backup des Portals (💾 Admin → System → Backup, Datei <b>.frnbak</b>)
        bringt alles mit: Benutzer mit ihren Passwörtern, Aliase, freigegebene Postfächer, Gruppen und Rechte, Abwesenheit und Regeln, 2FA, Passkeys,
        App-Passwörter, OAuth der Mailprogramme, Telefone, Kalender und Adressbücher sowie die Mail-Einstellungen.
        <b>Die Benutzer von N8M-Groupware werden dabei ersetzt</b> – danach meldest du dich mit deinem Konto aus dem Portal an.</div>
        <div class="row"><label>Backup des Portals (.frnbak)</label><input type="file" name="file" accept=".frnbak"></div>
        <div class="row"><label>Passwort des Backups</label><input type="password" name="pw" autocomplete="off"></div>
        <div class="actions"><button class="btn">🔍 Prüfen</button></div>
        ${last ? `<div class="notice-box">✅ Zuletzt übernommen: ${fmtDate(last.at)} · ${num((last.result.tables || {}).users)} Benutzer aus <span class="mono">${esc((last.manifest || {}).host || '')} ${esc((last.manifest || {}).version || '')}</span></div>` : ''}</form>
      <div class="tile"><h3>🧭 So geht der Umzug</h3><ol class="n8m-steps">
        <li>Im Portal ein Backup erstellen und herunterladen.</li>
        <li>Hier: ✉️ E-Mail → 📮 Mailserver → <b>Mailserver installieren</b> (falls noch nicht), dann das Backup hochladen, prüfen, übernehmen.</li>
        <li>Mails und DKIM-Schlüssel vom alten Server holen (als root auf dem neuen Server):<pre class="term" style="white-space:pre-wrap">systemctl stop dovecot postfix
rsync -aHAX root@ALTER-SERVER:/var/mail/n8mail/ /var/mail/n8mail/
chown -R n8vmail:n8vmail /var/mail/n8mail
rsync -a root@ALTER-SERVER:/var/lib/rspamd/dkim/ /var/lib/rspamd/dkim/
chown -R _rspamd:_rspamd /var/lib/rspamd/dkim
systemctl start dovecot postfix</pre></li>
        <li>✉️ E-Mail → 📮 Mailserver → <b>Anwenden</b>.</li>
        <li>DNS (MX, mail., autodiscover., A/AAAA) auf diesen Server umstellen.</li>
        <li>Im Portal unter ✉️ E-Mail → 📮 Mailserver: <b>N8M-Groupware extern</b> eintragen und den Mailserver des Portals ausschalten.</li></ol>
        <div class="dim">Ausführlich: <a href="https://github.com/dhartmann1979/n8m-groupware/blob/main/docs/de/umzug.md" target="_blank" rel="noopener">docs/de/umzug.md</a></div></div>
      ${p ? `<form class="tile" style="grid-column:1/-1" data-submit="importApply" data-args="[&quot;@this&quot;]"><h3>🔍 Das kommt mit</h3>
        <div class="kv"><div class="k">Portal</div><div class="v"><span class="mono">${esc([p.manifest.title, p.manifest.host].filter(Boolean).join(' · '))}</span> · adn-frn-server ${esc(p.manifest.version || '')} · ${fmtDate(p.manifest.created)}</div>
        <div class="k">Benutzer</div><div class="v">${num(p.user_count)}: ${p.users.slice(0, 12).map(u => `<span class="mono">${esc(u.username)}</span>`).join(', ')}${p.user_count > 12 ? ' …' : ''}</div>
        <div class="k">Mail-Domains</div><div class="v">${esc(p.domains || '–')} ${p.mail_enabled ? '<span class="pill ok">Mailserver an</span>' : ''}</div>
        <div class="k">N8-Mail</div><div class="v">${num(t.mail_aliases)} Aliase · ${num(t.mail_shared)} freigegeben · ${num(t.mail_groups)} Gruppen · ${num(t.mail_rules)} Regelsätze · ${num(t.mail_signatures)} Signaturen</div>
        <div class="k">Anmeldung</div><div class="v">${num(t.auth_mfa)} mit 2FA · ${num(t.auth_passkeys)} Passkeys · ${num(t.mail_app_passwords)} App-Passwörter · ${num(t.mail_oauth_grants)} OAuth</div>
        <div class="k">Geräte</div><div class="v">${num(t.eas_devices)} ActiveSync</div>
        <div class="k">Kalender & Kontakte</div><div class="v">${num(p.dav_files)} Dateien</div>
        <div class="k">Einstellungen</div><div class="v">${num(p.settings.length)} (mail.*, auth.*, Wartung)</div></div>
        <label class="acl-check" style="margin-top:10px"><input type="checkbox" name="ok" required> Ich habe verstanden: die Benutzer von N8M-Groupware werden ersetzt.</label>
        <div class="actions"><button class="btn danger">📦 Jetzt übernehmen</button></div></form>` : ''}
      </div>`;
}
async function importCheck(f) {
    const file = f.file.files[0];
    try {
        if (file) await uploadFile('/api/admin/portal-import/upload', file);
        const p = await api('POST', '/api/admin/portal-import/check', { password: f.pw.value });
        await loadImport(p);
    } catch (e) { toast(e.message, true); }
}
async function importApply(f) {
    if (!await confirmBox({ title: 'Jetzt aus dem Portal übernehmen?', body: 'Benutzer, N8-Mail, 2FA, Kalender und Einstellungen kommen aus dem Backup des Portals. Danach meldest du dich mit deinem Portal-Konto an.' }, 'Übernehmen', 'danger')) return;
    try {
        const r = await api('POST', '/api/admin/portal-import', { confirm: true });
        toast(`📦 Übernommen: ${r.tables.users || 0} Benutzer, ${r.dav} Kalenderdateien`);
        setTimeout(() => location.reload(), 2500);
    } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- 📜 events & journal
async function loadLogs() {
    const d = await api('GET', '/api/admin/logs');
    $('admin-logs').innerHTML = `<div class="tile"><h3>📜 Ereignisse</h3><div class="term logview" id="logView">${d.entries.slice(-400).map(e => `<div class="${e.level === 'warn' ? 'w' : ''}"><span class="t">${fmtTime(e.ts)}</span> ${esc(e.text)}</div>`).join('') || '<div class="t">Noch keine Ereignisse.</div>'}</div>
        <div class="actions" style="justify-content:flex-start">${['n8m', 'postfix', 'dovecot', 'rspamd'].map(u => `<button class="btn" data-click="loadJournal" ${ACT(u)}>Journal ${u}</button>`).join('')}</div>
        <pre class="term hidden" id="jView" style="height:360px"></pre></div>`;
    const v = $('logView'); v.scrollTop = v.scrollHeight;
}
async function loadJournal(unit) {
    const j = $('jView'); j.classList.remove('hidden'); j.textContent = 'Lädt …';
    try { j.textContent = (await api('GET', `/api/admin/journal?lines=300&unit=${unit}`)).text; j.scrollTop = j.scrollHeight; } catch (e) { j.textContent = e.message; }
}

// ---------------------------------------------------------------- ⚖️ Impressum & Datenschutz (N8 Legal: by default from the N8-Portal)
async function loadLegalAdmin() {
    const el = $('admin-legal'); el.className = 'tab-pane-inner';
    await N8Legal.view(el, { req: api, toast: (m, bad) => toast(m, bad), onChange: checkLegal });
}
async function checkLegal() {
    if (!isAdmin() || !window.N8Legal) return;
    let d; try { d = await api('GET', '/api/admin/legal'); } catch (e) { return; }
    const warn = !!(d.warnings || []).length;
    if (warn !== !!S.legalWarn) { S.legalWarn = warn; showAdmin(S.admin.tab); }
    N8Legal.banner($('legalBanner'), { req: api, onOpen: () => showAdmin('legal') });
}

// ---------------------------------------------------------------- 🆘 emergency access of the N8-Portal, 📰 live box on the portal
async function loadEmergency() {
    const d = await api('GET', '/api/admin/emergency');
    $('admin-emergency').innerHTML = `<div class="grid g2"><div class="tile"><h3>🆘 Notzugang vom N8-Portal</h3>
        <div class="subt">Das N8-Portal legt einen Notzugang für alle N8-Systeme fest und verteilt nur seinen Hash – verschlüsselt und signiert mit dem Sync-Schlüssel
        unter 📰 N8-Portal. Damit kommt ein Admin hier hinein, auch wenn alle eigenen Konten gesperrt oder vergessen sind. Er hat kein Postfach und keinen zweiten Faktor.</div>
        <div class="kv" style="margin-top:10px">
            <div class="k">Vom Portal annehmen</div><div class="v"><label class="switch"><input type="checkbox" id="emAccept" ${d.accept ? 'checked' : ''} data-change="emergencySet"><span></span></label></div>
            <div class="k">Stand</div><div class="v">${d.rev ? (d.active ? `<span class="pill ok">aktiv</span> <span class="mono">${esc(d.user)}</span> · von ${esc(d.by || '?')} · ${fmtDate(d.set_at)}` : '<span class="pill">widerrufen</span>') : '<span class="dim">noch nichts vom Portal angekommen</span>'}</div>
            <div class="k">Zuletzt erhalten</div><div class="v">${fmtDate(d.received)}</div>
            ${d.locked_until ? `<div class="k">Gesperrt bis</div><div class="v"><span class="pill bad">${fmtDate(d.locked_until)}</span></div>` : ''}</div></div>
        <div class="tile"><h3>📜 Letzte Ereignisse</h3>${(d.events || []).length ? `<div class="tbl-wrap"><table class="tbl"><tbody>${d.events.map(e => `<tr><td>${fmtDate(e.ts)}</td><td>${esc({ login: '🔓 Anmeldung', locked: '⛔ gesperrt', revoked: '🗑️ widerrufen' }[e.kind] || e.kind)}</td><td class="mono">${esc(e.user || '')}</td><td class="mono">${esc(e.ip || '')}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Keine.</div>'}</div></div>`;
}
async function emergencySet() {
    try { await api('POST', '/api/admin/emergency', { accept: $('emAccept').checked }); toast('Gespeichert'); loadEmergency(); } catch (e) { toast(e.message, true); }
}
async function loadPortalFeed() {
    const d = await api('GET', '/api/admin/settings');
    const sec = d.sections.find(x => x.id === 'feed') || { fields: [] };
    $('admin-portal').innerHTML = `<div class="grid g2"><form class="tile" data-submit="saveSettings" data-args="[&quot;@this&quot;]"><h3>📰 N8-Portal</h3>
        <div class="subt">Das N8-Portal (adn-frn-server) zeigt eine Live-Box von N8M-Groupware: Zustand des Mailservers, Postfächer, freigegebene Postfächer, Geräte.
        Mit jeder Anfrage bringt es den 🆘 Notzugang mit. Im Portal unter 📰 Portal → 🧩 Widgets → <b>✉️ N8M-Groupware</b> die Adresse dieses Servers und denselben Sync-Schlüssel eintragen.</div>
        <div class="form-grid">${sec.fields.map(fieldHtml).join('')}</div>
        <div class="actions"><button type="button" class="btn" data-click="feedNewKey">🔑 Neuer Schlüssel</button><button class="btn primary">Speichern</button></div></form>
        <div class="tile"><h3>⚖️ Impressum, Datenschutz und 📰 Ticker</h3><div class="subt">Impressum und Datenschutz kommen standardmäßig vom Portal (stündlich, nur bei Änderungen) –
        unter ⚖️ Impressum & Datenschutz lässt sich auch eine eigene Fassung pflegen. Der Nachrichtenticker des Portals läuft unter der Kopfzeile mit.</div>
        <div class="actions" style="justify-content:flex-start"><button class="btn" data-click="showAdmin" ${ACT('legal')}>⚖️ Impressum & Datenschutz</button></div></div></div>`;
}
async function feedNewKey() {
    try {
        const r = await api('POST', '/api/admin/feed/key', {});
        modal(`<h2>🔑 Neuer Sync-Schlüssel</h2><p class="dim">Im Portal unter 📰 Portal → 🧩 Widgets → ✉️ N8M-Groupware eintragen. Er wird hier nur jetzt im Klartext gezeigt.</p>
            <pre class="term" style="white-space:pre-wrap;user-select:all">${esc(r.key)}</pre>
            <div class="actions"><button class="btn" data-click="copyToast" ${ACT(r.key)}>📋 Kopieren</button><button class="btn primary" data-click="adminModalDone">Fertig</button></div>`);
    } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- start
async function boot() {
    try {
        S.info = await api('GET', '/api/info');
        S.me = S.info.user || null;
        renderHeader(); renderUser();
        if (!S.me) {
            if (!S.info.setup_needed) { openLogin(); return; }
            $('adminNav').innerHTML = '';
            $('admin-home').innerHTML = `<div class="tile"><h3>👋 Willkommen bei N8M-Groupware</h3><div class="subt">Noch gibt es keinen Superadmin – es gibt
                bewusst keinen Werks-Login. Lege ihn einmal auf der Konsole des Servers an und lade dann diese Seite neu:</div>
                <pre class="term" style="user-select:all">sudo n8m set-superadmin NAME</pre>
                <div class="subt">Der Superadmin bekommt wie jeder Benutzer ein Postfach. Danach führt dich die Übersicht in 5 Schritten durch die Einrichtung.</div></div>`;
            return;
        }
        if (!isAdmin()) {
            $('admin-home').innerHTML = `<div class="tile"><h3>✉️ N8M</h3><div class="subt">Das Admin-Center ist nur für Admins. Deine Mails, Kalender und Kontakte findest du in N8M.</div>
                <div class="actions" style="justify-content:flex-start"><a class="btn primary" href="/n8m" style="text-decoration:none;color:#fff">✉️ N8M öffnen</a></div></div>`;
            $('adminNav').innerHTML = ''; return;
        }
        if (S.me.mfa_setup && window.openSecurity) setTimeout(openSecurity, 300);
        const h = location.hash.replace('#', '').split('/');
        showAdmin(h[0] === 'admin' && h[1] ? h[1] : 'home');
        renderStrip();
        setTimeout(() => checkCrashes(), 900); setTimeout(() => window.checkDbcrypt && checkDbcrypt(), 1200); setTimeout(checkLegal, 1500);
        setTimeout(checkUpdateBanner, 2000);
        if (N8Kit.ticker) N8Kit.ticker({ src: '/api/n8/ticker' });
    } catch (e) { console.error(e); setTimeout(boot, 3000); }
}
window.addEventListener('hashchange', () => {                       // links like #admin/mailboxes work without a reload
    const h = location.hash.replace('#', '').split('/');
    if (S.me && isAdmin() && h[0] === 'admin' && h[1] && h[1] !== (S.admin && S.admin.tab)) showAdmin(h[1]);
});
