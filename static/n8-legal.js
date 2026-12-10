/*
 * N8 Legal 1.1.0 – Impressum & Datenschutz, shared by the N8schicht web interfaces
 * (adn-frn-server, HBlink4-FreeRadioID, N8 Crosslink, N8-HotSpot, N8-Gateway).
 * The same file is in every repository; change it in one, copy it to the others. Server side: n8_legal.py.
 *
 *   N8Legal.footer(el)              adds „Impressum · Datenschutz“ to a footer (links to /impressum and /datenschutz);
 *                                   done automatically on load for [data-n8legal-footer], footer.site-footer or the first <footer>
 *   N8Legal.view(el, { req, toast }) Admin → 🎨 Darstellung → ⚖️ Impressum & Datenschutz
 *                                    req(method, url, body) → JSON (the page's own fetch with its CSRF header)
 *                                    GET /api/admin/legal · POST /api/admin/legal {data} · POST /api/admin/legal/reset
 *                                    1.1: POST /api/admin/legal/source {mode: portal|local, url} · POST /api/admin/legal/sync
 *                                    (Angaben vom N8-Portal übernehmen – Standard – oder eigene pflegen)
 *   N8Legal.banner(el, { req, onOpen })  hint bar in the admin area while the details are unconfirmed or incomplete
 *   N8Legal.NAV_ITEM                 { id: 'legal', label: '⚖️ Impressum & Datenschutz' } – put it into the group „darstellung“
 */
