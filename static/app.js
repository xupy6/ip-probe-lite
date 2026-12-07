const $ = (id) => document.getElementById(id);
const agree = $('agree');
const createBtn = $('createBtn');
const lookupBtn = document.querySelector('#lookupForm button');

const sync = () => {
  createBtn.disabled = !agree.checked;
  lookupBtn.disabled = !agree.checked;
};
agree.addEventListener('change', sync);
$('openTerms').addEventListener('click', (event) => { event.preventDefault(); $('termsModal').hidden = false; });
$('closeTerms').addEventListener('click', () => { $('termsModal').hidden = true; });

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `请求失败 ${response.status}`);
  return data;
}

const escapeHtml = (v) =>
  String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');

createBtn.addEventListener('click', async () => {
  $('createError').textContent = '';
  try {
    const data = await api('/api/links', { method: 'POST', body: JSON.stringify({ accepted: true }) });
    $('outUrl').value = data.url;
    $('outCode').textContent = data.code;
    $('created').hidden = false;
    $('codeInput').value = data.code;
  } catch (err) {
    $('createError').textContent = err.message;
  }
});

document.querySelectorAll('[data-copy]').forEach((btn) =>
  btn.addEventListener('click', async () => {
    const target = $(btn.dataset.copy);
    const text = target.value ?? target.textContent;
    try {
      await navigator.clipboard.writeText(text);
      const old = btn.textContent;
      btn.textContent = '已复制';
      setTimeout(() => { btn.textContent = old; }, 1200);
    } catch { target.select?.(); }
  }),
);

$('lookupForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const code = $('codeInput').value.trim().toUpperCase();
  $('lookupError').textContent = '';
  $('visits').innerHTML = '';
  $('summary').hidden = true;
  if (code.length !== 6) { $('lookupError').textContent = '查询码是 6 位'; return; }
  try {
    const data = await api('/api/lookup', { method: 'POST', body: JSON.stringify({ code, accepted: true }) });
    $('summary').hidden = false;
    $('summary').innerHTML = `<span>查询码 <b>${escapeHtml(data.code)}</b></span><span>${data.visits.length} 次访问</span>`;
    if (!data.visits.length) { $('visits').innerHTML = '<p class="empty">还没有访问记录</p>'; return; }
    $('visits').innerHTML = data.visits.map((v) => {
      const place = [v.country, v.region, v.city].filter(Boolean).join(' · ');
      const extra = v.extra || {};
      const device = [v.device, v.browser].filter(Boolean).join(' · ');
      return `
        <article class="visit">
          <div class="visit-head"><b>${escapeHtml(v.ip)}</b><time>${escapeHtml(v.created_at)}</time></div>
          <div class="loc">${escapeHtml(place || '归属地未知')}${v.isp ? ` · ${escapeHtml(v.isp)}` : ''}</div>
          <div class="muted">${escapeHtml(device)}${extra.screen ? ` · 屏幕 ${escapeHtml(extra.screen)}` : ''}${extra.tz ? ` · ${escapeHtml(extra.tz)}` : ''}</div>
        </article>`;
    }).join('');
  } catch (err) {
    $('lookupError').textContent = err.message;
  }
});

sync();
