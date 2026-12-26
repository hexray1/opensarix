# Sarix — Naam Faisla Pack (Sir ke faisle ke liye)

> **Status:** Sirf faisla-pack hai. Naam 'Sarix' Sir ka confirm hai — ye file
> naam badalne ka order nahi hai, aur isse kuch publish / signup / kharid
> nahi hota. Faisla Sir ka hai.
> **Research date:** 26 Dec 2026. Ye legal advice **nahi** hai — trademark
> par professional jaanch chahiye (neeche §3).
> **Aadhaar:** `docs/PUBLISH-CHECKLIST.md` §1 (Wave 2) + is lane ki fresh
> public-API jaanch (PyPI / npm / GitHub / RDAP, 26 Dec 2026).

---

## 1. Collision HIGH — pura saboot

### 1.1 Exact 'Sarix' pehle se maujood (6 bade takraav)

| # | Kaun | Saboot | Risk |
|---|------|--------|------|
| 1 | **Pelco Sarix®** | Surveillance camera product line, ® registered mark spec sheets me | Registered trademark, badi company, camera/screen-adjacent field |
| 2 | **SARIX SA** (Switzerland, 1993 se) | Precision Micro EDM maker; live website `sarix.com` | Exact naam + .com unke paas, 30+ saal purani company |
| 3 | **Sarix GmbH/Srl** (Bolzano, Italy, 2013 se) | Software company — IoT, embedded, HMI, cloud (Clutch profile) | Exact naam, **software field hi hai** |
| 4 | **PyPI `sarix`** (AvixoSec) | Fresh jaanch 26 Dec 2026: `pypi.org/pypi/sarix/json` → **200**, version **0.4.5**, summary "Semantic security verification CLI for scanner alerts and AI-written code", author "Sarix Maintainers" | **Sabse seedha takraav:** developer tool, Python package naam taken |
| 5 | **GitHub user `sarix`** | Fresh jaanch 26 Dec 2026: `api.github.com/users/sarix` → **200**, account **5 Apr 2014** se, 0 public repo, 0 follower | Exact handle taken (purana khaali account, par claim nahi ho sakta bina GitHub process ke) |
| 6 | **Sarix (YouTube creator)** + dash3 "Sarix" AI persona | Search sanket ~463K subscribers; AI workforce listing me exact naam | Handle/SEO confusion, AI space me ek aur istemal |

### 1.2 Sound-alike (bolne me takraav)

Saarix/SAARIX (SaaS & AI WordPress theme + demo pages), Syarix (AI agents
company, syarix.com), Siarix (AI control plane) — teeno AI/software space
me hi hain. Bolne me Sarix ≈ Saarix, confusion pakka.

### 1.3 Nishkarsh

Naam khaali nahi hai: **1 registered trademark + 2 exact-naam companies
(ek software) + PyPI taken + GitHub handle taken + .com taken.** Iska
matlab naam chhodna hi padega, ye nahi hai — matlab hai publish se pehle
professional trademark jaanch zaroori hai, aur exact naam har jagah
milne ki ummeed kam hai. Backup pattern §2 me hai.

Sources (Wave 2 checklist §1 se): Pelco spec sheet/manual (pelco.com),
SARIX SA (sarix.com), Sarix GmbH/Srl (clutch.co/profile/sarix-gmbhsrl),
PyPI (pypi.org/project/sarix/), Saarix theme, Syarix (syarix.com/about/).

---

## 2. Availability jaanch — 26 Dec 2026 (public API, sach label ke saath)

> ⚠️ **Sach label:** 404 ka matlab hai "is samay registry me nahi mila —
> available **lagta** hai". Pakka daava nahi: naam reserved/blocked ho
> sakta hai, ya jaanch aur claim ke beech koi le sakta hai. Final pakki
> jaanch claim/publish ke samay hi hogi, Sir ki haan ke baad.

### 2.1 PyPI (pypi.org JSON API)

| Naam | Result | Matlab |
|------|--------|--------|
| `sarix` | **200 — taken** (v0.4.5, security CLI) | Exact naam nahi milega |
| `sarix-operator` | 404 — available lagta hai | **Sabse saaf backup:** brand + descriptor |
| `sarix-ai` | 404 — available lagta hai | Chhota, par generic |
| `getsarix` | 404 — available lagta hai | Domain/handle pattern se match (§2.4) |
| `sarixos` | 404 — available lagta hai | OS wala daava zyada bada lag sakta hai |
| `sarix-hq` / `sarixhq` / `sarix-app` / `sarix-core` / `sovereign-sarix` | 404 — available lagte hain | Extra options |

### 2.2 npm (registry.npmjs.org)

`sarix`, `sarix-ai`, `getsarix`, `sarix-operator` — chaaro **404,
available lagte hain.** npm par exact `sarix` bhi khaali lagta hai
(PyPI se ulta).

### 2.3 GitHub handle (api.github.com/users/)

