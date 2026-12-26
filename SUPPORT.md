# Support

Sarix is open-source alpha software, maintained in the open. This page says
honestly where to get help, what to include, and what response to expect —
no fake SLA, no support theatre.

## Before you ask

1. Read the [README](README.md) — it states exactly what works in the
   current wave and what does not work yet.
2. Search existing [GitHub issues](https://github.com/hexray1/opensarix/issues)
   for your problem or question.
3. Try the latest version or commit you can reasonably use; note which one
   you ran.

## Where to go

| You have… | Go to |
|-----------|-------|
| A reproducible bug | Open an issue with the **Bug report** template |
| A feature idea | Open an issue with the **Feature request** template |
| A usage question | Open an issue; include the exact command you ran and what you expected |
| A security vulnerability | **Not a public issue.** Follow [SECURITY.md](SECURITY.md) |
| A conduct concern | Follow [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) |
| Code to contribute | Read [CONTRIBUTING.md](CONTRIBUTING.md) first (ground rules, DCO sign-off, tests) |

GitHub issues are the support channel for now. There is no official
Discord, forum, or support email yet — if one is announced, it will be
linked from the README. Anything claiming otherwise is not official.

Hindi, Hinglish, and English are all welcome in issues.

## What to include

Good reports get fixed faster. Include:

- Sarix version or commit SHA, operating system, and `python3 --version`
- The exact command you ran (for example `python3 -m sarix.cli do "..."`)
- What you expected, and what actually happened
- The relevant error, traceback, or audit-log excerpt

**Redact first:** never paste API keys, tokens, passwords, personal data,
or private file contents into an issue. Sarix reads keys from environment
variables and never prints them; keep it that way in your report too.

## Supported versions

| Version | Support |
|---------|---------|
| 0.1.x (alpha) | Best effort; fixes land on the latest release line |
| Older than latest | Please reproduce on the latest version before reporting |

Security fixes land on the latest release line only — see
[SECURITY.md](SECURITY.md).

## What response to expect

- This is a small, open-source project, not a company help desk. Replies
  are best effort; there is no guaranteed response time for general
  questions and bug reports.
- Security reports are the exception: they are acknowledged within
  **72 hours** under [SECURITY.md](SECURITY.md).
- Issues that are duplicates, lack a reproduction, or ask Sarix to bypass
  its safety tiers may be closed with a stated reason.
- Maintainer decisions on scope are final, but will always come with a
  stated reason.

## Helping others

Answering questions, improving docs, adding tests, and translating are all
real contributions. Start with [CONTRIBUTING.md](CONTRIBUTING.md).
