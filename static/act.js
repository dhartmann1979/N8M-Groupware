/* ADN FRN Server – Verteiler für Klicks und Eingaben (2.79: Content-Security-Policy ohne 'unsafe-inline').
 *
 * Die Seiten haben keine Inline-Handler (onclick=, onchange= …) mehr. Das Markup nennt eine globale Funktion und ihre
 * Argumente:  data-click / data-change / data-input / data-submit / data-toggle / data-enter = Funktionsname,
 *             data-args = Argumente als JSON (geschrieben mit ACT(...)).
 * Platzhalter in den Argumenten: "@this" = das Element, "@event" = das Ereignis, "@value" = sein Wert,
 *             "@checked" = angehakt?, "@open" = <details> offen?, "@form" = das Formular des Elements
 * data-stop:  der Klick geht nicht weiter nach oben (früher event.stopPropagation()).
 * data-err="remove" entfernt ein Bild, das nicht lädt; data-err="fb" ersetzt es durch den Text aus data-fb;
 * data-err="src" lädt einmal die Ersatzadresse aus data-src.
 * Wie bei echten Handlern laufen Klick-, change- und input-Handler auch an den Eltern-Elementen.
 * Die Argumente stehen als JSON in einem maskierten Attribut – ein Anführungszeichen in einem Wert kann nicht mehr ausbrechen.
 */
'use strict';

function ACT(...a) {
    return 'data-args="' + JSON.stringify(a).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])) + '"';
}

function actRun(el, name, ev) {
    const fn = name && window[name];
    if (typeof fn !== 'function') return undefined;
    let a = [];
    try { a = el.dataset.args ? JSON.parse(el.dataset.args) : []; } catch (e) { return undefined; }
    return fn(...a.map(x => x === '@this' ? el : x === '@event' ? ev : x === '@value' ? el.value
        : x === '@checked' ? el.checked : x === '@open' ? el.open : x === '@form' ? el.form : x));
}

(function () {
    const up = (el, sel) => (el && el.parentElement ? el.parentElement.closest(sel) : null);
    const from = (ev, sel) => (ev.target && ev.target.closest ? ev.target.closest(sel) : null);

    // data-stop: in der Capture-Phase anhalten (sonst sähen Eltern mit eigenem Listener den Klick zuerst)
    document.addEventListener('click', ev => {
        const stop = from(ev, '[data-stop]');
        if (!stop) return;
        ev.stopPropagation();
        let el = from(ev, '[data-click]');
        while (el && stop.contains(el)) {
            if (!el.disabled) actRun(el, el.dataset.click, ev);
            if (el === stop) break;
            el = up(el, '[data-click]');
        }
    }, true);
    document.addEventListener('click', ev => {
        let el = from(ev, '[data-click]');
        if (el && el.tagName === 'A' && el.getAttribute('href') === '#') ev.preventDefault();
        while (el) {
            if (!el.disabled) actRun(el, el.dataset.click, ev);
            el = up(el, '[data-click]');
        }
    });
    for (const kind of ['change', 'input']) {
        document.addEventListener(kind, ev => {
            for (let el = from(ev, `[data-${kind}]`); el; el = up(el, `[data-${kind}]`)) actRun(el, el.dataset[kind], ev);
        });
    }
    document.addEventListener('submit', ev => {
        const f = from(ev, '[data-submit]');
        if (!f) return;
        ev.preventDefault();
        actRun(f, f.dataset.submit, ev);
    });
    document.addEventListener('keydown', ev => {
        if (ev.key !== 'Enter') return;
        const el = from(ev, '[data-enter]');
        if (el && el === ev.target) actRun(el, el.dataset.enter, ev);
    });
    // toggle, error und load steigen nicht auf – auf dem Weg nach unten abgefangen
    document.addEventListener('toggle', ev => {
        const el = ev.target;
        if (el && el.dataset && el.dataset.toggle) actRun(el, el.dataset.toggle, ev);
    }, true);
    document.addEventListener('error', ev => {
        const el = ev.target;
        if (!el || !el.dataset || !el.dataset.err) return;
        if (el.dataset.err === 'fb') el.replaceWith(document.createTextNode(el.dataset.fb || ''));
        else if (el.dataset.err === 'src') { const s = el.dataset.src; delete el.dataset.err; if (s) el.src = s; }
        else el.remove();
    }, true);
})();

// kleine Helfer für frühere Inline-Ausdrücke
function pwEye(btn) { const i = btn.previousElementSibling; i.type = i.type === 'password' ? 'text' : 'password'; }
function modalClose(el) { const m = el.closest('.modal-overlay'); if (m) (m._close ? m._close() : m.remove()); }
function modalRemove(el) { const m = el.closest('.modal-overlay'); if (m) m.remove(); }
function removeClosest(el, sel) { const x = el.closest(sel); if (x) x.remove(); }