| Handle | Result |
|--------|--------|
| `sarix` | **200 — taken** (2014 se, 0 repo) |
| `getsarix` | 404 — available lagta hai |
| `sarix-ai` | 404 — available lagta hai |
| `sarixhq` | 404 — available lagta hai |
| `sarix-operator` | 404 — available lagta hai |

Note: apne account/org ke neeche repo naam `sarix` aam taur par sambhav
hai (repo naam owner-wise unique hota hai) — par AvixoSec/sarix se
search confusion rahega.

### 2.4 Domain (RDAP jaanch)

| Domain | RDAP result | Matlab |
|--------|-------------|--------|
| `sarix.com` | 200 — **registered** (SARIX SA ki live site) | Taken |
| `sarix.app` | 200 — **registered** | Taken |
| `sarix.in` | 200 — **registered** | Taken |
| `sarix.io` | 404 — unregistered **lagta** hai | Registrar par pakki jaanch baaki |
| `sarix.dev` | 404 — unregistered **lagta** hai | Registrar par pakki jaanch baaki |
| `sarix.co.in` | 404 — unregistered **lagta** hai | Registrar par pakki jaanch baaki |
| `getsarix.com` | 404 (Verisign RDAP) — unregistered **lagta** hai | Pattern-match option |
| `sarixhq.com` | rdap.org 404, Verisign timeout — **lagta hai khaali, pakka nahi** | Registrar par jaanch baaki |
| `sarix.ai` / `getsarix.ai` | 403/400 — **unknown**, RDAP ne jawab nahi diya | Koi daava nahi; registrar par hi pata chalega |

Seema sach: RDAP 404 = registry me record nahi mila; premium/reserved
pricing ya registrar-block isse nahi dikhta. Kharid Sir ki haan + card
ke bina nahi hogi — is lane me kuch kharida nahi gaya.

### 2.5 Ek-pattern sujhav (jo bhi chunein, sab jagah ek)

- **Pattern G (get-):** PyPI `getsarix` + GitHub `getsarix` + domain
  `getsarix.com` (lagta khaali) — teeno jagah ek naam, SEO ek jagah.
- **Pattern O (operator):** PyPI `sarix-operator` + GitHub
  `sarix-operator` + domain `sarix.dev`/`sarix.io` (lagte khaale) —
  descriptor saath chalta hai, trademark confusion kam.

---

## 3. India trademark — Class 9 + 42 raasta, cost, samay

> Ye aam jaankari hai, legal advice nahi. **Professional jaanch chahiye**
> — khaaskar is naam par, jahan pehle se registered/foreign marks hain.

### 3.1 Class kyun 9 + 42 dono

- **Class 9** = downloadable/installable software (desktop app, mobile
  app, SDK) — Sarix ka core yahi hai.
- **Class 42** = SaaS / online non-downloadable software, cloud/AI
  service — cloud/team layer aate hi ye lagega.
- Sirf ek class = dusri class me koi aur wahi naam le sakta hai; isliye
  software brand aam taur par dono me file karte hain.

### 3.2 Govt fee (IP India, Form TM-A, e-filing, per class per mark)

| Applicant | Per class | Class 9 + 42 kul |
|-----------|-----------|------------------|
| Individual / DPIIT startup / small enterprise (Udyam) | ₹4,500 | **₹9,000** |
| Company/LLP (bina DPIIT/Udyam proof) | ₹9,000 | **₹18,000** |

Source: IP India "Forms & Official Fees" (ipindia.gov.in) — Trade Marks
Rules 2017, First Schedule. Paper filing ₹500/class zyada. Renewal
10 saal baad ₹9,000/class (TM-R). Opposition/counter-statement (TM-O)
₹2,700/class agar kabhi aaye.

### 3.3 Professional cost (search + filing, bazaar sanket)

- Sirf search/report: ~₹500–₹2,000 (ek service par ₹999, dusri par
  ₹1,499 likha mila).
- Search + filing professional fee: ~₹1,000–₹15,000 per class ke beech
  alag-alag services par (₹999, ₹3,499, ₹8,500, ₹12,000 ke udaharan
  mile) + 18% GST professional fee par.
- Matlab Class 9+42 ka kul andaz (individual): govt ₹9,000 +
  professional ~₹2,000–₹24,000 + GST — **quote liye bina pakka number
  nahi.** Sasta wala hamesha achha nahi; is naam par search ki quality
  hi asal cheez hai.

### 3.4 Process ke steps aur samay

1. **Clearance search** — register me identical + phonetic-similar marks,
   sambandhit classes me (1–2 din).
2. **Form TM-A file** — IP India portal, application number usi din.
3. **Formality check** — kuch din se kuch hafte.
4. **Examination** — examiner Section 9 (distinctive hai ya nahi) +
   Section 11 (purane mark se takraav) par report; aam taur par
   2–6 mahine me.
