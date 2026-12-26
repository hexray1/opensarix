# Contributing to Sarix

Welcome, Ruler. 👑 Sarix is Apache-2.0 open core, built in the open.
Contributions of code, tests, skills, docs, translations, and honest bug
reports are all welcome.

## Ground rules (the short version)

1. **Safety layer is never paywalled and never weakened silently.** Any PR
   touching `policy.py`, `audit.py`, `killswitch.py`, or sandbox confinement
   needs a test proving the invariant still holds, and gets extra review.
2. **Honest claims only.** No fake benchmarks, no "quantum-powered", no
   "100% success". If a feature is a stub, label it a stub in code and docs.
3. **Stdlib first.** Wave 1 is Python 3.12 standard library only. A new
   dependency needs a strong reason discussed in an issue first.
4. **Name spelling:** `Sarix` — only the first letter capital. Everywhere.
5. **Secrets never in code, tests, logs, or commits.** Keys come from
   environment variables. If you accidentally commit one, rotate it and tell
   us immediately.

## Developer Certificate of Origin (DCO)

We use the [DCO](https://developercertificate.org/) instead of a CLA. This is
deliberate: nobody — including the maintainer — gets the right to relicense
your contribution under different terms later. The Apache-2.0 license is
permanent.

Sign off every commit:

```bash
git commit -s -m "fix(policy): block T5 secret read via symlink"
```

This adds a `Signed-off-by: Your Name <your@email>` line, certifying that you
wrote the change (or have the right to submit it) under the project's license.
PRs without sign-off will be asked to amend (`git commit --amend -s`, or
`git rebase --signoff` for a series).

## Getting set up

```bash
git clone <this-repo-url> sarix
cd sarix
python3 --version          # 3.12+
python3 -m sarix.cli --help
```

No install step, no virtualenv required for Wave 1 (stdlib only). If you use
one anyway, that's fine — just don't commit it (see `.gitignore`).

## Running tests

Full suite:

```bash
python3 -m unittest discover -s tests -v
```

One module:

```bash
python3 -m unittest tests.test_policy -v
python3 -m unittest tests.test_integration -v
```

Benchmark (real tasks, honest numbers — failures included):

```bash
python3 -m sarix.cli bench run
```

Rules for tests:

- Every module gets `tests/test_<module>.py` using stdlib `unittest`.
- Tests must run **offline**. Use `file://` / `data:` pages, temp dirs, and
  the offline rule engine — never a live API or a real key.
- A test that needs an optional module or tool (e.g. tesseract) must **skip**
  cleanly when it's absent, never fail or fake a pass.
- New behaviour ⇒ new test. Bug fix ⇒ regression test that failed before.

## Making a change

1. **Open an issue first** for anything beyond a small fix — especially new
   action kinds, tier changes, platform operators, or dependencies. Small
   typo/doc fixes can go straight to PR.
2. Keep PRs focused: one change, one reason. Note which module contract
   shapes (`Action`, `StepResult`, `Intent`, `Decision`) you touch, if any.
3. Follow the existing style: clear names, docstrings that tell the truth
   (including limitations), no cleverness that hides a side effect.
4. Update docs in the same PR: README capability lists must stay truthful —
   if your PR makes something work, move it from "does not work yet"; if it's
   partial, say exactly which part.
5. Run the full test suite and paste the pass/skip count in the PR description.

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

**Security bugs are different** — do not open a public issue. Follow
[SECURITY.md](SECURITY.md).

## Trademark note

Contributing code does not grant rights to the Sarix name or logo. Forks must
ship under a different name — see [TRADEMARK.md](TRADEMARK.md).

## Code of conduct

Be direct, be kind, attack problems not people. Harassment, spam, fake
engagement, and deceptive benchmarks are removal offences. Maintainer
decisions on scope are final, but will always come with a stated reason.
