/* N8M-Groupware – Admin → ✉️ E-Mail (N8 Mail) and 🌐 Netz → ✉️ Mail domains.
 * Uses the helpers of app.js: api, $, esc, toast, confirmBox, fieldHtml, formValues, fmtDate, S, showAdmin. */
'use strict';

const MAIL = { view: null, out: '' };
const MAIL_SRV_KEYS = ['mail.enabled', 'mail.outbound', 'mail.direct_ip', 'mail.relay_host', 'mail.relay_port', 'mail.relay_tls', 'mail.relay_user', 'mail.relay_password', 'mail.relay_spf',
    'mail.inbound_tls', 'mail.quota_mb', 'mail.max_size_mb', 'mail.postmaster', 'mail.spam_junk', 'mail.spam_reject'];
const MAIL_DMARC_KEYS = ['mail.dkim_selector', 'mail.dmarc_policy', 'mail.dmarc_alignment', 'mail.dmarc_rua', 'mail.bimi', 'mail.bimi_vmc', 'mail.mta_sts'];

async function mailView(force) {
    if (!MAIL.view || force) MAIL.view = await api('GET', '/api/admin/mail');
    return MAIL.view;
}
const isSuper = () => S.me && S.me.role === 'superadmin';
function mailFields(keys) { return keys.map(k => (MAIL.view.fields || []).find(f => f.key === k)).filter(Boolean); }
function svcBadge(name, st) {
    const ok = st === 'active';
    return `<span class="badge ${ok ? 'ok' : st === 'inactive' || st === 'unknown' ? 'warn' : 'err'}">${ok ? '●' : '○'} ${esc(name)} · ${esc(st || '–')}</span>`;
}
function mailWarnings(v) {
    return (v.warnings || []).map(w => `<div class="notice-box">⚠️ ${esc(w)}</div>`).join('');
}
async function saveMailForm(form, after) {
    try {
        const r = await api('POST', '/api/admin/mail/settings', { changes: formValues(form) });
        toast(r.message || 'Saved');
        await mailView(true);
        if (after) after();
    } catch (e) { toast(e.message, true); }
}
async function mailAction(act, btn) {
    if (act === 'disable' && !await confirmBox({ title: 'Switch the mail server off?', body: 'Dovecot and Rspamd stop, Postfix gets its configuration from before N8 Mail. Mailboxes and DKIM keys stay on the disk.' }, 'Switch off')) return;
    if (act === 'install' && !await confirmBox({ title: 'Install the mail server?', body: 'postfix, dovecot-imapd, dovecot-lmtpd, dovecot-sieve and rspamd are installed with apt and set up – this takes a few minutes.' }, 'Install')) return;
    const old = btn.textContent; btn.disabled = true; btn.textContent = '⏳ …';
    const out = $('mailOut'); if (out) { out.hidden = false; out.textContent = 'Running – this can take a few minutes …'; }
    try {
        const r = await api('POST', '/api/admin/mail/action', { action: act });
        MAIL.view = r.view; MAIL.out = (r.message || '') + (r.log ? '\n\n' + r.log : '');
        toast((r.ok === false ? '⚠️ ' : '✅ ') + (r.message || act), r.ok === false);
        renderMailSrv();
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = old; if (out) out.textContent = e.message; }
}

