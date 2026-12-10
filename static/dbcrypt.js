/* N8M-Groupware – 🔐 Admin → System → Database encryption (N8 DB-Crypt, SQLCipher) and the notice bar after the update.
 * The assistant leads step by step: what happens → salt → write it down → type it again → encrypt. The salt is never stored;
 * the server keeps only the key derived from it (scrypt) in <data>/.dbkey and converts the database at the next start.
 * Uses the helpers of app.js: api, $, esc, toast, fmtDate, fmtBytes, showAdmin, showTab, isAdmin, S. */
'use strict';

const DBC = { st: null, step: 1, mode: 'gen', salt: '', fp: '', kind: '', written: false };
const DBC_ALPHA = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const DBC_STEPS = ['What happens', 'Salt', 'Write it down', 'Type it again', 'Encrypt'];

function dbcNorm(s) {          // the same as n8_dbcrypt.normalize on the server
    s = String(s || '').normalize('NFC').trim();
    const g = s.replace(/[\s\-_]+/g, '').toUpperCase();
    if (g.length === 40 && [...g].every(c => DBC_ALPHA.includes(c))) return g.match(/.{5}/g).join('-');
    return s.replace(/\s+/g, ' ');
}

// ---------------------------------------------------------------- notice bar (admins, after the update to 2.34)
async function checkDbcrypt() {
    if (!isAdmin()) return;
    let d;
    try { d = await api('GET', '/api/admin/dbcrypt'); } catch (e) { return; }
    DBC.st = d;
    if (!d.encrypted !== !!S.dbcOff) { S.dbcOff = !d.encrypted; if (S.tab === 'admin' && S.admin.tab !== 'dbcrypt') showAdmin(S.admin.tab); }
    const bar = $('dbcryptBanner'); if (!bar) return;
    const sa = S.me && S.me.role === 'superadmin';
    bar.innerHTML = `<span>🔐 <b>The database is not encrypted yet.</b> <span>The SQLite database can be encrypted (SQLCipher, AES-256) – an assistant leads you step by step, with a salt only you know.</span>${d.available ? '' : ' <span class="dim">(SQLCipher is installed first – one click in the assistant.)</span>'}${sa ? '' : ' <span class="dim">Only the superadmin can switch it on.</span>'}</span>
        <span class="actions" style="margin:0">${sa ? '<button class="btn primary" data-dbc-open>🧭 Start the assistant</button>' : ''}<button class="btn" data-dbc-later>Later (7 days)</button></span>`;
    bar.classList.toggle('hidden', !d.banner);
    const r = d.result;          // just finished: say so once
    if (r && r.time && String(r.time) !== localStorage.getItem('n8m-dbc-seen')) {
        try { localStorage.setItem('n8m-dbc-seen', String(r.time)); } catch (e) { }
        if (r.ok) toast(`🔐 Database encrypted – fingerprint ${r.fingerprint}`); else toast(`🔐 Encryption failed: ${r.error}`, true);
    }
}
document.addEventListener('click', async e => {
    const b = e.target.closest('[data-dbc-open],[data-dbc-later]');
    if (!b) return;
    if (b.dataset.dbcOpen !== undefined) { showTab('admin', 'dbcrypt'); return; }
    try { await api('POST', '/api/admin/dbcrypt/later', {}); $('dbcryptBanner').classList.add('hidden'); toast('Reminder hidden for 7 days'); }
    catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- the page
async function loadDbcryptAdmin() {
    DBC.st = await api('GET', '/api/admin/dbcrypt');
    if (DBC.st.pending) return dbcProgress();
    DBC.step = 0;
    renderDbcrypt();
}
function dbcStatusTile(d) {
    const r = d.result;
    const state = d.encrypted
        ? `<div class="dbc-state ok"><div class="dbc-ico">🔐</div><div><b>Encrypted</b><div class="dim"><span>${esc(d.library || 'SQLCipher')}</span> · AES-256 · <span>HMAC-SHA512 per page</span></div></div></div>`
        : `<div class="dbc-state warn"><div class="dbc-ico">🔓</div><div><b>Not encrypted</b><div class="dim">Anyone who gets a copy of the database file can read it.</div></div></div>`;
    return `<div class="tile"><h3>🔐 Database encryption</h3>
        <div class="subt">The SQLite database holds everything: settings, users and password hashes, mail settings, rules, 2FA, devices. Encrypted, the file is unreadable without the key – copies, snapshots, a disk taken out.</div>
        ${state}
        <div class="kv" style="margin-top:12px">
            <div class="k">Library</div><div class="v">${d.available ? esc(d.library) : '<span class="cl-bad">missing</span> <span class="dim">– the update or „Fix“ installs it</span>'}</div>
            ${d.encrypted ? `<div class="k">Fingerprint of the key</div><div class="v mono">${esc(d.fingerprint || '?')}</div>
            <div class="k">Since</div><div class="v">${esc(fmtDate(d.since))}${d.by ? ` · <span translate="no">${esc(d.by)}</span>` : ''}</div>
            <div class="k">Salt</div><div class="v">${d.kind === 'own' ? 'own phrase' : 'generated'}</div>
            <div class="k">Key file</div><div class="v mono" style="font-size:11px">${esc(d.key_path)} (600)</div>` : ''}
            <div class="k">Database</div><div class="v">${fmtBytes(d.db_size)}</div></div>
        ${r && r.ok === false ? `<div class="notice-box cl-alarm" style="margin-top:12px">⚠️ <span>Last attempt failed</span> (${esc(fmtDate(r.time))}): <b>${esc(r.error)}</b> – <span>the database stayed as it was.</span></div>` : ''}
        ${!d.available ? `<div class="notice-box" style="margin-top:12px">🧩 <span>SQLCipher is not installed on this server yet. „Install now“ runs „Fix“ (Permissions &amp; sudo) – it installs SQLCipher; on a Raspberry Pi it is built and takes a few minutes. No restart needed.</span></div>
            <div class="actions" style="justify-content:flex-start"><button class="btn primary" data-dbc-install>🔧 Install SQLCipher now</button><button class="btn" data-click="showAdmin" data-args="[&quot;sys-perms&quot;]">🔐 Permissions &amp; sudo</button></div>
            <div id="dbcInst"></div>` : ''}
        ${S.me.role !== 'superadmin' ? '<div class="notice-box">👑 Only the superadmin can switch encryption on or change the salt.</div>'
            : d.available ? `<div class="actions" style="justify-content:flex-start"><button class="btn primary" data-dbc-start>${d.encrypted ? '🔁 Change the salt (new key)' : '🧭 Start the assistant'}</button></div>` : ''}
    </div>`;
}
function dbcInfoTile(d) {
    return `<div class="tile"><h3>🧂 Salt and key</h3>
        <div class="subt">You choose the salt – generated (recommended, 40 characters) or an own phrase. From it the server derives the 256-bit key (scrypt) and keeps only the key, next to the database, so the service starts by itself.</div>
        <ul class="dbc-list">
            <li><b>The salt is stored nowhere.</b> <span>Write it down or keep it in your password safe – it is your recovery key.</span></li>
            <li><span>Key file lost (e.g. only the database copied to a new machine)?</span> <code>sudo n8m db-key-recover</code> <span>creates it again from the salt.</span></li>
            <li><span>Backups (.frnbak) stay as they are: encrypted with their own password and restorable on any machine – on restore the database is encrypted with the key of that machine.</span></li>
            <li><span>Master &amp; Backup: each server has its own key; the sync is encrypted with the sync key as before.</span></li>
            <li><span>Protects the file at rest – not against root on the running machine.</span></li>
        </ul>
        <div class="notice-box">🧩 <span>The same assistant comes to all N8schicht systems (HBlink4-FreeRadioID, N8 Crosslink, N8 Hotspot) – you may use the same salt everywhere: each system derives its own key from it.</span></div>
    </div>`;
}
function renderDbcrypt() {
    const d = DBC.st, el = $('admin-dbcrypt');
    if (!DBC.step) { el.innerHTML = `<div class="tiles tiles-even">${dbcStatusTile(d)}${dbcInfoTile(d)}</div>`; return; }
    const steps = DBC_STEPS.map((t, i) => `<li class="${i + 1 < DBC.step ? 'done' : i + 1 === DBC.step ? 'cur' : ''}"><span class="n">${i + 1 < DBC.step ? '✓' : i + 1}</span><span>${esc(t)}</span></li>`).join('');
    el.innerHTML = `<div class="tile dbc-wiz"><h3>🧭 <span>${d.encrypted ? 'Change the salt' : 'Encrypt the database'}</span> <span class="dim">– <span>step</span> ${DBC.step}/5</span></h3>
        <ol class="dbc-steps">${steps}</ol><div class="dbc-body" id="dbcBody">${dbcStep()}</div>
        <div class="actions"><button class="btn" data-dbc-back>${DBC.step === 1 ? 'Cancel' : '◀ Back'}</button>${DBC.step < 5 ? '<button class="btn primary" data-dbc-next>Next ▶</button>' : '<button class="btn primary" data-dbc-go>🔐 Encrypt now</button>'}</div></div>`;
    dbcBind();
}
function dbcStep() {
    const d = DBC.st;
    if (DBC.step === 1) return `<p>${d.encrypted ? 'The database gets a new key from a new salt (SQLCipher rekey). The old salt is no longer valid afterwards.' : 'The assistant encrypts the SQLite database of this server with SQLCipher (AES-256).'}</p>
        <ol class="dbc-list"><li>You choose a <b>salt</b> – generated or your own phrase.</li><li>You <b>write it down</b> (password safe, paper in a safe place).</li>
            <li>You <b>type it again</b> – so a typing error cannot lock you out.</li><li>The dashboard <b>restarts</b>, encrypts the database before it opens it, checks every table and removes the unencrypted file. This takes a few seconds; FRN stations stay connected (the Java FRN server keeps running).</li></ol>
        <div class="notice-box">💾 <span>Recommended first: a backup.</span> <button class="btn small" data-click="showAdmin" data-args="[&quot;backup&quot;]">💾 Backup</button></div>`;
    if (DBC.step === 2) return `<div class="dbc-choice">
            <label class="dbc-opt ${DBC.mode === 'gen' ? 'on' : ''}"><input type="radio" name="dbcmode" value="gen" ${DBC.mode === 'gen' ? 'checked' : ''}><b>🎲 Generate a salt</b> <span class="badge ok">recommended</span><div class="dim">40 characters in 8 groups, about 200 bit – no 0/O and 1/I, easy to write down.</div></label>
            <label class="dbc-opt ${DBC.mode === 'own' ? 'on' : ''}"><input type="radio" name="dbcmode" value="own" ${DBC.mode === 'own' ? 'checked' : ''}><b>✍️ Own phrase</b><div class="dim">At least 20 characters – a sentence only you know. Counts exactly as typed (upper/lower case).</div></label></div>
        ${DBC.mode === 'gen' ? `<div class="dbc-salt mono" id="dbcSalt" translate="no">${esc(DBC.salt || '…')}</div>
            <div class="actions" style="justify-content:flex-start"><button class="btn" data-dbc-new>🎲 Another one</button><button class="btn" data-dbc-copy>📋 Copy</button><button class="btn" data-dbc-dl>⬇️ Save as text file</button></div>`
            : `<div class="row"><label for="dbcOwn">Your salt</label><div class="pw-wrap"><input type="password" id="dbcOwn" value="${esc(DBC.mode === 'own' ? DBC.salt : '')}" autocomplete="off" spellcheck="false" translate="no"><button type="button" class="btn small" data-dbc-eye>👁</button></div>
                <div class="dbc-meter"><span id="dbcMeter"></span></div><div class="help" id="dbcLen"></div></div>`}`;
    if (DBC.step === 3) return `<p><b>Write the salt down now</b> – without it the key cannot be created again if the key file is lost.</p>
        <div class="dbc-salt mono ${DBC.mode === 'own' ? 'own' : ''}" translate="no">${DBC.mode === 'own' ? '•'.repeat(Math.min(40, DBC.salt.length)) : esc(DBC.salt)}</div>
        <div class="kv"><div class="k">Fingerprint of the key</div><div class="v mono">${esc(DBC.fp)}</div></div>
        <div class="help">The fingerprint is shown in the admin area afterwards – with it you can check later that a salt is the right one (the same salt gives the same fingerprint).</div>
        ${DBC.mode === 'gen' ? '<div class="actions" style="justify-content:flex-start"><button class="btn" data-dbc-copy>📋 Copy</button><button class="btn" data-dbc-dl>⬇️ Save as text file</button></div>' : ''}
        <label class="switch-row" style="margin-top:12px"><label class="switch"><input type="checkbox" id="dbcWritten" ${DBC.written ? 'checked' : ''}><span></span></label> <span>I have written down the salt and keep it safe.</span></label>`;
    if (DBC.step === 4) return `<p>Type the salt again – from your note, not by copying${DBC.mode === 'gen' ? ' (upper/lower case, spaces and dashes do not matter)' : ''}.</p>
        <div class="row"><label for="dbcAgain">Salt</label><input type="text" id="dbcAgain" autocomplete="off" spellcheck="false" translate="no" class="mono"></div>
        <div class="help" id="dbcMatch"></div>`;
    return `<p>${d.encrypted ? 'Ready: the database gets the new key.' : 'Ready: the database is encrypted now.'}</p>
        <div class="kv"><div class="k">Salt</div><div class="v">${DBC.mode === 'gen' ? 'generated' : 'own phrase'} · <span>checked</span> ✓</div>
            <div class="k">Fingerprint</div><div class="v mono">${esc(DBC.fp)}</div><div class="k">Database</div><div class="v">${fmtBytes(d.db_size)}</div></div>
        <div class="notice-box">♻️ <span>The dashboard restarts (a few seconds) and converts the database before it opens it. If anything goes wrong the database stays as it was and the reason is shown here.</span></div>`;
}
function dbcBind() {
    const own = $('dbcOwn');
    if (own) {
        const upd = () => {
            const n = dbcNorm(own.value), ok = n.length >= (DBC.st.min_own || 20) && new Set(n).size >= 8;
            $('dbcMeter').style.width = Math.min(100, n.length / 40 * 100) + '%'; $('dbcMeter').className = ok ? 'ok' : 'bad';
            $('dbcLen').textContent = `${n.length} ${dbcT('characters')}` + (ok ? ' ✓' : ` – ${dbcT('at least')} ${DBC.st.min_own || 20}`);
        };
        own.addEventListener('input', upd); upd();
    }
    const again = $('dbcAgain');
    if (again) {
        const upd = () => { const m = dbcNorm(again.value) === dbcNorm(DBC.salt); $('dbcMatch').innerHTML = again.value ? (m ? `<span class="cl-ok">✓ ${esc(dbcT('matches'))}</span>` : `<span class="cl-bad">✕ ${esc(dbcT('does not match yet'))}</span>`) : ''; };
        again.addEventListener('input', upd); again.focus();
        again.addEventListener('paste', e => { if (DBC.mode === 'gen') { e.preventDefault(); toast('Please type it from your note', true); } });
    }
}
const dbcT = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);
async function dbcNewSalt() { DBC.salt = (await api('POST', '/api/admin/dbcrypt/salt', {})).salt; DBC.fp = ''; }
function dbcDownload() {
    const host = location.hostname, txt = `N8 DB-Crypt – Salz der Datenbank / salt of the database\n\nSystem:      N8M-Groupware (${host})\nSalz/salt:   ${DBC.salt}\nFingerprint: ${DBC.fp || '(nach Schritt 2)'}\nErstellt:    ${new Date().toLocaleString()}\n\nWiederherstellen / recover: sudo n8m db-key-recover\nSicher aufbewahren – nicht auf dem Server speichern.\n`;
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([txt], { type: 'text/plain' }));
    a.download = `n8-salz-n8m-groupware-${host}.txt`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
$('admin-dbcrypt').addEventListener('change', e => {
    if (e.target.name === 'dbcmode') { DBC.mode = e.target.value; DBC.salt = ''; DBC.fp = ''; if (DBC.mode === 'gen') dbcNewSalt().then(renderDbcrypt); else renderDbcrypt(); }
    if (e.target.id === 'dbcWritten') DBC.written = e.target.checked;
});
$('admin-dbcrypt').addEventListener('click', async e => {
    const b = e.target.closest('button'); if (!b) return;
    try {
        if (b.dataset.dbcInstall !== undefined) {
            b.disabled = true;
            $('dbcInst').innerHTML = `<ul class="n8-steps"><li class="run">${esc(dbcT('Installing SQLCipher – this can take a few minutes'))}</li></ul>`;
            let r = {};
            try { r = await api('POST', '/api/admin/perms/fix', {}); } catch (err) { r = { message: err.message }; }
            DBC.st = await api('GET', '/api/admin/dbcrypt');
            if (DBC.st.available) { toast(`🔐 ${DBC.st.library} ${dbcT('installed')}`); checkDbcrypt(); return renderDbcrypt(); }
            b.disabled = false;
            $('dbcInst').innerHTML = `<div class="notice-box cl-alarm">⚠️ <span>SQLCipher could not be installed.</span> <span>On the console:</span> <code>sudo /opt/n8m-groupware/scripts/n8-admin.sh fix-perms</code></div>
                <pre class="mono" style="max-height:220px;overflow:auto;font-size:11px;white-space:pre-wrap">${esc(String(r.message || '').replace(/\x1b\[[0-9;]*m/g, '').split('\n').filter(l => /sqlcipher|SQLCipher|apt|pip|fehl|Fehler|error/i.test(l)).slice(-25).join('\n'))}</pre>`;
            return;
        }
        if (b.dataset.dbcStart !== undefined) { Object.assign(DBC, { step: 1, mode: 'gen', salt: '', fp: '', written: false }); return renderDbcrypt(); }
        if (b.dataset.dbcBack !== undefined) { DBC.step = DBC.step === 1 ? 0 : DBC.step - 1; if (!DBC.step) DBC.salt = ''; return renderDbcrypt(); }
        if (b.dataset.dbcNew !== undefined) { await dbcNewSalt(); return renderDbcrypt(); }
        if (b.dataset.dbcCopy !== undefined) { await navigator.clipboard.writeText(DBC.salt); return toast('Copied'); }
        if (b.dataset.dbcDl !== undefined) return dbcDownload();
        if (b.dataset.dbcEye !== undefined) { const i = $('dbcOwn'); i.type = i.type === 'password' ? 'text' : 'password'; return; }
        if (b.dataset.dbcNext !== undefined) {
            if (DBC.step === 1) { DBC.step = 2; if (DBC.mode === 'gen' && !DBC.salt) await dbcNewSalt(); return renderDbcrypt(); }
            if (DBC.step === 2) {
                if (DBC.mode === 'own') DBC.salt = $('dbcOwn').value;
                b.disabled = true;
                const r = await api('POST', '/api/admin/dbcrypt/check', { salt: DBC.salt });
                DBC.salt = r.salt; DBC.fp = r.fingerprint; DBC.kind = r.kind; DBC.step = 3; return renderDbcrypt();
            }
            if (DBC.step === 3) { if (!DBC.written) return toast('Please confirm that you have written down the salt', true); DBC.step = 4; return renderDbcrypt(); }
            if (DBC.step === 4) { if (dbcNorm($('dbcAgain').value) !== dbcNorm(DBC.salt)) return toast('The salt does not match – check your note', true); DBC.again = $('dbcAgain').value; DBC.step = 5; return renderDbcrypt(); }
        }
        if (b.dataset.dbcGo !== undefined) {
            b.disabled = true;
            await api('POST', '/api/admin/dbcrypt/start', { salt: DBC.salt, confirm: DBC.again });
            DBC.salt = DBC.again = ''; DBC.startedAt = Date.now() / 1000;
            return dbcProgress();
        }
    } catch (err) { b.disabled = false; toast(err.message, true); }
});
// after „Encrypt now“: the dashboard restarts and converts the database – wait for it and show the result
async function dbcProgress() {
    const el = $('admin-dbcrypt'), since = DBC.startedAt || 0;
    if ($('dbcryptBanner')) $('dbcryptBanner').classList.add('hidden');
    const steps = ['The dashboard restarts', 'Encrypting and checking the database', 'The dashboard answers again'];
    const draw = (n, bad) => { el.innerHTML = `<div class="tile dbc-wiz"><h3>🔐 <span>Encrypting the database</span></h3>
        <ul class="n8-steps">${steps.map((s, i) => `<li class="${i < n ? 'done' : i === n ? (bad ? 'bad' : 'run') : ''}">${esc(dbcT(s))}</li>`).join('')}</ul><div id="dbcRes"></div></div>`; };
    draw(0);
    for (let i = 0; i < 90; i++) {
        await new Promise(r => setTimeout(r, 1500));
        let d;
        try { d = await api('GET', '/api/admin/dbcrypt'); } catch (e) { draw(1); continue; }
        if (d.pending) { draw(1); continue; }
        if (d.result && d.result.time >= since - 5) {
            DBC.st = d; draw(3, !d.result.ok);
            $('dbcRes').innerHTML = d.result.ok
                ? `<div class="notice-box">✅ <b>${esc(dbcT(d.result.mode === 'rekey' ? 'New key active' : 'Database encrypted'))}</b> – <span>fingerprint</span> <code>${esc(d.result.fingerprint)}</code>. <span>Keep the salt safe – it is stored nowhere.</span></div>
                   <div class="actions" style="justify-content:flex-start"><button class="btn primary" data-click="showAdmin" data-args="[&quot;dbcrypt&quot;]">OK</button></div>`
                : `<div class="notice-box cl-alarm">⚠️ <b>${esc(d.result.error)}</b> – <span>the database stayed as it was.</span></div><div class="actions" style="justify-content:flex-start"><button class="btn" data-click="showAdmin" data-args="[&quot;dbcrypt&quot;]">◀ Back</button></div>`;
            try { localStorage.setItem('n8m-dbc-seen', String(d.result.time)); } catch (e) { }
            $('dbcryptBanner') && $('dbcryptBanner').classList.add('hidden');
            return;
        }
    }
    $('dbcRes').innerHTML = '<div class="notice-box cl-alarm">⚠️ N8M-Groupware does not answer yet – reload the page in a minute or look at the log (journalctl -u n8m).</div>';
}
