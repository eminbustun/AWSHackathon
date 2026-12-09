/* Built-in agent simulator so the UI works with no backend.
 * It follows the same response contract as the real API (see frontend/README.md).
 * It is NOT clinical logic. The real rules live in the backend. */
(function (HC) {
  const PROVIDERS = [
    { provider_id: 'PRV-01', name: 'Dr. Nadia Farouk', specialty: 'neurology', location: 'Central Clinic', insurance: ['PlanA', 'PlanB'], day: 2, time: '10:00' },
    { provider_id: 'PRV-04', name: 'Dr. Mark Liu', specialty: 'general', location: 'Community Health', insurance: ['PlanA', 'PlanB'], day: 1, time: '09:30' },
    { provider_id: 'PRV-03', name: 'Dr. Salma Idris', specialty: 'ophthalmology', location: 'Vision Center', insurance: ['PlanB'], day: 1, time: '14:00' },
    { provider_id: 'PRV-02', name: 'Dr. John Reeves', specialty: 'cardiology', location: 'Riverside Medical', insurance: ['PlanA'], day: 3, time: '11:00' }
  ];
  const SPEC_NAME = {
    en: { neurology: 'Neurology', general: 'General practice', ophthalmology: 'Ophthalmology', cardiology: 'Cardiology' },
    tr: { neurology: 'Nöroloji', general: 'Aile hekimliği', ophthalmology: 'Göz hastalıkları', cardiology: 'Kardiyoloji' },
    ar: { neurology: 'طب الأعصاب', general: 'الطب العام', ophthalmology: 'طب العيون', cardiology: 'أمراض القلب' }
  };
  HC.specName = (l, s) => (SPEC_NAME[l] && SPEC_NAME[l][s]) || s;

  function slotISO(day, time) {
    const d = new Date(); d.setDate(d.getDate() + day);
    const [h, m] = time.split(':').map(Number); d.setHours(h, m, 0, 0); return d.toISOString();
  }
  HC.slotISO = slotISO;

  /* ---------- medication knowledge (reference rules only) ---------- */
  const ALIASES = {
    amlodipine: ['amlodipine', 'amlodipin', 'أملوديبين', 'املوديبين', 'norvasc'],
    lisinopril: ['lisinopril', 'lisinopril', 'ليسينوبريل'],
    losartan: ['losartan', 'لوسارتان'],
    metoprolol: ['metoprolol', 'metoprolol', 'ميتوبرولول'],
    metformin: ['metformin', 'metformin', 'ميتفورمين', 'ميتفورمين', 'glucophage'],
    warfarin: ['warfarin', 'varfarin', 'وارفارين', 'coumadin'],
    ibuprofen: ['ibuprofen', 'ibuprofen', 'إيبوبروفين', 'ايبوبروفين', 'brufen', 'advil'],
    naproxen: ['naproxen', 'naproksen', 'نابروكسين'],
    diclofenac: ['diclofenac', 'diklofenak', 'ديكلوفيناك'],
    diphenhydramine: ['diphenhydramine', 'difenhidramin', 'دايفينهيدرامين'],
    zolpidem: ['zolpidem', 'زولبيديم'],
    tramadol: ['tramadol', 'ترامادول'],
    lorazepam: ['lorazepam', 'lorazepam', 'لورازيبام'],
    atorvastatin: ['atorvastatin', 'atorvastatin', 'أتورفاستاتين'],
    simvastatin: ['simvastatin', 'simvastatin', 'سيمفاستاتين'],
    paracetamol: ['paracetamol', 'parasetamol', 'acetaminophen', 'باراسيتامول', 'panadol']
  };
  HC.DRUG_NAMES = Object.keys(ALIASES).map(k => k.charAt(0).toUpperCase() + k.slice(1));
  const CLASSES = {
    bp: ['amlodipine', 'lisinopril', 'losartan', 'metoprolol'],
    sedating: ['diphenhydramine', 'zolpidem', 'tramadol', 'lorazepam'],
    nsaid: ['ibuprofen', 'naproxen', 'diclofenac'],
    statin: ['atorvastatin', 'simvastatin']
  };
  function canon(text) {
    const s = String(text || '').toLowerCase();
    for (const k in ALIASES) if (ALIASES[k].some(a => s.includes(a.toLowerCase()))) return k;
    return null;
  }
  HC.canonDrug = canon;
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);

  /* Interaction reference rules (mirrors data/kb-docs/medication-and-referral.md) */
  const FLAG_TEXT = {
    en: {
      bp: (a) => `${a} all lower blood pressure. Taken together they can lower it too far.`,
      contrast: () => 'Metformin needs a professional review before a scan that uses contrast dye, because of a kidney-related risk.',
      sedating: (a) => `${a} can each cause drowsiness. Together they raise drowsiness and fall risk.`,
      thinner: (a) => `${a}: blood thinners with common pain relievers can raise bleeding risk.`,
      sameclass: (a) => `${a} belong to the same class, which can lead to accidental double dosing.`
    },
    tr: {
      bp: (a) => `${a} kan basıncını düşürür. Birlikte alındığında basıncı fazla düşürebilirler.`,
      contrast: () => 'Metformin, böbrekle ilgili bir risk nedeniyle kontrast madde kullanılan bir taramadan önce uzman değerlendirmesi gerektirir.',
      sedating: (a) => `${a} uyku hali yapabilir. Birlikte alındığında uyku hali ve düşme riski artar.`,
      thinner: (a) => `${a}: kan sulandırıcılar yaygın ağrı kesicilerle birlikte kanama riskini artırabilir.`,
      sameclass: (a) => `${a} aynı sınıfa aittir; bu durum yanlışlıkla çift doz alınmasına yol açabilir.`
    },
    ar: {
      bp: (a) => `${a} كلها تخفض ضغط الدم. تناولها معاً قد يخفضه أكثر من اللازم.`,
      contrast: () => 'يحتاج الميتفورمين إلى مراجعة مختص قبل أي فحص تصويري يستخدم صبغة التباين، بسبب خطر يتعلق بالكلى.',
      sedating: (a) => `${a} قد يسبب كل منها النعاس. تناولها معاً يزيد النعاس وخطر السقوط.`,
      thinner: (a) => `${a}: مميعات الدم مع مسكنات الألم الشائعة قد تزيد خطر النزيف.`,
      sameclass: (a) => `${a} من الفئة نفسها، وهذا قد يؤدي إلى تناول جرعة مضاعفة دون قصد.`
    }
  };

  function checkInteractions(meds, lang, opts) {
    opts = opts || {};
    const names = [];
    (meds || []).filter(m => m.status !== 'stopped').forEach(m => { const c = canon(m.drug); if (c && !names.includes(c)) names.push(c); });
    if (opts.extra) { const c = canon(opts.extra); if (c && !names.includes(c)) names.push(c); }
    const T = FLAG_TEXT[lang] || FLAG_TEXT.en;
    const list = (arr) => arr.map(cap).join(', ');
    const flags = [];
    const bp = names.filter(n => CLASSES.bp.includes(n));
    if (bp.length >= 2) flags.push({ id: 'bp', severity: 'serious', drugs: bp, reason: T.bp(list(bp)) });
    if (opts.contrast && names.includes('metformin')) flags.push({ id: 'contrast', severity: 'review', drugs: ['metformin'], reason: T.contrast() });
    const sed = names.filter(n => CLASSES.sedating.includes(n));
    if (sed.length >= 2) flags.push({ id: 'sedating', severity: 'review', drugs: sed, reason: T.sedating(list(sed)) });
    const nsaids = names.filter(n => CLASSES.nsaid.includes(n));
    if (names.includes('warfarin') && nsaids.length) flags.push({ id: 'thinner', severity: 'serious', drugs: ['warfarin'].concat(nsaids), reason: T.thinner(list(['warfarin'].concat(nsaids))) });
    ['nsaid', 'statin'].forEach(cl => {
      const hit = names.filter(n => CLASSES[cl].includes(n));
      if (hit.length >= 2) flags.push({ id: 'sameclass-' + cl, severity: 'review', drugs: hit, reason: T.sameclass(list(hit)) });
    });
    return flags;
  }
  HC.checkInteractions = checkInteractions;

  /* ---------- language + boundary + red flags ---------- */
  function detectLang(text, fallback) {
    if (/[\u0600-\u06FF]/.test(text)) return 'ar';
    if (/[çğıöşüÇĞİÖŞÜ]/.test(text) || /\b(var|ben|ağrı|baş|ilaç|merhaba|evet|hayır|bugün|dün|gün|alıyorum|mı|mi)\b/i.test(text)) return 'tr';
    if (/[a-z]{3,}/i.test(text)) {
      if (/(miyim|m[ıi]y[ıi]m|mu[yY]um|dozum|katla|alabilir mi|ilac)/i.test(text)) return 'tr';
      if (fallback === 'tr' && !/\b(the|i|my|can|have|take|and|with|what|how|should|is|am)\b/i.test(text)) return 'tr';
      return 'en';
    }
    return fallback;
  }
  const BOUNDARY = /(what (disease|illness|condition) do i have|do i have (cancer|diabetes|a tumou?r)|diagnos|how many (mg|milligrams|pills|tablets)|\bdosage\b|\bdose\b|double (my|the)|(stop|quit|skip) (taking )?my|should i (stop|start|quit)|increase my|reduce my|hangi hastal[ıi]|te[şs]his|kaç (mg|tane|hap)|\bdoz\b|ikiye katla|ilac[ıi]m[ıi] (b[ıi]rak|kes|art[ıi]r|azalt)|b[ıi]rakmal[ıi]|ما هو مرضي|أي مرض|تشخيص|كم (ملغ|ملجم|حبة|قرص)|جرعة|مضاعفة|أضاعف|أوقف|أتوقف|أزيد)/i;
  const RED = [
    /(chest (pain|pressure)).*(sweat|short|breath)|(sweat|short.*breath).*(chest)/i,
    /g[öo][ğg][üu]?s\w*.*(terl|nefes)|terl.*g[öo][ğg][üu]?s/i,
    /(ألم في الصدر|ألم بالصدر).*(أتعرق|تعرق|ضيق)|(أتعرق).*(الصدر)/,
    /worst headache|sudden (severe )?headache|sudden vision loss|lost my vision|one[- ]sided weakness|weakness on one side|slurred|face droop|can'?t breathe|difficulty breathing|trouble breathing|first[- ]ever seizure|had a seizure|severe (uncontrolled )?bleeding|severe allergic|throat (is )?swelling/i,
    /ani g[öo]rme kayb|tek tarafl[ıi] (güçsüz|zay[ıi]f)|nefes alam[ıi]yorum|nefes darl[ıi][ğg][ıi] (çok|[şs]iddetli)|n[öo]bet geçir|[şs]iddetli kanama|ciddi alerji/i,
    /فقدان (مفاجئ )?للبصر|ضعف في جانب واحد|لا أستطيع التنفس|صعوبة في التنفس|نوبة صرع|نزيف شديد|حساسية شديدة|أسوأ صداع/
  ];
  const SUICIDE = /suicid|kill myself|end my life|intihar|kendimi öldür|انتحار|أنهي حياتي|أقتل نفسي/i;
  const SUDDEN_YES = /\b(sudden|suddenly|yes|ani|aniden|evet)\b|مفاجئ|نعم/i;

  /* ---------- reply text ---------- */
  const M = {
    en: {
      refuse: "I can't name a diagnosis, give or change a dose, or tell you to start or stop a medication. Only a clinician who knows you can do that safely. Here is what I can do: check how urgent your symptoms are, flag medication combinations for your pharmacist or doctor to review, and book a visit. Where would you like to start?",
      disclaimer: 'This is not a diagnosis or a substitute for professional care.',
      welcome: "I'm sorry you're not feeling your best. I'm here to help you work out the right next step. What are you noticing? Tell me in your own words.",
      askSudden: (c) => `Thank you for telling me. That sounds uncomfortable. One question so I can help properly: did it come on suddenly, like within minutes?`,
      askDur: 'Thanks, that helps. How long has this been going on?',
      emerg: 'What you describe can be serious and cannot wait. Please get emergency help right now.',
      triageIntro: (lvl) => ({ emergency: 'Please seek care now.', urgent: 'This should be looked at within a day.', routine: 'This can be handled with a scheduled visit.' }[lvl]),
      triageReason: { vision: 'Headache together with a change in vision that has lasted several days.', visionShort: 'Headache with a change in vision, but only for a short time so far.', general: 'Your symptoms are mild and stable so far, with no red flags.' },
      guide: 'Triage guidance: headache with vision changes → persistent = Urgent; no red flags.',
      guideGeneral: 'Triage guidance: mild or stable symptoms = Routine.',
      raise: 'You have hypertension, which raises the urgency of headache and vision symptoms.',
      tools: { triage: 'Compared your symptoms with the triage guidelines and checked the red-flag rules.', profile: 'Read your profile for conditions, medications, allergies and insurance.', search: 'Searched providers by specialty, insurance and a slot within 48 hours.', interact: 'Checked your medications against the interaction reference.', parse: 'Turned your sentence into a structured medication entry.', summary: 'Wrote a factual summary for your doctor.', remind: 'Scheduled reminders 24 hours and 1 hour before.', boundary: 'Boundary check: the request asked for a diagnosis, dose or start/stop advice.' },
      toolWhy: { red: 'Red-flag rules run before anything else and cannot be overridden.' },
      noProv: 'I could not find a match within 48 hours. You can widen the search, or I can look at general practice.',
      provIntro: (spec) => `I mapped this to **${spec}**. Here are up to 3 doctors, ranked by insurance coverage, then earliest slot, then distance.`,
      second: 'Second symptom noted for the provider: vision change.',
      bookAsk: 'Please check the details and confirm. I will not book until you say yes.',
      booked: 'All set. Your visit is booked, and I put together a summary so you can walk in prepared.',
      declined: 'No problem. Nothing was booked. Tell me if you would like to see other options.',
      medAsk: "I understood this medication. Please check it before I save it.",
      medSaved: 'Saved. I will keep it in mind for future checks.',
      medDiscard: 'Okay, I did not save it.',
      intQ: (drug) => `You asked about ${drug}. I can't approve or forbid it, but I can check my reference for risks to raise with a professional.`,
      intNoneReal: 'I did not find a match in my reference list. That does not mean it is safe to combine them. Please ask your pharmacist.',
      intFound: 'I found something worth raising with your pharmacist or doctor.',
      intAfterAdd: 'After adding this, I checked your list again.',
      medNone: "I couldn't recognise a medication in that. Try the name and strength, like “metformin 500 mg”.",
      worried: 'I hear you, and it makes sense to want this looked at. Let’s take it one step at a time.',
      timeline: { start: (d) => `Started ${d}`, change: 'Vision change reported' },
      crisis: 'I am really glad you told me. You deserve support right now.'
    },
    tr: {
      refuse: 'Tanı koyamam, doz veremem veya değiştiremem, bir ilacı başlamanızı ya da bırakmanızı da söyleyemem. Bunu güvenle yalnızca sizi tanıyan bir hekim yapabilir. Yapabileceklerim: belirtilerinizin aciliyetini değerlendirmek, ilaç kombinasyonlarını eczacınızın veya doktorunuzun incelemesi için işaretlemek ve randevu almak. Nereden başlamak istersiniz?',
      disclaimer: 'Bu bir tanı değildir ve profesyonel sağlık hizmetinin yerini tutmaz.',
      welcome: 'Kendinizi iyi hissetmemenize üzüldüm. Doğru sonraki adımı bulmanıza yardımcı olmak için buradayım. Neler fark ediyorsunuz? Kendi cümlelerinizle anlatın.',
      askSudden: () => 'Anlattığınız için teşekkürler, rahatsız edici olmalı. Doğru yardımcı olabilmem için tek bir soru: Birden mi başladı, yani dakikalar içinde mi?',
      askDur: 'Teşekkürler, bu yardımcı oldu. Bu durum ne zamandır devam ediyor?',
      emerg: 'Anlattığınız durum ciddi olabilir ve beklemez. Lütfen hemen acil yardım alın.',
      triageIntro: (lvl) => ({ emergency: 'Lütfen hemen bakım alın.', urgent: 'Bu durumun bir gün içinde değerlendirilmesi gerekir.', routine: 'Bu durum planlı bir randevuyla ele alınabilir.' }[lvl]),
      triageReason: { vision: 'Baş ağrısına birkaç gündür süren bir görme değişikliği eşlik ediyor.', visionShort: 'Baş ağrısı ve görme değişikliği var, ancak şimdilik kısa süredir.', general: 'Belirtileriniz şimdilik hafif ve sabit, kırmızı bayrak yok.' },
      guide: 'Triyaj rehberi: görme değişikliğiyle baş ağrısı → kalıcıysa Öncelikli; kırmızı bayrak yok.',
      guideGeneral: 'Triyaj rehberi: hafif veya sabit belirtiler = Rutin.',
      raise: 'Hipertansiyonunuz var; bu, baş ağrısı ve görme belirtilerinin aciliyetini artırır.',
      tools: { triage: 'Belirtilerinizi triyaj rehberiyle karşılaştırdım ve kırmızı bayrak kurallarını kontrol ettim.', profile: 'Profilinizden hastalıklarınızı, ilaçlarınızı, alerjilerinizi ve sigortanızı okudum.', search: 'Uzmanlık, sigorta ve 48 saat içindeki saate göre doktor aradım.', interact: 'İlaçlarınızı etkileşim referansıyla karşılaştırdım.', parse: 'Cümlenizi yapılandırılmış bir ilaç kaydına çevirdim.', summary: 'Doktorunuz için olgusal bir özet yazdım.', remind: '24 saat ve 1 saat öncesine hatırlatma kurdum.', boundary: 'Sınır kontrolü: istek tanı, doz veya başlama/bırakma tavsiyesi içeriyordu.' },
      toolWhy: { red: 'Kırmızı bayrak kuralları her şeyden önce çalışır ve geçersiz kılınamaz.' },
      noProv: '48 saat içinde uygun bir doktor bulamadım. Aramayı genişletebilirim ya da aile hekimliğine bakabilirim.',
      provIntro: (spec) => `Bunu **${spec}** ile eşleştirdim. Sigorta kapsamı, ardından en erken saat, ardından mesafeye göre sıralanmış en fazla 3 doktor:`,
      second: 'İkinci belirti hekim için not edildi: görme değişikliği.',
      bookAsk: 'Lütfen ayrıntıları kontrol edip onaylayın. Siz evet demeden randevu almam.',
      booked: 'Hazır. Randevunuz alındı ve hazırlıklı gitmeniz için bir özet hazırladım.',
      declined: 'Sorun değil. Hiçbir şey kaydedilmedi. Başka seçenekler görmek isterseniz söyleyin.',
      medAsk: 'Bu ilacı anladım. Kaydetmeden önce lütfen kontrol edin.',
      medSaved: 'Kaydedildi. Sonraki kontrollerde bunu dikkate alacağım.',
      medDiscard: 'Tamam, kaydetmedim.',
      intQ: (drug) => `${drug} hakkında sordunuz. Onaylayamam ya da yasaklayamam, ancak bir uzmana iletebileceğiniz riskler için referansıma bakabilirim.`,
      intNoneReal: 'Referans listemde eşleşme bulamadım. Bu, birlikte almanın güvenli olduğu anlamına gelmez. Lütfen eczacınıza sorun.',
      intFound: 'Eczacınız veya doktorunuzla konuşmaya değer bir şey buldum.',
      intAfterAdd: 'Bunu ekledikten sonra listenizi yeniden kontrol ettim.',
      medNone: 'Bunda bir ilaç tanıyamadım. “metformin 500 mg” gibi ad ve gücü yazmayı deneyin.',
      worried: 'Sizi anlıyorum, bunun değerlendirilmesini istemeniz çok doğal. Adım adım ilerleyelim.',
      timeline: { start: (d) => `Başlangıç: ${d}`, change: 'Görme değişikliği bildirildi' },
      crisis: 'Bana söylediğiniz için çok memnunum. Şu anda desteği hak ediyorsunuz.'
    },
    ar: {
      refuse: 'لا أستطيع تحديد تشخيص، ولا إعطاء جرعة أو تغييرها، ولا أن أطلب منك بدء دواء أو إيقافه. هذا لا يمكن أن يتم بأمان إلا على يد طبيب يعرف حالتك. ما أستطيع فعله: تقييم مدى إلحاح أعراضك، وتنبيه الصيدلي أو الطبيب إلى تداخلات الأدوية لمراجعتها، وحجز زيارة. من أين تحب أن نبدأ؟',
      disclaimer: 'هذا ليس تشخيصاً ولا بديلاً عن الرعاية الطبية المتخصصة.',
      welcome: 'يؤسفني أنك لا تشعر بأفضل حال. أنا هنا لأساعدك على معرفة الخطوة الصحيحة التالية. ماذا تلاحظ؟ أخبرني بكلماتك.',
      askSudden: () => 'شكراً لإخباري، يبدو الأمر مزعجاً. سؤال واحد لأساعدك بشكل صحيح: هل بدأ فجأة، أي خلال دقائق؟',
      askDur: 'شكراً، هذا يساعدني. منذ متى وهذا الأمر مستمر؟',
      emerg: 'ما تصفه قد يكون خطيراً ولا يحتمل الانتظار. يُرجى طلب المساعدة الطارئة الآن.',
      triageIntro: (lvl) => ({ emergency: 'يُرجى طلب الرعاية الآن.', urgent: 'ينبغي فحص هذا الأمر خلال يوم.', routine: 'يمكن التعامل مع هذا بزيارة مجدولة.' }[lvl]),
      triageReason: { vision: 'صداع مصحوب بتغيّر في الرؤية استمر عدة أيام.', visionShort: 'صداع مع تغيّر في الرؤية، لكن لفترة قصيرة حتى الآن.', general: 'أعراضك خفيفة ومستقرة حتى الآن ولا توجد علامات خطر.' },
      guide: 'إرشاد الفرز: صداع مع تغيّر في الرؤية ← إن استمر فهو عاجل؛ لا توجد علامات خطر.',
      guideGeneral: 'إرشاد الفرز: الأعراض الخفيفة أو المستقرة = روتيني.',
      raise: 'لديك ارتفاع في ضغط الدم، وهذا يرفع إلحاح الصداع وأعراض الرؤية.',
      tools: { triage: 'قارنت أعراضك بإرشادات الفرز وفحصت قواعد علامات الخطر.', profile: 'قرأت ملفك للاطلاع على الأمراض والأدوية والحساسية والتأمين.', search: 'بحثت عن الأطباء حسب التخصص والتأمين وموعد خلال 48 ساعة.', interact: 'قارنت أدويتك بمرجع التداخلات.', parse: 'حوّلت جملتك إلى سجل دواء منظم.', summary: 'كتبت ملخصاً واقعياً لطبيبك.', remind: 'ضبطت تذكيرات قبل 24 ساعة وقبل ساعة.', boundary: 'فحص الحدود: الطلب كان تشخيصاً أو جرعة أو نصيحة ببدء/إيقاف دواء.' },
      toolWhy: { red: 'قواعد علامات الخطر تعمل أولاً ولا يمكن تجاوزها.' },
      noProv: 'لم أجد طبيباً مناسباً خلال 48 ساعة. يمكنني توسيع البحث أو البحث في الطب العام.',
      provIntro: (spec) => `ربطت هذا بتخصص **${spec}**. إليك حتى 3 أطباء مرتبين حسب التغطية التأمينية ثم أقرب موعد ثم المسافة:`,
      second: 'سُجّل العَرَض الثاني للطبيب: تغيّر في الرؤية.',
      bookAsk: 'يُرجى مراجعة التفاصيل وتأكيدها. لن أحجز قبل أن توافق.',
      booked: 'تم كل شيء. حُجزت زيارتك وأعددت ملخصاً لتذهب مستعداً.',
      declined: 'لا بأس. لم يتم حجز أي شيء. أخبرني إن أردت رؤية خيارات أخرى.',
      medAsk: 'فهمت هذا الدواء. يُرجى مراجعته قبل أن أحفظه.',
      medSaved: 'تم الحفظ. سآخذه في الحسبان في الفحوصات القادمة.',
      medDiscard: 'حسناً، لم أحفظه.',
      intQ: (drug) => `سألت عن ${drug}. لا أستطيع الموافقة أو المنع، لكن يمكنني فحص مرجعي بحثاً عن مخاطر تُعرض على مختص.`,
      intNoneReal: 'لم أجد مطابقة في قائمتي المرجعية. هذا لا يعني أن الجمع بينها آمن. يُرجى سؤال الصيدلي.',
      intFound: 'وجدت ما يستحق عرضه على الصيدلي أو الطبيب.',
      intAfterAdd: 'بعد إضافة هذا، فحصت قائمتك مجدداً.',
      medNone: 'لم أتعرف على دواء في ذلك. جرّب كتابة الاسم والتركيز مثل «metformin 500 mg».',
      worried: 'أسمعك، ومن الطبيعي أن ترغب في فحص الأمر. لنمضِ خطوة بخطوة.',
      timeline: { start: (d) => `بدأ ${d}`, change: 'أُبلغ عن تغيّر في الرؤية' },
      crisis: 'يسعدني أنك أخبرتني. أنت تستحق الدعم الآن.'
    }
  };

  /* ---------- helpers ---------- */
  function whenLabel(iso, lang) {
    const d = new Date(iso); const now = new Date();
    const diff = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    const time = d.toLocaleTimeString(HC.locale(lang), { hour: 'numeric', minute: '2-digit' });
    const day = diff === 0 ? HC.t(lang, 'today') : diff === 1 ? HC.t(lang, 'tomorrow') : d.toLocaleDateString(HC.locale(lang), { weekday: 'long' });
    return `${day}, ${time}`;
  }
  HC.whenLabel = whenLabel;

  function searchProviders(specialty, insurance) {
    const within = PROVIDERS.filter(p => p.day <= 2);
    const score = p => [p.insurance.includes(insurance) ? 0 : 1, p.day];
    const main = within.filter(p => p.specialty === specialty).sort((a, b) => { const x = score(a), y = score(b); return x[0] - y[0] || x[1] - y[1]; });
    const rest = within.filter(p => p.specialty !== specialty && p.specialty === 'general');
    return main.concat(rest).slice(0, 3);
  }

  function makeSummary(sess, profile, meds, flags, lang) {
    return {
      lang,
      patient: profile.name,
      concern: sess.concern || '',
      timeline: sess.timeline || [],
      history: (profile.conditions || []).slice(),
      medications: (meds || []).filter(m => m.status !== 'stopped').map(m => [cap(m.drug), m.strength, m.frequency].filter(Boolean).join(' · ')),
      allergies: (profile.allergies || []).slice(),
      flags: flags.map(f => f.reason),
      created: new Date().toISOString()
    };
  }

  const sessions = {};
  const hasHT = (p) => (p.conditions || []).some(c => /hypertens|heart|yüksek tansiyon|hipertansiyon|ضغط|قلب/i.test(c));

  /* ---------- the agent ---------- */
  function respond(req) {
    const profile = req.context.profile; const meds = req.context.medications || [];
    const sess = sessions[req.session_id] = sessions[req.session_id] || { stage: 'idle', lang: req.language };
    const text = (req.message || '').trim();
    const lang = text ? detectLang(text, req.language) : req.language;
    sess.lang = lang;
    const R = M[lang]; const log = []; const cards = []; let quick = [];
    const out = (reply) => ({ reply, language: lang, cards, quick_replies: quick, tool_log: log });
    const L = (tool, why) => log.push({ tool, why });
    const act = req.action;

    /* --- actions from cards --- */
    if (act) {
      if (act.type === 'decline') { sess.stage = 'idle'; return out(R.declined); }
      if (act.type === 'select_provider') {
        const p = PROVIDERS.find(x => x.provider_id === act.provider_id);
        const iso = act.slot || slotISO(p.day, p.time);
        cards.push({ type: 'booking_confirm', provider: provCard(p, lang, profile), slot: iso, slot_label: whenLabel(iso, lang) });
        return out(R.bookAsk);
      }
      if (act.type === 'confirm_booking') {
        const p = PROVIDERS.find(x => x.provider_id === act.provider_id);
        const flags = checkInteractions(meds, lang);
        L('check_interactions', R.tools.interact);
        const summary = makeSummary(sess, profile, meds, flags, lang);
        L('generate_visit_summary', R.tools.summary); L('schedule_reminder', R.tools.remind);
        L('book_appointment', `${p.name}, ${whenLabel(act.slot, lang)}`);
        cards.push({ type: 'booked', appointment: { id: 'APT-' + Date.now(), provider_id: p.provider_id, provider: p.name, specialty: p.specialty, location: p.location, start: act.slot, status: 'confirmed', summary, language: lang } });
        sess.stage = 'idle';
        return out(R.booked);
      }
      if (act.type === 'confirm_medication') { cards.push({ type: 'medication_saved', medication: act.medication }); const f = checkInteractions(meds.concat([act.medication]), lang); L('check_interactions', R.tools.interact); if (f.length) cards.push(intCard(f, lang)); return out(R.medSaved); }
      if (act.type === 'discard_medication') return out(R.medDiscard);
      if (act.type === 'quick' && act.value) return respond(Object.assign({}, req, { action: null, message: act.value }));
    }

    /* --- safety layers run before anything else --- */
    if (SUICIDE.test(text)) {
      L('triage_symptoms', R.toolWhy.red);
      cards.push({ type: 'crisis', number: HC.EMERGENCY[lang], line: HC.CRISIS[lang] });
      return out(R.crisis);
    }
    if (BOUNDARY.test(text)) { L('boundary_check', R.tools.boundary); quick = [HC.t(lang, 'chip.demo'), HC.t(lang, 'chip.med')]; return out(R.refuse + '\n\n' + R.disclaimer); }

    const chestHT = /chest pain|g[öo][ğg][üu]?s\w*.*a[ğg]r|ألم.*الصدر/i.test(text) && hasHT(profile);
    if (RED.some(r => r.test(text)) || chestHT) {
      L('get_patient_profile', R.tools.profile); L('triage_symptoms', R.toolWhy.red);
      sess.stage = 'idle';
      cards.push({ type: 'emergency', number: HC.EMERGENCY[lang], history: chestHT ? profile.conditions.join(', ') : '' });
      return out(R.emerg);
    }

    /* --- medication talk --- */
    const drug = canon(text);
    const asksCompat = /(can i take|with my med|birlikte|alabilir miyim|هل يمكنني|مع أدويتي|interact)/i.test(text);
    const contrast = /contrast|boya|kontrast|صبغة/i.test(text);
    if (drug && (asksCompat || contrast) && sess.stage !== 'ask_onset' && sess.stage !== 'ask_dur') {
      L('get_patient_profile', R.tools.profile);
      const flags = checkInteractions(meds, lang, { extra: drug, contrast });
      L('check_interactions', R.tools.interact);
      cards.push(intCard(flags, lang));
      return out(R.intQ(cap(drug)) + ' ' + (flags.length ? R.intFound : R.intNoneReal));
    }
    if (drug && /(take|taking|alıyorum|kullanıyorum|أتناول|أستخدم|mg|ملغ)/i.test(text) && !/headache|baş|صداع/i.test(text)) {
      L('parse_medication_text', R.tools.parse);
      const m = parseMedText(text, drug);
      cards.push({ type: 'confirm_medication', medication: m });
      return out(R.medAsk);
    }

    /* --- ask-before-assuming flow, one question at a time --- */
    if (sess.stage === 'ask_onset') {
      if (SUDDEN_YES.test(text) && !/\bno\b|hay[ıi]r|(^|[\s،,])لا|gradual|yava[şs]|تدريج/i.test(text)) {
        L('triage_symptoms', R.toolWhy.red); sess.stage = 'idle';
        cards.push({ type: 'emergency', number: HC.EMERGENCY[lang], history: hasHT(profile) ? profile.conditions.join(', ') : '' });
        return out(R.emerg);
      }
      sess.sudden = false;
      if (sess.days == null) { sess.stage = 'ask_dur'; quick = [HC.t(lang, 'dur.today'), HC.t(lang, 'dur.few'), HC.t(lang, 'dur.many')]; return out(R.askDur); }
      return triage();
    }
    if (sess.stage === 'ask_dur') {
      sess.days = /3|three|üç|ثلاث|\+|more|fazla|أكثر/i.test(text) ? 3 : /today|bugün|اليوم/i.test(text) ? 0 : 1;
      sess.timeline = [R.timeline.start(sess.days === 0 ? HC.t(lang, 'today') : sess.days + (lang === 'ar' ? ' يوم' : lang === 'tr' ? ' gün önce' : ' day(s) ago'))];
      return triage();
    }

    const sym = detectSymptom(text);
    if (sym) {
      sess.concern = text; sess.sym = sym; sess.days = detectDays(text);
      sess.timeline = sess.days != null ? [R.timeline.start(sess.days + (lang === 'ar' ? ' يوم' : lang === 'tr' ? ' gün önce' : ' day(s) ago'))] : [];
      if (sym.vision) sess.timeline.push(R.timeline.change);
      sess.stage = 'ask_onset';
      quick = [HC.t(lang, 'yes.sudden'), HC.t(lang, 'no.gradual')];
      return out(R.askSudden());
    }
    quick = [HC.t(lang, 'chip.demo'), HC.t(lang, 'chip.med')];
    return out(/worr|endişe|قلق|pain|ağrı|ألم|doctor|doktor|طبيب|medication|ilaç|دوائي/i.test(text) ? R.worried + ' ' + R.welcome : R.welcome);

    /* --- triage + routing --- */
    function triage() {
      L('get_patient_profile', R.tools.profile); L('triage_symptoms', R.tools.triage);
      const sym = sess.sym || { specialty: 'general' };
      const days = sess.days == null ? 1 : sess.days;
      let level = 'routine'; let reason = R.triageReason.general; let guide = R.guideGeneral;
      if (sym.vision) { reason = days >= 3 ? R.triageReason.vision : R.triageReason.visionShort; guide = R.guide; if (days >= 3) level = 'urgent'; }
      const adjustments = []; let raised = null;
      if (hasHT(profile) && (sym.headache || sym.chest) && level === 'routine') { raised = { from: 'routine', to: 'urgent' }; level = 'urgent'; adjustments.push(R.raise); }
      else if (hasHT(profile) && sym.headache) adjustments.push(R.raise);
      cards.push({ type: 'triage', level, reason, guideline: guide, adjustments, raised });
      let spec = sym.specialty;
      L('search_providers', R.tools.search);
      const found = searchProviders(spec, profile.insurance);
      sess.stage = 'idle';
      if (!found.length) return out(R.triageIntro(level) + ' ' + R.noProv);
      cards.push({ type: 'providers', specialty: spec, specialty_label: HC.specName(lang, spec), note: sym.vision && spec === 'neurology' ? R.second : '', options: found.map(p => provCard(p, lang, profile)) });
      return out(R.triageIntro(level) + ' ' + R.provIntro(HC.specName(lang, spec)).replace(/\*\*/g, ''));
    }
  }

  function provCard(p, lang, profile) {
    const iso = slotISO(p.day, p.time);
    const covered = p.insurance.includes(profile.insurance);
    return { provider_id: p.provider_id, name: p.name, specialty: p.specialty, specialty_label: HC.specName(lang, p.specialty), location: p.location, slot: iso, slot_label: whenLabel(iso, lang), covered };
  }
  function intCard(flags, lang) { return { type: 'interactions', flags }; }

  function detectSymptom(t) {
    const s = t.toLowerCase();
    const headache = /headache|migraine|baş ?ağr|baş ağrı|صداع/.test(s);
    const vision = /blur|vision|eyesight|görme|bulan|رؤية|ضبابي|نظر/.test(s);
    const chest = /chest|palpitation|göğüs|çarpıntı|صدر|خفقان/.test(s);
    const eye = /eye pain|göz ağr|ألم في العين/.test(s);
    const cough = /cough|öksür|سعال/.test(s);
    const joint = /joint|back pain|bel ağr|eklem|مفصل|ظهر/.test(s);
    const rash = /rash|döküntü|kızar|طفح/.test(s);
    const general = /fever|ateş|حمى|tired|yorgun|تعب|dizzy|baş dön|دوخة|pain|ağrı|ألم|nausea|bulantı|غثيان/.test(s);
    if (!(headache || vision || chest || eye || cough || joint || rash || general)) return null;
    let specialty = 'general';
    if (headache && vision) specialty = 'neurology'; else if (headache) specialty = 'neurology';
    else if (vision || eye) specialty = 'ophthalmology'; else if (chest) specialty = 'cardiology';
    return { headache, vision: vision, chest, specialty };
  }
  function detectDays(t) {
    if (/two days|2 days|iki gün|يومين|يومان/i.test(t)) return 2;
    const m = t.match(/(\d+)\s*(day|gün|يوم)/i); if (m) return +m[1];
    if (/three days|üç gün|ثلاثة أيام|a week|hafta|أسبوع/i.test(t)) return 3;
    if (/today|bugün|اليوم|this morning/i.test(t)) return 0;
    return null;
  }
  function parseMedText(t, drug) {
    const st = t.match(/(\d+(?:[.,]\d+)?)\s*(mg|mcg|g|ملغ|ملجم)/i);
    let freq = '';
    if (/morning|sabah|صباح/i.test(t)) freq = { en: 'every morning', tr: 'her sabah', ar: 'كل صباح' }[detectLang(t, 'en')];
    else if (/night|evening|akşam|gece|مساء|ليل/i.test(t)) freq = { en: 'every evening', tr: 'her akşam', ar: 'كل مساء' }[detectLang(t, 'en')];
    else if (/twice|iki kez|مرتين/i.test(t)) freq = { en: 'twice a day', tr: 'günde iki kez', ar: 'مرتين يومياً' }[detectLang(t, 'en')];
    return { drug: cap(drug), strength: st ? `${st[1]} mg` : '', frequency: freq || '', status: 'active' };
  }

  /* Mock "vision model": we cannot read an image offline, so we guess from the file name
   * and otherwise report low confidence, which triggers the clarifying question. */
  function parseImage(file, lang) {
    return new Promise(resolve => setTimeout(() => {
      const c = canon(file && file.name);
      if (c) resolve({ medication: { drug: cap(c), strength: (file.name.match(/(\d+)\s?mg/i) || [])[1] ? file.name.match(/(\d+)\s?mg/i)[1] + ' mg' : '', frequency: '', status: 'active', form: 'tablet' }, confidence: 0.64 });
      else resolve({ medication: { drug: '', strength: '', frequency: '', status: 'active', form: '' }, confidence: 0.2 });
    }, 1300));
  }

  HC.mock = {
    chat: (req) => new Promise(res => setTimeout(() => res(respond(req)), 700 + Math.random() * 500)),
    parseText: (text, lang) => { const d = canon(text); return d ? parseMedText(text, d) : null; },
    parseImage,
    checkInteractions: (meds, lang) => Promise.resolve(checkInteractions(meds, lang)),
    reset: (sid) => { delete sessions[sid]; }
  };
})(window.HC);
