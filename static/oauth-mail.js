/* N8M-Groupware – OAuth page of N8 Mail: log in with a passkey instead of name + password (n8-auth.js), then reload. */
'use strict';
(function () {
    const b = document.getElementById('pkBtn'), err = document.getElementById('pkErr');
    if (!b) return;
    if (!window.N8Auth || !N8Auth.supported()) { b.disabled = true; b.title = 'Passkeys brauchen HTTPS'; return; }
    b.addEventListener('click', async () => {
        b.disabled = true; err.hidden = true;
        try { await N8Auth.passkeyLogin({}); location.reload(); }
        catch (e) { err.textContent = e.message; err.hidden = false; }
        finally { b.disabled = false; }
    });
})();
