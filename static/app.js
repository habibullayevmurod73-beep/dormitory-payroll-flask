// Umumiy kichik yordamchilar
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const fmt = n => String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');

// Oynalar (dialog)
document.addEventListener('click', e => {
  const opener = e.target.closest('[data-open]');
  if (opener) {
    e.preventDefault();
    const dlg = document.getElementById(opener.dataset.open);
    if (!dlg) return;
    if (opener.dataset.action) dlg.querySelector('form').action = opener.dataset.action;
    // data-set-* atributlari bilan forma maydonlarini to'ldirish
    for (const [k, v] of Object.entries(opener.dataset)) {
      if (!k.startsWith('set')) continue;
      const field = k.slice(3).replace(/^./, c => c.toLowerCase());
      const el = dlg.querySelector(`[name="${field}"]`) || dlg.querySelector(`[data-field="${field}"]`);
      if (!el) continue;
      if ('value' in el && el.tagName !== 'DIV' && el.tagName !== 'SPAN') el.value = v; else el.textContent = v;
      el.dispatchEvent(new Event('input', {bubbles: true}));
    }
    dlg.showModal();
    const first = dlg.querySelector('[autofocus]') || dlg.querySelector('input:not([type=hidden]),select');
    if (first) setTimeout(() => first.focus(), 30);
  }
  if (e.target.closest('[data-close]')) e.target.closest('dialog').close();
});
$$('dialog').forEach(d => d.addEventListener('click', e => { if (e.target === d) d.close(); }));

// O'chirishdan oldin so'rash
document.addEventListener('submit', e => {
  const msg = e.target.dataset.confirm;
  if (msg && !confirm(msg)) e.preventDefault();
});

// Summani yozayotganda 1 000 000 ko'rinishida chiqarish
document.addEventListener('input', e => {
  const el = e.target;
  if (!el.matches('[data-money]')) return;
  const raw = el.value.replace(/\s/g, '');
  if (/^\d+$/.test(raw)) {
    const pos = el.value.length - el.selectionStart;
    el.value = fmt(raw);
    try { el.setSelectionRange(el.value.length - pos, el.value.length - pos); } catch (_) {}
  }
});

// Jadvalda qidirish
$$('[data-filter]').forEach(inp => {
  const rows = $$(inp.dataset.filter);
  inp.addEventListener('input', () => {
    const v = inp.value.trim().toLowerCase();
    rows.forEach(r => { r.style.display = !v || r.textContent.toLowerCase().includes(v) ? '' : 'none'; });
  });
});

// Grafik ustiga sichqoncha olib borganda summa ko'rsatish
const tip = document.createElement('div');
tip.className = 'tip';
document.body.appendChild(tip);
document.addEventListener('mousemove', e => {
  const t = e.target.closest('[data-tip]');
  if (!t) { tip.style.opacity = 0; return; }
  tip.innerHTML = t.dataset.tip;
  tip.style.opacity = 1;
  tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
  tip.style.top = (e.clientY - 44) + 'px';
});

// Xabarlar 6 soniyadan keyin yo'qoladi
setTimeout(() => $$('.toast.success').forEach(t => { t.style.transition = 'opacity .4s'; t.style.opacity = 0; setTimeout(() => t.remove(), 400); }), 6000);