// ---------------------------------------------------------------- 📮 Mail server
async function loadMailSrv() { await mailView(true); renderMailSrv(); }
function renderMailSrv() {
    const v = MAIL.view, st = v.state || {}, sv = st.services || {}, la = st.last_apply, c = st.cert || {};
    const inst = !!st.installed, conf = !!st.configured, main = (v.domains || [])[0];
    const kv = (k, val) => `<div class="row"><label>${esc(k)}</label><div>${val}</div></div>`;
    $('admin-mailsrv').innerHTML = `<div class="tiles tiles-even">
      <div class="tile">
        <h3>📮 Mail server</h3>
        <div class="subt">Postfix (SMTP) · Dovecot (IMAP) · Rspamd (spam, DKIM, SPF/DMARC check) on this machine. Every N8M user has a mailbox with the same password.</div>
        ${mailWarnings(v)}
        <div class="mail-svcs">${['postfix', 'dovecot', 'rspamd'].map(u => svcBadge(u, sv[u] || (inst ? 'unknown' : 'not installed'))).join(' ')}</div>
        ${kv('Installed', inst ? `✅ ${esc(Object.entries(st.versions || {}).map(([k, x]) => k + ' ' + x).join(' · '))}` : '<span class="dim">no</span>')}
        ${kv('Configured', conf ? '✅ yes' : '<span class="dim">not yet</span>')}
        ${kv('Mail domains', (v.domains || []).length ? v.domains.map(d => `<code>${esc(d)}</code>`).join(' ') : '<span class="dim">none</span> <button class="btn small" data-click="showAdmin" data-args="[&quot;maildomains&quot;]">✉️ Mail domains</button>')}
        ${kv('Certificate', c.names ? `${c.days != null ? `<span class="badge ${c.days < 14 ? 'err' : 'ok'}">${c.days} days</span> ` : ''}<span class="dim">${esc((c.names || []).filter(n => n.startsWith('mail.') || n.startsWith('mta-sts.')).join(', ') || '–')}</span>` : '<span class="dim">–</span>')}
        ${kv('Queue', st.queue != null ? `${st.queue} waiting` : '–')}
        ${kv('Mailboxes', `${(v.boxes || []).filter(b => b.ready && !b.disabled).length} active${st.storage_kb != null ? ` · ${(st.storage_kb / 1024).toFixed(1)} MB` : ''}`)}
        ${kv('Last apply', la ? `${la.ok ? '✅' : '⚠️'} ${esc(fmtDate(la.time))} · ${la.mailboxes} mailboxes` : '<span class="dim">never</span>')}
        ${kv('Status checked', st.time ? esc(fmtDate(st.time)) : '<span class="dim">never</span>')}
        <div class="actions" style="justify-content:flex-start">
          <button class="btn small" id="mailStatusBtn">🔄 Check status</button>
          ${inst ? `<button class="btn small primary" id="mailApplyBtn">✅ Apply</button>` : ''}
          ${isSuper() && !inst ? '<button class="btn small primary" id="mailInstallBtn">⚙️ Install mail server</button>' : ''}
          ${isSuper() && inst ? '<button class="btn small" id="mailInstallBtn">⚙️ Install again / repair</button>' : ''}
          ${isSuper() && conf ? '<button class="btn small danger" id="mailOffBtn">⏻ Switch off</button>' : ''}
        </div>
        <pre class="log mail-out" id="mailOut" ${MAIL.out ? '' : 'hidden'}>${esc(MAIL.out)}</pre>
      </div>
      <form class="tile" id="mailSrvForm" data-submit="mailFormSubmit" data-args="[&quot;@this&quot;, &quot;renderMailSrv&quot;]">
        <h3>📤 Sending, TLS & limits</h3>
        <div class="subt">Outgoing mail goes either directly to the mail server of the receiver (Gmail, Outlook, GMX …) or through the server of your provider (upstream/smarthost) – always encrypted when the other side can. Mail programs only connect with TLS.</div>
        ${mailFields(MAIL_SRV_KEYS).map(fieldHtml).join('')}
        <div class="actions"><button class="btn primary">Save</button></div>
      </form>
      <div class="tile" id="mailDirectTile">${mailDirectTile()}</div>
      <div class="tile">
        <h3>📱 Mail programs</h3>
        <div class="subt">Thunderbird, Outlook, Apple Mail, K-9/FairEmail … – user name is the e-mail address (or the N8M user name), the password the N8M password.</div>
        ${main ? `<table class="tbl mail-client"><tbody>
          <tr><td>Incoming (IMAP)</td><td><code>mail.${esc(main)}</code></td><td>993</td><td><span class="badge ok">SSL/TLS</span></td></tr>
          <tr><td>Outgoing (SMTP)</td><td><code>mail.${esc(main)}</code></td><td>465</td><td><span class="badge ok">SSL/TLS</span></td></tr>
          <tr><td>or</td><td><code>mail.${esc(main)}</code></td><td>587</td><td><span class="badge ok">STARTTLS</span></td></tr>
          <tr><td>Authentication</td><td colspan="3">normal password</td></tr></tbody></table>
          <div class="dim" style="margin-top:8px">Mail programs find the settings by themselves through the SRV records (🧾 DNS templates). Unencrypted IMAP (143) is off.</div>`
        : '<div class="dim">Enter a mail domain first.</div>'}
        <h3 style="margin-top:16px">🔐 Security</h3>
        <ul class="mail-list">
          <li>Only TLS 1.2+: IMAPS 993, SMTPS 465, submission 587 (STARTTLS required), login only after TLS.</li>
          <li>Port 25: STARTTLS offered${v.fields && (v.fields.find(f => f.key === 'mail.inbound_tls') || {}).value ? ' and <b>required</b>' : ''}; SPF, DKIM and DMARC of incoming mail are checked, spam goes to “Junk”.</li>
          <li>Outgoing: DKIM signature for every domain; direct: STARTTLS whenever the receiver offers it, HELO = mail.&lt;domain&gt;; upstream only encrypted with a checked certificate.</li>
          <li>Users send only with their own address (or their aliases).</li>
          <li>Passwords: Dovecot only gets a SHA512-CRYPT hash; the webmail uses its own master access, never the user's password.</li>
        </ul>
      </div></div>`;
    // 2.35: direct sending or upstream – show only the fields of the chosen way
    const out = $('f_mail.outbound'), relayKeys = ['mail.relay_host', 'mail.relay_port', 'mail.relay_tls', 'mail.relay_user', 'mail.relay_password', 'mail.relay_spf'];
    const toggle = () => {
        const direct = out && out.value === 'direct';
        relayKeys.forEach(k => { const el = $('f_' + k); if (el) el.closest('.row').hidden = direct; });
        const d = $('f_mail.direct_ip'); if (d) d.closest('.row').hidden = !direct;
    };
    if (out) { out.addEventListener('change', toggle); toggle(); }
    if (!MAIL.direct) api('GET', '/api/admin/mail/direct-check').then(r => { MAIL.direct = r.last || {}; MAIL.mxExtra = r.mx_extra || ''; MAIL.mxDefault = r.mx_default || []; if ($('mailDirectTile')) $('mailDirectTile').innerHTML = mailDirectTile(); }).catch(() => { });
    $('mailStatusBtn').onclick = e => mailAction('status', e.target);
    if ($('mailApplyBtn')) $('mailApplyBtn').onclick = e => mailAction('apply', e.target);
    if ($('mailInstallBtn')) $('mailInstallBtn').onclick = e => mailAction('install', e.target);
    if ($('mailOffBtn')) $('mailOffBtn').onclick = e => mailAction('disable', e.target);
}

