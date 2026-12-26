# Contributing to OpenSarix

Welcome, Ruler. 👑 **Swagat hai — aapka pehla contribution yahin se shuru
hota hai.**

Sarix is Apache-2.0 open core, built in the open. Code, tests, skills, docs,
translations, examples, and honest bug reports — sab welcome hai.

> **Bhasha ki koi tension nahi.** Issue aur PR me English, Hindi, ya
> Hinglish — jo aaramdayak ho, wahi likho. Perfect English zaroori nahi hai;
> saaf baat zaroori hai. / Write in English, Hindi, or Hinglish — whichever
> is comfortable. Clear beats perfect.

Pehla contribution chhota ho to bhi poora contribution hai. Ek typo fix, ek
saaf example, ek naya test — yahi sahi shuruaat hai.

## 5-minute setup

Sarix Python standard library only hai — **koi `pip install` nahi, koi
dependency nahi.** Python 3.12+ aur Git, bas itna chahiye.

**Minute 1 — Fork aur clone.** GitHub par
[hexray1/opensarix](https://github.com/hexray1/opensarix) ko **Fork** karo,
phir apna fork clone karo (`<your-username>` apne GitHub naam se badlo):

```bash
git clone https://github.com/<your-username>/opensarix.git
cd opensarix
```

**Minute 2 — Python check.**

```bash
python3 --version          # 3.12 ya usse naya
```

Windows par `python3` ki jagah aksar `python` chalta hai — neeche ke saare
commands me wahi badlav kar lo.

**Minute 3 — Sarix chalakar dekho.**

```bash
python3 -m sarix.cli --help
python3 -m sarix.cli do "report file dhundho" --dry-run
```

`--dry-run` sirf plan dikhata hai, kuch execute nahi karta — bina dare
experiment karo.

**Minute 4 — Ek test module chalao** (poora suite baad me):

```bash
python3 -m unittest tests.test_policy -v
```

**Minute 5 — Apna pehla kaam chuno** (agla section). Bas, setup khatm.
Virtualenv zaroori nahi hai; use karna hai to kar sakte ho, bas commit mat
karna (`.gitignore` dekh lo).

Atak gaye? Error ka exact message copy karke issue me poochho (secrets
hata kar) — Hinglish me poochhna bilkul theek hai. Madad ke raaste
[SUPPORT.md](SUPPORT.md) me hain.

## Pehla contribution — kahan se shuru karun?

### Raasta 1: `good first issue` uthao (sabse aasan)

1. Khule hue beginner-friendly kaam dekho:
   [**good first issue**](https://github.com/hexray1/opensarix/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
   · [**help wanted**](https://github.com/hexray1/opensarix/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22)
2. Jo kaam samajh aaye, us par comment karo: *"Main ye le raha/rahi hoon"* /
   *"I'd like to work on this."* Isse do log ek hi kaam nahi karte.
   Maintainer ke confirm/assign karne ke baad shuru karo.
3. Issue me diye gaye hints aur acceptance criteria follow karo. Kuch saaf
   na ho to wahi issue me poochho — sawaal poochhna kamzori nahi, achhi
   aadat hai.
4. Kaam ho jaye to neeche wale [PR kadam](#pull-request--kadam-dar-kadam)
   follow karo.

### Raasta 2: List khaali hai ya kuch pasand nahi aaya?

To khud ek chhota, saaf kaam propose karo — **Good first issue** template
se naya issue kholo (Issues → New issue → *Good first issue*). Aise kaam
pehle contribution ke liye perfect hain:

- **Docs:** typo, uljha hua paragraph saaf karna, Hindi/Hinglish example
  jodna, README/docs me koi purani ya galat baat pakadna.
- **Test:** kisi maujooda behaviour ke liye ek aur test case likhna
  (`tests/test_<module>.py`, stdlib `unittest`).
- **Example:** `examples/` me ek chhota, chalne wala example.
- **Skill:** `skills/<name>/SKILL.md` playbook sudharna ya naya likhna
  (neeche [Adding a skill](#adding-a-skill) dekho).
- **Error message:** koi message jo samajh na aaye, use saaf shabdon me
  likhna.

Chhota typo/doc fix hai to issue ka intezaar mat karo — seedha PR bhej do.

### Pehle PR ke liye ye mat uthao

Ye hisse extra review maangte hain, isliye pehle contribution ke liye
nahi hain: safety layer (`policy.py`, `audit.py`, `killswitch.py`,
sandbox confinement), approval-tier badlav, nayi dependency, naya action
kind ya platform operator. In par kaam karna hai to pehle issue kholkar
baat karo.

## Repo ka naksha — kya kahan hai

| Jagah | Kya hai |
| --- | --- |
| `sarix/` | Asli code — CLI, policy, audit, operators |
| `tests/` | Har module ka `test_<module>.py` (stdlib `unittest`) |
| `skills/` | Playbooks: `skills/<name>/SKILL.md` |
| `docs/` | Guides — [GETTING-STARTED](docs/GETTING-STARTED.md) se shuru karo |
| `examples/` | Chhote chalne wale examples |
| `.github/` | Issue/PR templates aur CI |

## Test chalana

Ek module (roz ka kaam — tez hai):

```bash
python3 -m unittest tests.test_policy -v
python3 -m unittest tests.test_integration -v
```

Poora suite (PR bhejne se pehle):

```bash
python3 -m unittest discover -s tests -v
```

Benchmark (asli tasks, imaandaar numbers — failures samet):

```bash
python3 -m sarix.cli bench run
```

Test ke niyam:

- Har module ke liye `tests/test_<module>.py`, stdlib `unittest` se.
- Tests **offline** chalne chahiye. `file://` / `data:` pages, temp dirs,
  aur offline rule engine use karo — kabhi live API ya asli key nahi.
- Jo test kisi optional cheez (jaise tesseract) par nirbhar hai, woh uske
  na hone par saaf **skip** kare — fail ya nakli pass kabhi nahi.
- Naya behaviour ⇒ naya test. Bug fix ⇒ regression test jo fix se pehle
  fail hota tha.

## Pull request — kadam dar kadam

1. **Branch banao** (apne fork me, `main` par seedha kaam mat karo):

   ```bash
   git checkout -b fix/short-description
   ```

2. **Ek chhota badlav karo.** Ek PR, ek kaam, ek wajah. Agar contract
   shapes (`Action`, `StepResult`, `Intent`, `Decision`) chhuye hain to
   PR me batao.
3. **Test chalao** — pehle sambandhit module, phir poora suite (upar wale
   commands). Pass/fail/skip ginti PR description me chipkao.
4. **Docs bhi usi PR me sudharo.** README ki capability list sachhi rehni
   chahiye: jo kaam karne laga use "does not work yet" se hatao, jo aadha
   hai use aadha hi likho.
5. **Sign-off ke saath commit karo** (DCO — neeche samjhaya hai):

   ```bash
   git add <changed-files>
   git commit -s -m "fix(docs): setup steps saaf kiye"
   ```

6. **Push karke PR kholo:**

   ```bash
   git push origin fix/short-description
   ```

   GitHub par apne fork se `hexray1/opensarix` ke `main` branch par pull
   request kholo. Template bharo, aur sambandhit issue jodo
   (`Closes #123`).
7. **Review ka jawaab do.** Maintainer kuch badalne ko kahe to wahi branch
   par naya commit push kar do — PR apne aap update ho jayega. Sign-off
   bhool gaye ho to `git commit --amend -s` (ek commit) ya
   `git rebase --signoff` (kai commits).

Bade badlav (naya action kind, tier badlav, platform operator, dependency)
ke liye PR se pehle issue kholo. Chhote typo/doc fix seedha PR.

## Ground rules (the short version)

1. **Safety layer is never paywalled and never weakened silently.** Any PR
   touching `policy.py`, `audit.py`, `killswitch.py`, or sandbox confinement
   needs a test proving the invariant still holds, and gets extra review.
2. **Honest claims only.** No fake benchmarks, no "quantum-powered", no
   "100% success". If a feature is a stub, label it a stub in code and docs.
3. **Stdlib first.** Sarix is Python 3.12 standard library only. A new
   dependency needs a strong reason discussed in an issue first.
4. **Name spelling:** `Sarix` / `OpenSarix` — only the first letter capital.
   Everywhere.
5. **Secrets never in code, tests, logs, or commits.** Keys come from
   environment variables. If you accidentally commit one, rotate it and tell
   us immediately.

Style: clear names, docstrings that tell the truth (limitations samet), no
cleverness that hides a side effect.

## Developer Certificate of Origin (DCO)

We use the [DCO](https://developercertificate.org/) instead of a CLA. This is
deliberate: nobody — including the maintainer — gets the right to relicense
your contribution under different terms later. The Apache-2.0 license is
permanent.

Sign off every commit — `git commit -s` (upar kadam 5). This adds a
`Signed-off-by: Your Name <your@email>` line, certifying that you wrote the
change (or have the right to submit it) under the project's license. PRs
without sign-off will be asked to amend.

## Adding a skill

Skills are playbooks in `skills/<name>/SKILL.md`. Copy an existing one
(e.g. `skills/files/SKILL.md`) and keep the structure: front-matter
(`name`, `description`), when to use it, the exact steps, which approval tier
each step falls under, and failure behaviour. A skill must never instruct
Sarix to bypass a tier — sending, deleting, and paying always route through
approval, no matter what the skill says.

## Reporting bugs

Open an issue with: version/commit, platform, exact command, expected vs
actual behaviour, and the relevant audit-log excerpt (redact secrets and
personal data first). A minimal reproduction beats a long description.
Bug report template (Issues → New issue → *Bug report*) ye sab kadam dar
kadam poochhta hai.

**Security bugs are different** — do not open a public issue. Follow
[SECURITY.md](SECURITY.md).

## Trademark note

Contributing code does not grant rights to the Sarix name or logo. Forks must
ship under a different name — see [TRADEMARK.md](TRADEMARK.md).

## Code of conduct

Be direct, be kind, attack problems not people. Harassment, spam, fake
engagement, and deceptive benchmarks are removal offences. Maintainer
decisions on scope are final, but will always come with a stated reason.
Poora [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) padh lo.

---

**Dhanyavaad / Thank you** — aapka samay aur aapka pehla chhota sa badlav,
dono ki keemat hai. Kuch atke to issue me poochho; hum yahin hain. 👑
