/* N8M-Groupware – ✉️ N8M: N8-Mail as a web client of its own, like Outlook on the web (/n8m, /owa, own domain).
 * The mail, calendar and contacts views are those of the dashboard (webmail.js, webmail-pim.js); this file brings the small
 * helpers they expect from app.js (api, $, esc, toast, modal, S …), the top bar (apps, search, settings, account) and the login. */
'use strict';

const $ = id => document.getElementById(id);
const S = { info: null, me: null, tab: 'mail' };
const n8mT = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);

function esc(v) { return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
async function api(method, url, body) {
    const opt = { method, credentials: 'same-origin', headers: { 'X-N8': '1' } };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    const r = await fetch(url, opt);
    let j = {};
    try { j = await r.json(); } catch (e) { }
    if (r.status === 401 && S.me) { S.me = null; n8mLogin(); }            // the session ran out – log in again, N8M stays open
    if (!r.ok) { const err = new Error(j.error || r.statusText); err.status = r.status; throw err; }
    return j;
}
function toast(msg, bad) {
    const t = document.createElement('div');
    t.className = 'n8m-toast ' + (bad ? 'bad' : 'ok');
    t.setAttribute('role', bad ? 'alert' : 'status');
    t.textContent = msg; document.body.appendChild(t); setTimeout(() => t.remove(), bad ? 6000 : 3200);
}
function modal(html, locked, wide) {
    $('modalRoot').innerHTML = `<div class="overlay" id="ov"><div class="modal ${wide ? 'wide' : ''}">${html}</div></div>`;
    if (!locked) $('ov').addEventListener('click', e => { if (e.target.id === 'ov') closeModal(); });
    if (locked) $('ov').dataset.locked = '1';
}
function closeModal() { $('modalRoot').innerHTML = ''; }
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('ov')?.dataset.locked) closeModal(); });
function fmtDate(ts) { return ts ? new Date(ts * 1000).toLocaleString(N8Kit.locale(), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '–'; }
function isAdmin() { return S.me && (S.me.role === 'admin' || S.me.role === 'superadmin'); }

// ---------------------------------------------------------------- colours: light like Outlook on the web, or dark
const N8M_LIGHT = { preset: 'daylight', accent: '#0f6cbd', accent2: '#2b88d8', background: '#f3f5f9', glow1: '#cfe4fa', glow2: '#e6dcfb', glow3: '#d6f3e2', text: '#1b2433', panel: '#ffffff', glow: 20, glass: 96, blur: false, radius: 10 };
const N8M_DARK = { preset: 'n8', accent: '#5ac8fa', glow: 70, glass: 40, radius: 12 };
function n8mMode() { try { return localStorage.getItem('n8m.mode') || 'light'; } catch (e) { return 'light'; } }
function rgba(hex, a) {
    const h = String(hex || '#000').replace('#', ''), f = h.length === 3 ? h.split('').map(c => c + c).join('') : h.padEnd(6, '0');
    return `rgba(${parseInt(f.slice(0, 2), 16)}, ${parseInt(f.slice(2, 4), 16)}, ${parseInt(f.slice(4, 6), 16)}, ${a})`;
}
function n8mTheme(mode) {
    const r = N8Theme.apply(mode === 'dark' ? N8M_DARK : N8M_LIGHT);
    const c = r.colors, light = r.light, root = document.documentElement, set = (k, v) => root.style.setProperty(k, v);
    set('--user-accent', c.accent); set('--user-text', c.text); set('--user-muted', rgba(c.text, light ? .68 : .64));
    set('--theme-accent-soft', rgba(c.accent, light ? .12 : .18)); set('--theme-accent-border', rgba(c.accent, .38));
    set('--theme-accent-focus', rgba(c.accent, .62)); set('--theme-accent-shadow', rgba(c.accent, .16)); set('--theme-accent-glow', rgba(c.accent, .35));
    set('--theme-input-bg', light ? '#ffffff' : 'rgba(0,0,0,.28)'); set('--theme-input-border', rgba(c.text, light ? .18 : .14));
    set('--theme-option-bg', light ? '#ffffff' : '#141a2e'); set('--theme-popover', light ? 'rgba(255,255,255,.99)' : 'rgba(16,22,40,.985)');
    set('--theme-header', light ? 'rgba(255,255,255,.9)' : 'rgba(20,26,45,.75)');
    document.documentElement.dataset.n8m = mode;
}
function n8mSetMode(mode) { try { localStorage.setItem('n8m.mode', mode); } catch (e) { } n8mTheme(mode); }

// ---------------------------------------------------------------- login
function n8mSplash(text) { $('n8mSplash').hidden = !text; $('n8mSplashT').textContent = text ? n8mT(text) : ''; document.body.classList.toggle('n8m-out', !!text); }
function n8mLogin() {
    n8mSplash('Sign in to N8M');
    N8Kit.login.open({
        logo: '/static/n8logos/groupware.svg', title: 'N8M',
        subtitle: 'Mail · Calendar · Contacts – sign in with your e-mail address or user name.',
        remember: 'Stay logged in (30 days)', closable: false,
        submit: async v => n8mAfterLogin(await N8Auth.login(v, '/static/n8logos/groupware.svg')),
        passkey: N8Auth.supported() ? async o => n8mAfterLogin(await N8Auth.passkeyLogin(o)) : null,
        autofill: N8Auth.supported() ? async rem => { const u = await N8Auth.autofill(rem); if (u) { n8mAfterLogin(u); return true; } return false; } : null,
    });
}
function n8mAfterLogin(user) { S.me = user; closeModal(); if (window.N8Kit && N8Kit.login.close) N8Kit.login.close(); setTimeout(n8mBoot, 0); }
async function n8mLogout() { try { await api('POST', '/api/auth/logout', {}); } catch (e) { } location.reload(); }

// ---------------------------------------------------------------- top bar: apps, search, settings, account
function n8mTools() {
    const me = S.me || {}, name = me.display_name || me.username || '';
    const addr = (S.info && S.info.mail && S.info.mail.address) || '';
    $('n8mTools').innerHTML = `
        <button class="n8m-tb" id="n8mOof" title="${esc(n8mT('Automatic replies'))}" aria-label="${esc(n8mT('Automatic replies'))}">🏖️</button>
        <button class="n8m-tb" id="n8mMode" title="${esc(n8mT(n8mMode() === 'dark' ? 'Light mode' : 'Dark mode'))}" aria-label="${esc(n8mT('Dark mode'))}">${n8mMode() === 'dark' ? '☀️' : '🌙'}</button>
        <button class="n8m-tb" id="n8mGear" title="${esc(n8mT('Settings'))}" aria-label="${esc(n8mT('Settings'))}">⚙️</button>
        <span class="n8m-lang" id="n8mLang"></span>
        <button class="n8m-me" id="n8mMe" title="${esc(name)}${addr ? ' · ' + esc(addr) : ''}" aria-label="${esc(n8mT('My account'))}">${window.wmAvatar ? wmAvatar(name, addr) : esc(name.slice(0, 2))}</button>`;
    $('n8mOof').onclick = () => window.wmOof && wmOof();
    $('n8mMode').onclick = () => { n8mSetMode(n8mMode() === 'dark' ? 'light' : 'dark'); n8mTools(); };
    $('n8mGear').onclick = e => { const r = e.currentTarget.getBoundingClientRect(); n8mSettings(r.right - 240, r.bottom + 4); };
    $('n8mMe').onclick = e => { const r = e.currentTarget.getBoundingClientRect(); n8mAccount(r.right - 260, r.bottom + 4); };
    if (N8Kit.langSwitch) N8Kit.langSwitch($('n8mLang'));
}
function n8mSettings(x, y) {
    N8Ctx.show(x, y, [
        { icon: '🏖️', label: 'Automatic replies', action: () => wmOof() },
        { icon: '📋', label: 'Rules', action: () => wmRules() },
        { icon: '✍️', label: 'Signatures', action: () => wmSigManager() },
        { icon: '📱', label: 'Phone & Outlook', action: () => wmDevices() },
        { sep: true },
        { icon: '🛡️', label: 'Security & login', action: () => window.openSecurity && openSecurity() },
        { icon: n8mMode() === 'dark' ? '☀️' : '🌙', label: n8mMode() === 'dark' ? 'Light mode' : 'Dark mode', action: () => { n8mSetMode(n8mMode() === 'dark' ? 'light' : 'dark'); n8mTools(); } },
    ]);
}
function n8mAccount(x, y) {
    const me = S.me || {};
    N8Ctx.show(x, y, [
        { icon: '👤', label: me.display_name || me.username, disabled: true },
        { icon: '🛡️', label: 'Security & login', action: () => window.openSecurity && openSecurity() },
        { icon: '⚙️', label: 'Admin-Center', action: () => { location.href = '/admin'; }, hidden: !isAdmin() },
        { sep: true },
        { icon: '🚪', label: 'Log out', action: n8mLogout },
    ]);
}
function n8mWaffle(x, y) {
    const i = S.info || {};
    N8Ctx.show(x, y, [
        { icon: '✉️', label: 'Mail', action: () => window.wmView && wmView('mail') },
        { icon: '📅', label: 'Calendar', action: () => window.wmView && wmView('cal'), hidden: !(WM.me && WM.me.dav) },
        { icon: '👤', label: 'Contacts', action: () => window.wmView && wmView('book'), hidden: !(WM.me && WM.me.dav) },
        { sep: true },
        { icon: '📰', label: 'N8-Portal', action: () => { location.href = i.portal_url; }, hidden: !i.portal_url },
        { icon: '⚙️', label: 'Admin-Center', action: () => { location.href = '/admin'; }, hidden: !isAdmin() },
    ]);
}
function n8mBindTop() {
    $('n8mWaffle').onclick = e => { const r = e.currentTarget.getBoundingClientRect(); n8mWaffle(r.left, r.bottom + 4); };
    $('n8mNav').onclick = e => { e.stopPropagation(); document.body.classList.toggle('n8m-nav'); };
    document.addEventListener('click', e => {             // small windows: the folder drawer closes when you tap beside it
        if (document.body.classList.contains('n8m-nav') && !e.target.closest('.wm-side, .n8ctx')) document.body.classList.remove('n8m-nav');
    });
    // the big search in the top bar drives the search of the mail list (Outlook on the web: search on top)
    let t;
    $('n8mSearch').oninput = e => {
        clearTimeout(t);
        t = setTimeout(() => { if (WM.view && WM.view !== 'mail') wmView('mail'); WM.q = e.target.value.trim(); WM.page = 0; wmLoadList(); }, 350);
    };
    $('n8mSearch').onkeydown = e => { if (e.key === 'Escape') { e.target.value = ''; e.target.dispatchEvent(new Event('input')); } };
    document.addEventListener('keydown', e => {            // „/“ jumps into the search, „N“ writes a new mail (like Outlook)
        if (e.target.closest('input, textarea, select, [contenteditable="true"]') || e.ctrlKey || e.metaKey || e.altKey || $('ov')) return;
        if (e.key === '/') { e.preventDefault(); $('n8mSearch').focus(); }
        else if ((e.key === 'n' || e.key === 'N') && window.wmCompose && (!WM.view || WM.view === 'mail')) { e.preventDefault(); wmCompose(); }
    });
}

// ---------------------------------------------------------------- start
let n8mBound = false;
async function n8mBoot() {
    n8mTheme(n8mMode());
    if (!n8mBound) { n8mBound = true; n8mBindTop(); }
    let info;
    try { info = await api('GET', '/api/info'); }
    catch (e) { n8mSplash('The server does not answer – trying again …'); setTimeout(n8mBoot, 4000); return; }
    S.info = info; S.me = info.user || null;
    if (!S.me) return n8mLogin();
    if (!info.mail) { n8mTools(); n8mSplash('There is no mailbox for this account (yet). An admin switches N8-Mail on for you.'); return; }
    n8mSplash('');
    if (S.me.mfa_setup && window.openSecurity) setTimeout(openSecurity, 300);       // 🛡️ rule „everybody“: first the second factor
    document.title = 'N8M · ' + info.mail.address;
    n8mTools();
    await loadWebmail();
    n8mTools();                                            // now with the avatar of the mailbox
}
window.n8mBoot = n8mBoot;
