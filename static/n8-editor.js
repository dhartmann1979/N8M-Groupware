/* N8 Editor (2.38) – the rich-text editor of the webmail and the author system (news), the same in both.
 *   N8Editor.create(host, { html, upload(file) → Promise<{src, alt}>, minHeight, onChange, placeholder })
 *     → { el, html(), text(), setHtml(h), insertHtml(h), focus() }
 * Toolbar: font, size, bold, italic, underline, strike-through, colour, highlight, align left/centre/right/justify, lists,
 * indent, quote, link, picture, line, remove formatting, undo/redo. Pictures: paste (Ctrl+V), drag & drop or the button –
 * upload() stores them (news: on the server, webmail: inline). A click on a picture shows size and position;
 * 2.49: also caption (<figure class="n8-fig">), gallery of the pictures next to it (<div class="n8-gallery">), full width, shadow/round/frame.
 * Right click: N8Ctx menu with cut/copy/paste and the formats. Paste of HTML is cleaned (the server cleans again).
 * N8Ctx.show(x, y, items) – the context menu, also used by the webmail list: items [{icon, label, action, sub:[…], sep, disabled}]. */
(function () {
    'use strict';
    const T = s => (window.N8Kit && N8Kit.i18n ? N8Kit.i18n.t(s) : s);
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const FONTS = [['', 'Font'], ['Arial, Helvetica, sans-serif', 'Arial'], ['Verdana, Geneva, sans-serif', 'Verdana'], ['Tahoma, sans-serif', 'Tahoma'],
        ['"Trebuchet MS", sans-serif', 'Trebuchet MS'], ['Georgia, serif', 'Georgia'], ['"Times New Roman", Times, serif', 'Times New Roman'],
        ['Garamond, serif', 'Garamond'], ['"Courier New", Courier, monospace', 'Courier New'], ['"Comic Sans MS", cursive', 'Comic Sans MS'],
        ['Impact, sans-serif', 'Impact']];
    const SIZES = ['', '10px', '11px', '12px', '13px', '14px', '16px', '18px', '20px', '24px', '28px', '32px', '40px', '48px'];
    const ALLOWED = new Set(['P', 'DIV', 'SPAN', 'BR', 'B', 'STRONG', 'I', 'EM', 'U', 'S', 'STRIKE', 'DEL', 'SUB', 'SUP', 'FONT', 'UL', 'OL', 'LI',
        'BLOCKQUOTE', 'H1', 'H2', 'H3', 'H4', 'HR', 'A', 'IMG', 'TABLE', 'THEAD', 'TBODY', 'TR', 'TD', 'TH', 'PRE', 'CODE', 'FIGURE', 'FIGCAPTION', 'MARK', 'SMALL']);
    const STYLES = ['font-family', 'font-size', 'font-weight', 'font-style', 'text-decoration', 'text-decoration-line', 'color', 'background-color',
        'text-align', 'margin-left', 'padding-left', 'width', 'max-width', 'float', 'line-height', 'display', 'margin', 'vertical-align', 'height'];

    // ------------------------------------------------------------ context menu
    let ctxEl = null;
    function ctxClose() { if (ctxEl) { ctxEl.remove(); ctxEl = null; } document.removeEventListener('mousedown', outside, true); document.removeEventListener('keydown', key, true); }
    function outside(e) { if (ctxEl && !ctxEl.contains(e.target)) ctxClose(); }
    function key(e) { if (e.key === 'Escape') ctxClose(); }
    function ctxShow(x, y, items) {
        ctxClose();
        const build = list => `<div class="n8ctx-m">${list.filter(Boolean).filter(i => !i.hidden).map((i, n) => i.sep ? '<hr>' :
            `<button type="button" class="n8ctx-i${i.sub ? ' has-sub' : ''}" data-n="${n}" ${i.disabled ? 'disabled' : ''}><span class="ic">${i.icon || ''}</span><span>${esc(T(i.label))}</span>${i.key ? `<kbd>${esc(i.key)}</kbd>` : ''}${i.sub ? '<span class="car">›</span>' : ''}</button>`).join('')}</div>`;
        const flat = items.filter(Boolean).filter(i => !i.hidden);
        ctxEl = document.createElement('div');
        ctxEl.className = 'n8ctx';
        ctxEl.innerHTML = build(flat);
        document.body.appendChild(ctxEl);
        const r = ctxEl.getBoundingClientRect();
        ctxEl.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 6)) + 'px';
        ctxEl.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 6)) + 'px';
        ctxEl.firstChild.__items = flat;
        ctxEl.addEventListener('click', e => {
            const b = e.target.closest('.n8ctx-i'); if (!b) return;
            const it = (b.closest('.n8ctx-m').__items || [])[+b.dataset.n];
            if (!it || it.sub || it.disabled) return;
            ctxClose(); it.action && it.action();
        });
        const drop = m => ctxEl.querySelectorAll('.n8ctx-m.sub').forEach(x => { if (x.__pm === m) { drop(x); x.remove(); } });
        ctxEl.addEventListener('mouseover', e => {
            const b = e.target.closest('.n8ctx-i'); if (!b) return;
            const m = b.closest('.n8ctx-m'), it = (m.__items || [])[+b.dataset.n];
            if (m.__open === b) return;
            drop(m); m.__open = null;
            if (!it || !it.sub) return;
            const sm = document.createElement('div');
            sm.innerHTML = build(it.sub); const subm = sm.firstChild;
            subm.classList.add('sub'); subm.__items = it.sub.filter(Boolean).filter(i => !i.hidden); subm.__pm = m; m.__open = b;
            ctxEl.appendChild(subm);
            const br = b.getBoundingClientRect(), sr = subm.getBoundingClientRect(), cr = ctxEl.getBoundingClientRect();
            let left = br.right - cr.left - 2; if (br.right + sr.width > innerWidth) left = br.left - cr.left - sr.width + 2;
            subm.style.left = left + 'px'; subm.style.top = Math.max(-cr.top + 4, Math.min(br.top - cr.top - 4, innerHeight - cr.top - sr.height - 6)) + 'px';
        });
        setTimeout(() => { document.addEventListener('mousedown', outside, true); document.addEventListener('keydown', key, true); }, 0);
    }

    // ------------------------------------------------------------ cleaning pasted HTML (the server cleans again)
    function cleanNode(node, imgOk) {
        [...node.childNodes].forEach(n => {
            if (n.nodeType === 8) { n.remove(); return; }
            if (n.nodeType !== 1) return;
            const tag = n.tagName;
            if (['SCRIPT', 'STYLE', 'META', 'LINK', 'TITLE', 'IFRAME', 'OBJECT', 'EMBED', 'FORM', 'SVG', 'XML', 'O:P'].includes(tag)) { n.remove(); return; }
            cleanNode(n, imgOk);
            if (!ALLOWED.has(tag)) { n.replaceWith(...n.childNodes); return; }
            [...n.attributes].forEach(a => {
                const k = a.name.toLowerCase();
                if (k === 'style') {
                    const keep = STYLES.map(p => n.style.getPropertyValue(p) ? `${p}: ${n.style.getPropertyValue(p)}` : '').filter(Boolean).join('; ');
                    keep && !/url\(|expression/i.test(keep) ? n.setAttribute('style', keep) : n.removeAttribute('style');
                } else if (k === 'href' && tag === 'A') { if (!/^(https?:|mailto:)/i.test(a.value)) n.removeAttribute('href'); }
                else if (k === 'src' && tag === 'IMG') { if (!imgOk(a.value)) n.remove(); }
                else if (!['alt', 'title', 'colspan', 'rowspan', 'face', 'size', 'color', 'align', 'class', 'data-wrap', 'data-gap'].includes(k)) n.removeAttribute(a.name);
            });
        });
        return node;
    }

    // ------------------------------------------------------------ the editor
    function create(host, opts) {
        opts = opts || {};
        const imgOk = opts.imgOk || (s => /^(data:image\/(png|jpe?g|gif|webp);|\/api\/)/i.test(s));
        host.classList.add('n8ed');
        host.innerHTML = `<div class="n8ed-tb">
            <select data-c="font" title="${esc(T('Font'))}">${FONTS.map(([v, l]) => `<option value="${esc(v)}">${esc(T(l))}</option>`).join('')}</select>
            <select data-c="size" title="${esc(T('Size'))}">${SIZES.map(v => `<option value="${v}">${v ? v.replace('px', '') : esc(T('Size'))}</option>`).join('')}</select>
            <span class="sep"></span>
            <button type="button" data-c="bold" title="${esc(T('Bold'))} (Ctrl+B)"><b>B</b></button><button type="button" data-c="italic" title="${esc(T('Italic'))} (Ctrl+I)"><i>I</i></button>
            <button type="button" data-c="underline" title="${esc(T('Underline'))} (Ctrl+U)"><u>U</u></button><button type="button" data-c="strikeThrough" title="${esc(T('Strike-through'))}"><s>S</s></button>
            <label class="n8ed-col" title="${esc(T('Text colour'))}">A<input type="color" data-c="foreColor" value="#e8b931"></label>
            <label class="n8ed-col hl" title="${esc(T('Highlight'))}">🖍<input type="color" data-c="hiliteColor" value="#fff59d"></label>
            <span class="sep"></span>
            <button type="button" data-c="justifyLeft" title="${esc(T('Align left'))}">⯇</button><button type="button" data-c="justifyCenter" title="${esc(T('Centre'))}">≡</button>
            <button type="button" data-c="justifyRight" title="${esc(T('Align right'))}">⯈</button><button type="button" data-c="justifyFull" title="${esc(T('Justify'))}">☰</button>
            <span class="sep"></span>
            <button type="button" data-c="insertUnorderedList" title="${esc(T('List'))}">•</button><button type="button" data-c="insertOrderedList" title="${esc(T('Numbered list'))}">1.</button>
            <button type="button" data-c="outdent" title="${esc(T('Indent less'))}">⇤</button><button type="button" data-c="indent" title="${esc(T('Indent more'))}">⇥</button>
            <button type="button" data-c="quote" title="${esc(T('Quote'))}">❝</button><button type="button" data-c="h2" title="${esc(T('Heading'))}">H</button>
            <span class="sep"></span>
            <button type="button" data-c="link" title="${esc(T('Link'))}">🔗</button>${opts.upload ? `<label class="n8ed-btn" title="${esc(T('Picture'))}">🖼️<input type="file" accept="image/*" multiple hidden data-c="img"></label>` : ''}${opts.gallery ? `<button type="button" data-c="gallery" title="${esc(T('Choose from the gallery'))}">🗂️</button>` : ''}
            <button type="button" data-c="insertHorizontalRule" title="${esc(T('Line'))}">―</button><button type="button" data-c="removeFormat" title="${esc(T('Remove formatting'))}">⌫</button>
            <span class="sep"></span><button type="button" data-c="undo" title="${esc(T('Undo'))}">↶</button><button type="button" data-c="redo" title="${esc(T('Redo'))}">↷</button>
            ${opts.extra || ''}</div>
            <div class="n8ed-area" contenteditable="true" spellcheck="true" translate="no" data-ph="${esc(opts.placeholder || '')}" style="min-height:${opts.minHeight || 260}px"></div>
            <div class="n8ed-imgbar" hidden></div>`;
        const tb = host.querySelector('.n8ed-tb'), area = host.querySelector('.n8ed-area'), ibar = host.querySelector('.n8ed-imgbar');
        area.innerHTML = opts.html || '';
        try { document.execCommand('styleWithCSS', false, true); document.execCommand('defaultParagraphSeparator', false, 'div'); } catch (e) { }
        let saved = null;
        const save = () => { const s = getSelection(); if (s.rangeCount && area.contains(s.anchorNode)) saved = s.getRangeAt(0).cloneRange(); };
        const restore = () => { area.focus(); if (saved) { const s = getSelection(); s.removeAllRanges(); s.addRange(saved); } };
        const changed = () => { opts.onChange && opts.onChange(); };
        const cmd = (c, v) => { restore(); document.execCommand(c, false, v); save(); changed(); };
        // font size in px: browsers only know 1–7 – mark with 7 and turn it into px
        const fontSize = px => {
            restore(); document.execCommand('fontSize', false, '7');
            area.querySelectorAll('font[size="7"]').forEach(f => { const s = document.createElement('span'); s.style.fontSize = px; s.append(...f.childNodes); f.replaceWith(s); });
            area.querySelectorAll('span').forEach(s => { if (s.style.fontSize === 'xxx-large' || s.style.fontSize === '-webkit-xxx-large') s.style.fontSize = px; });
            save(); changed();
        };
        const insertHtml = h => { restore(); document.execCommand('insertHTML', false, h); save(); changed(); };
        const link = () => { save(); const u = prompt(T('Link address (https://…)'), 'https://'); if (u && /^(https?:|mailto:)/i.test(u.trim())) cmd('createLink', u.trim()); };
        const quote = () => cmd('formatBlock', 'blockquote');
        const heading = () => cmd('formatBlock', 'h3');
        const addImages = async files => {
            if (!opts.upload) return;
            for (const f of [...files].filter(f => /^image\//.test(f.type))) {
                try { const r = await opts.upload(f); insertHtml(`<img src="${esc(r.src)}" alt="${esc(r.alt || '')}" style="max-width: 100%">`); }
                catch (e) { (window.toast || alert)(`${f.name}: ${e.message}`, true); }
            }
        };
        // 🗂️ gallery (2.39): opts.gallery() → {src, alt} – a picture, icon or logo of the authoring system
        const fromGallery = async () => {
            save();
            try { const r = await opts.gallery(); if (r && r.src) insertHtml(`<img src="${esc(r.src)}" alt="${esc(r.alt || '')}" style="max-width: 100%">`); }
            catch (e) { (window.toast || alert)(e.message, true); }
        };
        const run = c => ({ link, quote, h2: heading, gallery: fromGallery }[c] ? { link, quote, h2: heading, gallery: fromGallery }[c]() : cmd(c));
        tb.addEventListener('mousedown', e => { if (e.target.closest('button')) e.preventDefault(); });
        tb.addEventListener('click', e => { const b = e.target.closest('button[data-c]'); if (b) run(b.dataset.c); });
        tb.addEventListener('change', e => {
            const c = e.target.dataset.c;
            if (c === 'font' && e.target.value) cmd('fontName', e.target.value);
            if (c === 'size' && e.target.value) fontSize(e.target.value);
            if (c === 'foreColor' || c === 'hiliteColor') cmd(c, e.target.value);
            if (c === 'img') { addImages(e.target.files); e.target.value = ''; }
            if (e.target.tagName === 'SELECT') e.target.selectedIndex = 0;
        });
        tb.addEventListener('focusin', save, true);
        area.addEventListener('keyup', save); area.addEventListener('mouseup', save); area.addEventListener('input', changed);
        // paste: pictures are uploaded, HTML is cleaned, everything else as text
        area.addEventListener('paste', e => {
            const cd = e.clipboardData; if (!cd) return;
            const files = [...cd.files || []].filter(f => /^image\//.test(f.type));
            if (files.length) { e.preventDefault(); save(); addImages(files); return; }
            const h = cd.getData('text/html');
            if (h) {
                e.preventDefault();
                const d = document.createElement('div'); d.innerHTML = h.replace(/<!--[\s\S]*?-->/g, '');
                insertHtml(cleanNode(d, imgOk).innerHTML);
            }
        });
        area.addEventListener('dragover', e => { if ([...(e.dataTransfer.types || [])].includes('Files')) { e.preventDefault(); host.classList.add('drag'); } });
        area.addEventListener('dragleave', () => host.classList.remove('drag'));
        area.addEventListener('drop', e => {
            host.classList.remove('drag');
            if (!e.dataTransfer.files.length) return;
            e.preventDefault();
            const r = document.caretRangeFromPoint ? document.caretRangeFromPoint(e.clientX, e.clientY) : null;
            if (r) { const s = getSelection(); s.removeAllRanges(); s.addRange(r); save(); }
            addImages(e.dataTransfer.files);
        });
        // pictures: free size (slider or the handle at the corner), position and how the text runs around, with a free gap
        let curImg = null;
        const handle = document.createElement('div'); handle.className = 'n8ed-handle'; handle.hidden = true; host.appendChild(handle);
        // 2.49: a picture can stand in a frame with caption (<figure class="n8-fig">) or in a gallery (<div class="n8-gallery">) –
        // size and position then belong to the frame or the whole gallery
        const box = img => (img.closest && (img.closest('.n8-gallery') || img.closest('figure.n8-fig'))) || img;
        const modeOf = img0 => { const img = box(img0); return img.dataset.wrap || (img.style.float === 'left' ? 'left' : img.style.float === 'right' ? 'right' : img.style.display === 'block' ? 'center' : 'inline'); };
        const gapOf = img => parseInt(box(img).dataset.gap || '12', 10);
        const apply = (img0, mode, gap) => {
            const img = box(img0);
            img.dataset.wrap = mode; img.dataset.gap = gap;
            const g = gap + 'px', st = img.style;
            st.float = ''; st.display = ''; st.margin = ''; st.verticalAlign = '';
            if (mode === 'wide') { st.display = 'block'; st.margin = `${g} 0`; st.width = '100%'; return; }
            if (mode === 'left') { st.float = 'left'; st.margin = `4px ${g} ${g} 0`; }                       // picture left, text right of it
            else if (mode === 'right') { st.float = 'right'; st.margin = `4px 0 ${g} ${g}`; }                // picture right, text left of it
            else if (mode === 'center') { st.display = 'block'; st.margin = `${g} auto`; }                   // own line, text above and below
            else if (mode === 'blockleft') { st.display = 'block'; st.margin = `${g} auto ${g} 0`; }
            else if (mode === 'blockright') { st.display = 'block'; st.margin = `${g} 0 ${g} auto`; }
            else { st.verticalAlign = 'middle'; st.margin = `0 ${Math.round(gap / 3)}px`; }                  // in the line of text
        };
        const imgSet = (w, mode, gap) => {
            if (!curImg) return;
            const b = box(curImg);
            if (w) { b.style.width = w; b.style.maxWidth = '100%'; if (b === curImg) b.style.height = 'auto'; b.removeAttribute('width'); b.removeAttribute('height'); }
            if (mode || gap != null) apply(curImg, mode || modeOf(curImg), gap != null ? gap : gapOf(curImg));
            changed(); showBar(curImg, true);
        };
        const MODES = [['left', '◧', 'Left, text right of it'], ['right', '◨', 'Right, text left of it'], ['blockleft', '⬒', 'Own line, left – text above and below'],
            ['center', '▣', 'Own line, centred – text above and below'], ['blockright', '⬓', 'Own line, right – text above and below'], ['wide', '⬛', 'Full width'],
            ['inline', '¶', 'In the line of text']];
        const LOOKS = [['shadow', '🌑', 'Shadow'], ['round', '◯', 'Round corners'], ['frame', '▢', 'Frame']];
        // caption: <img> ⇄ <figure class="n8-fig"><img><figcaption>
        const moveLayout = (from, to) => {
            ['float', 'display', 'margin', 'width', 'maxWidth', 'verticalAlign'].forEach(k => { to.style[k] = from.style[k]; from.style[k] = ''; });
            if (from.dataset.wrap) { to.dataset.wrap = from.dataset.wrap; delete from.dataset.wrap; }
            if (from.dataset.gap) { to.dataset.gap = from.dataset.gap; delete from.dataset.gap; }
            LOOKS.forEach(([k]) => { if (from.classList.contains('n8-' + k)) { from.classList.remove('n8-' + k); to.classList.add('n8-' + k); } });
            if (!from.getAttribute('class')) from.removeAttribute('class');
        };
        const toggleCaption = img => {
            const fig = img.closest('figure.n8-fig');
            if (fig && !img.closest('.n8-gallery')) {                                       // remove the caption
                moveLayout(fig, img); img.style.height = 'auto'; fig.replaceWith(img); return img;
            }
            if (fig) { if (!fig.querySelector('figcaption')) { const c = document.createElement('figcaption'); c.textContent = T('Caption'); fig.appendChild(c); } else fig.querySelector('figcaption').remove(); return img; }
            const f = document.createElement('figure'); f.className = 'n8-fig';
            if (!img.closest('.n8-gallery')) { moveLayout(img, f); if (!f.style.width) f.style.width = img.style.width || '60%'; if (!f.dataset.wrap) { f.dataset.wrap = 'center'; f.style.display = 'block'; f.style.margin = '12px auto'; } }
            const p = img.parentElement;
            img.replaceWith(f); f.appendChild(img); img.style.width = '100%'; img.style.height = 'auto';
            const c = document.createElement('figcaption'); c.textContent = T('Caption'); f.appendChild(c);
            if (p && p !== area && p.tagName === 'P' && !p.textContent.trim() && p.querySelectorAll('img').length === 1) p.replaceWith(f);
            return img;
        };
        // gallery: this picture and the pictures right next to it (same paragraph or the picture-only paragraphs around) in a grid
        const unit = img => img.closest('figure.n8-fig') || img;
        const onlyPics = el => el && el.nodeType === 1 && ['P', 'DIV', 'FIGURE'].includes(el.tagName) && !el.classList.contains('n8-gallery') && !el.textContent.replace(/\s/g, '').length && el.querySelector('img')
            || (el && el.tagName === 'FIGURE' && el.classList.contains('n8-fig'));
        const makeGallery = img => {
            const u = unit(img), blk = u.parentElement === area ? u : u.parentElement;
            let blocks = [blk];
            if (onlyPics(blk)) {
                for (let p = blk.previousElementSibling; onlyPics(p); p = p.previousElementSibling) blocks.unshift(p);
                for (let n = blk.nextElementSibling; onlyPics(n); n = n.nextElementSibling) blocks.push(n);
            }
            let units = onlyPics(blk) ? blocks.flatMap(b => b.matches('figure.n8-fig') ? [b] : [...b.querySelectorAll('img')].map(unit).filter((x, i, a) => a.indexOf(x) === i))
                : [...blk.children].filter(x => x === u || x.tagName === 'IMG' || x.matches('figure.n8-fig'));
            if (units.length < 2) { (window.toast || alert)(T('Put a second picture right next to it first (same line or the line below).'), true); return; }
            units = units.slice(0, 12);
            const g = document.createElement('div');
            g.className = `n8-gallery n${Math.min(units.length, 4)}`; g.dataset.wrap = 'wide'; g.dataset.gap = '12'; g.style.display = 'block'; g.style.width = '100%'; g.style.margin = '12px 0';
            (onlyPics(blk) ? blocks[0] : blk)[onlyPics(blk) ? 'before' : 'after'](g);
            units.forEach(x => {
                const im = x.tagName === 'IMG' ? x : x.querySelector('img');
                ['float', 'display', 'margin', 'width', 'maxWidth', 'verticalAlign'].forEach(k => { x.style[k] = ''; if (im) im.style[k] = ''; });
                delete x.dataset.wrap; delete x.dataset.gap; g.appendChild(x);
            });
            if (onlyPics(blk)) blocks.forEach(b => { if (b !== g && !b.querySelector('img')) b.remove(); });
            return units[0].tagName === 'IMG' ? units[0] : units[0].querySelector('img');
        };
        const dissolveGallery = img => {
            const g = img.closest('.n8-gallery'); if (!g) return img;
            const items = [...g.children].filter(x => x.tagName === 'IMG' || x.matches('figure.n8-fig'));
            items.forEach(x => { x.style.display = 'block'; x.style.width = '70%'; x.style.margin = '12px auto'; x.dataset.wrap = 'center'; x.dataset.gap = '12'; if (x.tagName === 'IMG') x.style.height = 'auto'; });
            g.replaceWith(...items);
            return img;
        };
        const place = img => {
            const r = box(img).getBoundingClientRect(), hr = host.getBoundingClientRect();
            ibar.style.left = Math.max(0, Math.min(r.left - hr.left, hr.width - (ibar.offsetWidth || 460) - 4)) + 'px';
            ibar.style.top = Math.max(0, r.top - hr.top - 76) + 'px';
            handle.hidden = false; handle.style.left = (r.right - hr.left - 7) + 'px'; handle.style.top = (r.bottom - hr.top - 7) + 'px';
        };
        const showBar = (img, keep) => {
            curImg = img;
            const bx = box(img), gal = img.closest('.n8-gallery');
            const w = Math.round(parseFloat(bx.style.width) || bx.getBoundingClientRect().width / area.clientWidth * 100), m = modeOf(img);
            if (!keep || ibar.hidden) {
                ibar.innerHTML = `<div class="r"><span title="${esc(T('Size'))}">↔</span><input type="range" min="5" max="100" value="${w}" data-k="w"><b data-v="w">${w}%</b>
                    <span class="sep"></span><span title="${esc(T('Gap to the text'))}">⟷</span><input type="range" min="0" max="48" value="${gapOf(img)}" data-k="g"><b data-v="g">${gapOf(img)} px</b></div>
                    <div class="r">${MODES.map(([k, ic, t]) => `<button type="button" data-m="${k}" title="${esc(T(t))}">${ic}</button>`).join('')}
                    <span class="sep"></span>${['25', '50', '75', '100'].map(x => `<button type="button" data-w="${x}%">${x}%</button>`).join('')}
                    <span class="sep"></span><button type="button" data-x="1" title="${esc(T('Remove'))}">🗑</button></div>
                    <div class="r"><button type="button" data-cap="1" title="${esc(T('Caption'))}">📝</button><button type="button" data-gal="1" title="${esc(T(gal ? 'Dissolve the gallery' : 'Gallery with the pictures next to it'))}">${gal ? '⊟' : '▦'}</button>
                    ${gal ? [2, 3, 4].map(n => `<button type="button" data-cols="${n}" title="${esc(T('Columns'))}">${n}▥</button>`).join('') : ''}
                    <span class="sep"></span>${LOOKS.map(([k, ic, t]) => `<button type="button" data-look="${k}" title="${esc(T(t))}">${ic}</button>`).join('')}</div>`;
            }
            ibar.hidden = false;
            ibar.querySelectorAll('[data-m]').forEach(b => b.classList.toggle('on', b.dataset.m === m));
            ibar.querySelectorAll('[data-look]').forEach(b => b.classList.toggle('on', bx.classList.contains('n8-' + b.dataset.look)));
            ibar.querySelectorAll('[data-cols]').forEach(b => b.classList.toggle('on', !!gal && gal.classList.contains('n' + b.dataset.cols)));
            const cb = ibar.querySelector('[data-cap]'); if (cb) cb.classList.toggle('on', !!(img.closest('figure.n8-fig') && img.closest('figure.n8-fig').querySelector('figcaption')));
            const vw = ibar.querySelector('[data-v="w"]'); if (vw) vw.textContent = Math.round(parseFloat(bx.style.width) || w) + '%';
            place(img);
        };
        const hideBar = () => { ibar.hidden = true; handle.hidden = true; curImg = null; };
        ibar.addEventListener('mousedown', e => { if (e.target.tagName !== 'INPUT') e.preventDefault(); });
        ibar.addEventListener('input', e => {
            if (!curImg) return;
            if (e.target.dataset.k === 'w') { const b = box(curImg); b.style.width = e.target.value + '%'; b.style.maxWidth = '100%'; if (b === curImg) b.style.height = 'auto'; ibar.querySelector('[data-v="w"]').textContent = e.target.value + '%'; }
            if (e.target.dataset.k === 'g') { apply(curImg, modeOf(curImg), +e.target.value); ibar.querySelector('[data-v="g"]').textContent = e.target.value + ' px'; }
            place(curImg); changed();
        });
        ibar.addEventListener('click', e => {
            const b = e.target.closest('button'); if (!b || !curImg) return;
            if (b.dataset.w) { imgSet(b.dataset.w); ibar.querySelector('[data-k="w"]').value = parseInt(b.dataset.w, 10); }
            else if (b.dataset.m) imgSet(null, b.dataset.m);
            else if (b.dataset.x) { curImg.remove(); hideBar(); changed(); }
            else if (b.dataset.look) { box(curImg).classList.toggle('n8-' + b.dataset.look); changed(); showBar(curImg, true); }
            else if (b.dataset.cols) { const g = curImg.closest('.n8-gallery'); if (g) { g.classList.remove('n2', 'n3', 'n4'); g.classList.add('n' + b.dataset.cols); changed(); showBar(curImg, true); } }
            else if (b.dataset.cap || b.dataset.gal) {
                const img = b.dataset.cap ? toggleCaption(curImg) : curImg.closest('.n8-gallery') ? dissolveGallery(curImg) : makeGallery(curImg);
                changed(); if (img && img.isConnected) { ibar.hidden = true; showBar(img); } else hideBar();
            }
        });
        // drag the corner: free size
        handle.addEventListener('mousedown', e => {
            if (!curImg) return;
            e.preventDefault();
            const img = curImg, bx = box(img), x0 = e.clientX, w0 = bx.getBoundingClientRect().width, aw = area.clientWidth;
            const mv = ev => { const pct = Math.max(5, Math.min(100, (w0 + ev.clientX - x0) / aw * 100)); bx.style.width = pct.toFixed(1) + '%'; if (bx === img) img.style.height = 'auto'; bx.style.maxWidth = '100%'; showBar(img, true); const r = ibar.querySelector('[data-k="w"]'); if (r) r.value = Math.round(pct); };
            const up = () => { removeEventListener('mousemove', mv); removeEventListener('mouseup', up); changed(); };
            addEventListener('mousemove', mv); addEventListener('mouseup', up);
        });
        area.addEventListener('click', e => { if (e.target.tagName === 'IMG') showBar(e.target); else hideBar(); });
        area.addEventListener('scroll', () => curImg && place(curImg));
        area.addEventListener('dragstart', () => hideBar());           // moving a picture: drag it to another place in the text
        new ResizeObserver(() => curImg && curImg.isConnected && place(curImg)).observe(area);
        // right click
        area.addEventListener('contextmenu', e => {
            e.preventDefault(); save();
            const img = e.target.tagName === 'IMG' ? e.target : null;
            if (img) showBar(img);
            const hasSel = !getSelection().isCollapsed;
            ctxShow(e.clientX, e.clientY, [
                { icon: '✂️', label: 'Cut', key: 'Ctrl+X', disabled: !hasSel, action: () => cmd('cut') },
                { icon: '📋', label: 'Copy', key: 'Ctrl+C', disabled: !hasSel, action: () => cmd('copy') },
                { icon: '📥', label: 'Paste', key: 'Ctrl+V', action: async () => {
                    try {
                        if (navigator.clipboard && navigator.clipboard.read) {
                            const items = await navigator.clipboard.read();
                            for (const it of items) {
                                const t = it.types.find(x => x.startsWith('image/'));
                                if (t) { const b = await it.getType(t); return addImages([new File([b], 'bild.' + t.split('/')[1], { type: t })]); }
                            }
                        }
                        const t = await navigator.clipboard.readText(); insertHtml(esc(t).replace(/\n/g, '<br>'));
                    } catch (x) { (window.toast || alert)(T('The browser does not allow it here – please use Ctrl+V'), true); }
                } },
                { sep: true },
                { icon: '𝐁', label: 'Bold', action: () => cmd('bold') }, { icon: '𝐼', label: 'Italic', action: () => cmd('italic') },
                { icon: 'U̲', label: 'Underline', action: () => cmd('underline') }, { icon: 'S̶', label: 'Strike-through', action: () => cmd('strikeThrough') },
                { icon: 'Aa', label: 'Font', sub: FONTS.slice(1).map(([v, l]) => ({ label: l, action: () => cmd('fontName', v) })) },
                { icon: '↕', label: 'Size', sub: SIZES.slice(1).map(v => ({ label: v.replace('px', ' px'), action: () => fontSize(v) })) },
                { icon: '≡', label: 'Alignment', sub: [{ label: 'Align left', action: () => cmd('justifyLeft') }, { label: 'Centre', action: () => cmd('justifyCenter') },
                    { label: 'Align right', action: () => cmd('justifyRight') }, { label: 'Justify', action: () => cmd('justifyFull') }] },
                img ? { icon: '🖼️', label: 'Picture', sub: [...['25%', '50%', '75%', '100%'].map(w => ({ label: w, action: () => imgSet(w) })), { sep: true },
                    ...MODES.map(([k, ic, t]) => ({ icon: ic, label: t, action: () => imgSet(null, k) })), { sep: true },
                    { icon: '📝', label: 'Caption', action: () => { toggleCaption(img); changed(); hideBar(); } },
                    { icon: img.closest('.n8-gallery') ? '⊟' : '▦', label: img.closest('.n8-gallery') ? 'Dissolve the gallery' : 'Gallery with the pictures next to it',
                      action: () => { img.closest('.n8-gallery') ? dissolveGallery(img) : makeGallery(img); changed(); hideBar(); } },
                    ...LOOKS.map(([k, ic, t]) => ({ icon: ic, label: t, action: () => { box(img).classList.toggle('n8-' + k); changed(); } })), { sep: true },
                    { label: 'Remove', action: () => { img.remove(); hideBar(); changed(); } }] } : null,
                { sep: true },
                { icon: '🔗', label: 'Link', action: link }, opts.gallery ? { icon: '🗂️', label: 'Choose from the gallery', action: fromGallery } : null,
                { icon: '⌫', label: 'Remove formatting', action: () => cmd('removeFormat') },
                { icon: '⊞', label: 'Select all', action: () => cmd('selectAll') },
            ]);
        });
        return {
            el: area,
            html: () => area.innerHTML.replace(/<div><br><\/div>$/, ''),
            text: () => area.innerText,
            setHtml: h => { area.innerHTML = h || ''; },
            insertHtml: h => { area.focus(); if (!saved) { const r = document.createRange(); r.selectNodeContents(area); r.collapse(false); saved = r; } insertHtml(h); },
            focus: (end) => { area.focus(); if (end === 'start') { const r = document.createRange(); r.setStart(area, 0); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); } },
        };
    }
    window.N8Editor = { create, clean: (h, imgOk) => { const d = document.createElement('div'); d.innerHTML = h || ''; return cleanNode(d, imgOk || (() => true)).innerHTML; } };
    window.N8Ctx = { show: ctxShow, close: ctxClose };
})();
