"""Lane 9 (Wave 2) tests — skills_impl: Excel xlsx-lite, Tally GST XML,
WhatsApp Web draft. Chalao:
cd ~/workspace/sarix && python3 -m unittest tests.test_skills_impl -v

Saari file-likhai tempfile sandbox ke andar hi hoti hai.
"""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.skills_impl import (  # noqa: E402
    ApprovalRequired,
    ManualSendOnly,
    PERMISSION_TIERS,
    build_tally_xml,
    compute_gst,
    normalize_phone,
    read_csv,
    read_xlsx,
    validate_voucher,
    whatsapp_draft,
    write_csv,
    write_tally_xml,
    write_xlsx,
)


class SandboxCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sandbox = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


# ---------------------------------------------------------------------------
# Excel / CSV
# ---------------------------------------------------------------------------

class CsvTest(SandboxCase):
    def test_roundtrip_unicode_commas_quotes_newline(self):
        rows = [
            ["naam", "amount", "note"],
            ["शर्मा ट्रेडर्स", "11800", 'bola "kal, pakka"'],
            ["line1\nline2", "-500", ""],
        ]
        path = self.sandbox / "data.csv"
        result = write_csv(path, rows, sandbox_dir=self.sandbox)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rows"], 3)
        # '-500' string formula-injection se bachne ke liye neutralise hua
        back = read_csv(path, sandbox_dir=self.sandbox)
        self.assertEqual(back[0], rows[0])
        self.assertEqual(back[1], rows[1])
        self.assertEqual(back[2][0], "line1\nline2")
        self.assertEqual(back[2][1], "'-500")

    def test_formula_injection_neutralised_numbers_untouched(self):
        path = self.sandbox / "evil.csv"
        write_csv(
            path,
            [["=cmd|' /C calc'!A0", "+2+2", "@SUM(A1)", -500, 3.5, None]],
            sandbox_dir=self.sandbox,
        )
        back = read_csv(path, sandbox_dir=self.sandbox)
        self.assertEqual(
            back[0],
            ["'=cmd|' /C calc'!A0", "'+2+2", "'@SUM(A1)", "-500", "3.5", ""],
        )

    def test_overwrite_needs_approval(self):
        path = self.sandbox / "a.csv"
        write_csv(path, [["x"]], sandbox_dir=self.sandbox)
        with self.assertRaises(ApprovalRequired):
            write_csv(path, [["y"]], sandbox_dir=self.sandbox)
        write_csv(path, [["y"]], sandbox_dir=self.sandbox, overwrite=True)
        self.assertEqual(read_csv(path, sandbox_dir=self.sandbox), [["y"]])

    def test_sandbox_escape_rejected(self):
        outside = self.sandbox.parent / "bahar.csv"
        with self.assertRaises(PermissionError):
            write_csv(outside, [["x"]], sandbox_dir=self.sandbox)
        with self.assertRaises(PermissionError):
            write_csv("../bahar.csv", [["x"]], sandbox_dir=self.sandbox)
        self.assertFalse(outside.exists())


