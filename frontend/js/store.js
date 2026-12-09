/* Local persistence (synthetic demo data only). Keyed per demo patient. */
(function (HC) {
  HC.PERSONAS = [
    { id: 'PAT-01', name: 'Aisha Rahman', age: 54, language: 'ar', conditions: ['hypertension'], allergies: [], insurance: 'PlanA', location: 'Dubai', meds: ['amlodipine'] },
    { id: 'PAT-02', name: 'David Chen', age: 61, language: 'en', conditions: ['type 2 diabetes'], allergies: ['penicillin'], insurance: 'PlanB', location: 'Dubai', meds: ['metformin'] },
    { id: 'PAT-03', name: 'Omar Haddad', age: 33, language: 'ar', conditions: [], allergies: [], insurance: 'PlanA', location: 'Sharjah', meds: [] }
  ];
  const key = id => 'hc.v1.' + id;

  function seed(p) {
    return {
      profile: { id: p.id, name: p.name, age: p.age, language: p.language, conditions: p.conditions.slice(), allergies: p.allergies.slice(), insurance: p.insurance, location: p.location },
      medications: p.meds.map((m, i) => ({ id: 'M' + i, drug: m.charAt(0).toUpperCase() + m.slice(1), strength: '', frequency: '', status: 'active' })),
      appointments: []
    };
  }
  HC.store = {
    load(id) {
      try { const raw = localStorage.getItem(key(id)); if (raw) return JSON.parse(raw); } catch (e) { /* ignore */ }
      return seed(HC.PERSONAS.find(p => p.id === id));
    },
    save(id, data) { try { localStorage.setItem(key(id), JSON.stringify(data)); } catch (e) { /* storage full or blocked */ } },
    wipe(id) { try { localStorage.removeItem(key(id)); } catch (e) { /* ignore */ } },
    getLang() { try { return localStorage.getItem('hc.lang'); } catch (e) { return null; } },
    setLang(l) { try { localStorage.setItem('hc.lang', l); } catch (e) { /* ignore */ } }
  };
})(window.HC);
