# Sarix v0.1.0 — Release Notes (draft, publish NAHI)

> **Status:** Draft. Ye notes taiyaari ke liye hain; release tabhi hoga jab
> Sir alag se haan kahein. Tag `v0.1.0` abhi bana nahi hai.
> **Sachhe number:** Wave 2 verified (26 Dec 2026) — 472 test pass, 2 skip
> (tesseract + live OCR build VM par nahi the), benchmark 125/125.
> Wave 1 number tha: 180 test pass, 1 skip, bench 52/52.
> **Wave 3 number (leader verified 26 Dec 2026):** tests `771 pass, 1 skip (772 ran)`,
> benchmark `171/171 pass`, date `26 Dec 2026`.
> Wave 3 number leader ne asal run se bhara hai.

---

## Ek line me

**Sarix — Sovereign Screen Operator. Rule Every Screen.** 👑
Tum task bolo (English / Hindi / Hinglish), Sarix plan banata hai, har step
ko hard safety policy se check karta hai, sandbox ke andar kaam karta hai,
result verify karta hai, aur hash-chained audit log me sab likh deta hai.

> Bolte hi ho gaya — with permission, proof, and a kill switch.

## Ye alpha hai, finished product nahi

v0.1.0 ek **working core** hai. Jo chalta hai wahi neeche likha hai; jo
nahi chalta, wo bhi saaf likha hai. Koi inflated claim nahi.

### ✅ Kya chalta hai

- **CLI operator loop** — `do "<task>"`: planner → policy check → executor →
  verifier, dry-run preview, aur har step se pehle kill-switch check.
- **Hinglish / Hindi / English intent parsing** — "report file dhundho",
  "naam badlo X se Y", "mail draft karo … ko", "ruk / stop / band karo".
- **Sandboxed Linux file operator** — find, rename, read, write, list sirf
  sandbox directory ke andar. Bahar ke path reject. Delete matlab trash
  folder me move, asal delete kabhi nahi.
- **Browser extraction (read-only)** — page ka title, text, links, forms.
  Local `file://` / `data:` page offline bhi chalte hain.
- **Policy engine (the Shield)** — approval tiers T0–T5. Model sirf action
  propose karta hai; alag deterministic policy engine decide karta hai.
  Model apne action khud approve nahi kar sakta.
- **Hash-chained audit log** — har event SHA-256 se chained; tampering se
  chain toot ti hai aur `verify()` batata hai kahan.
- **Kill switch** — file-based, dusra process bhi Sarix ko rok sakta hai.
- **Model router, BYOK** — NVIDIA, Gemini, OpenAI, OpenRouter, ya local
  Ollama environment key se. Key nahi? Deterministic offline rule engine
  se Sarix phir bhi chalta hai. Keys kabhi print/log nahi hoti.
- **Local memory** — SQLite remember/recall, task history. Local-first;
  default me kuch machine se bahar nahi jata.
- **MCP server** — stdio JSON-RPC 2.0: `sarix_do`, `sarix_policy_check`,
  `sarix_audit_verify`, `sarix_stop`.
- **Vision interface** — tesseract ho to OCR; na ho to Sarix saaf bolta hai,
  text invent nahi karta.
- **Benchmark harness** — 125 real offline tasks (Wave 2). Khud chalao:
  `python3 -m sarix.bench2`. Failures chhupaye nahi jate.
- **Overlay UI** — standalone page: task input, replay timeline, timer,
  dikhai dene wala kill-switch button. Zero external CDN.

### 🚧 Kya NAHI chalta abhi (labelled, chhupaya nahi)

- ❌ Windows / macOS / Android operator — adapters/scaffold hain, asli
  machine par verified nahi. Label tabhi badlega jab asli test pass ho.
- ❌ Voice control live — interface hai, asli mic/STT test baaki hai.
- ❌ Full desktop clicking / mouse control — CDP client hai, asli Chrome
  par verified nahi; extraction read-only hai.