class XlsxTest(SandboxCase):
    def test_write_real_xlsx_and_read_back(self):
        rows = [
            ["naam", "amount", "paid", "note"],
            ["शर्मा ट्रेडर्स", 11800, True, "GST 18%"],
            ["Gupta & Sons <Delhi>", 99.5, False, None],
            ["=1+1 formula nahi, text hai", -42, True, "  spaces  "],
        ]
        path = self.sandbox / "report.xlsx"
        result = write_xlsx(path, rows, sheet_name="Sales",
                            sandbox_dir=self.sandbox)
        self.assertEqual((result["rows"], result["cols"]), (4, 4))

        # Asli OOXML package hai: zaroori parts maujood, XML parse hota hai
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            ET.fromstring(zf.read("xl/workbook.xml"))

        back = read_xlsx(path, sandbox_dir=self.sandbox)
        self.assertEqual(back[0], rows[0])
        self.assertEqual(back[1], ["शर्मा ट्रेडर्स", 11800, True, "GST 18%"])
        self.assertEqual(back[2], ["Gupta & Sons <Delhi>", 99.5, False, None])
        self.assertEqual(
            back[3], ["=1+1 formula nahi, text hai", -42, True, "  spaces  "]
        )

    def test_read_shared_strings_xlsx(self):
        """Excel ke banaye style (sharedStrings) wala xlsx bhi padhe."""
        path = self.sandbox / "excel-made.xlsx"
        shared = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
            '2006/main" count="3" uniqueCount="3">'
            "<si><t>party</t></si><si><t>Sharma</t></si>"
            "<si><r><t>rich </t></r><r><t>text</t></r></si></sst>"
        )
        sheet = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="B1"><v>2500</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>1</v></c>'
            '<c r="C2" t="s"><v>2</v></c></row>'
            "</sheetData></worksheet>"
        )
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("xl/sharedStrings.xml", shared)
            zf.writestr("xl/worksheets/sheet1.xml", sheet)
        back = read_xlsx(path, sandbox_dir=self.sandbox)
        self.assertEqual(back[0], ["party", 2500, None])  # rectangular pad
        self.assertEqual(back[1], ["Sharma", None, "rich text"])

    def test_xlsx_overwrite_and_sandbox_gates(self):
        path = self.sandbox / "r.xlsx"
        write_xlsx(path, [["a"]], sandbox_dir=self.sandbox)
        with self.assertRaises(ApprovalRequired):
            write_xlsx(path, [["b"]], sandbox_dir=self.sandbox)
        with self.assertRaises(PermissionError):
            write_xlsx(self.sandbox.parent / "bahar.xlsx", [["a"]],
                       sandbox_dir=self.sandbox)

    def test_bad_sheet_name_and_nan_rejected(self):
        with self.assertRaises(ValueError):
            write_xlsx(self.sandbox / "x.xlsx", [["a"]],
                       sheet_name="bad/name", sandbox_dir=self.sandbox)
        with self.assertRaises(ValueError):
            write_xlsx(self.sandbox / "x.xlsx", [[float("nan")]],
                       sandbox_dir=self.sandbox)
        self.assertFalse((self.sandbox / "x.xlsx").exists())


# ---------------------------------------------------------------------------
# Tally + GST
# ---------------------------------------------------------------------------

SALES = {
    "voucher_type": "Sales",
    "date": "2026-12-25",
    "voucher_number": "INV-101",
    "party_name": "Sharma Traders",
    "party_gstin": "27ABCDE1234F1Z5",
    "place_of_supply": "Maharashtra",
    "narration": "Laptop sale",
    "taxable_value": 10000,
    "gst_rate": 18,
    "cgst": 900,
    "sgst": 900,
    "igst": 0,
    "total": 11800,
    "items": [{"name": "Laptop", "qty": 1, "rate": 10000,
               "amount": 10000, "hsn_sac": "847130"}],
}


class GstComputeTest(unittest.TestCase):
    def test_intra_state_split(self):
        got = compute_gst(10000, 18, intra_state=True)
        self.assertEqual((got["cgst"], got["sgst"], got["igst"]),
                         (900.0, 900.0, 0.0))
        self.assertEqual(got["grand_total"], 11800.0)

    def test_inter_state_igst_and_odd_paisa(self):
        got = compute_gst(999, 18, intra_state=False)
        self.assertEqual(got["igst"], 179.82)
        odd = compute_gst(101, 5, intra_state=True)  # tax 5.05, aadha 2.53/2.52
        self.assertEqual(round(odd["cgst"] + odd["sgst"], 2), 5.05)


