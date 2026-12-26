# Sarix — Launch Pack (drafts only, post NAHI)

> **Status:** Sirf drafts. Show HN / Product Hunt / X par kuch post nahi
> hua, hoga bhi nahi bina Sir ki alag haan ke.
> **Sachhe number:** Wave 2 verified (26 Dec 2026) — 472 test pass,
> 2 skip (tesseract + live OCR build VM par nahi the), benchmark 125/125.
> Wave 1 number tha: 180 test pass, 1 skip, bench 52/52.
> **Wave 3 number (leader verified 26 Dec 2026):** tests `771 pass, 1 skip (772 ran)`,
> benchmark `171/171 pass`. Wave 3 number bhara hai; post sirf Sir ki haan par. Repo/demo URL bhi placeholder: `[REPO-URL]`,
> `[DEMO-URL]`.

## Launch ke niyam (har draft par laagu)

1. **Upvote maangna nahi.** Na HN par, na Product Hunt par, na X par —
   "upvote karo", doston se vote karwana, vote ke badle kuch dena: sab
   band. Ye un platforms ke rules ke khilaf bhi hai aur imaandari ke bhi.
2. **Jhootha number nahi.** Fake stars, fake users, fake downloads,
   badha-chadha benchmark — bilkul nahi. Number wahi jo repo me asal
   run se verify ho, date ke saath.
3. **FOMO nahi.** "Limited time", countdown, "sirf aaj" — nahi.
4. **Jo nahi chalta, wo bhi likho.** Windows/macOS/Android, voice,
   desktop clicking roadmap hai to draft me saaf likha rahega.
5. **Bade shabd claim nahi bante.** Quantum computer par chalne ka ya
   ASI hone ka daava kisi draft me nahi; "quantum-inspired" aur
   "ASI-ready architecture" wali imaandar framing hi rahegi.
6. **Post sirf Sir ki haan par.** Ye file taiyaari hai, permission nahi.

---

## 1. Show HN draft

### Title options (ek chuno; HN style — saaf, bina hype)

1. `Show HN: Sarix – open-source screen operator with a hard safety policy`
2. `Show HN: Sarix – an AI operator that can't approve its own actions`
3. `Show HN: Sarix – Hinglish-first, policy-gated computer operator (Apache-2.0)`

### Body draft

```
Hi HN, I built Sarix, an open-source "Sovereign Screen Operator":
you state a task (English, Hindi, or Hinglish), it plans the steps,
checks each step against a deterministic safety policy, executes
inside a sandbox, verifies the result, and writes a hash-chained
audit log of everything it did.

The design rule I care about most: the model only proposes actions.
A separate policy engine decides. The model can never approve its
own actions. Approval tiers:

- T0 read/extract: auto, always audited
- T1 reversible write (rename, draft): auto, audited, undoable
- T2 send (mail/message/post): your approval, every time
- T3 delete: your approval + file list, goes to trash, never oblivion
- T4 pay/spend: never auto
- T5 read secrets, edit logs, bypass policy: blocked, always

Plus a file-based kill switch ("ruk" / "stop") checked before every
step, dry-run previews, and local-first memory (SQLite). Bring your
own model key (NVIDIA/Gemini/OpenAI/OpenRouter/Ollama) or run fully
offline with the built-in rule engine. It also speaks MCP, so other
agents can use it as hands.

Honest status: this is an alpha core, not a finished product.
What works today: CLI operator loop, Hinglish/Hindi/English intent
parsing, sandboxed Linux file operator, read-only web extraction,
policy engine, audit chain, kill switch, model router, local
memory, MCP server, OCR interface, overlay UI.
What does NOT work yet: Windows/macOS/Android operators, voice,
full desktop clicking, screenshot capture. Those are labelled
stubs/roadmap in the README, not hidden.

Numbers, because receipts matter: 472 pass, 2 skip (Wave 2 verified 26 Dec 2026, kul 474) tests passing
(Wave 1 was 180 pass, 1 skip), local benchmark 125/125 (Wave 2)
(Wave 1: 52/52). Python 3.12, standard library only, zero
dependencies. Apache-2.0; the name/logo are trademark-reserved.

Repo: [REPO-URL]
Demo (15s): [DEMO-URL]

I'd especially like feedback on the policy-tier model: is T0–T5 the
right split, and what would you need before letting an operator
touch your real files?
```

### HN posting notes (leader ke liye)

- Pehla comment khud ka ho: kyun banaya, kya nahi chalta, roadmap.
- Har sawal ka jawab sachha; "quantum/ASI" shabd claim ke roop me kabhi
  nahi — README wali honest framing hi rakho.
- Upvote maangna / doston se vote karwana HN rules ke khilaf hai — nahi.

---

## 2. Product Hunt draft