5. **Reply/hearing** — objection aaye to 1 mahine me jawab; hearing
   lage to mahine aur.
6. **Trade Marks Journal me advertisement** — acceptance ke baad.
7. **Opposition window — 4 mahine, kanoon se fixed**, kam nahi ho sakta.
   Koi oppose kare to counter-statement 2 mahine me; ladai 1–3 saal
   tak ja sakti hai.
8. **Certificate** — bina opposition ke; validity filing date se
   **10 saal**, renewable.

**Kul samay (bina opposition):** sources 6–12 mahine se 12–24 mahine
tak kehte hain — sach ye hai ki Registry koi timeline guarantee nahi
deta; 4 mahine opposition window pakka lagega. "TM" nishaan filing ke
baad use ho sakta hai, "®" sirf registration ke baad.

### 3.5 Professional search kyun zaroori (is naam par khaaskar)

- Pelco Sarix® registered hai, SARIX SA + Italian software company
  exact naam par hain — ye marks India me file hain ya nahi, kin
  classes me hain, aur hamari specification unse kitni door hai, ye
  register ki gehri jaanch se hi pata chalega; khud ki upar-upar search
  phonetic/related-class takraav chhod deti hai.
- Galat specification ya galat class = objection/opposition me paisa
  aur saal barbaad; sahi drafting professional ka kaam hai.
- Publish ke baad naam badalna sabse mehenga padta hai (users, links,
  SEO, package naam) — isliye jaanch publish se **pehle**.

Sources: IP India fees page (ipindia.gov.in/pages/trade-marks/learn/
forms-and-official-fees); process/timeline guides (trademarkregistration
office.in, vakillabs.com, incorpx.io — Dec 2026 updated); class 9/42
guides (prodigylegal.com, selvams.com); professional fee sanket
(corpbridge.in/pricing, globaltrademarkcompany.com,
companyavenueadvisory.com, legalclarity.org).

---

## 4. Options — faisla Sir ka

| | A. Naam rakho, risk ke saath | B. Wahi brand + backup package/handle naam | C. Naya naam |
|---|---|---|---|
| **Kya hoga** | Brand "Sarix — Sovereign Screen Operator" hi rahe; exact naam jahan mile wahan lo (npm `sarix` lagta khaali, domain `sarix.dev`/`.io` lagte khaale), jahan na mile wahan chhodo | Brand Sarix hi rahe; PyPI `sarix-operator` (ya `getsarix`), GitHub `getsarix`/`sarix-operator`, domain `getsarix.com` ya `sarix.dev` — ek pattern sab jagah (§2.5) | Naya coined naam, pehle din se saaf: PyPI/npm/GitHub/domain/trademark sab exact milne ki jaanch karke chuno |
| **Fayda** | Sir ka confirm naam, koi rebrand mehnat nahi; descriptor + alag logo se confusion kam hota hai | Brand bachta hai + har jagah ek consistent naam milta hai; `pip install sarix-operator` saaf pehchan deta hai; SEO ek pattern par jamta hai | Collision risk sabse kam; trademark milne ka chance sabse zyada; global scale par koi purana bojh nahi |
| **Nuksan** | PyPI/GitHub/.com exact naam kabhi nahi milega; Pelco/Italy-company se confusion + opposition ka risk hamesha; search me dusre Sarix upar aayenge | Package naam brand se alag — user ko ek extra naam yaad rakhna padega; trademark risk A wala hi rehta hai (brand wahi hai) | Sir ka confirm naam chhutega; naya naam sochna + saari jaanch dobara; Wave 1–2 ki pehchan/docs badalne padenge |
| **Cost** | Trademark jaanch + filing (Class 9+42 govt ₹9,000 individual + professional) — bina iske risk andha hai | A wali cost + domain (~₹800–₹3,000/saal andaz, TLD par; `.ai` mehenga) — package/handle muft | Nayi jaanch + trademark wahi ₹9,000 govt + professional; rebrand mehnat sabse zyada, par ek baar ki |

**Salah (ek line):** Option **B** — brand Sarix rakho, ek backup pattern
(`getsarix` ya `sarix-operator`) sab jagah lock karo, aur publish se
pehle Class 9/42 professional trademark jaanch karwa lo; jaanch me
bada takraav nikle tabhi Option C par jao.

---

*Lane 11, Wave 3 — 26 Dec 2026. Sirf faisla-pack; kuch publish, signup
ya kharid nahi hua. Naam ka antim faisla Sir ka hai.*

## Sir ka faisla — 26 Dec 2026
Brand naam: **OpenSarix** (Sir: 'OpenSarix', 'Name', 'Brand'). Product Sarix, open-source brand OpenSarix.
Check 26 Dec 2026: PyPI opensarix 404 (khaali lagta hai), npm opensarix 404, GitHub user opensarix 404, web par exact OpenSarix product nahi mila. Ye availability ka sanket hai, trademark clearance nahi — publish se pehle professional jaanch baaki.
