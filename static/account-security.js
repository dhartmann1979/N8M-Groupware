/* N8M-Groupware – 🛡️ Security & login of the own account: authenticator app (TOTP), passkeys / FIDO2 security keys,
 * recovery codes, app passwords for mail programs, OAuth connections of N8 Mail, password lock for mail programs.
 * Uses the helpers of app.js (api, modal, closeModal, toast, esc, S) and n8-auth.js. German base, English below. */
'use strict';

const SEC = { d: null, view: 'main', setup: null, codes: null, newApp: null, ask: null, sessions: [] };
const secT = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);
const secAgo = ts => ts ? fmtDate(ts) : secT('nie');

async function openSecurity() {
    SEC.view = 'main'; SEC.setup = null; SEC.codes = null; SEC.newApp = null; SEC.ask = null;
    modal('<h2>🛡️ Sicherheit & Anmeldung</h2><div class="dim">lädt …</div>', false, true);
    await secLoad();
}
async function secLoad() {
    try {
        const [d, ss] = await Promise.all([api('GET', '/api/account/security'), api('GET', '/api/account/sessions').catch(() => ({ sessions: [] }))]);
        SEC.d = d; SEC.sessions = ss.sessions || [];
        if (d.active && S.me && S.me.mfa_setup) S.me.mfa_setup = false;      // rule fulfilled
    } catch (e) { toast(e.message, true); return; }
    secRender();
}
// 2.58: what adds a way into the account asks for the password again (unless the login is younger than 10 minutes)
async function secGuard(fn) {
    try { return await fn(); }
    catch (e) {
        if (e.status === 428) { SEC.ask = { what: 'confirm', retry: fn }; secRender(); return; }
        throw e;
    }
}
function secUA(ua) {
    ua = ua || '';
    const b = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : (ua.split(/[ /]/)[0] || '?');
    const os = /Windows/.test(ua) ? 'Windows' : /iPhone|iPad/.test(ua) ? 'iOS' : /Android/.test(ua) ? 'Android' : /Mac OS/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : '';
    return b + (os ? ' · ' + os : '');
}
function secRender() {
    const d = SEC.d;
    if (!d) return;
    let body = '';
    if (SEC.codes) body = secCodesView();
    else if (SEC.setup) body = secSetupView();
    else if (SEC.newApp) body = secAppView();
    else if (SEC.ask) body = secAskView();
    else body = secMainView(d);
    modal(`<div class="sec">${body}</div>`, false, true);
    const c = document.querySelector('.sec input[autofocus]');
    if (c) setTimeout(() => c.focus(), 30);
}
function secMainView(d) {
    const pk = d.passkeys || [], on = d.active;
    const ss = SEC.sessions || [];
    return `<h2>🛡️ Sicherheit & Anmeldung</h2>
    ${S.me && S.me.mfa_setup && !on ? `<div class="notice-box">🛡️ ${esc(secT('Für dein Konto ist die Zwei-Faktor-Anmeldung Pflicht. Richte eine Authenticator-App oder einen Passkey ein – danach geht alles wie gewohnt.'))}</div>` : ''}
    <div class="sec-hero ${on ? 'on' : ''}"><div class="sec-shield" aria-hidden="true">${on ? '🛡️' : '🔓'}</div><div>
        <b>${on ? 'Zwei-Faktor-Anmeldung ist an' : 'Zwei-Faktor-Anmeldung ist aus'}</b>
        <div class="dim">${on ? 'Nach dem Passwort fragt die Anmeldung nach dem Code der App oder deinem Sicherheitsschlüssel.' : 'Schütze dein Konto und dein Postfach mit einer Authenticator-App oder einem Passkey.'}</div></div></div>

    <section class="sec-card"><div class="sec-head"><span class="sec-ic">📱</span><div><h3>Authenticator-App</h3>
        <div class="dim">6-stellige Codes aus Aegis, Google/Microsoft Authenticator, 1Password, Bitwarden …</div></div>
        ${d.totp ? '<span class="pill ok">an</span>' : '<span class="pill">aus</span>'}</div>
        <div class="actions">${d.totp ? `<button class="btn small" data-click="secAsk" data-args="[&quot;totp-off&quot;]">Ausschalten</button>` : `<button class="btn primary small" data-click="secTotpBegin">Einrichten</button>`}</div></section>

    <section class="sec-card"><div class="sec-head"><span class="sec-ic">🔑</span><div><h3>Passkeys & Sicherheitsschlüssel</h3>
        <div class="dim">FIDO2 / WebAuthn: YubiKey, Face ID, Touch ID, Windows Hello, Android. Ein Passkey ersetzt Benutzername und Passwort.</div></div>
        <span class="pill ${pk.length ? 'ok' : ''}">${pk.length}</span></div>
        ${pk.length ? `<div class="sec-list">${pk.map(k => `<div class="sec-row"><span class="sec-kic">${k.passkey ? '🔐' : '🗝️'}</span><div class="sec-grow">
            <b>${esc(k.name)}</b> <span class="dim">${k.passkey ? 'Passkey' : 'Sicherheitsschlüssel'}${k.synced ? ' · synchronisiert' : ''}</span>
            <div class="dim small">Angelegt ${fmtDate(k.created_at)} · zuletzt ${secAgo(k.last_used)}</div></div>
            <button class="btn small" title="Umbenennen" data-click="secRename" ${ACT(k.id)}>✏️</button>
            <button class="btn small" title="Entfernen" data-click="secAsk" ${ACT('pk-del', k.id)}>🗑️</button></div>`).join('')}</div>` : ''}
        <div class="actions"><input type="text" id="secPkName" placeholder="Name, z. B. YubiKey oder iPhone" maxlength="60">
        <button class="btn primary small" data-click="secAddPasskey" ${N8Auth.supported() ? '' : 'disabled title="Nur über HTTPS mit der eigenen Domain"'}>➕ Hinzufügen</button></div></section>

    ${on ? `<section class="sec-card"><div class="sec-head"><span class="sec-ic">🧾</span><div><h3>Wiederherstellungscodes</h3>
        <div class="dim">Für den Notfall, wenn Handy und Schlüssel weg sind – jeder Code geht genau einmal.</div></div>
        <span class="pill ${d.recovery_left > 2 ? 'ok' : 'warn'}">${d.recovery_left} übrig</span></div>
        <div class="actions"><button class="btn small" data-click="secAsk" data-args="[&quot;recovery&quot;]">Neue Codes erzeugen</button></div></section>` : ''}

    ${d.mail ? `<h3 class="sec-sub">✉️ Mailprogramme (N8 Mail)</h3>
    <section class="sec-card"><div class="sec-head"><span class="sec-ic">🔐</span><div><h3>OAuth-Verbindungen</h3>
        <div class="dim">Programme, die sich mit OAuth 2.0 angemeldet haben (IMAP/SMTP mit XOAUTH2 oder OAUTHBEARER, ActiveSync, EWS, CalDAV/CardDAV).</div></div>
        <span class="pill ${d.grants.length ? 'ok' : ''}">${d.grants.length}</span></div>
        ${d.grants.length ? `<div class="sec-list">${d.grants.map(g => `<div class="sec-row"><span class="sec-kic">🔗</span><div class="sec-grow"><b>${esc(g.client)}</b>
            <div class="dim small">Seit ${fmtDate(g.created_at)} · zuletzt ${secAgo(g.last_used)}${g.last_proto ? ' (' + esc(g.last_proto) + ')' : ''} · gültig bis ${new Date(g.expires_at * 1000).toLocaleDateString(N8Kit.locale())}</div></div>
            <button class="btn small" data-click="secRevoke" ${ACT(g.id)}>Beenden</button></div>`).join('')}</div>` : ''}
        ${d.oauth.on ? `<details class="sec-det"><summary>Daten für das Mailprogramm</summary><div class="sec-kv">
            <span>Aussteller (Issuer)</span><code>${esc(d.oauth.issuer)}</code><span>Client-ID</span><code>${esc(d.oauth.client_id)}</code>
            <span>Autorisierung</span><code>${esc(d.oauth.authorize)}</code><span>Token</span><code>${esc(d.oauth.token)}</code>
            <span>Scope</span><code>mail</code><span>Benutzer</span><code>${esc(d.address)}</code></div>
            <div class="dim small">PKCE (S256) ist Pflicht. Programme können sich auch selbst registrieren (RFC 7591).</div></details>` : '<div class="dim">OAuth ist auf diesem Server ausgeschaltet.</div>'}</section>

    <section class="sec-card"><div class="sec-head"><span class="sec-ic">🗝️</span><div><h3>App-Passwörter</h3>
        <div class="dim">Für Programme ohne OAuth: ein eigenes, zufälliges Passwort je Gerät – einzeln widerrufbar. Benutzername bleibt <b>${esc(d.address)}</b>.</div></div>
        <span class="pill ${d.app_passwords.length ? 'ok' : ''}">${d.app_passwords.length}/10</span></div>
        ${d.app_passwords.length ? `<div class="sec-list">${d.app_passwords.map(a => `<div class="sec-row"><span class="sec-kic">📨</span><div class="sec-grow"><b>${esc(a.name)}</b>
            <span class="dim mono">…${esc(a.hint)}</span><div class="dim small">Angelegt ${fmtDate(a.created_at)} · zuletzt ${secAgo(a.last_used)}${a.last_proto ? ' (' + esc(a.last_proto) + ')' : ''}</div></div>
            <button class="btn small" title="Löschen" data-click="secAppDel" ${ACT(a.id)}>🗑️</button></div>`).join('')}</div>` : ''}
        <div class="actions"><input type="text" id="secAppName" placeholder="Name, z. B. Thunderbird Laptop" maxlength="60">
        <button class="btn primary small" data-click="secAppNew">➕ Erzeugen</button></div></section>

    <section class="sec-card ${on ? '' : 'off'}"><div class="sec-head"><span class="sec-ic">🚫</span><div><h3>Passwort für Mailprogramme sperren</h3>
        <div class="dim">${on ? 'An: IMAP, SMTP, ActiveSync, EWS und CalDAV/CardDAV nehmen nur noch App-Passwörter und OAuth – wer dein Passwort kennt, kommt nicht ans Postfach.' : 'Geht, sobald die Zwei-Faktor-Anmeldung an ist.'}</div></div>
        <label class="switch"><input type="checkbox" ${d.mail_pw_off ? 'checked' : ''} ${on ? '' : 'disabled'} data-change="secMailPw" data-args="[&quot;@this&quot;]"><span></span></label></div></section>` : ''}
    <h3 class="sec-sub">💻 Angemeldete Geräte</h3>
    <section class="sec-card"><div class="sec-head"><span class="sec-ic">💻</span><div><h3>Anmeldungen im Browser</h3>
        <div class="dim">Wo du gerade angemeldet bist. Unbekanntes Gerät? Abmelden und das Passwort ändern.</div></div>
        <span class="pill ${ss.length ? 'ok' : ''}">${ss.length}</span></div>
        ${ss.length ? `<div class="sec-list">${ss.map(x => `<div class="sec-row"><span class="sec-kic">${x.current ? '🟢' : '💻'}</span><div class="sec-grow">
            <b>${esc(secUA(x.user_agent))}</b> ${x.current ? `<span class="pill ok">${esc(secT('dieses Gerät'))}</span>` : ''}
            <div class="dim small">${esc(x.ip || '')} · seit ${fmtDate(x.created_at)}</div></div>
            ${x.current ? '' : `<button class="btn small" data-click="secEndSession" ${ACT(x.id)}>Abmelden</button>`}</div>`).join('')}</div>` : ''}
        ${ss.length > 1 ? `<div class="actions"><button class="btn small" data-click="secEndSession" data-args="[&quot;others&quot;]">Alle anderen abmelden</button></div>` : ''}</section>
    <div class="actions"><button class="btn" data-click="closeModal">Schließen</button></div>`;
}
async function secEndSession(id) {
    try { const r = await api('DELETE', `/api/account/sessions/${id}`); toast(`${r.ended} ${secT('abgemeldet')}`); secLoad(); } catch (e) { toast(e.message, true); }
}
function secSetupView() {
    const s = SEC.setup;
    return `<h2>📱 Authenticator-App einrichten</h2>
    <ol class="sec-steps"><li>Öffne deine Authenticator-App und scanne den QR-Code.</li><li>Gib den 6-stelligen Code ein, den die App zeigt.</li></ol>
    <div class="sec-qr">${s.qr}</div>
    <div class="dim small" style="text-align:center">Scannen geht nicht? Schlüssel von Hand eingeben:</div>
    <div class="sec-secret mono">${esc(s.secret)}</div>
    <form data-submit="secTotpEnable" data-args="[&quot;@this&quot;]"><div class="row"><label>Code aus der App</label>
        <input type="text" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123456" autofocus required></div>
        <div class="err" id="secErr"></div>
        <div class="actions"><button type="button" class="btn" data-click="secSetupCancel">Abbrechen</button><button class="btn primary">Einschalten</button></div></form>`;
}
function secCodesView() {
    return `<h2>🧾 Deine Wiederherstellungscodes</h2>
    <div class="notice-box">⚠️ Jetzt sichern – sie werden nur dieses eine Mal gezeigt. Jeder Code ersetzt einmal den Code der App, wenn Handy oder Schlüssel weg sind.</div>
    <div class="sec-codes mono">${SEC.codes.map(c => `<span>${esc(c)}</span>`).join('')}</div>
    <div class="actions"><button class="btn" data-click="secCopyCodes">📋 Kopieren</button>
        <button class="btn" data-click="secDownload">⬇️ Als Datei</button><button class="btn primary" data-click="secCodesDone">Gesichert</button></div>`;
}
function secAppView() {
    const a = SEC.newApp;
    return `<h2>🗝️ App-Passwort für „${esc(a.name)}“</h2>
    <div class="dim">Im Mailprogramm als Passwort eintragen – Benutzername <b>${esc(SEC.d.address)}</b>. Es wird nur jetzt gezeigt.</div>
    <div class="sec-apppw mono">${esc(a.password)}</div>
    <div class="actions"><button class="btn" data-click="secCopy" ${ACT(a.password)}>📋 Kopieren</button><button class="btn primary" data-click="secAppDone">Fertig</button></div>`;
}
const SEC_ASK = {
    'totp-off': ['Authenticator-App ausschalten', 'Ausschalten'], 'pk-del': ['Schlüssel entfernen', 'Entfernen'],
    'recovery': ['Neue Wiederherstellungscodes', 'Neue Codes'], 'mail-on': ['Passwort für Mailprogramme wieder erlauben', 'Erlauben'],
    'confirm': ['Mit Passwort bestätigen', 'Weiter'],
};
function secAskView() {
    const [title, btn] = SEC_ASK[SEC.ask.what];
    return `<h2>${esc(title)}</h2><div class="dim">Zur Sicherheit bitte dein Passwort eingeben.</div>
    <form data-submit="secAskGo" data-args="[&quot;@this&quot;]"><div class="row"><label>Passwort</label>
        <input type="password" name="password" autocomplete="current-password" autofocus required></div><div class="err" id="secErr"></div>
        <div class="actions"><button type="button" class="btn" data-click="secAskCancel">Abbrechen</button><button class="btn primary">${esc(btn)}</button></div></form>`;
}
function secAsk(what, arg) { SEC.ask = { what, arg }; secRender(); }
async function secAskGo(f) {
    const { what, arg } = SEC.ask, password = f.password.value;
    try {
        if (what === 'confirm') {                     // 2.58: confirmed – the step the user wanted runs again
            await api('POST', '/api/account/confirm', { password });
            const retry = SEC.ask.retry; SEC.ask = null; secRender();
            return await retry();
        }
        if (what === 'totp-off') await api('POST', '/api/account/totp', { action: 'disable', password });
        if (what === 'pk-del') await api('POST', `/api/account/passkeys/${encodeURIComponent(arg)}`, { delete: true, password });
        if (what === 'mail-on') await api('POST', '/api/account/mail-password', { off: false, password });
        if (what === 'recovery') { const r = await api('POST', '/api/account/recovery', { password }); SEC.codes = r.recovery; }
        SEC.ask = null; toast('Gespeichert');
        if (SEC.codes) secRender(); else secLoad();
    } catch (e) { $('secErr').textContent = e.message; }
}
async function secTotpBegin() {
    try { await secGuard(async () => { SEC.setup = await api('POST', '/api/account/totp', { action: 'begin' }); secRender(); }); }
    catch (e) { toast(e.message, true); }
}
async function secTotpEnable(f) {
    try {
        const code = f.code.value;
        const r = await secGuard(() => api('POST', '/api/account/totp', { action: 'enable', code }));
        if (!r) return;
        SEC.setup = null; toast('Authenticator-App eingeschaltet');
        if (r.sessions_ended) toast(`${r.sessions_ended} ${secT('andere Anmeldungen beendet')}`);
        if (r.recovery && r.recovery.length) { SEC.codes = r.recovery; await secLoad(); } else secLoad();
    } catch (e) { $('secErr').textContent = e.message; }
}
async function secAddPasskey() {
    const name = ($('secPkName') || {}).value || '';
    try {
        const r = await secGuard(() => N8Auth.createPasskey(name));
        if (!r) return;
        toast('Schlüssel hinzugefügt');
        if (r.sessions_ended) toast(`${r.sessions_ended} ${secT('andere Anmeldungen beendet')}`);
        if (r.recovery && r.recovery.length) SEC.codes = r.recovery;
        await secLoad();
    } catch (e) { toast(e.message, true); }
}
async function secRename(id) {
    const k = (SEC.d.passkeys || []).find(p => p.id === id);
    const name = window.prompt(secT('Neuer Name'), k ? k.name : '');
    if (!name) return;
    try { await api('POST', `/api/account/passkeys/${encodeURIComponent(id)}`, { name }); secLoad(); } catch (e) { toast(e.message, true); }
}
async function secAppNew() {
    const name = ($('secAppName') || {}).value || '';
    try { await secGuard(async () => { SEC.newApp = await api('POST', '/api/account/app-passwords', { name }); secRender(); }); }
    catch (e) { toast(e.message, true); }
}
async function secAppDel(id) {
    try { await api('DELETE', `/api/account/app-passwords/${id}`); toast('App-Passwort gelöscht'); secLoad(); } catch (e) { toast(e.message, true); }
}
async function secRevoke(id) {
    try { await api('DELETE', `/api/account/oauth/${id}`); toast('Verbindung beendet'); secLoad(); } catch (e) { toast(e.message, true); }
}
async function secMailPw(cb) {
    if (!cb.checked) { cb.checked = true; secAsk('mail-on'); return; }
    try { await api('POST', '/api/account/mail-password', { off: true }); toast('Passwort für Mailprogramme gesperrt'); secLoad(); }
    catch (e) { cb.checked = false; toast(e.message, true); }
}
function secCopy(t) { navigator.clipboard && navigator.clipboard.writeText(t).then(() => toast('Kopiert'), () => {}); }
function secDownload() {
    const host = location.hostname, txt = `Wiederherstellungscodes – ${S.me ? S.me.username : ''} @ ${host}\n\n${SEC.codes.join('\n')}\n\nJeder Code geht genau einmal.\n`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([txt], { type: 'text/plain' })); a.download = `wiederherstellungscodes-${host}.txt`; a.click();
}

