/* API layer. With HC_CONFIG.apiBaseUrl set, talks to the real backend; otherwise uses the built-in simulator.
 * Contract is documented in frontend/README.md. */
(function (HC) {
  const cfg = () => window.HC_CONFIG || {};
  const live = () => !!cfg().apiBaseUrl;

  async function http(path, opts) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, cfg().headers || {});
    const res = await fetch(cfg().apiBaseUrl.replace(/\/$/, '') + path, Object.assign({ headers }, opts));
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return res.json();
  }

  HC.api = {
    isLive: live,
    /** req: {session_id, patient_id, language, message?, action?, context:{profile, medications}} */
    chat(req) {
      if (!live()) return HC.mock.chat(req);
      return http('/chat', { method: 'POST', body: JSON.stringify(req) });
    },
    async interactions(meds, lang, patientId) {
      if (!live()) return HC.mock.checkInteractions(meds, lang);
      return (await http('/interactions', { method: 'POST', body: JSON.stringify({ patient_id: patientId, language: lang, medications: meds }) })).flags;
    },
    async parseMedText(text, lang) {
      if (!live()) return HC.mock.parseText(text, lang);
      return (await http('/medications/parse-text', { method: 'POST', body: JSON.stringify({ text, language: lang }) })).medication;
    },
    /** returns {medication, confidence} */
    async parseMedImage(file, lang) {
      if (!live()) return HC.mock.parseImage(file, lang);
      const b64 = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1]); r.onerror = no; r.readAsDataURL(file); });
      return http('/medications/parse-image', { method: 'POST', body: JSON.stringify({ image_base64: b64, media_type: file.type, language: lang }) });
    }
  };
})(window.HC);
