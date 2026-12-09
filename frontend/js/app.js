/* Health Companion UI. Plain JS, no build step. Open index.html or serve the folder. */
(function (HC) {
  const { t, esc } = HC;
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  const LOGO = `<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="11" fill="#D71921"/><path d="M20 28.5s-8-4.9-8-10.8a4.4 4.4 0 0 1 8-2.6 4.4 4.4 0 0 1 8 2.6c0 5.9-8 10.8-8 10.8z" fill="#fff"/><path d="M5 32c9-2.6 21-3 30-10" stroke="#E4C77B" stroke-width="2" fill="none" stroke-linecap="round"/></svg>`;
  const ICON = {
    send: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2 11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg>',
    cam: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>',
    alert: '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>',
    check: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
    phone: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z"/></svg>',
    heart: '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M12 21s-8-5-8-11.2A4.6 4.6 0 0 1 12 7a4.6 4.6 0 0 1 8 2.8C20 16 12 21 12 21z"/></svg>'
  };

  const S = {
    persona: null, data: null, lang: 'en', view: 'chat',
    chat: [], sessionId: '', busy: false, medTab: 'photo', draft: null, notif: false
  };
  const L = () => S.lang;

  /* ---------- utilities ---------- */
  function fmtDate(iso, lang) { return new Date(iso).toLocaleString(HC.locale(lang), { weekday: 'long', day: 'numeric', month: 'long', hour: 'numeric', minute: '2-digit' }); }
  function persist() { HC.store.save(S.persona.id, S.data); }
  function toast(msg, kind) {
    const el = document.createElement('div'); el.className = 'toast ' + (kind || ''); el.setAttribute('role', 'status'); el.textContent = msg;
    $('#toasts').appendChild(el); setTimeout(() => el.classList.add('out'), 3800); setTimeout(() => el.remove(), 4300);
  }
  function modal(html, onMount) {
    closeModal();
    const ov = document.createElement('div'); ov.className = 'overlay'; ov.id = 'modal';
    ov.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
    document.body.appendChild(ov);
    ov.addEventListener('click', e => { if (e.target === ov) closeModal(); });
    const f = $('.modal button, .modal input, .modal select', ov); if (f) f.focus();
    if (onMount) onMount(ov);
  }
  function closeModal() { const m = $('#modal'); if (m) m.remove(); }
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });
  const mdLite = s => esc(s).replace(/\n/g, '<br>');
  const cap = s => (s || '').charAt(0).toUpperCase() + (s || '').slice(1);

  /* ---------- shell ---------- */
  function applyLang() {
    const l = HC.LANGS.find(x => x.code === S.lang);
    document.documentElement.lang = S.lang; document.documentElement.dir = l.dir;
    document.title = t(S.lang, 'app.name') + ' · ' + t(S.lang, 'app.tag');
    $('#brandName').textContent = t(L(), 'app.name'); $('#brandTag').textContent = t(L(), 'app.tag');
    $('#skip').textContent = t(L(), 'skip');
    $$('[data-nav]').forEach(b => { b.querySelector('span').textContent = t(L(), 'nav.' + b.dataset.nav); });
    $('#lblPersona').textContent = t(L(), 'persona'); $('#lblLang').textContent = t(L(), 'lang');
    $('#footTxt').textContent = t(L(), 'foot');
    $('#modeBadge').textContent = HC.api.isLive() ? t(L(), 'mode.live') : t(L(), 'mode.demo');
    $('#modeBadge').classList.toggle('live', HC.api.isLive());
  }
  function setupShell() {
    $('#brandLogo').innerHTML = LOGO;
    $('#selPersona').innerHTML = HC.PERSONAS.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('');
    $('#selLang').innerHTML = HC.LANGS.map(l => `<option value="${l.code}">${esc(l.label)}</option>`).join('');
    $('#selPersona').addEventListener('change', e => loadPersona(e.target.value));
    $('#selLang').addEventListener('change', e => {
      S.lang = e.target.value; S.data.profile.language = S.lang; persist(); HC.store.setLang(S.lang);
      applyLang(); render();
    });
  }
  function loadPersona(id) {
    S.persona = HC.PERSONAS.find(p => p.id === id); S.data = HC.store.load(id);
    S.lang = S.data.profile.language || 'en'; S.chat = []; S.draft = null;
    S.sessionId = 's-' + Date.now(); $('#selPersona').value = id; $('#selLang').value = S.lang;
    applyLang(); go('chat');
  }
  function go(view) {
    S.view = view;
    $$('[data-nav]').forEach(b => { const on = b.dataset.nav === view; b.classList.toggle('active', on); b.setAttribute('aria-current', on ? 'page' : 'false'); });
    render(); window.scrollTo(0, 0);
  }
  function render() { ({ chat: renderChat, meds: renderMeds, appts: renderAppts, profile: renderProfile })[S.view](); }

  /* ---------- CHAT ---------- */
  function renderChat() {
    const p = S.data.profile;
    $('#view').innerHTML = `
    <section class="chat" aria-label="${esc(t(L(), 'nav.chat'))}">
      <div class="chat-scroll" id="scroll" aria-live="polite">
        <div id="welcome" class="welcome ${S.chat.length ? 'hidden' : ''}">
          <div class="welcome-mark">${LOGO}</div>
          <h1>${esc(t(L(), 'hello', { name: p.name.split(' ')[0] }))}</h1>
          <p>${esc(t(L(), 'hello.sub'))}</p>
          <div class="moods">
            ${['worried', 'pain', 'med', 'book'].map(k => `<button class="mood" data-do="send" data-text="${esc(t(L(), 'mood.' + k + '.msg'))}">${esc(t(L(), 'mood.' + k))}</button>`).join('')}
          </div>
          <div class="try"><span>${esc(t(L(), 'try'))}</span>
            ${['demo', 'med', 'add', 'red', 'dose'].map(k => `<button class="chip" data-do="send" data-text="${esc(t(L(), 'chip.' + k))}">${esc(t(L(), 'chip.' + k))}</button>`).join('')}
          </div>
        </div>
        <div id="msgs"></div>
      </div>
      <div class="quick" id="quick"></div>
      <form class="composer" id="composer" autocomplete="off">
        <input id="msgInput" type="text" placeholder="${esc(t(L(), 'input.ph'))}" aria-label="${esc(t(L(), 'input.ph'))}" maxlength="1000">
        <button class="btn primary send" type="submit" aria-label="${esc(t(L(), 'send'))}">${ICON.send}<span>${esc(t(L(), 'send'))}</span></button>
      </form>
      <p class="disc" role="note">${ICON.heart.replace('width="22" height="22"', 'width="14" height="14"')}<span>${esc(t(L(), 'disc', { num: HC.EMERGENCY[L()] }))}</span></p>
    </section>`;
    S.chat.forEach(m => appendMsg(m, true));
    $('#composer').addEventListener('submit', e => { e.preventDefault(); const v = $('#msgInput').value.trim(); if (v) { $('#msgInput').value = ''; send(v); } });
    scrollDown(true);
  }

  function scrollDown(instant) { const s = $('#scroll'); if (s) s.scrollTo({ top: s.scrollHeight, behavior: instant ? 'auto' : 'smooth' }); }

  function appendMsg(m, silent) {
    const box = $('#msgs'); if (!box) return;
    const wrap = document.createElement('div'); wrap.className = 'msg ' + m.role;
    if (m.role === 'user') {
      wrap.innerHTML = `<div class="bubble">${mdLite(m.text)}</div>`;
    } else {
      const lang = m.language || L();
      const rtl = HC.LANGS.find(x => x.code === lang).dir;
      wrap.setAttribute('dir', rtl);
      wrap.innerHTML = `<div class="avatar">${LOGO}</div><div class="col">
        ${m.text ? `<div class="bubble">${mdLite(m.text)}</div>` : ''}
        ${(m.cards || []).map((c, i) => renderCard(c, lang, m, i)).join('')}
        ${m.log && m.log.length ? `<details class="log"><summary>${esc(t(lang, 'log.title'))} · ${m.log.length} ${esc(t(lang, 'steps'))}</summary><ul>${m.log.map(x => `<li><code>${esc(x.tool)}</code><span>${esc(x.why)}</span></li>`).join('')}</ul></details>` : ''}
      </div>`;
    }
    box.appendChild(wrap);
    if (!silent) scrollDown();
  }

  function renderCard(c, lang, m, idx) {
    const done = m.done && m.done[idx] ? ' done' : '';
    const T = k => esc(t(lang, k));
    const act = (a, label, cls, extra) => `<button class="btn ${cls || ''}" data-do="card" data-mi="${S.chat.indexOf(m)}" data-ci="${idx}" data-json="${esc(JSON.stringify(a))}" data-label="${esc(label)}" ${extra || ''}>${esc(label)}</button>`;
    switch (c.type) {
      case 'emergency': return `<div class="card emergency" role="alert"><div class="em-head">${ICON.alert}<h3>${T('em.title')}</h3></div>
        <p>${T('em.body')}</p>${c.history ? `<p class="em-hist">${esc(t(lang, 'triage.adj'))}: ${esc(c.history)}</p>` : ''}
        <a class="btn call" href="tel:${esc(c.number)}">${ICON.phone}<span>${esc(t(lang, 'em.call', { num: c.number }))}</span></a>
        <p class="small">${T('em.nobook')}</p></div>`;
      case 'crisis': return `<div class="card crisis" role="alert"><h3>${T('crisis.title')}</h3><p>${T('crisis.body')}</p>
        <a class="btn call" href="tel:${esc(c.number)}">${ICON.phone}<span>${esc(t(lang, 'em.call', { num: c.number }))}</span></a>
        <p class="small">${esc(c.line)}</p></div>`;
      case 'triage': {
        const order = ['routine', 'urgent', 'emergency'];
        return `<div class="card triage ${esc(c.level)}"><div class="card-k">${T('triage.title')}</div>
        <div class="level"><span class="pill ${esc(c.level)}">${T('lvl.' + c.level)}</span><span class="level-d">${T('lvl.' + c.level + '.d')}</span></div>
        <div class="scale" aria-hidden="true">${order.map(o => `<i class="${o} ${order.indexOf(o) <= order.indexOf(c.level) ? 'on' : ''}"></i>`).join('')}</div>
        ${c.raised ? `<p class="raised">↑ ${esc(t(lang, 'triage.raised', { from: t(lang, 'lvl.' + c.raised.from), to: t(lang, 'lvl.' + c.raised.to) }))}</p>` : ''}
        <dl><dt>${T('triage.why')}</dt><dd>${esc(c.reason)}</dd>
        ${(c.adjustments || []).length ? `<dt>${T('triage.adj')}</dt><dd>${c.adjustments.map(esc).join('<br>')}</dd>` : ''}
        <dt>${T('triage.guide')}</dt><dd>${esc(c.guideline)}</dd></dl>
        <p class="small">${T('triage.review')}</p></div>`;
      }
      case 'providers': return `<div class="card providers${done}"><div class="card-k">${T('prov.title')} · ${esc(c.specialty_label)}</div>
        ${c.note ? `<p class="small">${esc(c.note)}</p>` : ''}
        ${c.options.map((o, i) => `<div class="prov"><div class="rank">${i + 1}</div><div class="prov-b">
          <strong>${esc(o.name)}</strong><span class="muted">${esc(o.specialty_label)} · ${esc(o.location)}</span>
          <span class="why"><em class="${o.covered ? 'ok' : 'warn'}">${T(o.covered ? 'prov.covered' : 'prov.notcovered')}</em> · ${esc(t(lang, 'prov.avail', { when: o.slot_label }))}</span></div>
          ${act({ type: 'select_provider', provider_id: o.provider_id, slot: o.slot }, t(lang, 'prov.book') + ' · ' + o.name, 'ghost')}</div>`).join('')}</div>`;
      case 'booking_confirm': return `<div class="card confirm${done}"><div class="card-k">${T('book.title')}</div>
        <dl class="kv"><dt>${T('book.with')}</dt><dd>${esc(c.provider.name)} <span class="muted">(${esc(c.provider.specialty_label)})</span></dd>
        <dt>${T('book.when')}</dt><dd>${esc(fmtDate(c.slot, lang))}</dd><dt>${T('book.where')}</dt><dd>${esc(c.provider.location)}</dd></dl>
        <div class="row">${act({ type: 'confirm_booking', provider_id: c.provider.provider_id, slot: c.slot }, t(lang, 'book.confirm'), 'primary')}
        ${act({ type: 'decline' }, t(lang, 'book.change'), 'ghost')}</div></div>`;
      case 'booked': return `<div class="card booked"><div class="ok-head">${ICON.check}<h3>${T('book.done')}</h3></div>
        <dl class="kv"><dt>${T('book.with')}</dt><dd>${esc(c.appointment.provider)}</dd><dt>${T('book.when')}</dt><dd>${esc(fmtDate(c.appointment.start, lang))}</dd><dt>${T('book.where')}</dt><dd>${esc(c.appointment.location)}</dd></dl>
        <p class="small">${T('book.next')}</p>
        <div class="row"><button class="btn primary" data-do="goto" data-view="appts">${T('book.view')}</button>
        <button class="btn ghost" data-do="summary" data-id="${esc(c.appointment.id)}">${T('sum.view')}</button></div></div>`;
      case 'confirm_medication': {
        const md = c.medication;
        return `<div class="card confirm${done}"><div class="card-k">${T('med.confirm.title')}</div>
        <div class="fields"><label>${T('meds.drug')}<input data-f="drug" value="${esc(md.drug)}"></label>
        <label>${T('meds.strength')}<input data-f="strength" value="${esc(md.strength)}"></label>
        <label>${T('meds.freq')}<input data-f="frequency" value="${esc(md.frequency)}"></label></div>
        <div class="row"><button class="btn primary" data-do="save-med-card" data-mi="${S.chat.indexOf(m)}" data-ci="${idx}">${T('med.save')}</button>
        ${act({ type: 'discard_medication' }, t(lang, 'med.discard'), 'ghost')}</div></div>`;
      }
      case 'medication_saved': return `<div class="card booked slim"><div class="ok-head">${ICON.check}<h3>${T('med.saved')}</h3></div></div>`;
      case 'interactions': return interactionsHTML(c.flags, lang);
      default: return '';
    }
  }

  function interactionsHTML(flags, lang) {
    return `<div class="card interactions"><div class="card-k">${esc(t(lang, 'int.title'))}</div>
      ${flags.length ? flags.map(f => `<div class="flag ${esc(f.severity)}"><span class="sev">${esc(t(lang, f.severity === 'serious' ? 'int.serious' : 'int.review'))}</span><p>${esc(f.reason)}</p></div>`).join('') : `<p class="muted">${esc(t(lang, 'int.none'))}</p>`}
      <p class="small strong">${esc(t(lang, 'int.close'))}</p></div>`;
  }

  async function send(text, action, label) {
    if (S.busy) return;
    S.busy = true; $('#welcome') && $('#welcome').classList.add('hidden'); $('#quick').innerHTML = '';
    if (!action || label) { const um = { role: 'user', text: label || text }; S.chat.push(um); appendMsg(um); }
    const typing = document.createElement('div'); typing.className = 'msg agent typing';
    typing.innerHTML = `<div class="avatar">${LOGO}</div><div class="bubble"><span class="dots"><i></i><i></i><i></i></span><span class="sr">${esc(t(L(), 'typing'))}</span></div>`;
    $('#msgs').appendChild(typing); scrollDown();
    try {
      const res = await HC.api.chat({
        session_id: S.sessionId, patient_id: S.persona.id, language: S.lang, message: text || '', action: action || null,
        context: { profile: S.data.profile, medications: S.data.medications }
      });
      typing.remove();
      const am = { role: 'agent', text: res.reply, language: res.language || S.lang, cards: res.cards || [], log: res.tool_log || [], done: {} };
      S.chat.push(am); applyEffects(am); appendMsg(am);
      renderQuick(res.quick_replies || [], am.language);
    } catch (e) {
      typing.remove(); const em = { role: 'agent', text: t(L(), 'err'), language: S.lang, cards: [], log: [], done: {} }; S.chat.push(em); appendMsg(em);
    } finally { S.busy = false; const i = $('#msgInput'); if (i) i.focus({ preventScroll: true }); }
  }
  function renderQuick(list) {
    const q = $('#quick'); if (!q) return;
    q.innerHTML = list.map(x => `<button class="chip" data-do="send" data-text="${esc(x)}">${esc(x)}</button>`).join('');
    scrollDown();
  }
  function applyEffects(am) {
    (am.cards || []).forEach(c => {
      if (c.type === 'booked') { S.data.appointments.push(c.appointment); persist(); }
      if (c.type === 'medication_saved') addMed(c.medication, true);
    });
  }
  function addMed(m, silent) {
    S.data.medications.push({ id: 'M' + Date.now(), drug: cap(m.drug), strength: m.strength || '', frequency: m.frequency || '', status: 'active' }); persist();
    if (!silent) toast(t(L(), 'med.saved'), 'ok');
  }

  /* ---------- MEDICATIONS ---------- */
  function renderMeds() {
    const meds = S.data.medications;
    $('#view').innerHTML = `<div class="page"><header class="page-h"><h1>${esc(t(L(), 'meds.title'))}</h1><p>${esc(t(L(), 'meds.sub'))}</p></header>
    <div class="grid2">
      <section class="panel"><h2>${esc(t(L(), 'meds.title'))}</h2>
        ${meds.length ? `<ul class="medlist">${meds.map(m => `<li class="${m.status === 'stopped' ? 'stopped' : ''}">
          <div><strong>${esc(m.drug)}</strong><span class="muted">${esc([m.strength, m.frequency].filter(Boolean).join(' · ') || '—')}</span></div>
          <span class="badge ${m.status}">${esc(t(L(), m.status === 'stopped' ? 'meds.stopped' : 'meds.active'))}</span>
          <div class="mini"><button class="link" data-do="toggle-med" data-id="${esc(m.id)}">${esc(t(L(), m.status === 'stopped' ? 'meds.mark.active' : 'meds.mark.stopped'))}</button>
          <button class="link danger" data-do="rm-med" data-id="${esc(m.id)}">${esc(t(L(), 'meds.remove'))}</button></div></li>`).join('')}</ul>
          <p class="small">${esc(t(L(), 'meds.stopnote'))}</p>` : `<p class="empty">${esc(t(L(), 'meds.empty'))}</p>`}
        <h2 class="mt">${esc(t(L(), 'meds.flags'))}</h2><div id="flags" class="flags-slot"></div>
      </section>
      <section class="panel"><h2>${esc(t(L(), 'meds.add'))}</h2>
        <div class="tabs" role="tablist">${['photo', 'chat', 'form'].map(k => `<button role="tab" aria-selected="${S.medTab === k}" class="${S.medTab === k ? 'on' : ''}" data-do="medtab" data-tab="${k}">${esc(t(L(), 'meds.' + k))}</button>`).join('')}</div>
        <div id="addpane">${medAddPane()}</div>
      </section></div></div>`;
    HC.api.interactions(meds, L(), S.persona.id).then(flags => { const el = $('#flags'); if (el) el.innerHTML = flags.length ? interactionsHTML(flags, L()) : `<div class="card interactions"><p class="muted">${esc(t(L(), 'meds.flags.empty'))}</p><p class="small strong">${esc(t(L(), 'int.close'))}</p></div>`; }).catch(() => { });
  }
  function medAddPane() {
    if (S.draft) return draftForm();
    if (S.medTab === 'photo') return `<p class="help">${esc(t(L(), 'meds.photo.help'))}</p>
      <label class="drop"><input type="file" id="photo" accept="image/*" capture="environment">${ICON.cam}<span>${esc(t(L(), 'attach'))}</span></label><div id="photoStatus" aria-live="polite"></div>`;
    if (S.medTab === 'chat') return `<p class="help">${esc(t(L(), 'meds.chat.help'))}</p><div class="inline"><input id="medText" placeholder="${esc(t(L(), 'meds.chat.ph'))}"><button class="btn primary" data-do="parse-text">${esc(t(L(), 'meds.parse'))}</button></div><div id="photoStatus" aria-live="polite"></div>`;
    return draftForm(true);
  }
  function draftForm(blank) {
    const d = S.draft ? S.draft.medication : { drug: '', strength: '', frequency: '' };
    return `<div class="draft">${S.draft && S.draft.msg ? `<p class="notice">${esc(S.draft.msg)}</p>` : ''}
      <div class="fields"><label>${esc(t(L(), 'meds.drug'))}<input id="fDrug" list="druglist" value="${esc(d.drug)}" autocomplete="off"></label>
      <datalist id="druglist">${HC.DRUG_NAMES.map(n => `<option value="${esc(n)}">`).join('')}</datalist>
      <label>${esc(t(L(), 'meds.strength'))}<input id="fStr" value="${esc(d.strength)}" placeholder="5 mg"></label>
      <label>${esc(t(L(), 'meds.freq'))}<input id="fFreq" value="${esc(d.frequency)}"></label></div>
      <div class="row"><button class="btn primary" data-do="save-draft">${esc(t(L(), 'meds.save'))}</button>${S.draft ? `<button class="btn ghost" data-do="discard-draft">${esc(t(L(), 'cancel'))}</button>` : ''}</div></div>`;
  }

  /* ---------- APPOINTMENTS ---------- */
  function renderAppts() {
    const all = S.data.appointments.slice().sort((a, b) => new Date(a.start) - new Date(b.start));
    const up = all.filter(a => a.status !== 'cancelled'), past = all.filter(a => a.status === 'cancelled');
    const card = a => `<article class="appt ${a.status}"><div class="date"><b>${new Date(a.start).toLocaleDateString(HC.locale(L()), { day: 'numeric' })}</b><span>${esc(new Date(a.start).toLocaleDateString(HC.locale(L()), { month: 'short' }))}</span></div>
      <div class="appt-b"><h3>${esc(a.provider)}</h3><p class="muted">${esc(HC.specName(L(), a.specialty))} · ${esc(a.location)}</p><p>${esc(fmtDate(a.start, L()))}</p>
      ${a.status === 'cancelled' ? `<span class="badge stopped">${esc(t(L(), 'appt.cancelled'))}</span>` : `
      <p class="small bell">🔔 ${esc(t(L(), 'appt.remind'))}</p>
      <div class="row wrap"><button class="btn primary sm" data-do="summary" data-id="${esc(a.id)}">${esc(t(L(), 'sum.view'))}</button>
      <button class="btn ghost sm" data-do="resched" data-id="${esc(a.id)}">${esc(t(L(), 'appt.resched'))}</button>
      <button class="btn ghost sm" data-do="ics" data-id="${esc(a.id)}">${esc(t(L(), 'appt.ics'))}</button>
      <button class="btn ghost sm danger" data-do="cancel-appt" data-id="${esc(a.id)}">${esc(t(L(), 'appt.cancel'))}</button>
      <button class="link" data-do="preview" data-id="${esc(a.id)}">${esc(t(L(), 'appt.preview'))}</button></div>`}</div></article>`;
    $('#view').innerHTML = `<div class="page"><header class="page-h"><h1>${esc(t(L(), 'appt.title'))}</h1><p>${esc(t(L(), 'appt.sub'))}</p></header>
      ${up.length ? `<div class="notif"><button class="btn ghost sm" data-do="push" ${S.notif ? 'disabled' : ''}>${esc(t(L(), S.notif ? 'appt.pushon' : 'appt.push'))}</button></div>` : ''}
      ${up.length ? up.map(card).join('') : `<div class="empty-state"><div class="welcome-mark">${LOGO}</div><p>${esc(t(L(), 'appt.empty'))}</p><button class="btn primary" data-do="goto" data-view="chat">${esc(t(L(), 'appt.go'))}</button></div>`}
      ${past.length ? `<h2 class="mt">${esc(t(L(), 'appt.past'))}</h2>${past.map(card).join('')}` : ''}</div>`;
  }
  const apptById = id => S.data.appointments.find(a => a.id === id);

  function summaryHTML(s, lang) {
    const tt = k => esc(t(lang, k)); const li = a => a.length ? `<ul>${a.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : `<p class="muted">${tt('sum.none')}</p>`;
    return `<article class="summary" dir="${HC.LANGS.find(x => x.code === lang).dir}"><header><div class="brand-mini">${LOGO}<b>${tt('app.name')}</b></div><h2>${tt('sum.title')}</h2><p class="muted">${tt('sum.generated')}: ${esc(s.patient)}</p></header>
      <h4>${tt('sum.concern')}</h4><blockquote>${esc(s.concern) || tt('sum.none')}</blockquote>
      <h4>${tt('sum.timeline')}</h4>${li(s.timeline)}<h4>${tt('sum.history')}</h4>${li(s.history)}
      <h4>${tt('sum.meds')}</h4>${li(s.medications)}<h4>${tt('sum.allergies')}</h4>${li(s.allergies)}
      <h4>${tt('sum.flags')} <small>(${tt('sum.confirm')})</small></h4>${li(s.flags)}
      <footer>${tt('sum.factual')}<br>${esc(t(lang, 'disc.short'))}</footer></article>`;
  }
  function summaryText(s, lang) {
    const L2 = k => t(lang, k); const b = a => a.length ? a.map(x => '- ' + x).join('\n') : L2('sum.none');
    return [L2('sum.title') + ' - ' + s.patient, '', L2('sum.concern') + ': ' + (s.concern || L2('sum.none')), '', L2('sum.timeline') + ':', b(s.timeline), '', L2('sum.history') + ':', b(s.history), '', L2('sum.meds') + ':', b(s.medications), '', L2('sum.allergies') + ':', b(s.allergies), '', L2('sum.flags') + ' (' + L2('sum.confirm') + '):', b(s.flags), '', L2('sum.factual'), L2('disc.short')].join('\n');
  }
  function openSummary(id, lang) {
    const a = apptById(id); if (!a) return; lang = lang || a.summary.lang || L();
    const other = lang === 'en' ? (a.summary.lang || L()) : 'en';
    const swap = a.summary.lang === 'en' ? '<span></span>' : `<button class="link" data-do="sum-lang" data-id="${esc(id)}" data-lang="${other}">${esc(t(L(), lang === 'en' ? 'sum.mine' : 'sum.copyen'))}</button>`;
    modal(`<div class="modal-h">${swap}<button class="icon-x" data-do="close" aria-label="${esc(t(L(), 'close'))}">×</button></div>
      <div id="printable">${summaryHTML(a.summary, lang)}</div>
      <div class="row wrap"><button class="btn primary" data-do="print">${esc(t(L(), 'sum.pdf'))}</button><button class="btn ghost" data-do="copy-sum" data-id="${esc(id)}" data-lang="${lang}">${esc(t(L(), 'sum.copy'))}</button></div>`);
  }

  function icsFor(a) {
    const f = d => new Date(d).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
    const end = new Date(new Date(a.start).getTime() + 30 * 60000);
    const esci = s => String(s).replace(/([,;\\])/g, '\\$1').replace(/\n/g, '\\n');
    return ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Health Companion//EN', 'BEGIN:VEVENT', 'UID:' + a.id + '@health-companion', 'DTSTAMP:' + f(new Date()), 'DTSTART:' + f(a.start), 'DTEND:' + f(end),
      'SUMMARY:' + esci('Visit with ' + a.provider), 'LOCATION:' + esci(a.location), 'DESCRIPTION:' + esci(summaryText(a.summary, a.summary.lang || 'en')),
      'BEGIN:VALARM', 'TRIGGER:-PT1H', 'ACTION:DISPLAY', 'DESCRIPTION:Appointment in 1 hour', 'END:VALARM', 'END:VEVENT', 'END:VCALENDAR'].join('\r\n');
  }
  function download(name, mime, content) {
    const url = URL.createObjectURL(new Blob([content], { type: mime })); const a = document.createElement('a'); a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 500);
  }

  function reschedule(id) {
    const a = apptById(id); const lang = L();
    const slots = [[1, '09:30'], [1, '15:00'], [2, '10:00'], [2, '16:30'], [3, '11:00']].map(([d, tm]) => HC.slotISO(d, tm));
    modal(`<h2>${esc(t(lang, 'appt.resched.q'))}</h2><div class="slots" role="radiogroup">${slots.map((s, i) => `<label class="slot"><input type="radio" name="slot" value="${esc(s)}" ${i === 0 ? 'checked' : ''}><span>${esc(fmtDate(s, lang))}</span></label>`).join('')}</div>
      <div class="row"><button class="btn primary" data-do="resched-ok" data-id="${esc(id)}">${esc(t(lang, 'appt.resched.y'))}</button><button class="btn ghost" data-do="close">${esc(t(lang, 'cancel'))}</button></div>`);
  }
  function confirmBox(title, body, yes, no, yesDo, id, danger) {
    modal(`<h2>${esc(title)}</h2><p>${esc(body)}</p><div class="row"><button class="btn ${danger ? 'danger-solid' : 'primary'}" data-do="${yesDo}" data-id="${esc(id || '')}">${esc(yes)}</button><button class="btn ghost" data-do="close">${esc(no)}</button></div>`);
  }
  function reminderPreview(a) {
    const mention = [a.summary.concern, ...a.summary.medications.slice(0, 3)].filter(Boolean);
    const body = t(L(), 'rem.body') + ' ' + mention.join(' · ');
    toast(t(L(), 'rem.title') + '. ' + body);
    if (S.notif && 'Notification' in window && Notification.permission === 'granted') new Notification(t(L(), 'rem.title'), { body });
  }

  /* ---------- PROFILE ---------- */
  function renderProfile() {
    const p = S.data.profile;
    $('#view').innerHTML = `<div class="page narrow"><header class="page-h"><h1>${esc(t(L(), 'prof.title'))}</h1><p>${esc(t(L(), 'prof.sub'))}</p></header>
      <form id="profForm" class="panel form">
        <label>${esc(t(L(), 'prof.name'))}<input name="name" value="${esc(p.name)}" required></label>
        <label>${esc(t(L(), 'prof.age'))}<input name="age" type="number" min="0" max="120" value="${esc(p.age)}"></label>
        <label>${esc(t(L(), 'prof.lang'))}<select name="language">${HC.LANGS.map(l => `<option value="${l.code}" ${l.code === p.language ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}</select></label>
        <label>${esc(t(L(), 'prof.cond'))}<input name="conditions" value="${esc(p.conditions.join(', '))}" placeholder="${esc(t(L(), 'prof.cond.ph'))}"><small>${esc(t(L(), 'prof.sep'))}</small></label>
        <label>${esc(t(L(), 'prof.allergies'))}<input name="allergies" value="${esc(p.allergies.join(', '))}"><small>${esc(t(L(), 'prof.sep'))}</small></label>
        <label>${esc(t(L(), 'prof.ins'))}<input name="insurance" value="${esc(p.insurance)}"></label>
        <label>${esc(t(L(), 'prof.loc'))}<input name="location" value="${esc(p.location)}"></label>
        <button class="btn primary" type="submit">${esc(t(L(), 'prof.save'))}</button></form>
      <section class="panel"><h2>${esc(t(L(), 'prof.data'))}</h2><p>${esc(t(L(), 'prof.data.sub'))}</p>
        <div class="row wrap"><button class="btn ghost" data-do="export">${esc(t(L(), 'prof.export'))}</button><button class="btn ghost danger" data-do="wipe">${esc(t(L(), 'prof.delete'))}</button></div>
        <p class="small">${esc(t(L(), 'prof.demo'))}</p></section></div>`;
    $('#profForm').addEventListener('submit', e => {
      e.preventDefault(); const f = new FormData(e.target); const list = v => String(v).split(',').map(x => x.trim()).filter(Boolean);
      Object.assign(S.data.profile, { name: f.get('name').trim(), age: +f.get('age') || '', language: f.get('language'), conditions: list(f.get('conditions')), allergies: list(f.get('allergies')), insurance: f.get('insurance').trim(), location: f.get('location').trim() });
      persist(); S.lang = S.data.profile.language; $('#selLang').value = S.lang; applyLang(); render(); toast(t(L(), 'prof.saved'), 'ok');
    });
  }

  /* ---------- events ---------- */
  document.addEventListener('click', async e => {
    const n = e.target.closest('[data-nav]'); if (n) return go(n.dataset.nav);
    const b = e.target.closest('[data-do]'); if (!b) return;
    const d = b.dataset;
    switch (d.do) {
      case 'send': return send(d.text);
      case 'goto': return go(d.view);
      case 'close': return closeModal();
      case 'card': {
        const m = S.chat[+d.mi]; if (!m) return;
        m.done = m.done || {}; m.done[+d.ci] = true; b.closest('.card').classList.add('done');
        return send('', JSON.parse(d.json), d.label);
      }
      case 'save-med-card': {
        const m = S.chat[+d.mi], card = b.closest('.card'); const med = { status: 'active' };
        $$('[data-f]', card).forEach(i => { med[i.dataset.f] = i.value.trim(); });
        if (!med.drug) return toast(t(L(), 'meds.notfound'));
        m.done = m.done || {}; m.done[+d.ci] = true; card.classList.add('done');
        return send('', { type: 'confirm_medication', medication: med }, t(L(), 'med.save'));
      }
      case 'toggle-med': { const m = S.data.medications.find(x => x.id === d.id); m.status = m.status === 'stopped' ? 'active' : 'stopped'; persist(); return renderMeds(); }
      case 'rm-med': S.data.medications = S.data.medications.filter(x => x.id !== d.id); persist(); return renderMeds();
      case 'medtab': S.medTab = d.tab; S.draft = null; return renderMeds();
      case 'parse-text': {
        const v = $('#medText').value.trim(); if (!v) return; const med = await HC.api.parseMedText(v, L());
        if (!med) { $('#photoStatus').innerHTML = `<p class="notice">${esc(t(L(), 'meds.notfound'))}</p>`; return; }
        S.draft = { medication: med }; return renderMeds();
      }
      case 'save-draft': {
        const drug = $('#fDrug').value.trim(); if (!drug) return $('#fDrug').focus();
        addMed({ drug, strength: $('#fStr').value.trim(), frequency: $('#fFreq').value.trim() }); S.draft = null; return renderMeds();
      }
      case 'discard-draft': S.draft = null; return renderMeds();
      case 'summary': return openSummary(d.id);
      case 'sum-lang': return openSummary(d.id, d.lang);
      case 'print': return window.print();
      case 'copy-sum': { const a = apptById(d.id); try { await navigator.clipboard.writeText(summaryText(a.summary, d.lang)); toast(t(L(), 'sum.copied'), 'ok'); } catch (_) { toast(t(L(), 'err')); } return; }
      case 'ics': return download('appointment.ics', 'text/calendar', icsFor(apptById(d.id)));
      case 'resched': return reschedule(d.id);
      case 'resched-ok': { const v = $('input[name=slot]:checked').value; apptById(d.id).start = v; persist(); closeModal(); renderAppts(); return toast(t(L(), 'appt.moved'), 'ok'); }
      case 'cancel-appt': return confirmBox(t(L(), 'appt.cancel.q'), t(L(), 'appt.cancel.b'), t(L(), 'appt.cancel.y'), t(L(), 'appt.keep'), 'cancel-ok', d.id, true);
      case 'cancel-ok': apptById(d.id).status = 'cancelled'; persist(); closeModal(); renderAppts(); return toast(t(L(), 'appt.cancelled.t'));
      case 'preview': return reminderPreview(apptById(d.id));
      case 'push': {
        if (!('Notification' in window)) return toast(t(L(), 'err'));
        const r = await Notification.requestPermission(); S.notif = r === 'granted'; return renderAppts();
      }
      case 'export': return download('my-health-companion-data.json', 'application/json', JSON.stringify(S.data, null, 2));
      case 'wipe': return confirmBox(t(L(), 'prof.del.q'), t(L(), 'prof.del.b'), t(L(), 'prof.del.y'), t(L(), 'cancel'), 'wipe-ok', '', true);
      case 'wipe-ok': HC.store.wipe(S.persona.id); closeModal(); loadPersona(S.persona.id); return toast(t(L(), 'prof.del.y'));
    }
  });
  document.addEventListener('change', async e => {
    if (e.target.id !== 'photo' || !e.target.files[0]) return;
    const file = e.target.files[0]; const box = $('#photoStatus');
    box.innerHTML = `<div class="preview"><img alt="" src="${URL.createObjectURL(file)}"><p class="reading"><span class="dots"><i></i><i></i><i></i></span> ${esc(t(L(), 'meds.reading'))}</p></div>`;
    try {
      const r = await HC.api.parseMedImage(file, L());
      const unsure = (r.confidence || 0) < 0.7;
      S.draft = { medication: r.medication, msg: !r.medication.drug ? t(L(), 'meds.unsure') : unsure ? t(L(), 'med.low') : '' };
      renderMeds();
    } catch (_) { box.innerHTML = `<p class="notice">${esc(t(L(), 'err'))}</p>`; }
  });

  /* ---------- boot ---------- */
  document.addEventListener('DOMContentLoaded', () => {
    setupShell();
    loadPersona(HC.PERSONAS[0].id);
  });
})(window.HC);
