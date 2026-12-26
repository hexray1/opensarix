# Sarix CDP Deep — screenshot / PDF / network / DOM snapshot / login gate

Wave 3, Lane 3. Module: `sarix/cdp_deep.py` (`DeepCDPClient`, subclass of
the Wave 2 `sarix.cdp.CDPClient`). Tests: `tests/test_cdp_deep.py`.
Python stdlib only, no new dependencies.

## Sach pehle: asli Chrome yahan nahi hai

Is VM par Chrome/Chromium binary **nahi** hai (2026-12-26 dobara check).
Sab kuch fake CDP server (stdlib socket/thread, real RFC 6455 framing)
se proven hai: protocol shapes, event ingestion, redaction, login-gate
logic. Asli Chrome ka behaviour — event ordering/timing, screenshot/PDF
rendering, real pages par DOMSnapshot payload, `--remote-debugging-port`
quirks — **unverified** hai. Neeche manual real-Chrome checklist hai;
woh pass hue bina "live Chrome tested" kabhi mat likho.

## Kya milta hai

| Kaam | CDP | API |
|---|---|---|
| Domains on | `Page.enable`, `Network.enable`, `DOM.enable` | `enable_domains()` |
| Screenshot | `Page.captureScreenshot` | `capture_screenshot(format="png"\|"jpeg"\|"webp", quality=, clip=, save_to=)` → bytes, magic-byte checked |
| PDF | `Page.printToPDF` (`ReturnAsBase64`) | `print_to_pdf(landscape=, scale=, paper_width=, margins…, save_to=)` → bytes, `%PDF` checked |
| Network log | `Network.requestWillBeSent` / `responseReceived` / `loadingFinished` / `loadingFailed` | `network_log.entries()` / `.summary()` |
| DOM snapshot | `DOMSnapshot.captureSnapshot` | `dom_snapshot()` → `DomSnapshot(raw, summary)`, strings secret-masked |
| Async events | (event pump) | `pump_events(timeout)`, `wait_for_event("Page.loadEventFired")` |
| Login gate | `Runtime.evaluate` probe (counts only, values kabhi nahi) | har interaction se pehle automatic; `probe_login_state()`, `guard_interaction()` |
| Ek-call flow | sab upar wala | `capture_page(url)` → screenshot+PDF+DOM+network+login assessment |

`enable_domains()` navigate se **pehle** call karo, warna shuru ke
network events miss honge. `Network.enable` me `maxPostDataSize=0`
bheja jata hai taaki post-data (jisme password ho sakta hai) events me
aaye hi na.

## Login gate — live logic

Har interaction (`click`, `click_selector`, `type_text`, `press_key`,
`submit_form`, `guarded_evaluate`) se pehle page **fresh probe** hota
hai. Block hota hai jab:

- visible **password field** ya **OTP field** ho (high confidence;
  change-password screen bhi gate hoga — sahi hai, woh bhi credential
  leta hai), ya
- **login form / login URL** ke saath username-or-email field ho
  (medium; email-first / SSO step). Sirf `/login` URL ya login par
  article, bina field ke, gate **nahi** hota.

Block par `LoginGateBlocked` uthta hai: andar T2 policy decision
(`message_send` — credentials submit karna bhejna hi hai) + detection
reasons + redacted URL. Blocked action wire par **nahi** jata (sirf
read-only probe gaya hota hai). Human approval ke baad wahi call
`approved=True` se jaati hai aur `login_approvals` me record hoti hai
(typed text kabhi record nahi hota). Probe fail ho to gate
**fail-closed**: approval bina interaction block.

Read-only capture (navigate, screenshot, PDF, DOM snapshot, network
log) login page par block **nahi** hota — operator ko login page
dekhna hi padega approval maangne ke liye, aur wahan se navigate-away
hamesha chalna chahiye. Phir bhi login page ka screenshot sensitive
samjho (typed username dikh sakta hai).

Seema (sach): probe heuristic hai, proof nahi. Cross-origin iframe /
canvas / band shadow-DOM ke andar ka login probe ko nahi dikhega.
Neeche Wave 2 intent gate (send/submit/pay/delete → T2/T3/T4) phir bhi
lagta hai. Inherited raw `evaluate()` arbitrary JS hai — mutating
expression ke liye `guarded_evaluate()` use karo.

## Network log privacy

Log me credentials kabhi nahi: `Authorization`/`Cookie`/api-key/token/
session headers redacted, URL ke sensitive query values redacted,
userinfo + fragment dropped, post-data store hi nahi hota (sirf
`has_post_data` flag). DOM snapshot strings `mask_secrets` se guzarti
hain.

## Wave 2 file me badlav (wajah ke saath)

`sarix/cdp.py` me teen badlav, teeno zaroori nikle:

1. `CDPClient.pump_event(timeout)` + `WebSocketClient.set_timeout()` —
   Network/Page events asynchronous aate hain; bina pump ke sirf wohi
   events milte jo kisi command response ke saath interleaved aaye.
2. **Receive reader rewrite** (`socket.makefile` → apna buffer +
   resumable frame parser): test ne pakda ki `makefile` reader socket
   timeout ke baad poison ho jata hai ("cannot read from timed out
   object") — matlab pump timeout ke baad agli command ka response padha
   hi nahi ja sakta tha. Naya parser partial frame consume nahi karta,
   isliye timeout mid-frame/mid-message bhi resumable hai
   (regression test: `test_pump_timeout_mid_frame_is_resumable`).
   Frame size cap 64 MiB bhi joda.
3. Docstring: screenshot/PDF/network ab `cdp_deep` me hai, ye note.

Wave 2 ke saare purane test bina badle pass hain.

## Fake-server pura flow (test me proven)

`TestFullFlow.test_local_page_flow_then_login_gate_block`:
domains enable → local page (`http://127.0.0.1:8000/index.html`)
navigate (network events interleaved) → load event → screenshot →
PDF → DOM snapshot → network summary (1 request, 200, finished,
secrets redacted) → page login ban gaya → `type_text` block (wire par
sirf probe) → `approved=True` par wahi action gaya.

## Asli Chrome manual checklist (jab Chrome mile)

```bash
google-chrome --remote-debugging-port=9222 --user-data-dir=/tmp/sarix-chrome about:blank
python3 -m http.server 8000   # local test page ke liye, alag terminal
```

```python
from sarix.cdp import discover_targets
from sarix.cdp_deep import DeepCDPClient

page = next(t for t in discover_targets() if t["type"] == "page")
with DeepCDPClient(page["webSocketDebuggerUrl"]) as cdp:
    out = cdp.capture_page("http://127.0.0.1:8000/")
    print(out["network_summary"], out["login"], len(out["screenshot_png"]))
    cdp.navigate("http://127.0.0.1:8000/login.html")  # password field wali page
    cdp.type_text("x")   # LoginGateBlocked aana chahiye
```

Check karo: screenshot asal me khulta hai, PDF valid hai, network log
me page ke saare requests hain, login page par block + approval flow,
logged-in session me send/pay intent gate. Jo fail ho, wohi sach
report karo — label tabhi badle jab pass ho.
