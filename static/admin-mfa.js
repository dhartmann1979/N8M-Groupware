/* N8M-Groupware – Admin → Benutzer & Zugang → 🛡️ 2FA & Anmeldung (2.60).
 * Who uses which second factor, passkeys, app passwords and OAuth connections of every user, recent events –
 * and the help desk: unlock codes, remove a single key, sign out everywhere, reset after a lost phone.
 * Two-factor login stays VOLUNTARY: the rule *Two-factor login required* is off unless an admin switches it on.
 * Uses the helpers of app.js: api, $, esc, toast, confirmBox, modal, closeModal, fmtDate, S; secUA from account-security.js. */
'use strict';

const AMFA = { d: null, filter: 'all', q: '', open: null };
const AMFA_POLICY = [['off', 'Niemand – 2FA ist freiwillig'], ['admins', 'Admins müssen 2FA nutzen'], ['all', 'Alle müssen 2FA nutzen']];
const AMFA_EVENTS = {
    login_2fa_failed: ['❌', 'Falscher Code'], login_2fa_locked: ['⛔', 'Codes gesperrt (zu viele falsche)'],
    mfa_totp_on: ['📱', 'Authenticator-App an'], mfa_totp_off: ['📱', 'Authenticator-App aus'],
    mfa_passkey_added: ['🔑', 'Passkey hinzugefügt'], mfa_passkey_removed: ['🔑', 'Passkey entfernt'],
    mfa_recovery_new: ['🧾', 'Neue Wiederherstellungscodes'], mfa_reset: ['♻️', 'Admin: 2FA zurückgesetzt'],
    mail_password_locked: ['✉️', 'Passwort für Mailprogramme gesperrt'], mail_password_unlocked: ['✉️', 'Passwort für Mailprogramme frei'],
    mfa_admin_passkey_removed: ['🛠️', 'Admin: Passkey entfernt'], mfa_admin_app_password_removed: ['🛠️', 'Admin: App-Passwort gelöscht'],
    mfa_admin_oauth_removed: ['🛠️', 'Admin: OAuth-Verbindung beendet'], mfa_admin_unlocked: ['🛠️', 'Admin: Code-Sperre aufgehoben'],
    mfa_admin_mail_pw_unlocked: ['🛠️', 'Admin: Passwort für Mailprogramme frei'], mfa_admin_sessions_ended: ['🛠️', 'Admin: überall abgemeldet'],
};

async function loadMfaAdmin() {
    AMFA.d = await api('GET', '/api/admin/mfa');
    renderMfaAdmin();
    if (AMFA.open != null) { const u = AMFA.d.users.find(x => x.id === AMFA.open); if (u && $('amfaUser')) amfaUser(u.id); }
}

function amfaFilterList() {
    const q = AMFA.q.trim().toLowerCase();
    return AMFA.d.users.filter(u => {
        if (q && !(u.username + ' ' + u.display_name).toLowerCase().includes(q)) return false;
        switch (AMFA.filter) {
            case 'on': return u.active;
            case 'off': return !u.active;
            case 'admins': return u.role !== 'user' && !u.active;
            case 'locked': return u.code_locked;
            case 'mail': return u.app_passwords.length || u.oauth.length;
            default: return true;
        }
    });
}

function amfaFactors(u) {
    if (!u.active) return '<span class="dim">– nur Passwort</span>';
    const p = u.passkeys.length;
    return [u.totp ? '<span class="pill ok" title="Authenticator-App">📱 App</span>' : '',
            p ? `<span class="pill ok" title="${esc(u.passkeys.map(k => k.name).join(', '))}">🔑 ${p} Passkey${p > 1 ? 's' : ''}</span>` : ''].join(' ');
}

