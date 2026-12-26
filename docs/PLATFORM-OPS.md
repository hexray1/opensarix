# Sarix Platform Ops — ek interface, teen OS adapter

Wave 2 Lane 3. Code: `sarix/platform_ops.py` · Tests: `tests/test_platform_ops.py`
(14 test, sab pass — headless Linux par; neeche seema padho).

## Sach pehle (tested / untested label)

| Adapter | Label | Sach |
|---|---|---|
| `LinuxPlatformOperator` | **partially-tested** | File half = Wave 1 `linux_op` (tested, sandbox jail samet). GUI half (xdotool/AT-SPI) **untested** — build machine headless Linux hai: no `DISPLAY`, no xdotool, no pyatspi. |
| `WindowsUIAOperator` | **untested** | Windows machine nahi thi. pywinauto UIA ke documented API par likha hai, kabhi Windows par chala nahi. Community beta chahiye (WAVE2 item 3). |
| `MacOSAXOperator` | **untested** | Mac nahi tha. pyobjc Quartz/AX documented API par likha hai, kabhi macOS par chala nahi. |

Label code me bhi hai: har adapter par `tested_status` + `tested_note`,
aur `describe()` / `detect_capabilities()` use hamesha saath dete hain.

## Common interface (`Operator`)

```python
from sarix.platform_ops import get_operator, detect_capabilities

op = get_operator(sandbox_dir="sandbox")   # is OS ka adapter
op.available()        # -> (bool, "saaf wajah")
op.list_windows()     # -> {"ok", "windows": [WindowInfo], "error"}
op.focus(window_id)   # -> {"ok", "error"}
op.click(x, y)        # -> {"ok", "error"}   screen coords, top-left origin
op.type(text)         # -> {"ok", "error"}   focused element me type
op.read_tree(window_id=None, max_depth=6)
                      # -> {"ok", "tree": TreeNode | None, "error"}
```

Shapes:

```
WindowInfo = {"id": str, "title": str, "app": str, "pid": int | None,
              "bounds": {"x","y","width","height"} | None, "focused": bool}
TreeNode   = {"role": str, "name": str, "bounds": dict | None,
              "children": [TreeNode]}
```

Niyam:

- **Import-safe har OS par.** Optional GUI package (pywinauto/comtypes,
  pyobjc, pyatspi) top-level import nahi hota — sirf method ke andar,
  availability check ke baad. Linux par Windows/macOS adapter import +
  construct karne se crash nahi hota.
- **Method raise nahi karta** unavailable/bad-argument par: hamesha
  `{"ok": False, "error": "<wajah>"}`. Jhoothi window/tree kabhi nahi.
- Galat argument (negative click, khaali type, khaali window_id)
  availability se pehle reject hota hai.
- `check_contract(operator)` interface ki jaanch hai (shape + label);
  dhyaan: available adapter par yeh asli click/type bhejega — sirf
  mock/unavailable par chalao.

## Capability detection

`detect_capabilities()` is machine ki sachchi report deta hai — platform
(`sys.platform`), display server (env se: `x11`/`wayland`/`None`), tools
(`shutil.which`), optional packages (`find_spec`, import kiye bina), har
adapter ka `available` + wajah + tested label, aur
`current_gui_operator` (sirf tab naam, jab GUI sach me available ho).

Build machine (25/26 Dec 2026) ki asli report: Linux x86_64, Python
3.12.3, `display_server: None`, xdotool/wmctrl nahi, koi optional
package nahi, teeno GUI adapter unavailable, `current_gui_operator:
None`. Matlab: is machine par sirf Linux file operator chalta hai.

## Har adapter kaise kaam karta hai

### Linux — `LinuxPlatformOperator(sandbox_dir=None)`
- File: `sarix.linux_op.LinuxOperator` ko wrap karta hai —
  `op.execute(action)` passthrough (StepResult), `op.files` seedha
  object. Sandbox jail/trash/read-cap sab Wave 1 wala hi hai.
  `sandbox_dir` na do to file half band (saaf error), GUI alag.
- GUI (X11): `xdotool` subprocess — `search --onlyvisible`,
  `windowactivate --sync`, `mousemove … click 1`, `type --delay 10`.
  `app` field khaali rehta hai (xdotool app naam nahi deta; jhooth nahi).
- `read_tree`: optional `pyatspi` (AT-SPI). Yahan `window_id` app ke
  naam se match hota hai, X window id se nahi — AT-SPI ke paas woh
  mapping seedha nahi hai. Yeh seema hai, chhupayi nahi gayi.
- **Wayland par GUI band**: xdotool native Wayland windows ko
  dekh/control nahi kar sakta; adapter saaf unavailable bolta hai.

### Windows — `WindowsUIAOperator()` (untested)
- Optional: `pip install pywinauto` (comtypes saath aata hai; akela
  comtypes kaafi nahi — adapter yeh saaf bolta hai).
- UIA backend: `Desktop(backend="uia").windows()`, `set_focus()`,
  `mouse.click(coords=…)`, `keyboard.send_keys(…)` (literal `{`/`}`
  escape hote hain taaki user ka text shortcut na ban jaye),
  tree = `element.children()` recursion, `control_type`/`name`/rect.
- Window id = window handle (string).

### macOS — `MacOSAXOperator()` (untested)
- Optional: `pip install pyobjc-framework-Quartz
  pyobjc-framework-Cocoa pyobjc-framework-ApplicationServices`.
- Windows list: Quartz `CGWindowListCopyWindowInfo` (sirf layer-0 app
  windows). `focused` hamesha `False` hai — frontmost verify kiye bina
  jhooth nahi bolte.
- Focus: `NSRunningApplication.activateWithOptions_`. Click/type:
  Quartz `CGEvent` (type unicode string se, layout-independent).
- Tree: AX (`AXUIElementCreateApplication` → `kAXWindowsAttribute` →
  role/title/position/size/children recursion).
- Window id = `"<pid>:<CGWindowNumber>"`.
- **Accessibility permission zaroori**: System Settings > Privacy &
  Security > Accessibility me Python process ko allow karna hoga,
  warna AX error aayega aur adapter use waise hi report karega.

## Seema (jo yeh layer nahi karta)

- Windows/macOS code **kabhi asli machine par nahi chala** — API naam
  documented hain, par pehli asli run par fix lag sakta hai. Label
  tabhi badlega jab asli machine par test pass ho.
- Linux GUI bhi is machine par test nahi hua (headless). X11 desktop +
  xdotool par pehli run hi uska test hogi.
- Screenshot/vision is layer me nahi hai (`vision.py` alag lane hai).
- Policy/kill-switch is layer me nahi hai: `click`/`type` asli input
  bhejte hain, isliye caller ko `policy.py`/`killswitch.py` se gate
  karna hoga — bilkul baaki actions ki tarah.
- Elevated/admin window (Windows UAC, macOS secure input) par input
  ruk sakta hai; woh error report hoga, bypass nahi hoga.