class TallyXmlTest(SandboxCase):
    def test_sales_xml_gst_fields_and_signs(self):
        xml_text = build_tally_xml([SALES], company_name="Infinex")
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "ENVELOPE")
        self.assertIn("Infinex", xml_text)
        voucher = root.find(".//VOUCHER")
        self.assertEqual(voucher.get("VCHTYPE"), "Sales")
        self.assertEqual(voucher.findtext("DATE"), "20261225")
        self.assertEqual(voucher.findtext("PARTYGSTIN"), "27ABCDE1234F1Z5")
        self.assertEqual(voucher.findtext("PLACEOFSUPPLY"), "Maharashtra")
        self.assertEqual(voucher.findtext("VOUCHERNUMBER"), "INV-101")

        ledgers = {
            el.findtext("LEDGERNAME"): (
                el.findtext("ISDEEMEDPOSITIVE"), el.findtext("AMOUNT"))
            for el in voucher.findall("ALLLEDGERENTRIES.LIST")
        }
        # Tally convention: debit negative, credit positive
        self.assertEqual(ledgers["Sharma Traders"], ("Yes", "-11800.00"))
        self.assertEqual(ledgers["Sales A/c"], ("No", "10000.00"))
        self.assertEqual(ledgers["CGST"], ("No", "900.00"))
        self.assertEqual(ledgers["SGST"], ("No", "900.00"))
        self.assertNotIn("IGST", ledgers)
        inv = voucher.find("ALLINVENTORYENTRIES.LIST")
        self.assertEqual(inv.findtext("GSTHSNNAME"), "847130")

    def test_purchase_inter_state_igst(self):
        purchase = {
            "voucher_type": "Purchase", "date": "2026-12-20",
            "party_name": "Delhi Supplier",
            "party_gstin": "07ABCDE1234F1Z6",
            "place_of_supply": "Assam",
            "taxable_value": 5000, "gst_rate": 18, "igst": 900, "total": 5900,
        }
        root = ET.fromstring(build_tally_xml([purchase]))
        voucher = root.find(".//VOUCHER")
        ledgers = {
            el.findtext("LEDGERNAME"): el.findtext("AMOUNT")
            for el in voucher.findall("ALLLEDGERENTRIES.LIST")
        }
        self.assertEqual(ledgers["Purchase A/c"], "-5000.00")
        self.assertEqual(ledgers["IGST"], "-900.00")
        self.assertEqual(ledgers["Delhi Supplier"], "5900.00")

    def test_explicit_ledger_entries_receipt(self):
        receipt = {
            "voucher_type": "Receipt", "date": "2026-12-25",
            "party_name": "Sharma Traders",
            "ledger_entries": [
                {"ledger_name": "Cash", "amount": 11800, "is_debit": True},
                {"ledger_name": "Sharma Traders", "amount": 11800,
                 "is_debit": False},
            ],
        }
        self.assertEqual(validate_voucher(receipt), [])
        ET.fromstring(build_tally_xml([receipt]))  # parse ho jaye

    def test_write_xml_file_gates(self):
        path = self.sandbox / "vouchers.xml"
        result = write_tally_xml(path, [SALES], sandbox_dir=self.sandbox)
        self.assertTrue(result["ok"])
        ET.fromstring(path.read_text(encoding="utf-8"))
        with self.assertRaises(ApprovalRequired):
            write_tally_xml(path, [SALES], sandbox_dir=self.sandbox)
        with self.assertRaises(PermissionError):
            write_tally_xml(self.sandbox.parent / "bahar.xml", [SALES],
                            sandbox_dir=self.sandbox)


