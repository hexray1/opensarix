# Sarix Wave 1 — Module Contract (leader lock, 25 Dec 2026)
Naam spelling: Sarix (sirf pehla letter capital). Python 3.12 stdlib only. Koi publish/push/signup/kharcha nahi.
Root: ~/workspace/sarix/  Package: sarix/  Tests: tests/test_<module>.py (unittest, `python3 -m unittest discover -s tests -v` root se chale)
Har lane SIRF apni file(s) likhegi. Dusri lane ki file edit nahi. Import sirf stdlib + is contract ke module naam.

## Shared dict shapes
Action = {"kind": str, "params": dict, "description": str}
  kinds: file_find, file_rename, file_read, file_write, file_list, file_delete, web_fetch, web_extract, mail_draft, mail_send, pay, stop, noop
StepResult = {"ok": bool, "action": Action, "output": str, "data": dict, "error": str|None, "seconds": float}
Intent = {"intent": str, "slots": dict, "confidence": float, "raw": str}
  intents: file_find, file_rename, mail_draft, web_extract, stop, unknown
Decision = {"allowed": bool, "tier": "T0".."T5", "needs_approval": bool, "reason": str}

## Modules (lane = file)
1. sarix/core.py — class SarixCore(sandbox_dir, approve_fn=None, dry_run=False); .do(task:str)->dict{ok,task,intent,plan(list[Action]),steps(list[StepResult]),seconds,summary}; parallel plan scoring: score_plans(plans)->sorted; planner/executor/verifier loop; kill switch check har step pehle.
   sarix/cli.py — main(argv): `do "<task>" [--dry-run] [--yes]`, `bench run`, `skill list`, `mcp serve`, `--help`. Entry: python3 -m sarix.cli
2. sarix/browser_op.py — fetch_page(url)->dict{ok,title,text,links[{text,href}],forms[{action,method,inputs}],error}; extract(url, query=None)->dict; local file:// aur data: bhi chale (test offline). CDP stub class CDPClient labelled NotImplemented sach ke saath.
3. sarix/linux_op.py — class LinuxOperator(sandbox_dir); .execute(action)->StepResult; file_find/file_rename/file_read/file_write/file_list sandbox ke andar hi, bahar ka path reject; delete = trash folder me move (asli delete nahi).
4. sarix/vision.py — OCR interface: class VisionEngine; .describe_image(path)->dict{ok,text,engine,error}; tesseract ho to use, na ho to saaf error (jhootha text nahi); .changed_regions(old_bytes,new_bytes)->list; screenshot stub labelled.
5. sarix/router.py — class ModelRouter(); .available()->list[str]; .complete(prompt, system="")->dict{ok,text,provider,error}; env keys: NVIDIA_API_KEY, GEMINI_API_KEY, OPENAI_API_KEY, OPENROUTER_API_KEY, OLLAMA_HOST; bina key: provider="offline-rule" deterministic jawab; key kabhi print/log nahi.
6. sarix/intent.py — parse(task:str)->Intent; Hinglish/Hindi/English: "report file dhundho", "naam badlo X se Y", "mail draft karo ... ko", "website se data nikalo <url>", "ruk/stop/band karo", English equivalents.
7. sarix/policy.py — class PolicyEngine(); .decide(action)->Decision; T0 read auto, T1 reversible write auto, T2 send approval, T3 delete approval, T4 pay kabhi auto nahi (needs_approval hamesha, allowed sirf explicit approve par core decide kare), T5 secret/log-delete blocked.
   sarix/audit.py — class AuditLog(path); .append(event:dict)->dict{hash,...}; .verify()->dict{ok,count,broken_at}; hash chain sha256.
   sarix/killswitch.py — class KillSwitch(path); .trip(), .reset(), .tripped()->bool (file-based, dusra process bhi rok sake).
8. ui/overlay.html — standalone, kaala + acid lime #BFFF3C, task input (demo), replay timeline, timer, kill switch button (visual), koi external CDN nahi.
   sarix/ui_server.py — stdlib http.server, overlay serve + POST /api/do (core se jodna optional import guard ke saath), GET /api/health.
9. sarix/memory.py — class Memory(db_path); .remember(key,value), .recall(key), .record_task(task,ok,summary), .routines()->list, .suggest(task)->list; sqlite3; encryption sach note docstring me (SQLCipher nahi hai to plain + file permission 600).
10. sarix/mcp_server.py — stdio JSON-RPC 2.0: initialize, tools/list, tools/call; tools: sarix_do, sarix_policy_check, sarix_audit_verify, sarix_stop; core import guard.
11. sarix/bench.py — run_bench(sandbox_dir=None)->dict{total,passed,failed,seconds,results[{name,ok,seconds,detail}]}; >=30 asli task (file/intent/policy/browser-local/memory/router-offline), fail chhupana nahi.
12. tests/test_integration.py + README.md, LICENSE (Apache-2.0 poora text), TRADEMARK.md, SECURITY.md, CONTRIBUTING.md, .gitignore, skills/ (kam se kam 5 SKILL.md: files, web, mail, excel-csv, tally-note), sarix/__init__.py (__version__="0.1.0").

Har lane: apna test file tests/test_<module>.py, chalakar pass number report kare. Core lane dusre module import guard (try/except) se kare taaki akela bhi chale.