// ---------------------------------------------------------------- 🩺 direct sending (2.35): what Gmail & Co. check
function mailDirectTile() {
    const v = MAIL.view || {}, f = (v.fields || []).find(x => x.key === 'mail.outbound'), mode = f ? f.value : 'direct';
    const r = MAIL.direct && MAIL.direct.checks ? MAIL.direct : null;
    const icon = { ok: '✅', warn: '🟡', bad: '❌', skip: '⚪' };
    const mx = r ? r.checks.filter(c => c.group === 'mx') : [];
    const mxRows = mx.map(c => `<tr class="${esc(c.status)}"><td>${icon[c.status] || '•'}</td><td><b translate="no">${esc(c.label.replace(/^MX /, ''))}</b></td>
        <td class="dim" translate="no">${esc(c.detail)}${c.fix ? `<div class="fix">👉 <span>${esc(c.fix)}</span></div>` : ''}</td></tr>`).join('');
    const rows = r ? r.checks.filter(c => c.group !== 'mx').map(c => `<div class="md-check ${esc(c.status)}"><span class="i">${icon[c.status] || '•'}</span>
        <div><b>${esc(c.label)}</b> <span class="dim" translate="no">${esc(c.detail)}</span>${c.fix ? `<div class="fix">👉 <span>${esc(c.fix)}</span></div>` : ''}</div></div>`).join('') : '';
    return `<h3>🩺 Direct sending</h3>
        <div class="subt">${mode === 'relay' ? 'Sending goes through the upstream right now. The check shows whether this server could also send directly.' : 'This server delivers directly to the mail server of the receiver. Gmail, Outlook & Co. only accept the mail when all of this fits.'}</div>
        ${r ? `<div class="md-sum ${r.bad ? 'bad' : r.warn ? 'warn' : 'ok'}">${r.bad ? `❌ <b>${r.bad}</b> <span>to fix</span>` : r.warn ? '🟡 <span>works – with hints</span>' : '✅ <span>Ready for Gmail & Co.</span>'}
            <span class="dim">· ${esc(fmtDate(r.time))} · <span>sends from</span> <span translate="no">${esc((r.send || []).join(', ') || '–')}</span> <span>as</span> <span translate="no">${esc(r.host || '–')}</span></span></div>
            <div class="md-checks">${rows}</div>
            ${mx.length ? `<h4 class="md-mx-h">📮 <span>MX test</span> <span class="dim">· ${r.mx_ok}/${r.mx_total} <span>accept the connection</span></span></h4>
                <div class="tbl-wrap"><table class="tbl md-mx">${mxRows}</table></div>` : ''}` : '<div class="dim" style="margin:10px 0">Not checked yet.</div>'}
        <div class="row" style="margin-top:8px"><label for="mxExtra">MX test: more domains</label><input type="text" id="mxExtra" value="${esc(MAIL.mxExtra || '')}" placeholder="z. B. arcor.de, mailbox.org, example.com" spellcheck="false">
            <div class="help"><span>Always tested:</span> <span translate="no">${esc((MAIL.mxDefault || []).join(', '))}</span></div></div>
        <div class="actions" style="justify-content:flex-start"><button class="btn primary" id="mailDirectBtn" data-click="mailDirectCheck" data-args="[&quot;@this&quot;]">🩺 Check direct sending</button>
            <button class="btn" data-click="showAdmin" data-args="[&quot;maildns&quot;]">🧾 DNS templates</button></div>
        <div class="help">MX test: connects to the mail server of every domain on port 25 like a real delivery (greeting, EHLO with your HELO name, is STARTTLS offered?) and says goodbye – no mail is sent. A refusal (e.g. „554 …“) shows what the provider does not like. Checks: port 25 outgoing (connects to the MX of gmail.com, sends nothing), reverse DNS (PTR) of the sending address forward-confirmed, HELO name, SPF, DKIM and DMARC of every mail domain, Spamhaus blocklist. Test mail: write from the webmail to your Gmail address and look at „Show original“ – SPF, DKIM and DMARC must say PASS.</div>`;
}
async function mailDirectCheck(btn) {
    btn.disabled = true; btn.textContent = '⏳ …';
    const ex = $('mxExtra') ? $('mxExtra').value : '';
    MAIL.mxExtra = ex;
    try { MAIL.direct = await api('POST', '/api/admin/mail/direct-check', { domains: ex }); toast(MAIL.direct.bad ? `🩺 ${MAIL.direct.bad} ✕` : '🩺 ✅'); }
    catch (e) { toast(e.message, true); }
    $('mailDirectTile').innerHTML = mailDirectTile();
}

// ---------------------------------------------------------------- 📬 Mailboxes
async function loadMailboxes() {
    const v = await mailView(true);
    const row = b => `<tr class="${b.disabled ? 'news-draft' : ''}"><td><b>${esc(b.address || b.local)}</b>${b.aliases.length ? `<div class="dim">${b.aliases.map(a => (b.custom_aliases || []).includes(a) ? `<span class="mb-alias">${esc(a)}</span>` : esc(a)).join(', ')}</div>` : ''}
            <div><button class="btn small" data-alias="${b.id}">✏️ <span>Aliases</span>${(b.custom_aliases || []).length ? ` (${b.custom_aliases.length})` : ''}</button></div></td>
        <td>${esc(b.username)}${b.display_name ? `<div class="dim">${esc(b.display_name)}</div>` : ''}</td>
        <td><span class="badge">${esc(b.role)}</span></td>
        <td>${b.disabled ? '<span class="badge warn">locked</span>' : b.ready ? '<span class="badge ok">active</span>' : '<span class="badge warn">waits for login</span>'}
            ${b.address === v.postmaster ? ' <span class="badge">📮 postmaster</span>' : ''}</td></tr>`;
    $('admin-mailboxes').innerHTML = `<div class="tile">
        <h3>📬 Mailboxes</h3>
        <div class="subt">Every N8M user automatically has a mailbox – the user name is the address, the password the N8M password. New users, new passwords, locked or deleted users reach the mail server by themselves.</div>
        ${(v.boxes || []).some(b => !b.ready) ? '<div class="notice-box">⏳ “waits for login”: users from before the mail server have no mail password yet – it is made at their next login to N8M (or when an admin sets a new password).</div>' : ''}
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Address</th><th>User</th><th>Role</th><th>Status</th></tr></thead>
        <tbody>${(v.boxes || []).map(row).join('') || '<tr><td colspan="4" class="dim">No mail domain yet.</td></tr>'}</tbody></table></div>
        ${(v.skipped || []).length ? `<h3 style="margin-top:14px">Without a mailbox</h3><div class="tbl-wrap"><table class="tbl"><tbody>${v.skipped.map(x => `<tr><td>${esc(x.username)}</td><td class="dim">${esc(x.reason)}</td></tr>`).join('')}</tbody></table></div>` : ''}
        <div class="dim" style="margin-top:10px">Role addresses postmaster@, abuse@, hostmaster@, dmarc@ and tls-reports@ of every domain go to ${v.postmaster ? `<b>${esc(v.postmaster)}</b>` : 'the superadmin'}.</div>
        <div class="actions" style="justify-content:flex-start"><button class="btn" data-click="showAdmin" data-args="[&quot;users&quot;]">👥 Users</button><button class="btn" data-click="showAdmin" data-args="[&quot;mailsrv&quot;]">📮 Mail server</button></div>
    </div>`;
    $('admin-mailboxes').querySelectorAll('[data-alias]').forEach(x => x.onclick = () => mailAliasEditor(+x.dataset.alias));
}

