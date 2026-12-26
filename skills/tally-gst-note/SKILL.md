---
name: tally-gst-note
description: Working notes for Tally Prime bookkeeping and GST tasks in Indian offices — voucher types, GST rates, return due dates, and reconciliation checklists. Use when the user asks about Tally entries, GST calculation, or return preparation. Notes only; Sarix does not file returns or post entries without approval.
---

# Tally + GST Notes

A reference skill for Indian office accounting work. Wave 1 Sarix does **not**
control Tally Prime directly and does **not** file GST returns. This skill
helps the user prepare, check, and understand entries and calculations; any
actual posting, filing, or payment is the user's action (posting/filing would
be Tier **T2**, payment Tier **T4** — never automatic).

> Tax rules change. Rates and due dates below are working notes, not legal
> advice. Verify against the current GST portal / your CA before filing.

## When to use

- "GST kitna lagega is bill par" / "calculate GST on this amount"
- "Tally me sales entry kaise karu" / "which voucher for this transaction"
- "GSTR-1 / GSTR-3B kab file karna hai" / "return due dates"
- "ITC match nahi ho raha" / "input tax credit reconciliation"

## GST basics (working notes)

- **Intra-state sale** (same state): CGST + SGST, each half the total rate.
  Example: 18% on ₹10,000 → CGST ₹900 + SGST ₹900, invoice total ₹11,800.
- **Inter-state sale**: IGST at the full rate. 18% on ₹10,000 → IGST ₹1,800.
- Common rate slabs: 0%, 5%, 12%, 18%, 28% (plus cess on specified goods).
  The correct slab depends on the HSN/SAC code — confirm the code, never
  guess the rate from the product name alone.
- **Place of supply** decides CGST/SGST vs IGST. For goods it is generally
  where movement terminates; services have their own rules. When in doubt,
  flag it for the CA instead of deciding silently.
- Tax invoice must carry: supplier GSTIN, invoice number/date, recipient
  GSTIN (B2B), HSN/SAC, taxable value, rate, and tax amount split.

## Returns (typical monthly pattern — verify current dates)

- **GSTR-1** (outward supplies): typically by the 11th of the next month
  (monthly filers); quarterly filers under QRMP have their own schedule.
- **GSTR-3B** (summary + payment): typically by the 20th of the next month
  for monthly filers; QRMP dates vary by state group.
- **GSTR-2B** is auto-generated (ITC statement) — reconcile purchase register
  against 2B before claiming ITC in 3B. Claim only matched, eligible ITC.
- Late filing attracts late fee and interest on delayed tax payment; exact
  amounts change by notification — check the portal, don't quote from memory.

## Tally Prime voucher map

| Transaction | Voucher | Shortcut |
|---|---|---|
| Credit sale | Sales | F8 |
| Credit purchase | Purchase | F9 |
| Money received | Receipt | F6 |
| Money paid | Payment | F5 |
| Bank/cash transfer | Contra | F4 |
| Adjustment / depreciation | Journal | F7 |
| Sales return | Credit Note | Alt+F8 (in Sales) |
| Purchase return | Debit Note | Alt+F9 (in Purchase) |

Setup checks before entries: company GSTIN and state set correctly, ledgers
created under the right groups (Duties & Taxes for GST ledgers), stock items
with HSN and GST rate, party ledgers with GSTIN and registration type.

## Reconciliation checklist

1. Sales register (Tally) ↔ GSTR-1 ↔ books: invoice count and taxable value.
2. Purchase register ↔ GSTR-2B: invoice-by-invoice; chase suppliers for
   missing invoices before claiming ITC.
3. GST payable ledger ↔ GSTR-3B payment ↔ electronic cash/credit ledger.
4. Bank book ↔ bank statement (BRS) before closing the month.
5. Any mismatch: list exact invoice numbers and amounts. Never "adjust" a
   difference into a suspense entry without telling the user.

## How Sarix helps (Wave 1)

- Calculate GST splits from amounts the user provides, showing the arithmetic.
- Read a CSV export from Tally (see `csv-excel` skill) and summarise totals,
  find duplicates, or flag rows missing GSTIN/HSN.
- Draft checklists and reminder notes for filing dates.
- Explain an entry in simple Hinglish/English before the user posts it.

## Safety

- Never file a return, make a tax payment, or post entries on the user's
  behalf in Wave 1. Prepare and explain; the user acts.
- GSTINs, PAN, and financial data are sensitive: keep them in the sandbox,
  never send them anywhere, and redact them in summaries when aggregates
  suffice.
- If a calculation depends on a rule you are unsure about (rate change,
  exemption, composition scheme limits), say so and point to the GST portal
  or a CA. A confident wrong tax number is worse than an honest "confirm
  kar lo".