(function () {
    'use strict';
    if (window.N8Legal) return;
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const card = (title, body, cls) => `<div class="n8-card${cls ? ' ' + cls : ''}"><h3>${title}</h3>${body}</div>`;
    
    // ------------------------------------------------------------ footer links
    function footer(el) {
        if (!el || el.querySelector('.n8legal-links')) return;
        const span = document.createElement('span');
        span.className = 'n8legal-links';
        span.setAttribute('translate', 'no');
        span.innerHTML = '<a href="/impressum">Impressum</a><span class="ft-sep"> · </span><a href="/datenschutz">Datenschutz</a>';
        if (el.children.length) {
            const sep = document.createElement('span'); sep.className = 'ft-sep'; sep.textContent = '·';
            el.appendChild(sep);
        }
        el.appendChild(span);
    }

    // ------------------------------------------------------------ admin hint bar
    async function banner(el, o) {
        if (!el) return;
        let d; try { d = await o.req('GET', '/api/admin/legal'); } catch (e) { el.innerHTML = ''; return; }
        const w = d.warnings || [];
        if (!w.length) { el.innerHTML = ''; el.hidden = true; return; }
        el.hidden = false;
        el.innerHTML = `<div class="n8legal-bar"><span>⚖️</span><div><b>Impressum &amp; Datenschutz prüfen</b>
            <div>${w.map(esc).join('<br>')}</div></div><button type="button" class="n8-btn primary sm">Jetzt prüfen</button></div>`;
        el.querySelector('button').onclick = () => o.onOpen && o.onOpen();
    }

    // ------------------------------------------------------------ admin view
    const F = [
        ['name', 'Name des Betreibers *', 'Vor- und Nachname (oder Name des Vereins/der Firma)'],
        ['org', 'Verein / Club / Firma', 'optional'],
        ['street', 'Straße und Hausnummer', 'ladungsfähige Anschrift – kein Postfach'],
        ['zip_city', 'PLZ und Ort', ''],
        ['country', 'Land', ''],
        ['callsign', 'Rufzeichen', 'optional'],
        ['email', 'E-Mail *', 'z. B. info@example.org'],
        ['phone', 'Telefon', 'optional'],
        ['responsible', 'Verantwortlich nach § 18 Abs. 2 MStV', 'leer = Betreiber mit Anschrift'],
        ['register', 'Register / USt-IdNr.', 'nur falls vorhanden'],
        ['hoster', 'Hosting-Anbieter', 'optional, für die Datenschutzerklärung (z. B. „Hetzner Online GmbH, Gunzenhausen“ oder „eigener Server“)'],
    ];

    async function view(el, o) {
        const req = o.req;
        const toast = (m, bad) => { if (o.toast) o.toast(m, bad); else if (bad) alert(m); };
        const paint = h => { el.innerHTML = h; };
        let d;
        try { d = await req('GET', '/api/admin/legal'); } catch (e) { paint(card('⚖️ Impressum & Datenschutz', `<div class="n8-help">⚠️ ${esc(e.message || e)}</div>`)); return; }
        const v = d.data || {};
        const sy = d.sync || {};
        const ro = !!sy.inherited;                     // vom Portal übernommen: hier nur ansehen
        const when = t => t ? new Date(t * 1000).toLocaleString(window.N8Kit ? N8Kit.locale() : 'de-DE') : '–';
        const host = u => String(u || '').replace(/^https?:\/\//, '');
        const srcState = !sy.available ? '' : sy.mode === 'local'
            ? `<div class="n8legal-src-st">✏️ Dieses System nutzt <b>eigene Angaben</b> – es wird nichts vom Portal übernommen.</div>`
            : sy.self
                ? `<div class="n8legal-ok">🏠 <b>Dieses System ist die Quelle.</b> Andere N8-Systeme übernehmen die Angaben von hier
                    (<code>${esc(host(sy.url))}</code>). Änderungen unten werden beim nächsten Abgleich überall übernommen.</div>`
                : ro
                    ? `<div class="n8legal-ok">🔗 Übernommen von <b>${esc(host(sy.url))}</b>${sy.origin_system ? ' (' + esc(sy.origin_system) + ')' : ''}
                        · geändert ${esc(when(sy.changed))} · zuletzt geprüft ${esc(when(sy.checked))}</div>`
                    : `<div class="n8legal-src-st">⏳ Noch nicht vom Portal übernommen${sy.error ? '' : ' – der erste Abgleich läuft wenige Minuten nach dem Start'}.</div>`;
        const srcCard = !sy.available ? '' : card('🔗 Quelle der Angaben', `<p class="n8-help">Alle N8-Systeme können Impressum und Datenschutz
                vom <b>N8-Portal</b> übernehmen – dann sind die Angaben überall gleich und werden nur am Portal gepflegt. Das System sieht
                stündlich nach; <b>hat sich am Portal nichts geändert, wird nichts übertragen</b>. Die Datenschutzerklärung wird weiter
                passend zu den Funktionen dieses Systems erzeugt.</p>
            <div class="n8legal-modes">
                <label><input type="radio" name="n8lsrc" value="portal" ${sy.mode !== 'local' ? 'checked' : ''}> 🔗 Vom Portal übernehmen (Standard)</label>
                <label><input type="radio" name="n8lsrc" value="local" ${sy.mode === 'local' ? 'checked' : ''}> ✏️ Eigene Angaben</label></div>
            <div class="n8legal-src"><label>Portal<input type="url" data-s="url" value="${esc(sy.url)}" placeholder="${esc(sy.default_url)}" autocomplete="off"></label>
                <button type="button" class="n8-btn primary sm" data-a="src">💾 Speichern</button>
                <button type="button" class="n8-btn sm" data-a="sync" ${sy.mode === 'local' ? 'disabled' : ''}>🔄 Jetzt abgleichen</button></div>
            ${srcState}${sy.error && sy.mode !== 'local' ? `<div class="n8legal-bar">⚠️ <div>${esc(sy.error)}</div></div>` : ''}`);
        const inp = ([k, label, help]) => `<label>${esc(label)}<input type="${k === 'email' ? 'email' : 'text'}" data-k="${k}" value="${esc(v[k])}" maxlength="300" autocomplete="off">${help ? `<small class="n8-dim">${esc(help)}</small>` : ''}</label>`;
        const warn = (d.warnings || []).length
            ? `<div class="n8legal-bar">⚖️ <div>${d.warnings.map(esc).join('<br>')}</div></div>`
            : ro ? `<div class="n8legal-ok">✅ Angaben vom Portal übernommen${v.updated ? ', dort geprüft am ' + when(v.updated) : ''}</div>`
            : `<div class="n8legal-ok">✅ Angaben geprüft${v.updated ? ' am ' + new Date(v.updated * 1000).toLocaleString(window.N8Kit ? N8Kit.locale() : 'de-DE') : ''}</div>`;
        paint(`<div class="n8legal-admin">
            ${card('⚖️ Impressum & Datenschutz', `<p class="n8-help">Jede Installation braucht ein Impressum und eine Datenschutzerklärung mit den Angaben
                ihres <b>Betreibers</b>. Sie stehen öffentlich unter <a href="/impressum" target="_blank">/impressum</a> und
                <a href="/datenschutz" target="_blank">/datenschutz</a> und sind in der Fußzeile jeder Seite verlinkt. Vorbelegt sind die Angaben
                von Die N8schicht – betreibst du dieses System selbst, trage hier deine eigenen ein.</p>${warn}
                <p class="n8-help">ℹ️ Die Texte sind eine Vorlage für private, nicht-kommerzielle Funkprojekte und ersetzen keine Rechtsberatung.</p>`)}
            ${srcCard}
            ${ro ? `<p class="n8-help n8legal-ro">🔒 Die Angaben unten kommen vom Portal und sind hier nur zum Ansehen. Ändern am Portal –
                oder oben „Eigene Angaben“ wählen.</p>` : ''}
            <fieldset class="n8legal-fs" ${ro ? 'disabled' : ''}>
            <div class="n8legal-grid">
                ${card('👤 Betreiber & Anschrift', `<div class="n8-form n8legal-form">${F.slice(0, 6).map(inp).join('')}</div>`)}
                ${card('✉️ Kontakt & Verantwortung', `<div class="n8-form n8legal-form">${F.slice(6).map(inp).join('')}
                    <label class="n8legal-chk"><input type="checkbox" data-k="email_obfuscate" ${v.email_obfuscate ? 'checked' : ''}>
                    E-Mail verschleiert anzeigen (info(at)example.org) – erschwert Spam</label></div>`)}
            </div>
            <div class="n8legal-grid">
                ${card('📄 Impressum – Zusatz', `<p class="n8-help">Erscheint unter dem Impressum. Markdown light: <code># Überschrift</code>, <code>- Liste</code>,
                    <code>**fett**</code>, <code>[Text](https://…)</code>.</p><textarea class="n8legal-ta" data-k="extra" rows="7">${esc(v.extra)}</textarea>`)}
                ${card('🔏 Datenschutzerklärung', `<div class="n8legal-modes">
                    <label><input type="radio" name="n8lpm" value="template" ${v.privacy_mode !== 'custom' ? 'checked' : ''}> Vorlage für ${esc(d.system || 'dieses System')} (empfohlen)</label>
                    <label><input type="radio" name="n8lpm" value="custom" ${v.privacy_mode === 'custom' ? 'checked' : ''}> Eigener Text</label></div>
                    <div data-pm="template"><p class="n8-help">Die Vorlage wird aus deinen Angaben und den Funktionen dieses Systems erzeugt. Ergänzung (erscheint am Ende):</p>
                    <textarea class="n8legal-ta" data-k="privacy_extra" rows="5">${esc(v.privacy_extra)}</textarea></div>
                    <div data-pm="custom"><p class="n8-help">Eigener Text in Markdown light. <button type="button" class="n8-btn sm" data-a="copytpl">📋 Vorlage übernehmen</button></p>
                    <textarea class="n8legal-ta" data-k="privacy_custom" rows="12">${esc(v.privacy_custom)}</textarea></div>`)}
            </div>
            </fieldset>
            <div class="n8-actions">
                ${ro ? '' : '<button type="button" class="n8-btn primary" data-a="save">💾 Speichern &amp; bestätigen</button>'}
                <a class="n8-btn" href="/impressum" target="_blank">👁️ Impressum ansehen</a>
                <a class="n8-btn" href="/datenschutz" target="_blank">👁️ Datenschutz ansehen</a>
                ${ro ? '' : '<button type="button" class="n8-btn ghost" data-a="reset">⟲ Standard</button>'}
            </div></div>`);
        const mode = () => (el.querySelector('input[name=n8lpm]:checked') || {}).value || 'template';
        const showMode = () => el.querySelectorAll('[data-pm]').forEach(x => { x.hidden = x.dataset.pm !== mode(); });
        el.querySelectorAll('input[name=n8lpm]').forEach(r => { r.onchange = showMode; });
        showMode();
        el.querySelector('[data-a=copytpl]').onclick = () => {
            const ta = el.querySelector('[data-k=privacy_custom]');
            if (ta.value.trim() && !confirm('Eigenen Text durch die Vorlage ersetzen?')) return;
            ta.value = d.template || '';
        };
        const srcBtn = el.querySelector('[data-a=src]');
        if (srcBtn) srcBtn.onclick = async e => {
            const mode = (el.querySelector('input[name=n8lsrc]:checked') || {}).value || 'portal';
            if (mode === 'local' && sy.mode !== 'local' && !confirm('Eigene Angaben pflegen? Änderungen am Portal werden dann nicht mehr übernommen.')) return;
            e.target.disabled = true;
            try {
                const r = await req('POST', '/api/admin/legal/source', { mode, url: el.querySelector('[data-s=url]').value });
                const res = (r.last || {}).result;
                toast(res === 'error' ? '⚠️ ' + (r.last.error || 'Abgleich fehlgeschlagen') : mode === 'local' ? '✏️ Eigene Angaben' :
                    res === 'self' ? '🏠 Dieses System ist die Quelle' : res === 'kept_local' ? '✏️ Eigene Angaben bleiben (weichen vom Portal ab)' : '🔗 Angaben vom Portal übernommen', res === 'error');
                if (o.onChange) o.onChange(); view(el, o);
            } catch (x) { e.target.disabled = false; toast('⚠️ ' + (x.message || x), true); }
        };
        const syncBtn = el.querySelector('[data-a=sync]');
        if (syncBtn) syncBtn.onclick = async e => {
            e.target.disabled = true;
            try {
                const r = await req('POST', '/api/admin/legal/sync', {});
                const res = (r.last || {}).result;
                toast({ updated: '🔗 Neue Angaben vom Portal übernommen', unchanged: '✅ Am Portal hat sich nichts geändert – nichts übertragen',
                    self: '🏠 Dieses System ist die Quelle', kept_local: '✏️ Eigene Angaben bleiben', local: '✏️ Eigene Angaben' }[res]
                    || '⚠️ ' + ((r.last || {}).error || 'Abgleich fehlgeschlagen'), res === 'error');
                if (o.onChange) o.onChange(); view(el, o);
            } catch (x) { e.target.disabled = false; toast('⚠️ ' + (x.message || x), true); }
        };
        const saveBtn = el.querySelector('[data-a=save]');
        if (saveBtn) saveBtn.onclick = async e => {
            const data = { privacy_mode: mode() };
            el.querySelectorAll('[data-k]').forEach(i => { data[i.dataset.k] = i.type === 'checkbox' ? i.checked : i.value; });
            e.target.disabled = true;
            try { await req('POST', '/api/admin/legal', { data }); toast('✅ Impressum & Datenschutz gespeichert'); if (o.onChange) o.onChange(); view(el, o); }
            catch (x) { e.target.disabled = false; toast('⚠️ ' + (x.message || x), true); }
        };
        const resetBtn = el.querySelector('[data-a=reset]');
        if (resetBtn) resetBtn.onclick = async () => {
            if (!confirm('Alle Angaben auf die Vorgaben (Die N8schicht) zurücksetzen?')) return;
            try { await req('POST', '/api/admin/legal/reset', {}); toast('⟲ Zurückgesetzt'); if (o.onChange) o.onChange(); view(el, o); }
            catch (x) { toast('⚠️ ' + (x.message || x), true); }
        };
    }

    // ------------------------------------------------------------ styles (kept here so the kit CSS stays untouched)
    const css = `.n8legal-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:14px;align-items:stretch}
.n8legal-admin>.n8-actions{margin-top:14px;display:flex;gap:8px;flex-wrap:wrap}
@media (max-width:900px){.n8legal-grid{grid-template-columns:1fr}}
.n8legal-form{margin-top:4px}.n8legal-form small{font-weight:400;font-size:11.5px;opacity:.8}
.n8legal-chk{grid-column:1/-1;flex-direction:row!important;align-items:center;gap:8px!important}
.n8legal-ta{box-sizing:border-box;width:100%;flex:1;min-height:110px;padding:9px 11px;border-radius:10px;font:inherit;font-size:13px;line-height:1.45;resize:vertical;
 color:var(--text,#f5f7fb);background:rgba(0,0,0,.22);border:1px solid var(--glass-border,rgba(255,255,255,.14))}
html[data-theme-mode=light] .n8legal-ta{background:rgba(255,255,255,.85)}
.n8legal-ta:focus{outline:none;border-color:var(--accent,#5ac8fa)}
.n8legal-modes{display:flex;gap:16px;flex-wrap:wrap;margin:2px 0 8px;font-size:13px}
.n8legal-modes label{display:flex;gap:6px;align-items:center;cursor:pointer}
[data-pm]{display:flex;flex-direction:column;flex:1}[data-pm][hidden]{display:none}
.n8legal-bar{display:flex;gap:10px;align-items:center;padding:10px 14px;border-radius:14px;font-size:13px;line-height:1.45;margin:6px 0;
 background:rgba(255,159,10,.14);border:1px solid rgba(255,159,10,.45)}
.n8legal-bar>div{flex:1}.n8legal-ok{padding:8px 12px;border-radius:12px;font-size:13px;background:rgba(48,209,88,.13);border:1px solid rgba(48,209,88,.4);margin:6px 0}
.n8legal-links a{color:inherit}
#legalBanner{margin:10px 0 0}
.n8legal-admin>.n8-card+.n8-card{margin-top:14px}
.n8legal-fs{border:0;margin:0;padding:0;min-width:0}.n8legal-fs[disabled]{opacity:.72}
.n8legal-src{display:flex;gap:8px;align-items:flex-end;flex-wrap:wrap;margin:4px 0 8px}
.n8legal-src label{display:flex;flex-direction:column;gap:4px;flex:1;min-width:220px;font-size:12.5px;font-weight:600}
.n8legal-src input{box-sizing:border-box;width:100%;padding:8px 10px;border-radius:10px;font:inherit;font-size:13px;color:var(--text,#f5f7fb);
 background:rgba(0,0,0,.22);border:1px solid var(--glass-border,rgba(255,255,255,.14))}
html[data-theme-mode=light] .n8legal-src input{background:rgba(255,255,255,.85)}
.n8legal-src-st{padding:8px 12px;border-radius:12px;font-size:13px;background:rgba(90,200,250,.10);border:1px solid rgba(90,200,250,.35);margin:6px 0}
.n8legal-ro{margin:14px 0 0}`;
    const st = document.createElement('style'); st.textContent = css; (document.head || document.documentElement).appendChild(st);

    const auto = () => footer(document.querySelector('[data-n8legal-footer]') || document.querySelector('footer.site-footer, .site-footer') || document.querySelector('footer'));
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', auto); else auto();

    window.N8Legal = { footer, view, banner, NAV_ITEM: { id: 'legal', label: '⚖️ Impressum & Datenschutz' }, version: '1.1.0' };
})();