- **Name:** Sarix
- **Tagline (≤60 chars):** `Open-source screen operator with a hard safety policy`
- **Topics sujhav:** Artificial Intelligence, Open Source, Developer
  Tools, Automation, Productivity
- **Links:** `[REPO-URL]` (website tabhi jab asal site live ho)

### Description draft

```
Sarix is an open-source Sovereign Screen Operator. Say the task in
English, Hindi, or Hinglish — Sarix plans it, checks every step
against a hard safety policy (T0–T5 approval tiers), does it inside
a sandbox, verifies the result, and keeps a tamper-evident audit
log. Sending and deleting always need your approval; paying is
never automatic; reading secrets is blocked outright. A kill switch
stops everything, any time.

Alpha, honestly: CLI + sandboxed Linux file operator + read-only web
extraction + MCP server work today (472 pass, 2 skip (Wave 2 verified 26 Dec 2026, kul 474) tests,
benchmark 125/125 (Wave 2)). Windows/macOS/Android and voice are
roadmap, clearly labelled. Python 3.12, zero dependencies,
Apache-2.0, local-first, bring your own model key — or run offline.
```

### Maker comment draft

```
Hey Product Hunt 👋 I built Sarix because "trust me bro" agents scare
me. An operator that can rename, send, and delete on your machine
needs permission tiers, an audit trail it can't quietly edit, and a
kill switch — so that's the core I built first, before the shiny
parts.

What's real today: the policy engine, sandbox, audit chain, Hinglish
intent parsing, MCP server. What's not: desktop clicking, voice,
Windows/macOS/Android — all labelled as roadmap in the README.
Wave 1 numbers were 180 tests passing and 52/52 on our local
benchmark; current numbers are in the repo.

No fake anything: no inflated user counts, no countdown timers.
Just the code, the tests, and the receipts. Tell me what would make
you trust an operator with your screen.
```

### Gallery shot list (asal screenshot hi, mockup nahi)

1. Terminal: `do "report file dhundho" --dry-run` — plan + policy tiers
2. Overlay UI: task input + kill-switch button dikhta hua
3. Audit log verify output (hash chain OK)
4. Bench run output `125/125 (Wave 2)`
5. Policy tier table (README se)

---

## 3. 15-second demo script

> Poora 60-second script + 15s replay-clip storyboard alag file me hai:
> `docs/DEMO-SCRIPT.md` (hook: "Bolte hi ho gaya"). Neeche chhota wala
> version hai, dono ka matlab ek hi hai.

> Ek hi take, asal terminal. Koi speed-up chhupana nahi; agar command
> slow hai to wahi dikhega. Sandbox folder me pehle se 2-3 test file
> rakho (personal file kabhi demo me nahi).

| Time | Screen par | Bolna / caption |
|------|-----------|-----------------|
| 0–3s | Terminal khula, caption: "Sarix — Rule Every Screen" | "Ye hai Sarix. Tum bolo, operator kaam kare." |
| 3–7s | Type karo: `python3 -m sarix.cli do "report file dhundho" --dry-run` — plan + T0 policy decision dikhe | "Pehle plan, phir permission check. Bina approval kuch nahi hota." |
| 7–11s | Wahi command bina `--dry-run` chalao — file mili, audit entry bani | "Kaam sandbox ke andar, har step audit log me." |
| 11–13s | `python3 -m sarix.cli do "ruk"` — kill switch trip dikhe | "Aur 'ruk' bolte hi sab band. Kill switch hamesha haath me." |
| 13–15s | Bench/test number ki ek line + repo URL caption `[REPO-URL]` | "Open source, Apache-2.0. Receipts repo me hain." |

Backup shot (agar time bache): mail draft command — draft banta hai,
send ke liye approval maangta hai (T2) — ye safety wala point sabse
mazboot hai.

---

## 4. X thread draft (post NAHI, sirf draft)

> Niyam upar wale hi: upvote/retweet maangna nahi, jhootha number nahi,
> FOMO nahi. Har post 280 character ke andar rakha hai; number Wave 2
> verified hai, Wave 3 placeholder bhare bina thread nahi jayega.

