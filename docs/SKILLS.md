# Sarix Skills

**OpenSarix — Rule Every Screen.**

A skill is a playbook: a `SKILL.md` file in `skills/<name>/` that tells
the operator when to use it, what it may do, and where its safety
boundaries are. Skills with real code behind them name the module that
implements them; reference-only skills say so. Every skill obeys the
same [approval tiers](SAFETY.md) as the rest of Sarix — a skill cannot
grant itself permission.

List them any time:

```bash
python3 -m sarix.cli skill list
```

## The 8 bundled skills

| Skill | What it does | Implementation |
|---|---|---|
| [`files`](../skills/files/SKILL.md) | Find, list, read, rename, organise files inside the sandbox | `sarix/linux_op.py` |
| [`web-extract`](../skills/web-extract/SKILL.md) | Fetch a page; extract title, readable text, links, forms (read-only) | `sarix/browser_op.py` |
| [`mail-draft`](../skills/mail-draft/SKILL.md) | Draft mail for your review; sending is T2, approval every time | `sarix/mail_*.py` ([Mail](MAIL.md)) |
| [`csv-excel`](../skills/csv-excel/SKILL.md) | Inspect, summarise, clean CSV data in the sandbox | stdlib `csv` |
| [`excel-xlsx`](../skills/excel-xlsx/SKILL.md) | Read/write real `.xlsx` and CSV, stdlib only (`zipfile` + XML) | `sarix/skills_impl.py`, `sarix/skills_deep.py` |
| [`tally-gst-note`](../skills/tally-gst-note/SKILL.md) | Tally Prime + GST working notes: voucher types, rates, checklists (reference) | notes only |
| [`tally-gst`](../skills/tally-gst/SKILL.md) | Build Tally import XML with GST fields, validated before writing | `sarix/skills_impl.py`, `sarix/skills_deep.py` |
| [`whatsapp-web-draft`](../skills/whatsapp-web-draft/SKILL.md) | Draft a WhatsApp message + `wa.me` link; you press Send yourself | `sarix/skills_impl.py` |

## What the implemented skills actually do

**Spreadsheets** (`skills_impl.py`, `skills_deep.py`) — CSV read/write
with formula-injection neutralisation (a cell starting with `=` is
written as text, not a live formula), overwrite refused without
approval, and real `.xlsx` read/write including styled cells and
freeze panes. Types round-trip exactly: string, int, float, bool,
empty.

**Tally + GST** (`skills_impl.py`, `skills_deep.py`) — GST computation
for intra-state (CGST + SGST) and inter-state (IGST) supply, voucher
validation that rejects bad data before any XML exists, GSTIN checksum
validation, and Tally Prime import XML generation. Sarix prepares the
file; importing/posting in Tally and any GST filing or payment remain
your manual actions — never automatic.

**WhatsApp draft** (`skills_impl.py`) — phone-number normalisation and
a ready-to-review draft link. `send()` refuses by construction
(manual-send-only), and bulk recipient lists are refused. No WhatsApp
login, no network call.

**Files** (`linux_op.py`) — sandbox-jailed find/list/read/rename.
Escapes (absolute paths, `../`, outbound symlinks) are rejected.
Delete means move-to-trash after approval (T3).

**Web extract** (`browser_op.py`) — read-only extraction. It does not
click, log in, or submit forms; interactive browser control lives in
the CDP layer (`sarix/cdp.py`, `sarix/cdp_deep.py`, see
[CDP Deep](CDP-DEEP.md)) with a login-page gate.

## Safety rules every skill inherits

- Drafting is T1 (auto, audited). **Sending is T2** — your approval of
  the exact recipient and exact final text, every time.
- Posting/filing is T2; **payment is T4** — never automatic.
- Writes stay inside the sandbox; overwriting an existing file needs
  approval.
- A skill that cannot do something says so. Reference skills
  (`tally-gst-note`) never pretend to execute.

## Adding a skill

1. Create `skills/<your-skill>/SKILL.md` with front matter:

   ```markdown
   ---
   name: your-skill
   description: One line on what it does and when to use it.
   ---
   ```

2. Write the playbook: when to use it, the steps, the tier of each
   action, and the honest limits.
3. If it needs code, put the implementation in `sarix/` with tests in
   `tests/`, resolve every path inside the sandbox, and route external
   effects through the policy tiers.
4. Verify: `python3 -m sarix.cli skill list` shows it, and
   `python3 -m unittest discover -s tests` stays green.

The local skill registry (`sarix/marketplace.py`, see
[Marketplace](MARKETPLACE.md)) covers verified, free, local-first
skill distribution. See [Contributing](../CONTRIBUTING.md) for the
patch process (DCO sign-off, no CLA).