function renderMfaAdmin() {
    const d = AMFA.d, st = d.stats, el = $('admin-mfa');
    const pol = d.policy || 'off';
    const kpi = (k, v, sub, cls) => `<div class="kpi"><div class="k">${k}</div><div class="v ${cls || ''}">${v}</div>${sub ? `<div class="dim" style="font-size:12px">${sub}</div>` : ''}</div>`;
    const chips = [['all', 'Alle', st.users], ['on', 'Mit 2FA', st.active], ['off', 'Ohne 2FA', st.users - st.active],
        ['admins', 'Admins ohne 2FA', st.admins - st.admins_active], ['locked', 'Code-Sperre', st.locked],
        ['mail', 'Mailprogramme', d.users.filter(u => u.app_passwords.length || u.oauth.length).length]];
    const list = amfaFilterList();
    el.innerHTML = `<div class="amfa">
      <div class="tile"><h3>🛡️ 2FA & Anmeldung</h3>
        <div class="subt">Zwei-Faktor-Anmeldung ist <b>${pol === 'off' ? 'freiwillig' : pol === 'admins' ? 'für Admins Pflicht, für alle anderen freiwillig' : 'für alle Pflicht'}</b>.
          Jeder richtet sie selbst im Benutzermenü unter <i>🛡️ Sicherheit & Anmeldung</i> ein – mit Authenticator-App oder Passkey.</div>
        <div class="kpis">
          ${kpi('Benutzer mit 2FA', `${st.active} / ${st.users}`, `${st.percent} %`, st.percent >= 50 ? 'ok' : '')}
          ${kpi('Admins mit 2FA', `${st.admins_active} / ${st.admins}`, st.admins_active < st.admins ? '⚠️ nicht alle' : '✅ alle', st.admins_active < st.admins ? 'warn' : 'ok')}
          ${kpi('Authenticator · Passkeys', `${st.totp} · ${st.passkeys}`, 'Apps · Schlüssel')}
          ${kpi('App-Passwörter · OAuth', `${st.app_passwords} · ${st.oauth}`, 'Mailprogramme')}
        </div>
        ${st.locked ? `<div class="notice-box">⛔ Bei ${st.locked} Konto/Konten sind die Codes gerade gesperrt (10 falsche Codes in 15 Minuten). Wenn es der Benutzer selbst war, hebe die Sperre in den Details auf.</div>` : ''}
        ${st.low_recovery ? `<div class="notice-box">🧾 ${st.low_recovery} Benutzer mit 2FA haben weniger als 3 Wiederherstellungscodes übrig.</div>` : ''}
      </div>
      <form class="tile" data-submit="amfaSave" data-args="[&quot;@this&quot;]"><h3>⚙️ Regeln</h3>
        <div class="row"><label>Zwei-Faktor-Anmeldung Pflicht</label><select name="policy">${AMFA_POLICY.map(([v, l]) => `<option value="${v}" ${v === pol ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
        <div class="subt">Standard ist <b>Niemand</b>: alle dürfen, niemand muss. Bei einer Pflicht bleibt ohne zweiten Faktor der Adminbereich (bzw. auch der Webmailer) zu, die Einrichtung öffnet sich nach der Anmeldung von selbst.</div>
        <label class="row"><span><input type="checkbox" name="notify" ${d.notify ? 'checked' : ''}> 🔔 Sicherheits-Mails an die Benutzer</span></label>
        <div class="subt">Mail ins eigene Postfach bei jeder Änderung an 2FA, Passkeys, App-Passwörtern und OAuth – auch wenn ein Admin etwas ändert.</div>
        <div class="actions"><button class="btn primary">Speichern</button></div></form>
      <div class="tile amfa-users"><h3>👥 Benutzer</h3>
        <div class="chips" style="margin-bottom:10px">${chips.map(([id, l, n]) => `<button type="button" class="chip ${AMFA.filter === id ? 'info' : ''}" data-click="amfaFilter" ${ACT(id)}>${l} <b>${n}</b></button>`).join('')}
          <input type="search" id="amfaQ" placeholder="🔎 Suchen …" value="${esc(AMFA.q)}" data-input="amfaSearch" data-args="[&quot;@value&quot;]" style="max-width:200px;margin-left:auto"></div>
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Benutzer</th><th>Zweiter Faktor</th><th class="hide-sm">Codes</th><th class="hide-sm">Mailprogramme</th><th class="hide-sm">Angemeldet</th><th></th></tr></thead>
          <tbody id="amfaRows">${amfaRowsHtml(list)}</tbody></table></div>
      </div>
      <div class="tile"><h3>📜 Letzte Ereignisse</h3>
        ${d.events.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Zeit</th><th>Ereignis</th><th>Wer</th><th class="hide-sm">Detail</th><th class="hide-sm">Adresse</th></tr></thead><tbody>
          ${d.events.slice(0, 40).map(e => { const [ic, t] = AMFA_EVENTS[e.action] || ['•', e.action]; return `<tr><td>${fmtDate(e.ts)}</td><td>${ic} ${esc(t)}</td><td>${esc(e.username)}</td><td class="hide-sm dim">${esc(e.detail)}</td><td class="hide-sm dim">${esc(e.ip)}</td></tr>`; }).join('')}
        </tbody></table></div>` : '<div class="empty">Noch keine Ereignisse.</div>'}
      </div></div>`;
}

function amfaRowsHtml(list) {
    if (!list.length) return '<tr><td colspan="6" class="empty">Niemand passt zum Filter.</td></tr>';
    return list.map(u => `<tr>
        <td><b>${esc(u.username)}</b> <span class="pill ${u.role === 'superadmin' ? 'warn' : u.role === 'admin' ? 'ok' : ''}">${u.role}</span>
          ${u.disabled ? '<span class="pill bad">gesperrt</span>' : ''}${u.code_locked ? ' <span class="pill bad">⛔ Codes</span>' : ''}${u.missing ? ' <span class="pill warn">Pflicht fehlt</span>' : ''}
          <br><span class="dim">${esc(u.display_name)}</span></td>
        <td>${amfaFactors(u)}</td>
        <td class="hide-sm">${u.active ? `<span class="${u.recovery_left < 3 ? 'warn' : ''}">${u.recovery_left} / 10</span>` : '<span class="dim">–</span>'}</td>
        <td class="hide-sm">${u.app_passwords.length || u.oauth.length ? `${u.app_passwords.length ? `🔐 ${u.app_passwords.length}` : ''} ${u.oauth.length ? `🔗 ${u.oauth.length}` : ''}` : '<span class="dim">–</span>'}${u.mail_pw_off ? ' <span title="Passwort für Mailprogramme gesperrt">✉️🔒</span>' : ''}</td>
        <td class="hide-sm">${u.sessions ? `💻 ${u.sessions}` : '<span class="dim">–</span>'}<br><span class="dim">${u.last_login ? fmtDate(u.last_login) : 'nie'}</span></td>
        <td class="num"><button type="button" class="btn small" data-click="amfaUser" ${ACT(u.id)}>Details</button></td></tr>`).join('');
}
function amfaRows() { const t = $('amfaRows'); if (t) t.innerHTML = amfaRowsHtml(amfaFilterList()); }

async function amfaSave(f) {
    const policy = f.policy.value, notify = f.notify.checked;
    if (policy !== 'off' && policy !== AMFA.d.policy) {
        const miss = AMFA.d.users.filter(u => !u.active && (policy === 'all' || u.role !== 'user')).length;
        if (!await confirmBox({ title: '2FA zur Pflicht machen?', body: `${miss} Benutzer haben noch keinen zweiten Faktor. Sie müssen ihn nach der nächsten Anmeldung zuerst einrichten${policy === 'admins' ? ' – sonst bleibt der Adminbereich zu' : ' – sonst bleiben Adminbereich und Webmailer zu'}.` }, 'Pflicht einschalten')) return;
    }
    try { await api('POST', '/api/admin/settings', { changes: { 'auth.mfa_required': policy, 'auth.notify': notify } }); toast('Gespeichert'); loadMfaAdmin(); }
    catch (e) { toast(e.message, true); }
}

function amfaUser(id) {
    const u = AMFA.d.users.find(x => x.id === id);
    if (!u) return;
    AMFA.open = id;
    const m = u.manage, del = (fn, label) => m ? `<button type="button" class="btn small danger" data-click="amfaDel" ${fn}>${label}</button>` : '';
    const ua = s => window.secUA ? secUA(s) : s;
    modal(`<div id="amfaUser" class="amfa-user"><h2>🛡️ ${esc(u.username)} ${u.display_name ? `<span class="dim">· ${esc(u.display_name)}</span>` : ''}</h2>
      ${!m ? '<div class="notice-box">Admins verwaltet nur der Superadmin – hier nur ansehen.</div>' : ''}
      ${u.code_locked ? `<div class="notice-box">⛔ Codes gesperrt: 10 falsche Codes in 15 Minuten. Passkeys gehen weiter. ${m ? `<button type="button" class="btn small" data-click="amfaAct" ${ACT('mfa-unlock', id, 'POST')}>Sperre aufheben</button>` : ''}</div>` : ''}
      <h3>Zweiter Faktor</h3>
      <p>${u.active ? `📱 Authenticator-App: <b>${u.totp ? 'an' : 'aus'}</b> · 🧾 Wiederherstellungscodes: <b>${u.recovery_left}</b> übrig` : '<span class="dim">Keine 2FA – die Anmeldung braucht nur das Passwort. Das ist erlaubt (freiwillig).</span>'}</p>
      ${u.passkeys.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>🔑 Passkey / Schlüssel</th><th>Angelegt</th><th>Zuletzt</th><th></th></tr></thead><tbody>
        ${u.passkeys.map(k => `<tr><td>${esc(k.name)} <span class="dim">${k.passkey ? 'Passkey' : 'Sicherheitsschlüssel'}${k.synced ? ' · synchronisiert' : ''}</span></td><td>${fmtDate(k.created_at)}</td><td>${k.last_used ? fmtDate(k.last_used) : 'nie'}</td>
          <td class="num">${del(ACT('passkeys', id, k.id), 'Entfernen')}</td></tr>`).join('')}</tbody></table></div>` : ''}
      <h3>Mailprogramme</h3>
      ${u.app_passwords.length || u.oauth.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Zugang</th><th>Angelegt</th><th>Zuletzt</th><th></th></tr></thead><tbody>
        ${u.app_passwords.map(p => `<tr><td>🔐 ${esc(p.name)} <span class="dim">…${esc(p.hint)}</span></td><td>${fmtDate(p.created_at)}</td><td>${p.last_used ? fmtDate(p.last_used) + ' · ' + esc(p.last_proto || '') : 'nie'}</td>
          <td class="num">${del(ACT('app-passwords', id, p.id), 'Löschen')}</td></tr>`).join('')}
        ${u.oauth.map(g => `<tr><td>🔗 ${esc(g.client)} <span class="dim">OAuth</span></td><td>${fmtDate(g.created_at)}</td><td>${g.last_used ? fmtDate(g.last_used) + ' · ' + esc(g.last_proto || '') : 'nie'}</td>
          <td class="num">${del(ACT('oauth', id, g.id), 'Beenden')}</td></tr>`).join('')}</tbody></table></div>`
        : '<p class="dim">Keine App-Passwörter und keine OAuth-Verbindungen.</p>'}
      ${u.mail_pw_off ? `<p>✉️🔒 Das Passwort gilt nicht für Mailprogramme. ${m ? `<button type="button" class="btn small" data-click="amfaAct" ${ACT('mail-pw-unlock', id, 'POST', 'Passwort wieder für Mailprogramme erlauben?')}>Wieder erlauben</button>` : ''}</p>` : ''}
      <h3>Anmeldungen</h3>
      <p>💻 ${u.sessions} aktive Anmeldung(en) · zuletzt angemeldet ${u.last_login ? fmtDate(u.last_login) : 'nie'}</p>
      <div class="actions">
        ${m && u.sessions ? `<button type="button" class="btn" data-click="amfaAct" ${ACT('sessions', id, 'DELETE', 'Alle Anmeldungen dieses Benutzers beenden?')}>💻 Überall abmelden</button>` : ''}
        ${m && (u.active || u.app_passwords.length || u.oauth.length) ? `<button type="button" class="btn danger" data-click="amfaReset" ${ACT(id)}>♻️ 2FA zurücksetzen</button>` : ''}
        <button type="button" class="btn primary" data-click="amfaDone">Fertig</button></div></div>`, false, true);
}

async function amfaDel(kind, uid, item) {
    const u = AMFA.d.users.find(x => x.id === uid) || { passkeys: [], app_passwords: [], oauth: [] };
    const what = kind === 'passkeys' ? 'Passkey „' + ((u.passkeys.find(k => k.id === item) || {}).name || '') + '“'
        : kind === 'oauth' ? 'OAuth-Verbindung „' + ((u.oauth.find(g => g.id === item) || {}).client || '') + '“'
        : 'App-Passwort „' + ((u.app_passwords.find(p => p.id === item) || {}).name || '') + '“';
    if (!await confirmBox({ title: what + ' entfernen?', body: 'Der Benutzer bekommt eine Sicherheits-Mail (wenn eingeschaltet). Das lässt sich nicht rückgängig machen – er kann es aber selbst neu anlegen.' }, 'Entfernen', 'danger')) return amfaUser(uid);
    try { await api('DELETE', `/api/admin/users/${uid}/${kind}/${encodeURIComponent(item)}`); toast('Entfernt'); }
    catch (e) { toast(e.message, true); }
    await loadMfaAdmin(); amfaUser(uid);
}
async function amfaAct(path, uid, method, ask) {
    if (ask && !await confirmBox({ title: ask, body: '' }, 'Ja')) return amfaUser(uid);
    try { const r = await api(method, `/api/admin/users/${uid}/${path}`, method === 'DELETE' ? undefined : {}); toast(r.ended != null ? `${r.ended} beendet` : 'Erledigt'); }
    catch (e) { toast(e.message, true); }
    await loadMfaAdmin(); amfaUser(uid);
}
async function amfaReset(uid) {
    const u = AMFA.d.users.find(x => x.id === uid);
    if (!await confirmBox({ title: `2FA von ${u.username} zurücksetzen?`, body: 'Für den Fall „Handy und Schlüssel verloren“: Authenticator-App, Passkeys, Wiederherstellungscodes, App-Passwörter und OAuth-Verbindungen werden entfernt, alle Anmeldungen beendet. Danach reicht wieder das Passwort – der Benutzer kann 2FA neu einrichten.' }, 'Zurücksetzen', 'danger')) return amfaUser(uid);
    try { await api('POST', `/api/admin/users/${uid}/mfa-reset`, {}); toast('Zurückgesetzt'); }
    catch (e) { toast(e.message, true); }
    await loadMfaAdmin(); amfaUser(uid);
}

// 🛡️ 2.79: früher Inline-Ausdrücke in onclick=/oninput= (Content-Security-Policy ohne 'unsafe-inline')
function amfaFilter(id) { AMFA.filter = id; renderMfaAdmin(); }
function amfaSearch(v) { AMFA.q = v; amfaRows(); }
function amfaDone() { AMFA.open = null; closeModal(); }