class TallyValidationTest(unittest.TestCase):
    def test_valid_sales_no_errors(self):
        self.assertEqual(validate_voucher(SALES), [])

    def test_bad_gstin_caught(self):
        bad = dict(SALES, party_gstin="27ABC123")
        self.assertTrue(any("gstin" in e for e in validate_voucher(bad)))

    def test_cgst_sgst_and_igst_together_caught(self):
        bad = dict(SALES, igst=1800, total=13600)
        self.assertTrue(any("ek saath" in e for e in validate_voucher(bad)))

    def test_total_and_tax_mismatch_caught(self):
        bad = dict(SALES, total=12000)
        self.assertTrue(any("total" in e for e in validate_voucher(bad)))
        bad2 = dict(SALES, cgst=100, sgst=100, total=10200)
        self.assertTrue(any("tax hisaab" in e for e in validate_voucher(bad2)))

    def test_unbalanced_ledger_caught(self):
        bad = {
            "voucher_type": "Journal", "date": "2026-12-25",
            "ledger_entries": [
                {"ledger_name": "Rent A/c", "amount": 5000, "is_debit": True},
                {"ledger_name": "Cash", "amount": 4000, "is_debit": False},
            ],
        }
        self.assertTrue(any("balance" in e for e in validate_voucher(bad)))

    def test_bad_type_date_hsn_rate_caught(self):
        bad = dict(SALES, voucher_type="Sale", date="32-13-2026",
                   gst_rate=17,
                   items=[{"name": "X", "hsn_sac": "84"}])
        errors = validate_voucher(bad)
        self.assertGreaterEqual(len(errors), 4)

    def test_invalid_voucher_xml_never_built(self):
        with self.assertRaises(ValueError):
            build_tally_xml([dict(SALES, party_gstin="galat")])
        with self.assertRaises(ValueError):
            build_tally_xml([])


# ---------------------------------------------------------------------------
# WhatsApp Web draft
# ---------------------------------------------------------------------------

class WhatsAppTest(unittest.TestCase):
    def test_phone_normalisation(self):
        for raw in ("+91 98765 43210", "09876543210", "9876543210",
                    "+91-98765-43210", "0091 9876543210"):
            self.assertEqual(normalize_phone(raw), "919876543210", raw)

    def test_bad_phone_and_bulk_rejected(self):
        for raw in ("12345", "abcdefghij", "", "+91 123"):
            with self.assertRaises(ValueError, msg=raw):
                normalize_phone(raw)
        with self.assertRaises(TypeError):
            normalize_phone(["9876543210", "9876543211"])

    def test_draft_link_encoding_hinglish(self):
        message = "Namaste Sir, kal 10 baje meeting hai.\nDhanyavaad 🙏"
        draft = whatsapp_draft("9876543210", message)
        self.assertFalse(draft.sent)
        self.assertEqual(draft.status, "draft")
        self.assertTrue(draft.needs_approval)
        self.assertEqual(draft.tier, "T2")
        self.assertTrue(draft.link.startswith("https://wa.me/919876543210?text="))
        self.assertTrue(draft.web_link.startswith(
            "https://web.whatsapp.com/send?phone=919876543210&text="))
        self.assertEqual(unquote(draft.link.split("text=", 1)[1]), message)

    def test_send_blocked_without_approval(self):
        draft = whatsapp_draft("9876543210", "hello")
        with self.assertRaises(ApprovalRequired):
            draft.send()
        self.assertFalse(draft.sent)

    def test_send_still_manual_after_approval(self):
        draft = whatsapp_draft("9876543210", "hello")
        result = draft.approve()
        self.assertTrue(result["ok"])
        self.assertFalse(result["sent"])
        self.assertEqual(draft.status, "approved_manual_send")
        with self.assertRaises(ManualSendOnly):
            draft.send()
        self.assertFalse(draft.sent)  # kabhi auto-send nahi

    def test_empty_and_overlong_message_rejected(self):
        with self.assertRaises(ValueError):
            whatsapp_draft("9876543210", "   ")
        with self.assertRaises(ValueError):
            whatsapp_draft("9876543210", "x" * 5000)


class TierMapTest(unittest.TestCase):
    def test_permission_tiers_sane(self):
        self.assertEqual(PERMISSION_TIERS["excel_read"], "T0")
        self.assertEqual(PERMISSION_TIERS["whatsapp_draft"], "T1")
        self.assertEqual(PERMISSION_TIERS["whatsapp_send"], "T2")
        self.assertEqual(PERMISSION_TIERS["gst_file_or_pay"], "T4")


if __name__ == "__main__":
    unittest.main()
