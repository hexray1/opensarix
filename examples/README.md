# OpenSarix Examples — asli chalne wale / runnable examples

Har example chhota hai, Hinglish + English comments ke saath, aur
**temporary sandbox ke andar** chalta hai — koi asli mail, paisa ya
delete nahi hota. Python 3.12+, zero dependencies.

Each example is small, commented in Hinglish + English, and runs
inside a **temporary sandbox** — no real mail, money, or deletion.
Python 3.12+, zero dependencies.

Chalao / Run (repo root se — script kahin se bhi chalega):

```bash
python3 examples/01_hinglish_file_task.py
```

## Index

| # | Example | Kya dikhata hai / What it shows | Chalao / Run |
|---|---------|----------------------------------|--------------|
| 1 | [`01_hinglish_file_task.py`](01_hinglish_file_task.py) | Hinglish file task — "report file dhundho", "naam badlo … se …" sandbox me | `python3 examples/01_hinglish_file_task.py` |
| 2 | [`02_website_data_extract.py`](02_website_data_extract.py) | Website se data nikalo — title/links/query matches, read-only (T0); bina URL offline demo page, URL doge to asli page | `python3 examples/02_website_data_extract.py [URL] [query]` |
| 3 | [`03_mail_draft_approval_gate.py`](03_mail_draft_approval_gate.py) | Mail draft (T1, auto) vs mail bhejna (T2, approval gate — bina approval rukta hai) | `python3 examples/03_mail_draft_approval_gate.py` |
| 4 | [`04_mcp_server.py`](04_mcp_server.py) | MCP server istemal — stdio JSON-RPC subprocess, `initialize` / `tools/list` / `tools/call` | `python3 examples/04_mcp_server.py` |
| 5 | [`05_benchmark_and_skill.py`](05_benchmark_and_skill.py) | Benchmark chalao (sachha score) + skill istemal (CSV likho/padho, GST split) | `python3 examples/05_benchmark_and_skill.py` |

## Verified output (26 Dec 2026, har example chala kar dekha)

Sab 5 exit code 0 ke saath chale. Asli output ke khaas hisse:

```text
$ python3 examples/01_hinglish_file_task.py
Task 1: report file dhundho
  -> Mil gayi: purani-report.txt
Task 2: naam badlo purani-report.txt se nayi-report.txt
  -> Renamed purani-report.txt -> nayi-report.txt
Sandbox files ab / now: ['nayi-report.txt']

$ python3 examples/02_website_data_extract.py
Title: 'Demo Shop'  ok=True
Query 'price' ke matches / matches: ['Price: Rs 499']
# asli page bhi verified: ... 02_website_data_extract.py https://example.com example
#   -> Title: 'Example Domain', 1 match line

$ python3 examples/03_mail_draft_approval_gate.py
  -> Draft ban gaya: drafts/…-dost-example-com.eml — bheja NAHI gaya.
  -> Approval pending hai, step roka gaya: … mail bhejo (approval chahiye)
Policy mail_draft  tier=T1 allowed=True  needs_approval=False
Policy mail_send   tier=T2 allowed=False needs_approval=True
Policy pay         tier=T4 allowed=False needs_approval=True

$ python3 examples/04_mcp_server.py
Server: {'name': 'Sarix', 'version': '0.1.0'} protocol=2024-11-05
Tools: ['sarix_do', 'sarix_policy_check', 'sarix_audit_verify', 'sarix_stop']
sarix_policy_check(mail_send): tier=T2 allowed=False needs_approval=True
sarix_do dry-run: Dry-run: plan taiyaar hai, kuch execute nahi kiya (1 step)

$ python3 examples/05_benchmark_and_skill.py
Benchmark: 52/52 pass, 0 fail
CSV skill: 3 rows likhi, wapas padhi [['item', 'amount'], ['chai', '120'],
  ['biscuit', '80']], total = Rs 200
GST skill: Rs 1000 par 18% -> CGST Rs 90.0, SGST Rs 90.0, grand total Rs 1180.0
```

> Note: benchmark ka total badh sakta hai jaise-jaise naye tasks judte
> hain — example hamesha asli number print karta hai, hardcode nahi.
> (The benchmark total may grow as tasks are added — the example
> always prints the real number, never a hardcoded one.)

## Suraksha / Safety

- Har example `tempfile` sandbox banata hai aur khatam par saaf kar
  deta hai; audit log/kill switch bhi wahin rehte hain.
- Example 3 me approval di hi nahi jati — isliye send rukna hi sahi
  output hai. Draft `.eml` file hai, bheja gaya mail nahi.
- Example 4 me `sarix_do` dry-run hai — plan banta hai, execute nahi.
- Example 2 sirf read-only GET karta hai; login/click/form nahi.