// 2.38: own aliases per user – any name at one of the mail domains; the user receives on them and can send from them
function mailAliasEditor(uid) {
    const draw = () => {
        const b = (MAIL.view.boxes || []).find(x => x.id === uid); if (!b) return closeModal();
        const doms = MAIL.view.domains || [];
        const auto = b.aliases.filter(a => !(b.custom_aliases || []).includes(a));
        modal(`<h3>✏️ <span>Aliases of</span> <span translate="no">${esc(b.username)}</span></h3>
            <div class="subt"><span>Mail to an alias lands in the mailbox</span> <b translate="no">${esc(b.address)}</b>. <span>In the webmail the user can choose it as sender.</span></div>
            <div class="mb-alias-list">${(b.custom_aliases || []).map(a => `<div class="mb-alias-row"><code translate="no">${esc(a)}</code><button class="btn small danger" data-del="${esc(a)}">🗑</button></div>`).join('')
                || '<div class="dim">No own aliases yet.</div>'}</div>
            ${auto.length ? `<div class="dim" style="margin:6px 0"><span>Automatic (every mail domain):</span> <span translate="no">${auto.map(esc).join(', ')}</span></div>` : ''}
            <form id="aliasForm" class="mb-alias-add" data-submit="">
                <input type="text" id="alLocal" placeholder="info" maxlength="64" spellcheck="false" translate="no"><span>@</span>
                <select id="alDom">${doms.map(d => `<option>${esc(d)}</option>`).join('')}</select>
                <button class="btn primary" id="alAdd">＋ <span>Add</span></button></form>
            <div class="actions"><button class="btn" data-click="closeModal">Close</button></div>`, false, true);
        $('alAdd').onclick = async () => {
            try { const r = await api('POST', '/api/admin/mail/aliases', { user_id: uid, address: `${$('alLocal').value.trim()}@${$('alDom').value}` }); MAIL.view = r.view; toast(`✅ ${r.address}`); draw(); loadMailboxes(); }
            catch (e) { toast(e.message, true); }
        };
        document.querySelectorAll('[data-del]').forEach(x => x.onclick = async () => {
            try { const r = await api('DELETE', `/api/admin/mail/aliases/${encodeURIComponent(x.dataset.del)}`); MAIL.view = r.view; toast('🗑'); draw(); loadMailboxes(); }
            catch (e) { toast(e.message, true); }
        });
        $('alLocal').focus();
    };
    draw();
}

// ---------------------------------------------------------------- 🛡️ DMARC & BIMI
async function loadMailDmarc() {
    const v = await mailView(true);
    let b = {}; try { b = await api('GET', '/api/admin/mail/bimi'); } catch (e) { b = { svg: '', problems: [e.message], urls: {} }; }
    const dk = (v.state || {}).dkim || {};
    $('admin-maildmarc').innerHTML = `<div class="tiles tiles-even">
      <form class="tile" id="mailDmarcForm" data-submit="mailFormSubmit" data-args="[&quot;@this&quot;, &quot;loadMailDmarc&quot;]">
        <h3>🛡️ DKIM, DMARC & MTA-STS</h3>
        <div class="subt">The server signs every outgoing mail (DKIM), checks SPF, DKIM and DMARC of incoming mail and tells others how to treat forged mail. The DNS records are made for you under 🧾 DNS templates.</div>
        ${mailFields(MAIL_DMARC_KEYS).map(fieldHtml).join('')}
        <div class="actions"><button type="button" class="btn" data-click="showAdmin" data-args="[&quot;maildns&quot;]">🧾 DNS templates</button><button class="btn primary">Save</button></div>
        <h3 style="margin-top:14px">🔑 DKIM keys</h3>
        ${(v.domains || []).map(d => `<div class="row"><label><code>${esc(d)}</code></label><div>${dk[d] ? '<span class="badge ok">key ready (RSA 2048)</span>' : '<span class="badge warn">made at the next „Apply“</span>'}</div></div>`).join('') || '<div class="dim">No mail domain yet.</div>'}
      </form>
      <div class="tile">
        <h3>🏷️ BIMI logo</h3>
        <div class="subt">Your logo next to your mails in Gmail, Yahoo, Apple Mail … Needs DMARC quarantine or reject; Gmail and Apple also want a VMC/CMC certificate. The logo must be SVG Tiny PS – the server checks it and serves it under /.well-known/bimi/.</div>
        <div class="bimi-wrap"><div class="bimi-prev">${b.svg ? `<img alt="BIMI" src="data:image/svg+xml;base64,${btoa(unescape(encodeURIComponent(b.svg)))}">` : ''}</div>
          <div class="bimi-info">${(b.problems || []).length ? `<div class="notice-box">⚠️ ${b.problems.map(esc).join('<br>')}</div>` : '<span class="badge ok">✓ SVG Tiny PS</span>'}
            <div class="dim" style="margin-top:6px">${b.own ? 'own logo' : 'made automatically from the title'}</div>
            ${Object.entries(b.urls || {}).map(([d, u]) => `<div class="dim" style="font-size:12px"><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a></div>`).join('')}</div></div>
        <div class="row"><label for="bimiText">Letters</label><input type="text" id="bimiText" maxlength="3" placeholder="N8"></div>
        <div class="row"><label for="bimiAccent">Colour</label><input type="color" id="bimiAccent" value="#5ac8fa"></div>
        <div class="actions" style="justify-content:flex-start">
          <button class="btn" id="bimiGen">✨ Make logo</button>
          <label class="btn">📤 Upload SVG<input type="file" id="bimiFile" accept=".svg,image/svg+xml" hidden></label>
          ${b.own ? '<button class="btn" id="bimiReset">↺ Standard</button>' : ''}</div>
      </div></div>`;
    $('bimiGen').onclick = async () => {
        try { await api('POST', '/api/admin/mail/bimi', { generate: true, text: $('bimiText').value, accent: $('bimiAccent').value }); toast('✅ BIMI logo made'); loadMailDmarc(); }
        catch (e) { toast(e.message, true); }
    };
    $('bimiFile').onchange = async e => {
        const f = e.target.files[0]; if (!f) return;
        try { await api('POST', '/api/admin/mail/bimi', { svg: await f.text() }); toast('✅ BIMI logo saved'); loadMailDmarc(); } catch (x) { toast(x.message, true); }
    };
    if ($('bimiReset')) $('bimiReset').onclick = async () => { await api('POST', '/api/admin/mail/bimi', { reset: true }); loadMailDmarc(); };
}

