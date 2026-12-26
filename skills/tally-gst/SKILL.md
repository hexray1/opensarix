---
name: tally-gst
description: Build Tally Prime import XML from voucher data with GST fields (CGST/SGST/IGST, party GSTIN, place of supply), with validation before anything is written (sarix/skills_impl.py). Use when the user wants Tally entries prepared from bills/invoices or GST calculated. Sarix only prepares the XML file — importing/posting in Tally and any GST filing/payment are the user's manual actions, never automatic.
---

# Tally + GST (Wave 2, implemented)

Implementation: `sarix/skills_impl.py` — `compute_gst`, `validate_voucher`,
`build_tally_xml`, `write_tally_xml`. Stdlib only. Wave 1 ki
`tally-gst-note` skill reference notes hai; yeh uska asli implementation hai.

## Kab use karein / When to use

- "in bills ki Tally entry bana do" / "prepare Tally vouchers from these invoices"
- "GST kitna lagega, CGST SGST alag karo" / "calculate GST split"
- "Tally me import karne wali file bana do" / "make a Tally import file"

## Permission tier

| Kaam | Tier | Approval |
|---|---|---|
| GST calculate, voucher validate | T0 | auto |
| Tally import XML banana / nayi file likhna | T1 | auto (reversible) |
| Maujooda XML file overwrite | T2 | user approval zaroori |
| Tally Prime me import / entry post karna | T2 | **user khud kare** — Sarix nahi karta |
| GST return file karna / tax payment | T4 | **kabhi auto nahi** |

## Steps

1. Voucher data ikattha karo: type (Sales/Purchase/Receipt/Payment/Contra/
   Journal/Credit Note/Debit Note), date, party naam, party GSTIN (B2B),
   place of supply, taxable value, GST rate, items + HSN/SAC.
   Jo data user ne nahi diya, woh guess mat karo — poochho ya
   `[confirm: …]` rakho. Rate HSN/SAC se confirm hota hai, product ke naam
   se andaza nahi.
2. **GST hisaab:** intra-state (same state) = CGST + SGST aadha-aadha;
   inter-state = IGST poora. `compute_gst(taxable, rate, intra_state=…)`
   se nikalo, arithmetic user ko dikhao.
3. **Validate:** `validate_voucher` chalao. GSTIN format, CGST/SGST vs IGST
   alag, total = taxable + tax, debit = credit — kuch galat ho to XML
   banta hi nahi. Errors user ko saaf batao, khud "adjust" mat karo.
4. **XML banao (T1):** `write_tally_xml(path, vouchers, company_name=…,
   sandbox_dir=…)` — sandbox ke andar nayi file.
5. **Handover:** user ko batao — pehle Tally ki **test company** me import
   karke verify karo, phir asli company. Import user ka manual kaam hai.

## Seema / Limits (sach, chhupana nahi)

- XML Tally ke aam import format (ENVELOPE/IMPORTDATA/VOUCHER,
  ALLLEDGERENTRIES.LIST, debit negative) me banta hai, par **is machine par
  Tally Prime nahi hai — import live-test nahi hua.** Pehla import hamesha
  test company me.
- Ledger naam (`Sales A/c`, `Purchase A/c`, `CGST`, `SGST`, `IGST`, party
  ledger) company me **pehle se bane hone chahiye**; naam alag hon to
  voucher me `sales_ledger`/`cgst_ledger` aadi se batao. Sarix ledger
  master nahi banata.
- Sales/Purchase ke ledger entries auto bante hain; baaki voucher types
  (Receipt, Payment, Journal…) ke liye `ledger_entries` khud dene padte
  hain (debit kul = credit kul validation hai).
- GST rate aam slabs (0, 0.25, 3, 5, 12, 18, 28, 40%) me hi accept hota
  hai; cess, composition scheme, RCM, e-invoice/IRN, TDS — supported nahi.
- Tax niyam badalte hain: rate/due-date filing se pehle GST portal ya CA se
  confirm karo. Yeh skill legal advice nahi hai.

## Safety

- Return file, tax payment, Tally post — kabhi Sarix ke haath se nahi.
  Taiyaar karo, samjhao, user kare.
- GSTIN/PAN/financial data sensitive hai: sandbox me hi rahe, kahin bhejo
  mat, summary me jahan ho sake redact karo.
- Mismatch mile to exact invoice number + amount list karo; suspense entry
  me chupke se adjust kabhi nahi.
