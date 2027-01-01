// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

(() => {
  const remote = document.getElementById('tce-userscript');
  if (!remote) return;
  const fallback = () => {
    if (window.__tceStarted || window.__tceFallback) return;
    window.__tceFallback = true;
    console.warn('TCE: using the script bundled with the APK');
    window.TceScript.load();
  };
  const version = window.h5vcc?.tizentube?.GetVersion?.();
  if (/^\d+\.\d+\.\d+-(?:dev|alpha)\.[1-9]\d*$/.test(version)) {
    remote.removeAttribute('data-src');
    fallback();
    return;
  }
  const timeout = setTimeout(fallback, 8000);
  remote.onerror = fallback;
  remote.onload = () => {
    clearTimeout(timeout);
    if (!window.__tceStarted) fallback();
  };
  fetch(remote.dataset.src.split('?')[0], {
    method: 'HEAD', credentials: 'omit', redirect: 'error'
  }).then(response => {
    if (!response.ok) console.warn('TCE: Pages status', response.status);
  }).catch(() => console.warn('TCE: Pages unavailable'));
})();
