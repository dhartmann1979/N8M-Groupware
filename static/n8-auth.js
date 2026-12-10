/* N8M-Groupware – 🛡️ N8 Auth: login with second factor (authenticator app, recovery code, security key) and passkeys.
 * Used by the dashboard, the portal, N8 Mail and the OAuth page of N8 Mail. German base, English below.
 *   N8Auth.login({username, password, remember})  → user (asks for the second factor itself when needed)
 *   N8Auth.passkeyLogin({remember})               → user (passkey instead of name + password)
 *   N8Auth.createPasskey(name)                    → {id, name, recovery?} (logged in: add a key to the own account)
 *   N8Auth.supported()                            → WebAuthn available in this browser
 *   N8Auth.autofill(rememberFn)                   → user or null (2.58: passkeys offered in the user name field)
 */
'use strict';
(function () {
    const T = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    async function call(url, body) {
        const r = await fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-N8': '1' },
            body: JSON.stringify(body || {}) });
        let j = {};
        try { j = await r.json(); } catch (e) { }
        if (!r.ok) { const err = new Error(j.error || r.statusText); err.status = r.status; throw err; }
        return j;
    }
    // ------------------------------------------------------------ base64url ⇄ ArrayBuffer
    const toBuf = s => { s = String(s).replace(/-/g, '+').replace(/_/g, '/'); s += '='.repeat((4 - s.length % 4) % 4);
        const b = atob(s), u = new Uint8Array(b.length); for (let i = 0; i < b.length; i++) u[i] = b.charCodeAt(i); return u.buffer; };
    const toB64 = buf => { const u = new Uint8Array(buf); let s = ''; for (let i = 0; i < u.length; i++) s += String.fromCharCode(u[i]);
        return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
    const supported = () => !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext);
    function credJSON(c) {
        const r = c.response, out = { id: c.id, rawId: toB64(c.rawId), type: c.type, response: { clientDataJSON: toB64(r.clientDataJSON) } };
        if (r.attestationObject) { out.response.attestationObject = toB64(r.attestationObject); out.response.transports = r.getTransports ? r.getTransports() : []; }
        if (r.authenticatorData) { out.response.authenticatorData = toB64(r.authenticatorData); out.response.signature = toB64(r.signature);
            out.response.userHandle = r.userHandle ? toB64(r.userHandle) : ''; }
        return out;
    }
    function niceError(e) {
        if (e && (e.name === 'NotAllowedError' || e.name === 'AbortError')) return T('Abgebrochen oder Zeit abgelaufen.');
        if (e && e.name === 'InvalidStateError') return T('Dieser Schlüssel ist schon registriert.');
        if (e && e.name === 'SecurityError') return T('Passkeys gehen nur über HTTPS mit der eigenen Domain.');
        return (e && e.message) || T('Anmeldung fehlgeschlagen.');
    }
    // 2.58: passkey autofill ("conditional UI") – the browser offers the passkeys in the user name field
    let autoCtl = null;
    function stopAutofill() { if (autoCtl) { const c = autoCtl; autoCtl = null; try { c.abort(); } catch (e) { } } }
    async function autofill(remember) {
        if (!supported() || !PublicKeyCredential.isConditionalMediationAvailable) return null;
        try { if (!await PublicKeyCredential.isConditionalMediationAvailable()) return null; } catch (e) { return null; }
        stopAutofill();
        const ctl = autoCtl = new AbortController();
        let o, c;
        try {
            o = await call('/api/auth/passkey/options', {});
            if (ctl !== autoCtl) return null;
            c = await navigator.credentials.get({ publicKey: { ...o.publicKey, challenge: toBuf(o.publicKey.challenge) }, mediation: 'conditional', signal: ctl.signal });
        } catch (e) { if (ctl === autoCtl) autoCtl = null; return null; }      // aborted or not offered – the form stays
        if (ctl !== autoCtl || !c) return null;
        autoCtl = null;
        const r = await call('/api/auth/passkey', { cid: o.cid, credential: credJSON(c), ticket: '', remember: typeof remember === 'function' ? remember() : !!remember });
        return r.user;
    }
    async function getAssertion(o) {
        stopAutofill();
        const pk = { ...o.publicKey, challenge: toBuf(o.publicKey.challenge) };
        if (pk.allowCredentials) pk.allowCredentials = pk.allowCredentials.map(c => ({ ...c, id: toBuf(c.id) }));
        const c = await navigator.credentials.get({ publicKey: pk });
        return credJSON(c);
    }
    async function passkeyLogin(opts) {
        opts = opts || {};
        if (!supported()) throw new Error(T('Dieser Browser kann keine Passkeys (HTTPS nötig).'));
        const o = await call('/api/auth/passkey/options', opts.ticket ? { ticket: opts.ticket } : {});
        let cred;
        try { cred = await getAssertion(o); } catch (e) { throw new Error(niceError(e)); }
        const r = await call('/api/auth/passkey', { cid: o.cid, credential: cred, ticket: opts.ticket || '', remember: !!opts.remember });
        return r.user;
    }
    async function createPasskey(name) {
        if (!supported()) throw new Error(T('Dieser Browser kann keine Passkeys (HTTPS nötig).'));
        const o = await call('/api/account/passkeys/options', {});
        const pk = { ...o.publicKey, challenge: toBuf(o.publicKey.challenge), user: { ...o.publicKey.user, id: toBuf(o.publicKey.user.id) },
            excludeCredentials: (o.publicKey.excludeCredentials || []).map(c => ({ ...c, id: toBuf(c.id) })) };
        let c;
        try { c = await navigator.credentials.create({ publicKey: pk }); } catch (e) { throw new Error(niceError(e)); }
        return call('/api/account/passkeys', { cid: o.cid, credential: credJSON(c), name: name || '' });
    }

    // ------------------------------------------------------------ second step of the login (same look as the N8 login window)
    function secondStep(mfa, logo) {
        return new Promise((resolve, reject) => {
            document.querySelectorAll('.n8-login-ov').forEach(o => o.remove());
            const m = mfa.methods || [], hasCode = m.includes('totp') || m.includes('recovery'), hasKey = m.includes('passkey') && supported();
            const ov = document.createElement('div');
            ov.className = 'n8-login-ov n8-mfa-ov';
            ov.innerHTML = `<form class="n8-login" autocomplete="off" novalidate role="dialog" aria-modal="true" aria-labelledby="n8MfaT">
                <button type="button" class="n8-login-x" aria-label="${esc(T('Abbrechen'))}">✕</button>
                ${logo ? `<img class="n8-login-logo" src="${esc(logo)}" alt="">` : '<div class="n8-mfa-ic" aria-hidden="true">🛡️</div>'}
                <h2 id="n8MfaT">${esc(T('Zwei-Faktor-Anmeldung'))}</h2>
                <p class="n8-login-sub">${esc(T(hasCode ? (m.includes('totp') ? 'Gib den 6-stelligen Code aus deiner Authenticator-App ein' : 'Gib einen Wiederherstellungscode ein') : 'Bestätige mit deinem Sicherheitsschlüssel oder Passkey'))}</p>
                ${hasKey ? `<button type="button" class="n8-login-go n8-mfa-key"><span aria-hidden="true">🔑</span><span>${esc(T('Mit Sicherheitsschlüssel / Passkey'))}</span></button>` : ''}
                ${hasKey && hasCode ? `<div class="n8-mfa-or"><span>${esc(T('oder'))}</span></div>` : ''}
                ${hasCode ? `<label class="n8-field"><span>${esc(T('Code'))}</span>
                    <span class="n8-inp"><span class="n8-inp-ic" aria-hidden="true">🔢</span><input name="code" inputmode="numeric" autocomplete="one-time-code" autocapitalize="none" spellcheck="false" maxlength="14" placeholder="123 456"></span></label>
                    <div class="n8-mfa-hint">${esc(T('Handy weg? Einen Wiederherstellungscode (xxxxx-xxxxx) eingeben.'))}</div>` : ''}
                <div class="n8-login-err" role="alert" hidden></div>
                ${hasCode ? `<button type="submit" class="n8-login-go"><span class="n8-spin" aria-hidden="true"></span><span>${esc(T('Bestätigen'))}</span></button>` : ''}
            </form>`;
            document.body.appendChild(ov);
            const f = ov.querySelector('form'), err = f.querySelector('.n8-login-err');
            const fail = msg => { err.textContent = T(msg); err.hidden = false; f.classList.remove('shake'); void f.offsetWidth; f.classList.add('shake'); };
            const close = () => ov.remove();
            f.querySelector('.n8-login-x').addEventListener('click', () => { close(); reject(new Error(T('Abgebrochen.'))); });
            const key = f.querySelector('.n8-mfa-key');
            if (key) key.addEventListener('click', async () => {
                err.hidden = true; key.disabled = true; f.classList.add('busy');
                try { const u = await passkeyLogin({ ticket: mfa.ticket }); close(); resolve(u); }
                catch (e) { fail(e.message); if (e.message && /abgelaufen|expired/i.test(e.message) && !hasCode) { close(); reject(e); } }
                finally { key.disabled = false; f.classList.remove('busy'); }
            });
            if (hasCode) {
                const inp = f.code;
                inp.addEventListener('input', () => { if (/^\d{6}$/.test(inp.value.replace(/\s/g, ''))) f.requestSubmit(); });
                f.addEventListener('submit', async e => {
                    e.preventDefault(); err.hidden = true;
                    const code = inp.value.trim();
                    if (!code) { fail('Bitte den Code eingeben.'); inp.focus(); return; }
                    f.classList.add('busy');
                    try { const r = await call('/api/auth/mfa', { ticket: mfa.ticket, code }); close(); resolve(r.user); }
                    catch (x) { fail(x.message); inp.select(); if (/abgelaufen|expired/i.test(x.message || '')) { setTimeout(() => { close(); reject(x); }, 1600); } }
                    finally { f.classList.remove('busy'); }
                });
                setTimeout(() => inp.focus(), 30);
            } else if (key) setTimeout(() => key.click(), 60);      // only a key: ask for it right away
        });
    }

    async function login(v, logo) {
        stopAutofill();
        const r = await call('/api/auth/login', { username: v.username, password: v.password, remember: !!v.remember });
        if (r.mfa) {
            if (window.N8Kit && N8Kit.login) N8Kit.login.close();
            return secondStep(r.mfa, logo);
        }
        return r.user;
    }

    window.N8Auth = { login, passkeyLogin, createPasskey, supported, secondStep, call, autofill, stopAutofill };

    if (window.N8Kit && N8Kit.i18n) N8Kit.i18n.add({ base: 'de', en: {
        'Zwei-Faktor-Anmeldung': 'Two-factor login', 'Gib den 6-stelligen Code aus deiner Authenticator-App ein': 'Enter the 6-digit code of your authenticator app',
        'Gib einen Wiederherstellungscode ein': 'Enter a recovery code', 'Bestätige mit deinem Sicherheitsschlüssel oder Passkey': 'Confirm with your security key or passkey',
        'Mit Sicherheitsschlüssel / Passkey': 'With security key / passkey', 'oder': 'or', 'Code': 'Code', 'Bestätigen': 'Confirm', 'Abbrechen': 'Cancel',
        'Handy weg? Einen Wiederherstellungscode (xxxxx-xxxxx) eingeben.': 'Phone lost? Enter a recovery code (xxxxx-xxxxx).',
        'Bitte den Code eingeben.': 'Please enter the code.', 'Abgebrochen.': 'Cancelled.', 'Abgebrochen oder Zeit abgelaufen.': 'Cancelled or timed out.',
        'Dieser Schlüssel ist schon registriert.': 'This key is already registered.', 'Passkeys gehen nur über HTTPS mit der eigenen Domain.': 'Passkeys need HTTPS on the own domain.',
        'Dieser Browser kann keine Passkeys (HTTPS nötig).': 'This browser cannot use passkeys (HTTPS needed).', 'Anmeldung fehlgeschlagen.': 'Login failed.',
        'Mit Passkey anmelden': 'Log in with a passkey',
    } });
    if (window.N8Kit && N8Kit.i18n) N8Kit.i18n.add({ base: 'en', de: {
        'Wrong code.': 'Falscher Code.', 'Wrong code of the authenticator app.': 'Falscher Code der Authenticator-App.',
        'The login has expired – please enter the password again.': 'Die Anmeldung ist abgelaufen – bitte das Passwort erneut eingeben.',
        'The request has expired – please try again.': 'Die Anfrage ist abgelaufen – bitte noch einmal versuchen.',
        'This key is not registered here.': 'Dieser Schlüssel ist hier nicht registriert.', 'This key belongs to another account.': 'Dieser Schlüssel gehört zu einem anderen Konto.',
        'Signature of the key is wrong': 'Die Signatur des Schlüssels stimmt nicht', 'The key did not check a PIN or fingerprint': 'Der Schlüssel hat keine PIN bzw. keinen Fingerabdruck geprüft',
        'No security key of this account is registered for this address.': 'Für diese Adresse ist kein Sicherheitsschlüssel dieses Kontos registriert.',
        'This account is locked.': 'Dieses Konto ist gesperrt.', 'Invalid answer of the key': 'Ungültige Antwort des Schlüssels',
        'Too many wrong codes – codes are paused for 15 minutes. A passkey still works.': 'Zu viele falsche Codes – Codes sind für 15 Minuten gesperrt. Ein Passkey geht weiterhin.',
        'Too many requests – please wait a little.': 'Zu viele Anfragen – bitte kurz warten.',
    } });
})();