// admin: second factor of the users (users list) – reset when phone and keys are lost
async function adminMfaReset(id, name) {
    if (!confirm(secT('Zwei-Faktor-Anmeldung von') + ` ${name} ` + secT('zurücksetzen? Danach reicht wieder das Passwort.'))) return;
    try { await api('POST', `/api/admin/users/${id}/mfa-reset`, {}); toast('Zurückgesetzt'); closeModal(); }
    catch (e) { toast(e.message, true); }
}

if (window.N8Kit && N8Kit.i18n) N8Kit.i18n.add({ base: 'de', en: {
    'Sicherheit & Anmeldung': 'Security & login', 'lädt …': 'loading …', 'nie': 'never',
    'Zwei-Faktor-Anmeldung ist an': 'Two-factor login is on', 'Zwei-Faktor-Anmeldung ist aus': 'Two-factor login is off',
    'Nach dem Passwort fragt die Anmeldung nach dem Code der App oder deinem Sicherheitsschlüssel.': 'After the password the login asks for the code of the app or your security key.',
    'Schütze dein Konto und dein Postfach mit einer Authenticator-App oder einem Passkey.': 'Protect your account and your mailbox with an authenticator app or a passkey.',
    'Authenticator-App': 'Authenticator app', '6-stellige Codes aus Aegis, Google/Microsoft Authenticator, 1Password, Bitwarden …': '6-digit codes from Aegis, Google/Microsoft Authenticator, 1Password, Bitwarden …',
    'an': 'on', 'aus': 'off', 'Ausschalten': 'Switch off', 'Einrichten': 'Set up', 'Passkeys & Sicherheitsschlüssel': 'Passkeys & security keys',
    'FIDO2 / WebAuthn: YubiKey, Face ID, Touch ID, Windows Hello, Android. Ein Passkey ersetzt Benutzername und Passwort.': 'FIDO2 / WebAuthn: YubiKey, Face ID, Touch ID, Windows Hello, Android. A passkey replaces user name and password.',
    'Passkey': 'Passkey', 'Sicherheitsschlüssel': 'Security key', 'synchronisiert': 'synced', 'Angelegt': 'Created', 'zuletzt': 'last used', 'Umbenennen': 'Rename', 'Entfernen': 'Remove',
    'Name, z. B. YubiKey oder iPhone': 'Name, e.g. YubiKey or iPhone', 'Hinzufügen': 'Add', 'Wiederherstellungscodes': 'Recovery codes',
    'Für den Notfall, wenn Handy und Schlüssel weg sind – jeder Code geht genau einmal.': 'For emergencies when phone and keys are gone – each code works exactly once.',
    'übrig': 'left', 'Neue Codes erzeugen': 'Create new codes', 'Mailprogramme (N8 Mail)': 'Mail programs (N8 Mail)', 'OAuth-Verbindungen': 'OAuth connections',
    'Programme, die sich mit OAuth 2.0 angemeldet haben (IMAP/SMTP mit XOAUTH2 oder OAUTHBEARER, ActiveSync, EWS, CalDAV/CardDAV).': 'Programs that logged in with OAuth 2.0 (IMAP/SMTP with XOAUTH2 or OAUTHBEARER, ActiveSync, EWS, CalDAV/CardDAV).',
    'Seit': 'Since', 'gültig bis': 'valid until', 'Beenden': 'End', 'Daten für das Mailprogramm': 'Settings for the mail program', 'Aussteller (Issuer)': 'Issuer',
    'Client-ID': 'Client ID', 'Autorisierung': 'Authorization', 'Token': 'Token', 'Scope': 'Scope', 'Benutzer': 'User',
    'PKCE (S256) ist Pflicht. Programme können sich auch selbst registrieren (RFC 7591).': 'PKCE (S256) is required. Programs can also register themselves (RFC 7591).',
    'OAuth ist auf diesem Server ausgeschaltet.': 'OAuth is switched off on this server.', 'App-Passwörter': 'App passwords',
    'Für Programme ohne OAuth: ein eigenes, zufälliges Passwort je Gerät – einzeln widerrufbar. Benutzername bleibt': 'For programs without OAuth: an own random password per device – revocable one by one. The user name stays',
    'Löschen': 'Delete', 'Name, z. B. Thunderbird Laptop': 'Name, e.g. Thunderbird laptop', 'Erzeugen': 'Create', 'Passwort für Mailprogramme sperren': 'Lock the password for mail programs',
    'An: IMAP, SMTP, ActiveSync, EWS und CalDAV/CardDAV nehmen nur noch App-Passwörter und OAuth – wer dein Passwort kennt, kommt nicht ans Postfach.': 'On: IMAP, SMTP, ActiveSync, EWS and CalDAV/CardDAV only take app passwords and OAuth – knowing your password is not enough to get into the mailbox.',
    'Geht, sobald die Zwei-Faktor-Anmeldung an ist.': 'Possible once two-factor login is on.', 'Schließen': 'Close',
    'Authenticator-App einrichten': 'Set up the authenticator app', 'Öffne deine Authenticator-App und scanne den QR-Code.': 'Open your authenticator app and scan the QR code.',
    'Gib den 6-stelligen Code ein, den die App zeigt.': 'Enter the 6-digit code the app shows.', 'Scannen geht nicht? Schlüssel von Hand eingeben:': 'Cannot scan? Enter the key by hand:',
    'Code aus der App': 'Code from the app', 'Abbrechen': 'Cancel', 'Einschalten': 'Switch on', 'Deine Wiederherstellungscodes': 'Your recovery codes',
    '⚠️ Jetzt sichern – sie werden nur dieses eine Mal gezeigt. Jeder Code ersetzt einmal den Code der App, wenn Handy oder Schlüssel weg sind.': '⚠️ Save them now – they are shown only this once. Each code replaces the app code once when phone or keys are gone.',
    'Kopieren': 'Copy', 'Als Datei': 'As file', 'Gesichert': 'Saved them', 'App-Passwort für': 'App password for',
    'Im Mailprogramm als Passwort eintragen – Benutzername': 'Enter it as password in the mail program – user name', 'Es wird nur jetzt gezeigt.': 'It is shown only now.',
    'Fertig': 'Done', 'Authenticator-App ausschalten': 'Switch off the authenticator app', 'Schlüssel entfernen': 'Remove key', 'Neue Wiederherstellungscodes': 'New recovery codes',
    'Neue Codes': 'New codes', 'Passwort für Mailprogramme wieder erlauben': 'Allow the password for mail programs again', 'Erlauben': 'Allow',
    'Zur Sicherheit bitte dein Passwort eingeben.': 'For safety please enter your password.', 'Passwort': 'Password', 'Gespeichert': 'Saved',
    'Authenticator-App eingeschaltet': 'Authenticator app switched on', 'Schlüssel hinzugefügt': 'Key added', 'Neuer Name': 'New name',
    'App-Passwort gelöscht': 'App password deleted', 'Verbindung beendet': 'Connection ended', 'Passwort für Mailprogramme gesperrt': 'Password for mail programs locked',
    'Kopiert': 'Copied', 'Mit Passwort bestätigen': 'Confirm with your password', 'Weiter': 'Continue',
    'Angemeldete Geräte': 'Logged-in devices', 'Anmeldungen im Browser': 'Logins in browsers', 'dieses Gerät': 'this device', 'Abmelden': 'Log out',
    'Wo du gerade angemeldet bist. Unbekanntes Gerät? Abmelden und das Passwort ändern.': 'Where you are logged in right now. Unknown device? Log it out and change the password.',
    'Alle anderen abmelden': 'Log out all others', 'abgemeldet': 'logged out', 'andere Anmeldungen beendet': 'other logins ended',
    'Für dein Konto ist die Zwei-Faktor-Anmeldung Pflicht. Richte eine Authenticator-App oder einen Passkey ein – danach geht alles wie gewohnt.': 'Two-factor login is required for your account. Set up an authenticator app or a passkey – then everything works as usual.', 'Zwei-Faktor-Anmeldung von': 'Reset two-factor login of', 'zurücksetzen? Danach reicht wieder das Passwort.': '? Afterwards the password alone works again.',
    'Zurückgesetzt': 'Reset', '2FA': '2FA', '2FA zurücksetzen': 'Reset 2FA',
} });
if (window.N8Kit && N8Kit.i18n) N8Kit.i18n.add({ base: 'en', de: {
    'Security & login': 'Sicherheit & Anmeldung',
    'The current password is wrong.': 'Das aktuelle Passwort ist falsch.', 'Switch on two-factor login first.': 'Zuerst die Zwei-Faktor-Anmeldung einschalten.',
    'The code is wrong – check the time on the phone and try the next code.': 'Der Code stimmt nicht – Uhrzeit am Handy prüfen und den nächsten Code versuchen.',
    'Start the setup again.': 'Die Einrichtung bitte neu starten.', 'The authenticator app is already set up – switch it off first.': 'Die Authenticator-App ist schon eingerichtet – erst ausschalten.',
    'Please confirm with your password.': 'Bitte mit dem Passwort bestätigen.', 'Unknown login.': 'Unbekannte Anmeldung.',
    'Two-factor login is required – please set it up under 🛡️ Security & login.': 'Die Zwei-Faktor-Anmeldung ist Pflicht – bitte unter 🛡️ Sicherheit & Anmeldung einrichten.',
    'Unknown key.': 'Unbekannter Schlüssel.', 'Unknown app password.': 'Unbekanntes App-Passwort.', 'Unknown connection.': 'Unbekannte Verbindung.',
    'At most 10 app passwords – delete old ones first.': 'Höchstens 10 App-Passwörter – zuerst alte löschen.',
} });

// 🛡️ 2.79: früher Inline-Ausdrücke in onclick= (Content-Security-Policy ohne 'unsafe-inline')
function secSetupCancel() { SEC.setup = null; secRender(); }
function secCopyCodes() { secCopy((SEC.codes || []).join('\n')); }
function secCodesDone() { SEC.codes = null; secLoad(); }
function secAppDone() { SEC.newApp = null; secLoad(); }
function secAskCancel() { SEC.ask = null; secRender(); }