```
1/ Bolte hi ho gaya — par bina permission ke nahi. 👑

Sarix bana raha hoon: open-source Sovereign Screen Operator.
Tum task bolo (English/Hindi/Hinglish), Sarix plan + policy check
+ sandbox + audit log ke saath kaam karta hai.

2/ Sabse bada rule: model sirf action propose karta hai.
Alag deterministic policy engine decide karta hai.
Model apne action khud approve nahi kar sakta. Kabhi nahi.

3/ Approval tiers T0–T5:
Read = auto (audited)
Rename/draft = auto (undoable)
Send = tumhari approval, har baar
Delete = approval + trash, oblivion nahi
Pay = kabhi auto nahi
Secrets padhna = blocked, hamesha

4/ Aur kill switch: "ruk" bolte hi sab band.
Har step hash-chained audit log me — Sarix khud chupke se
apna record edit nahi kar sakta.

5/ Imaandari wala hissa: ye alpha core hai.
Aaj chalta hai: CLI, sandboxed Linux file operator,
read-only web extraction, MCP server, Hinglish intent.
Nahi chalta abhi: Windows/macOS/Android, voice,
desktop clicking. README me saaf likha hai.

6/ Number, receipts ke saath (Wave 2, 26 Dec 2026):
472 test pass, 2 skip. Benchmark 125/125.
Khud chala kar verify kar sakte ho — yahi point hai.
771 pass, 1 skip (772 ran) / 171/171 pass

7/ Python, stdlib-only, zero dependency.
Bring your own model key — ya bilkul offline chalao.
Apache-2.0. Safety layer kabhi paywall nahi hogi.

Repo: [REPO-URL]
Demo: [DEMO-URL]

Sawal ek hi hai: operator ko apni asal files chhune dene se
pehle tumhe kya chahiye hoga?
```

### X posting notes (leader ke liye)

- Thread ke saath 15s replay clip (`docs/DEMO-SCRIPT.md`) lage to
  pehle post me; clip asal run ka ho, mockup nahi.
- Kisi bade account ko tag karke reach maangna nahi. Jawab har
  sachhe sawal ka, bina hype ke.
- Number badle to thread naya bane; purana thread edit karke
  number chhupana nahi.

---

## 5. Pehle 10 FAQ (sachhe jawab)

**1. Sarix hai kya, ek line me?**
Open-source Sovereign Screen Operator: tum task bolo (English/Hindi/
Hinglish), Sarix plan + policy check + sandbox execution + audit log
ke saath kaam karta hai.

**2. Kya ye abhi mere poore computer ko control kar sakta hai?**
Nahi. Aaj CLI, sandboxed Linux file operator, read-only web extraction
aur MCP server chalta hai. Windows/macOS/Android, voice aur full
desktop clicking roadmap hai — README me saaf likha hai.

**3. Model galti kare ya prompt injection ho jaye to?**
Model sirf action propose karta hai; alag deterministic policy engine
decide karta hai. Send/delete par tumhari approval, payment kabhi
auto nahi, secrets padhna hamesha blocked. Har injection se hamesha
bachne ka daava hum nahi karte — defence in depth hai: goal lock, tiers,
approval gate, audit, kill switch.

**4. Mera data kahan jata hai?**
Local-first. Memory (SQLite) aur audit log tumhari machine par rehte
hain, telemetry default off hai. Model key doge to sirf wahi request
us provider ko jayegi jo tumne chuna; bina key ke offline rule engine
chalta hai.

**5. Kaun sa model chahiye? Paise lagenge?**
Bring your own key: NVIDIA, Gemini, OpenAI, OpenRouter, ya local
Ollama. Bina key ke bhi offline mode chalta hai. Sarix khud Apache-2.0
open source hai; safety layer kabhi paywall nahi hogi.

**6. Install kaise karun?**
Python 3.12+ chahiye, bas. Wave 1/2 core stdlib-only hai — zero
dependency, zero `pip install`. Repo clone karke
`python3 -m sarix.cli --help` chalao. (PyPI naam par note
PUBLISH-CHECKLIST.md §1 me hai.)

**7. Delete matlab file gayab?**
Nahi. Delete = trash folder me move, tumhari approval + file list
dikhane ke baad hi (T3). Jo undo nahi ho sakta, Sarix pehle bolta hai.

**8. Benchmark number kitne sachhe hain?**
Local benchmark hai, khud chala sakte ho:
`python3 -m sarix.cli bench run`. Wave 1: 52/52 tasks, 180 test pass
(1 skip — tesseract). Wave 2: `125/125 (Wave 2)`, `472 pass, 2 skip (Wave 2 verified 26 Dec 2026, kul 474)`.
Failures chhupaye nahi jate; dusre agent se tulna abhi nahi ki gayi,
isliye "sabse best" wala daava bhi nahi hai.

**9. "Quantum" aur "ASI" wale shabd kyun?**
Quantum-*inspired* engineering hai (parallel plan exploration,
approval-gate collapse, plan scoring) — quantum computer par nahi
chalta, aur quantum computer par chalne ka daava kabhi nahi karenge
jab tak asal QPU loop me na ho. ASI-ready architecture hai, ASI hone ka daava nahi —
wo shabd sirf benchmark proof ke baad.

**10. Fork kar sakta hoon? Naam bhi use kar sakta hoon?**
Code Apache-2.0 hai — fork karo, business banao. Naam "Sarix" aur
logo trademark-reserved hain (TRADEMARK.md): fork apne naam se ship
karo, "based on Sarix" kehna theek hai.

---

*Lane 12, Wave 3 taiyaari (Wave 2 draft par update). Sirf drafts;
kuch post nahi hua. URL publish din bharega.*
