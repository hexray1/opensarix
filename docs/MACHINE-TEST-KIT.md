# Sarix Machine-Test Kit — asli machine par ek command, label sach me badle

Naam spelling: **Sarix** (sirf pehla letter capital).

Code: `sarix/machine_kit.py` · Tests: `tests/test_machine_kit.py` ·
Sambandhit: `docs/PLATFORM-OPS.md`, `docs/ANDROID-COMPANION.md`

## Sach pehle

Windows UIA aur macOS AX adapter aaj bhi **untested** hain, aur Android
companion asli phone par test nahi hua hai — build machine headless Linux
hai. Yeh kit woh taiyaari hai jisse asli machine milte hi **ek command**
me probes chalein, saboot ke saath report bane, aur label tabhi badle jab
sach me pass ho. Kit ke apne test simulated contract test hain (fake probe
results); unse koi label nahi badla hai.

## Label ka niyam (fail-closed)

`tested` tabhi, jab **saare** shartein poori hon:

1. Target ke **saare critical probe PASS** hon (ek fail ya skip = label
   nahi badlega; skip ka matlab saboot nahi hai).
2. Har critical pass ke paas **khaali-nahi saboot (evidence)** ho.
3. Koi critical probe **missing / duplicate / unknown** na ho.
4. Report **simulated na ho** — fake results wali report label kabhi
   nahi badalti, chahe saare probe pass dikhen.

Non-critical probe fail/skip ho to label nahi rukta, par report me note
aata hai. Kit code me label **khud edit nahi karta**: report
"eligible" bole to insaan adapter ka `tested_status` + `tested_note`
(`sarix/platform_ops.py`) report ke hawale ke saath badalta hai, aur
report file sambhal kar rakhta hai. "Tested" ka matlab sirf us machine +
us OS version + us report ke probes tak hai — har Windows/Mac/phone ka
daava nahi.

## Suraksha (default band, flag par hi asli action)

- Default run **koi asli input nahi bhejta**. Focus/approval/command ke
  liye `--allow-actions`, click/type ke liye `--allow-input` + diye
  coordinates/text, kill-switch trip/reset ke liye
  `--allow-killswitch-trip` — alag-alag flag, jaan-bujh kar.
- Click sirf tester ke diye coordinates par hota hai, type sirf diya
  marker text. Pehle **khaali** Notepad/TextEdit kholo, usi ke andar
  click karo, wahi focused rakho. Kaam ke document par kabhi nahi.
- Companion token sirf env `SARIX_COMPANION_TOKEN` se aata hai; report,
  evidence aur print me kabhi nahi jata. URL me `?token=` ya
  username/password ho to kit probe skip karke wajah bolta hai.
- Window titles default report me **nahi** aate (privacy);
  `--include-titles` par hi aate hain.
- Kill switch pehle se tripped ho to kit use chhoota nahi (skip) —
  kisi aur ka roka hua kaam kit reset nahi karega.
- Exit code: `0` = label tested ke liye eligible, `1` = nahi
  (fail/skip/simulated), `2` = istemal ki galti.

## Ek command — Windows (UIA)

Taiyaari: Python 3.11+, repo ka folder, `pip install pywinauto`.
Khaali Notepad kholo, uske text area ke beech ke screen coordinates
note karo (misaal 400, 300 — apni screen ke hisaab se).

```powershell
python -m sarix.machine_kit --target windows --allow-actions `
  --allow-input --click-x 400 --click-y 300 `
  --type-text SARIX-TEST-123 --interactive `
  --out machine-report-windows
```

Kit kram se jaanchta hai: platform match, pywinauto/comtypes import,
adapter available, `list_windows`, WindowInfo shape, UIA `read_tree`,
tree roles, galat-argument rejection, focus, click, type — phir
`--interactive` me poochhta hai ki focus/click/type Notepad me **aankh
se** dikha ya nahi (marker text document me dikhna chahiye; baad me mita
do). Elevated/admin window wala probe optional (non-critical) hai:
admin Notepad par koshish karke jo ho woh likho, bypass kabhi nahi.

## Ek command — macOS (AX)

Taiyaari: `pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa
pyobjc-framework-ApplicationServices`, aur **Accessibility permission**:
System Settings > Privacy & Security > Accessibility me us Python/
Terminal ko allow karo jisse kit chalega. Khaali TextEdit document kholo.

```bash
python3 -m sarix.machine_kit --target macos --allow-actions \
  --allow-input --click-x 400 --click-y 300 \
  --type-text SARIX-TEST-123 --interactive \
  --out machine-report-macos