- ❌ Screenshot capture live — OCR diye gaye image file par chalta hai.
- ❌ Cloud sync, team/enterprise layer, skill marketplace — roadmap.
  Safety layer kabhi paywall nahi hogi.

## Safety promise 🛡️

| Tier | Kya | Rule |
|------|-----|------|
| **T0** | Read / look / extract | Auto — hamesha audited |
| **T1** | Reversible write (rename, draft, sandbox write) | Auto — audited, undoable |
| **T2** | Send (mail, message, post) | **Tumhari approval, har baar** |
| **T3** | Delete | **Approval** + file list + trash, oblivion nahi |
| **T4** | Pay / paisa kharch | **Kabhi auto nahi.** Explicit approval hi |
| **T5** | Secrets padhna, log delete, policy bypass | **Blocked. Hamesha.** |

Hum ye daava nahi karte ki system har prompt injection se hamesha bacha
rahega — imaandari se koi nahi kar sakta. Vaada defence in depth ka hai:
goal lock, policy tiers, approval gates, audit chain, kill switch.

## Number, receipts ke saath

| Metric | Wave 1 (25 Dec 2026) | Wave 2 (26 Dec 2026) | Wave 3 |
|--------|----------------------|----------------------|--------|
| Test suite | 180 pass, 1 skip | 472 pass, 2 skip | `771 pass, 1 skip (772 ran)` |
| Benchmark | 52/52 | 125/125 | `171/171 pass` |
| Machine | Linux VM, Python 3.12 | Linux VM, Python 3.12 | `26 Dec 2026` |

Benchmark local aur offline hai; dusre agent se tulna abhi nahi ki gayi,
isliye "sabse best" wala daava bhi nahi hai. Number khud verify karo:

```bash
python3 -m unittest discover -s tests -v
python3 -m sarix.bench2
```

## Install

Requirements: **Python 3.12+**. Core stdlib-only hai — zero dependency,
zero `pip install`.

```bash
git clone [REPO-URL] sarix
cd sarix
python3 -m sarix.cli --help
python3 -m sarix.cli do "report file dhundho" --dry-run
```

`[REPO-URL]` publish din leader bharega. PyPI par `sarix` naam pehle se
kisi aur ka hai (dekho `docs/PUBLISH-CHECKLIST.md` §1) — isliye
`pip install sarix` is project ka install raasta **nahi** hai.

## "Quantum-inspired", imaandari se ⚛️

Sarix quantum-*inspired* engineering use karta hai — parallel plan
exploration, approval-gate par plan ka ek permitted action me collapse,
plan scoring/pruning, API-first shortcut. Ye kisi quantum computer par
nahi chalta, aur aisa daava hum nahi karte. Waisa hi ASI par: architecture
ASI-ready hai, ASI hone ka daava nahi — wo shabd sirf benchmark proof ke
baad.

## Known limitations (v0.1.0)

- Sirf Linux par verified; Windows/macOS/Android asli-machine test baaki.
- Model live-call verification key milne par hoga; offline rule engine
  verified hai.
- Encryption abhi custom HMAC-based construction hai; SQLCipher/AEAD par
  jaana roadmap me hai — isliye ise bank-grade mat samjho.
- Desktop app (Tauri) scaffold hai, build verified nahi.
- Naam "Sarix" par pehle se dusre trademark/product maujood hain
  (collision HIGH — `docs/PUBLISH-CHECKLIST.md` §1). Professional
  trademark jaanch publish se pehle ka hard gate hai.
  `{{NOT_AFFILIATED_LINE — legal salah ke baad leader bharega, ya hatayega}}`

## License

Code **Apache-2.0** (LICENSE dekho). Naam "Sarix" aur logo
trademark-reserved hain (TRADEMARK.md) — fork apne naam se ship karo.

---

*Lane 12, Wave 3 taiyaari. Draft hai — kuch publish nahi hua.
Repo URL publish din bharega.*