// ---------------------------------------------------------------- 🧾 DNS templates
async function loadMailDns(check) {
    const el = $('admin-maildns');
    if (!check) el.innerHTML = '<div class="tile"><div class="dim">loading …</div></div>';
    let d; try { d = await api('GET', '/api/admin/mail/dns' + (check ? '?check=1' : '')); } catch (e) { el.innerHTML = `<div class="tile notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    MAIL.dns = d;
    const ck = r => !r.check ? '' : r.check.status === 'ok' ? '<span class="badge ok">✓ set</span>'
        : r.check.status === 'skip' ? '<span class="badge">–</span>'
        : r.check.status === 'diff' ? `<span class="badge err" title="${esc((r.check.found || []).join(' | '))}">≠ differs</span>` : '<span class="badge warn">missing</span>';
    const card = t => `<div class="tile mail-dns">
        <div class="news-head"><div><h3>🧾 ${esc(t.domain)}</h3><div class="subt">Mail server <code>${esc(t.host)}</code> · enter these records at your DNS provider. Required ones first; the PTR (reverse DNS) is set at your hosting provider.</div></div>
          <div class="actions" style="margin:0"><button class="btn small" data-copyzone="${esc(t.domain)}">📋 Copy all</button><button class="btn small" data-zone="${esc(t.domain)}">⬇ Zone file</button></div></div>
        <div class="tbl-wrap"><table class="tbl dns-tbl"><thead><tr><th>Type</th><th>Name</th><th>Value</th><th>Purpose</th>${d.checked ? '<th>DNS</th>' : ''}</tr></thead><tbody>
        ${t.records.map((r, i) => `<tr class="${r.required ? '' : 'dns-opt'}"><td><span class="badge">${esc(r.type)}</span>${r.priority != null ? ` <span class="dim">${r.priority}</span>` : ''}</td>
            <td class="dns-name"><code>${esc(r.name)}</code></td>
            <td class="dns-val"><code>${esc(r.value)}</code> <button class="btn small" data-copy="${esc(t.domain)}|${i}" title="Copy">📋</button></td>
            <td class="dim">${esc(r.why)}${r.required ? '' : ' <span class="badge">optional</span>'}</td>${d.checked ? `<td>${ck(r)}</td>` : ''}</tr>`).join('')}
        </tbody></table></div></div>`;
    el.innerHTML = `<div class="tile"><h3>🧾 DNS templates</h3>
        <div class="subt">Made from your settings: MX, A/AAAA, SPF${'' /* */}, DKIM (the public key appears after „Apply“), DMARC, BIMI, MTA-STS, TLS-RPT and SRV records for mail programs. „Check DNS“ asks the DNS what is set right now.</div>
        <div class="actions" style="justify-content:flex-start"><button class="btn primary" id="dnsCheck">🔎 Check DNS now</button><button class="btn" data-click="showAdmin" data-args="[&quot;maildomains&quot;]">✉️ Mail domains</button></div></div>
        ${d.templates.length ? d.templates.map(card).join('') : '<div class="tile dim">No mail domain yet.</div>'}`;
    $('dnsCheck').onclick = e => { e.target.disabled = true; e.target.textContent = '🔎 …'; loadMailDns(true); };
    el.querySelectorAll('[data-copy]').forEach(b => b.onclick = () => {
        const [dom, i] = b.dataset.copy.split('|'); const r = d.templates.find(t => t.domain === dom).records[+i];
        navigator.clipboard.writeText(r.value).then(() => toast('📋 Copied'));
    });
    el.querySelectorAll('[data-copyzone]').forEach(b => b.onclick = () => navigator.clipboard.writeText(d.zones[b.dataset.copyzone]).then(() => toast('📋 Copied')));
    el.querySelectorAll('[data-zone]').forEach(b => b.onclick = () => {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([d.zones[b.dataset.zone]], { type: 'text/plain' }));
        a.download = `${b.dataset.zone}.n8mail.zone.txt`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    });
}

// ---------------------------------------------------------------- 🌐 Netz → ✉️ Mail domains
async function loadMailDomains() {
    const v = await mailView(true);
    const doms = v.domains || [];
    const have = new Set(((v.state || {}).cert || {}).names || []);
    const wait = new Set(v.dns_waiting || []);
    const autoF = (v.fields || []).find(f => f.key === 'mail.auto_domains');
    $('admin-maildomains').innerHTML = `<div class="tiles tiles-even">
      <div class="tile">
        <h3>✉️ Mail domains</h3>
        <div class="subt">The first domain is the main domain (user@main-domain); every further domain is an alias for the same mailboxes. Each domain gets mail.&lt;domain&gt; on the Let's Encrypt certificate of N8M – the mail server uses only TLS.</div>
        ${mailWarnings(v)}
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Domain</th><th>Mail server</th><th>Certificate</th><th></th></tr></thead><tbody>
        ${doms.map((d, i) => `<tr><td><b>${esc(d)}</b> ${i === 0 ? '<span class="badge">main domain</span>' : ''}</td><td><code>mail.${esc(d)}</code></td>
            <td>${have.has('mail.' + d) ? '<span class="badge ok">✓ in the certificate</span>' : wait.has('mail.' + d) ? '<span class="badge warn">⏳ waits for DNS</span>' : '<span class="badge warn">not yet</span>'}</td>
            <td class="news-act">${i > 0 ? `<button class="btn small" data-up="${i}" title="Make main domain">⬆</button>` : ''}<button class="btn small danger" data-rm="${i}">Remove</button></td></tr>`).join('')
            || '<tr><td colspan="4" class="dim">No mail domain yet.</td></tr>'}</tbody></table></div>
        <div class="mail-add"><input type="text" id="mailDomNew" placeholder="example.org" autocomplete="off"><button class="btn primary" id="mailDomAdd">➕ Add mail domain</button></div>
        <form id="mailAutoForm" class="mail-auto" data-submit="mailFormSubmit" data-args="[&quot;@this&quot;, &quot;loadMailDomains&quot;]">${autoF ? fieldHtml(autoF) : ''}
          <div class="actions" style="justify-content:flex-start"><button class="btn small">Save</button><button type="button" class="btn small primary" id="mailAutoNow">🔄 Check now</button></div></form>
        <div class="dim" style="margin-top:8px">Fully automatic: new domains under 🔒 Domains &amp; HTTPS become mail domains, mail.&lt;domain&gt; gets on the Let's Encrypt certificate as soon as its DNS points to this server (checked every 30 minutes, without a restart), and the mail server takes it over by itself.</div>
        ${(v.auto_skip || []).length ? `<div class="dim" style="margin-top:6px">Removed by hand, not added again: ${v.auto_skip.map(esc).join(', ')}</div>` : ''}
      </div>
      <div class="tile">
        <h3>🧭 Order</h3>
        <ol class="mail-list">
          <li>DNS: mail.&lt;domain&gt; (A/AAAA) → this server; MX → mail.&lt;domain&gt;.</li>
          <li>🔒 Domains & HTTPS: N8M has its domain and HTTPS is on.</li>
          <li>Add the mail domain here (or let it be added automatically) – the certificate is extended by itself as soon as the DNS is right.</li>
          <li>📮 Mail server: ⚙️ Install, upstream, ✅ Apply.</li>
          <li>🧾 DNS templates: SPF, DKIM, DMARC, BIMI … at the DNS provider, PTR at the hosting provider.</li>
          <li>🔌 Ports: 25, 465, 587, 993 open in firewall and router.</li>
        </ol>
        <div class="actions" style="justify-content:flex-start"><button class="btn" data-click="showAdmin" data-args="[&quot;domains&quot;]">🔒 Domains & HTTPS</button><button class="btn" data-click="showAdmin" data-args="[&quot;maildns&quot;]">🧾 DNS templates</button><button class="btn" data-click="showAdmin" data-args="[&quot;mailsrv&quot;]">📮 Mail server</button></div>
      </div></div>`;
    const save = async list => {
        try { const r = await api('POST', '/api/admin/mail/settings', { changes: { 'mail.domains': list.join(', ') } }); toast(r.message || 'Saved'); loadMailDomains(); }
        catch (e) { toast(e.message, true); }
    };
    $('mailAutoNow').onclick = async e => {
        e.target.disabled = true; e.target.textContent = '⏳ …';
        try { const r = await api('POST', '/api/admin/mail/auto', {}); MAIL.view = r.view; toast('✅ ' + r.message); loadMailDomains(); }
        catch (x) { toast(x.message, true); e.target.disabled = false; }
    };
    $('mailDomAdd').onclick = () => {
        const d = $('mailDomNew').value.trim().toLowerCase().replace(/^mail\./, '').replace(/\.$/, '');
        if (!/^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}$/.test(d)) { toast('Not a valid domain', true); return; }
        if (doms.includes(d)) { toast('Already there', true); return; }
        save([...doms, d]);
    };
    $('admin-maildomains').querySelectorAll('[data-rm]').forEach(b => b.onclick = async () => {
        const d = doms[+b.dataset.rm];
        if (!await confirmBox({ title: `Remove ${d}?`, body: 'Addresses of this domain stop receiving mail after the next „Apply“. Mailboxes and mails stay.' }, 'Remove')) return;
        save(doms.filter((x, i) => i !== +b.dataset.rm));
    });
    $('admin-maildomains').querySelectorAll('[data-up]').forEach(b => b.onclick = () => { const i = +b.dataset.up; save([doms[i], ...doms.filter((x, j) => j !== i)]); });
}

// ---------------------------------------------------------------- 👥 2.49: shared mailboxes and groups (mailshare.py)
async function loadMailShared() {
    let v; try { v = await api('GET', '/api/admin/mail/shared'); } catch (e) { $('admin-mailshared').innerHTML = `<div class="tile notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    const R = { read: '👁', write: '✏️', delete: '🗑', send_as: '📤', send_on_behalf: '✉️', manage: '🔑' };
    const who = g => `<span class="badge" title="${esc(g.rights.join(', '))}" translate="no">${esc(g.label)} ${g.rights.map(r => R[r] || '').join('')}</span>`;
    const row = b => `<tr class="${b.disabled ? 'news-draft' : ''}"><td><b translate="no">${esc(b.address || b.local)}</b>${b.aliases.length ? `<div class="dim" translate="no">${b.aliases.map(esc).join(', ')}</div>` : ''}</td>
        <td translate="no">${esc(b.name)}</td>
        <td>${b.grants.map(who).join(' ') || '<span class="dim">–</span>'}${b.cal_grants.length ? `<div style="margin-top:4px">📅 ${b.cal_grants.map(who).join(' ')}</div>` : ''}</td>
        <td>${b.conflict ? '<span class="badge err">address taken by a user</span>' : b.disabled ? '<span class="badge warn">off</span>' : '<span class="badge ok">active</span>'}</td>
        <td class="news-act"><button class="btn small" data-perm="${b.ref}" data-t="${esc(b.name + ' <' + b.address + '>')}">🔑 <span>Permissions</span></button>
            <button class="btn small" data-cal="${b.ref}" data-t="${esc(b.name + ' <' + b.address + '>')}" title="Calendar">📅</button>
            <button class="btn small" data-ren="${b.id}" data-n="${esc(b.name)}" title="Rename">✏️</button>
            <button class="btn small" data-off="${b.id}" data-v="${b.disabled ? 0 : 1}" title="${b.disabled ? 'Switch on' : 'Switch off'}">${b.disabled ? '▶️' : '⏸'}</button>
            <button class="btn small danger" data-del="${b.id}" data-a="${esc(b.address)}">🗑</button></td></tr>`;
    $('admin-mailshared').innerHTML = `<div class="tile">
        <h3>👥 Shared mailboxes</h3>
        <div class="subt">Mailboxes without a login of their own (team@, info@, qsl@ …) – like Exchange. Who may read, change, delete or send from them is set with 🔑 Permissions. They appear in the webmail of everyone with access; with „Send as“ also in mail programs (SMTP).</div>
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Address</th><th>Name</th><th>Permissions</th><th>Status</th><th></th></tr></thead>
        <tbody>${v.items.map(row).join('') || '<tr><td colspan="5" class="dim">No shared mailbox yet.</td></tr>'}</tbody></table></div>
        <form class="mb-alias-add" id="shForm" data-submit="" style="margin-top:12px">
            <input type="text" id="shLocal" placeholder="team" maxlength="64" spellcheck="false" translate="no"><span translate="no">@${esc(v.domain || '…')}</span>
            <input type="text" id="shName" placeholder="Team N8schicht" maxlength="80"><button class="btn primary" id="shAdd">＋ <span>Create</span></button></form>
        <div class="dim" style="margin-top:8px">👁 read · ✏️ change · 🗑 delete · 📤 send as · ✉️ send on behalf · 🔑 manage permissions</div>
    </div>
    <div class="tile" style="margin-top:14px">
        <h3>👪 Groups</h3>
        <div class="subt">Give permissions to a whole group instead of every person – e.g. „Funkteam“ reads team@. Members get the rights of all their groups.</div>
        <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Group</th><th>Members</th><th></th></tr></thead>
        <tbody>${v.groups.map(g => `<tr><td><b translate="no">${esc(g.name)}</b>${g.description ? `<div class="dim">${esc(g.description)}</div>` : ''}</td>
            <td translate="no">${g.members.map(m => esc(m.display_name || m.username)).join(', ') || '<span class="dim">–</span>'}</td>
            <td class="news-act"><button class="btn small" data-gedit="${g.id}">✏️</button><button class="btn small danger" data-gdel="${g.id}">🗑</button></td></tr>`).join('')
            || '<tr><td colspan="3" class="dim">No group yet.</td></tr>'}</tbody></table></div>
        <div class="actions" style="justify-content:flex-start"><button class="btn" id="grNew">＋ <span>New group</span></button><button class="btn" data-click="showAdmin" data-args="[&quot;mailboxes&quot;]">📬 Mailboxes</button></div>
    </div>`;
    const P = $('admin-mailshared');
    const go = async (fn, ok) => { try { const r = await fn(); if (ok || (r && r.message)) toast(ok || r.message); loadMailShared(); } catch (e) { toast(e.message, true); } };
    $('shAdd').onclick = () => go(() => api('POST', '/api/admin/mail/shared', { local: $('shLocal').value.trim(), name: $('shName').value.trim() }));
    P.querySelectorAll('[data-perm]').forEach(b => b.onclick = async () => { await wmShareDialog('box', b.dataset.perm, b.dataset.t); });
    P.querySelectorAll('[data-cal]').forEach(b => b.onclick = async () => { await wmShareDialog('cal', b.dataset.cal, b.dataset.t); });
    P.querySelectorAll('[data-ren]').forEach(b => b.onclick = () => { const n = prompt('Name', b.dataset.n); if (n !== null) go(() => api('POST', `/api/admin/mail/shared/${b.dataset.ren}`, { name: n }), '💾'); });
    P.querySelectorAll('[data-off]').forEach(b => b.onclick = () => go(() => api('POST', `/api/admin/mail/shared/${b.dataset.off}`, { disabled: b.dataset.v === '1' }), '💾'));
    P.querySelectorAll('[data-del]').forEach(b => b.onclick = () => { if (confirm(`${b.dataset.a} – delete? Its permissions are removed, the mails stay on the server.`)) go(() => api('DELETE', `/api/admin/mail/shared/${b.dataset.del}`)); });
    const editGroup = g => {
        g = g || { name: '', description: '', members: [] };
        const ids = new Set(g.members.map(m => m.id));
        modal(`<h3>👪 ${g.id ? 'Edit group' : 'New group'}</h3>
            <div class="row"><label for="grName">Name</label><input type="text" id="grName" maxlength="60" value="${esc(g.name)}"></div>
            <div class="row"><label for="grDesc">Description</label><input type="text" id="grDesc" maxlength="200" value="${esc(g.description || '')}"></div>
            <div class="wm-perm"><div class="mb-alias-list">${v.users.map(u => `<label class="chk"><input type="checkbox" value="${u.id}" ${ids.has(u.id) ? 'checked' : ''}> <span translate="no">${esc(u.display_name || u.username)} · ${esc(u.address)}</span></label>`).join('')}</div></div>
            <div class="actions"><span class="grow"></span><button class="btn" data-click="closeModal">Cancel</button><button class="btn primary" id="grSave">💾 Save</button></div>`, false, true);
        $('grSave').onclick = async () => {
            try { await api('POST', '/api/admin/mail/groups', { id: g.id, name: $('grName').value, description: $('grDesc').value,
                members: [...document.querySelectorAll('.wm-perm input:checked')].map(x => +x.value) }); closeModal(); toast('💾'); loadMailShared(); }
            catch (e) { toast(e.message, true); }
        };
        $('grName').focus();
    };
    $('grNew').onclick = () => editGroup();
    P.querySelectorAll('[data-gedit]').forEach(b => b.onclick = () => editGroup(v.groups.find(g => g.id === +b.dataset.gedit)));
    P.querySelectorAll('[data-gdel]').forEach(b => b.onclick = () => { if (confirm('Delete this group and its permissions?')) go(() => api('DELETE', `/api/admin/mail/groups/${b.dataset.gdel}`), '🗑'); });
}

// ---------------------------------------------------------------- 📱 ActiveSync & 🔎 Autodiscover (2.52)
async function loadMailEas() {
    const P = $('admin-maileas');
    let v; try { v = await api('GET', '/api/admin/mail/devices'); } catch (e) { P.innerHTML = `<div class="tile notice-box">⚠️ ${esc(e.message)}</div>`; return; }
    const dev = d => esc(d.friendly || d.model || d.device_type || d.device_id);
    const status = d => d.blocked ? '<span class="badge err">⛔ blocked</span>' : d.provisioned ? '<span class="badge ok">● active</span>' : '<span class="badge warn">○ waiting for policy</span>';
    P.innerHTML = `<div class="tiles tiles-even">
      <form class="tile" id="easForm" data-submit="mailFormSubmit" data-args="[&quot;@this&quot;, &quot;loadMailEas&quot;]">
        <h3>📱 Exchange ActiveSync</h3>
        <div class="subt">Phones and Outlook sync mail, calendar and contacts like with an Exchange server – choose “Exchange” when adding the account, enter the address and the N8M password. Everything else comes by itself (Autodiscover).</div>
        <div class="mail-svcs"><span class="badge ${v.activesync ? 'ok' : 'warn'}">${v.activesync ? '●' : '○'} ActiveSync</span> <span class="badge ${v.autodiscover ? 'ok' : 'warn'}">${v.autodiscover ? '●' : '○'} Autodiscover</span></div>
        ${(v.fields || []).map(fieldHtml).join('')}
        <div class="actions"><button class="btn primary">Save</button></div>
      </form>
      <div class="tile">
        <h3>🔎 Addresses</h3>
        <div class="subt">Autodiscover and Autoconfig need the DNS records autodiscover.&lt;domain&gt; and autoconfig.&lt;domain&gt; (🧾 DNS templates); the certificate gets them by itself as soon as they point to this server.</div>
        ${(v.domains || []).length ? v.domains.map(d => `<div class="eas-dom"><b translate="no">${esc(d.domain)}</b>${d.waiting.length ? ` <span class="badge warn">⏳ waiting for DNS</span> <span class="dim" translate="no">${d.waiting.map(esc).join(', ')}</span>` : ' <span class="badge ok">✓ on the certificate</span>'}
          <table class="tbl mail-client"><tbody>
            <tr><td>ActiveSync</td><td><code translate="no">${esc(d.eas)}</code></td></tr>
            ${d.ews ? `<tr><td>EWS</td><td><code translate="no">${esc(d.ews)}</code></td></tr>` : ''}
            <tr><td>Autodiscover</td><td><code translate="no">${esc(d.autodiscover)}</code></td></tr>
            ${d.exchange_autodiscover ? `<tr><td>Exchange host</td><td><code translate="no">${esc(d.exchange_autodiscover)}</code></td></tr>` : ''}
            <tr><td>Autoconfig</td><td><code translate="no">${esc(d.autoconfig)}</code></td></tr></tbody></table></div>`).join('')
          : '<div class="dim">Enter a mail domain first.</div>'}
        <h3 style="margin-top:16px">🔐 Security</h3>
        <ul class="mail-list">
          <li>Only over HTTPS with the Let's Encrypt certificate; login with the N8M password (Basic auth inside TLS), 10 wrong passwords per IP lock for 15 minutes.</li>
          <li>Every device first fetches the policy (Provision) – here you can block or remove it at any time.</li>
          <li>Sending: only from the own address or aliases (or a shared mailbox with “send as”), at most 200 recipients per hour, DKIM signature like the webmail.</li>
        </ul>
      </div></div>
      <div class="tile" style="margin-top:14px">
        <h3>📱 Devices <span class="badge">${v.items.length}</span></h3>
        ${v.items.length ? `<table class="tbl"><thead><tr><th>User</th><th>Device</th><th>System</th><th>EAS</th><th>Last seen</th><th>Status</th><th></th></tr></thead><tbody>
          ${v.items.map(d => `<tr><td translate="no">${esc(d.username)}</td><td><b translate="no">${dev(d)}</b><div class="dim" translate="no">${esc(d.device_type)} · ${esc(d.device_id)}</div></td>
            <td translate="no">${esc(d.os || d.user_agent || '–')}</td><td>${esc(d.version || '–')}</td>
            <td>${esc(fmtDate(d.last_seen))}<div class="dim" translate="no">${esc(d.last_ip)} · ${esc(d.last_cmd)}</div></td><td>${status(d)}</td>
            <td class="nowrap"><button class="btn small" data-eas="${d.blocked ? 'unblock' : 'block'}" data-id="${d.id}">${d.blocked ? '✅ Allow' : '⛔ Block'}</button>
              <button class="btn small danger" data-eas="remove" data-id="${d.id}" title="Removes the device and its sync state – it sets itself up again at the next sync">🗑</button></td></tr>`).join('')}</tbody></table>`
        : '<div class="dim">No device yet. As soon as a phone or Outlook connects over ActiveSync it shows up here.</div>'}
      </div>`;
    P.querySelectorAll('[data-eas]').forEach(b => b.onclick = async () => {
        if (b.dataset.eas === 'remove' && !confirm('Remove this device? It loses its sync state and sets itself up again.')) return;
        try { await api('POST', `/api/admin/mail/devices/${b.dataset.id}`, { action: b.dataset.eas }); toast('✓'); loadMailEas(); } catch (e) { toast(e.message, true); }
    });
}

// 🛡️ 2.79: Formulare ohne onsubmit= – data-submit="mailFormSubmit" mit dem Namen der Funktion, die danach neu zeichnet
function mailFormSubmit(form, after) { return saveMailForm(form, typeof window[after] === 'function' ? window[after] : null); }