```

Upar wale probes ke alawa kit pyobjc imports aur
`AXIsProcessTrusted()` se permission ka saboot leta hai. Seema jo report
me rehti hai: adapter ka `focused` flag hamesha `False` hai (frontmost
verify kiye bina jhooth nahi) — optional probe me note karo.

## Ek command — Android companion (asli phone)

Companion desktop par chalta hai, phone remote hai (design:
`docs/ANDROID-COMPANION.md`). Taiyaari: companion LAN par chalao
(`python3 -m sarix.companion --host 0.0.0.0 --allow-lan`), phone usi
bharose wale Wi-Fi par rakho, phone browser me page kholkar token lagao.
Phir desktop se:

```bash
export SARIX_COMPANION_TOKEN='<wahi token jo companion ka hai>'
python3 -m sarix.machine_kit --target android \
  --companion-url http://<computer-LAN-IP>:8766 \
  --allow-actions --allow-killswitch-trip \
  --approval-wait-seconds 45 --interactive \
  --out machine-report-android
```

Kram: health, bina-token 401, status, approval roundtrip (45 second
card phone par dikhne ka waqt — card dikhe to phone par reject tap kar
sakte ho; nahi to kit khud reject karke `executed=False` jaanchta hai),
command intent, kill-switch trip→reset roundtrip — phir `--interactive`
me phone wale manual probe: page khula, approval card dikha/tap hua,
phone se kill-switch trip+reset. Aakhir me final status jaanchta hai ki
kill switch tripped nahi bacha. Dhyaan: kill-switch probe ke dauraan
core ruka rahega; koi asli kaam chal raha ho to woh waqt mat chuno.

Manual saboot bina interactive ke bhi de sakte ho (dohra sakte ho):

```bash
--manual-pass phone_page_loads='Pixel 8 Chrome me page khula, token laga'
--manual-fail phone_approval_card='card 45s me nahi dikha'
```

Saboot me phone/browser model aur jo dekha woh likho — "ok" jaisa
khaali saboot label ke kaam ka nahi hai (khaali evidence par kit label
rok deta hai).

## Report format

Har run do file banata hai (`--out PREFIX` na do to
`sarix-machine-report-<target>-<samay>.json/.md`):

- **JSON** (`schema_version: 1`): `target`, `simulated`, machine
  (OS/release/arch/Python — hostname jaan-bujh kar nahi), adapter ka
  purana label + note, summary counts (pass/fail/skip, critical
  pass/total), label faisla (`before`/`after`/`eligible`/`reasons`/
  `notes`), aur har probe ka `id`, `title`, `critical`, `kind`,
  `status`, `evidence`, `detail`, `duration_ms`.
- **Markdown**: wahi baat insaan ke padhne layak — label verdict pehle,
  "label kyun nahi badla" ki wajahen, probe table saboot ke saath, aur
  critical fail/skip par agla kadam.

Probe ginati: Windows 14 (12 critical), macOS 15 (13 critical),
Android 12 (10 critical), Linux GUI 13 (12 critical, bonus target).

## Simulated report (sirf format dekhne ke liye)

```bash
python3 -m sarix.machine_kit --target windows --simulate-all-pass \
  --out /tmp/sim-report
```

Report par bada **SIMULATED** watermark aata hai, exit code 1 rehta hai,
label nahi badalta. Yeh sirf report ka aakaar dekhne ke liye hai.

## Kit ke apne test (is machine par)

```bash
python3 -m unittest tests.test_machine_kit -v
# pytest ho to: python3 -m pytest tests/test_machine_kit.py -q
```

Simulated contract test saabit karte hain: fake all-pass se report banta
hai par simulated label nahi badalta; critical fail/skip/missing/khaali-
saboot par label rukta hai; non-critical fail label nahi rokta; galat
platform par kit skip karke sach bolta hai; bina flag ke koi click/type
nahi jata; companion token report me leak nahi hota; pehle se tripped
kill switch ko kit chhoota nahi.

## Seema (jo kit nahi karta)

- Asli machine ke bina kuch saabit nahi hota — is machine par Windows/
  macOS/Android label aaj bhi **untested** hi hain.
- Kit label khud nahi badalta, kuch publish/commit nahi karta, aur
  adapter code fix nahi karta: pehli asli run par bug mile to woh fail
  report me saboot ke saath aayega, fix alag kaam hai, phir kit dobara.
- Ek machine ka pass har machine ka pass nahi hai (OS version, display
  scaling, permission, OEM Android browser — sab farq dal sakte hain).
  Report me machine ki tafseel isiliye hai.
- Screenshot/vision, policy/kill-switch gating caller ki zimmedari —
  kit sirf adapter/companion ke probes chalata hai.
