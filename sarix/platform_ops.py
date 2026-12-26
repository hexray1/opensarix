"""Sarix platform abstraction layer (Wave 2, Lane 3).

One common ``Operator`` interface over three OS adapters:

    list_windows()            -> {"ok", "windows": [WindowInfo], "error"}
    focus(window_id)          -> {"ok", "error"}
    click(x, y)               -> {"ok", "error"}
    type(text)                -> {"ok", "error"}   (method name is ``type``)
    read_tree(window_id=None, max_depth=6)
                              -> {"ok", "tree": TreeNode | None, "error"}

WindowInfo = {"id": str, "title": str, "app": str, "pid": int | None,
              "bounds": {"x", "y", "width", "height"} | None,
              "focused": bool}
TreeNode   = {"role": str, "name": str, "bounds": dict | None,
              "children": [TreeNode]}

Rules (sach, hamesha):
  * Import-safe everywhere: optional GUI packages (pywinauto/comtypes on
    Windows, pyobjc on macOS, pyatspi on Linux) are NEVER imported at
    module top level. Importing this module on any OS cannot crash
    because a GUI package is missing.
  * Methods never raise for "unavailable" / bad arguments; they return
    {"ok": False, "error": "<saaf wajah>"}. Nothing is faked: if the
    OS, display, tool or package is missing, the error says so.
  * Every adapter carries a tested/untested label (``tested_status``):
      - LinuxPlatformOperator : "partially-tested" -- the file operator
        it wraps (sarix.linux_op, Wave 1) is tested; the GUI half
        (xdotool / AT-SPI) is UNTESTED on the build machine, which is a
        headless Linux VM with no DISPLAY and no xdotool.
      - WindowsUIAOperator    : "untested" -- no Windows machine was
        available. Code follows the documented pywinauto UIA API but
        has never run on Windows.
      - MacOSAXOperator       : "untested" -- no Mac was available.
        Code follows the documented pyobjc Quartz/AX API but has
        never run on macOS.
  * click/type send REAL input on a real desktop. This layer has no
    policy/kill-switch of its own; callers must gate it (policy.py /
    killswitch.py) exactly like any other action.

Stdlib only at import time. Optional packages, per OS:
  Windows : pip install pywinauto   (pulls comtypes)
  macOS   : pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa
            pyobjc-framework-ApplicationServices
            + Accessibility permission for the Python process
  Linux   : xdotool (X11) for windows/click/type;
            python3-pyatspi + AT-SPI enabled for read_tree.
            Wayland: xdotool cannot see/control native Wayland windows.
"""

from __future__ import annotations

import abc
import importlib.util
import os
import platform
import shutil
import subprocess
import sys

__all__ = [
    "Operator",
    "LinuxPlatformOperator",
    "WindowsUIAOperator",
    "MacOSAXOperator",
    "OperatorUnavailable",
    "detect_capabilities",
    "get_operator",
    "check_contract",
]

# Optional packages probed (find_spec only -- never imported here).
_OPTIONAL_PACKAGES = (
    "pywinauto", "comtypes",                # Windows UIA
    "Quartz", "AppKit", "ApplicationServices",  # macOS pyobjc
    "pyatspi",                              # Linux AT-SPI
)


class OperatorUnavailable(Exception):
    """Raised only by get_operator() on a wholly unsupported platform."""


def _ok(**extra):
    return {"ok": True, "error": None, **extra}


def _fail(error, **extra):
    return {"ok": False, "error": str(error), **extra}


def _bounds(x, y, width, height):
    try:
        return {"x": int(x), "y": int(y),
                "width": int(width), "height": int(height)}
    except (TypeError, ValueError):
        return None


def _validate_click(x, y):
    if isinstance(x, bool) or isinstance(y, bool):
        return "click coordinates must be numbers"
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return "click coordinates must be numbers"
    if x < 0 or y < 0:
        return "click coordinates must be >= 0"
    return None


def _validate_type(text):
    if not isinstance(text, str):
        return "type text must be a string"
    if text == "":
        return "type text is empty"
    return None


def _validate_window_id(window_id):
    if window_id is None or (isinstance(window_id, str)
                              and not window_id.strip()):
        return "window_id is required (list_windows se lo)"
    return None


class Operator(abc.ABC):
    """Common screen-operator interface. Subclass per OS.

    Class attributes every adapter must set honestly:
      platform_name  : "linux" | "windows" | "macos"
      tested_status  : "tested" | "partially-tested" | "untested"
      tested_note    : ek line me sach -- kya test hua, kya nahi.
    """

    platform_name = "unknown"
    tested_status = "untested"
    tested_note = "no adapter"

    @abc.abstractmethod
    def available(self):
        """-> (bool, reason_str). Reason hamesha saaf, khaali nahi."""

    @abc.abstractmethod
    def list_windows(self):
        """-> {"ok", "windows": [WindowInfo], "error"}"""

    @abc.abstractmethod
    def focus(self, window_id):
        """-> {"ok", "error"}; window_id list_windows() wala id."""

    @abc.abstractmethod
    def click(self, x, y):
        """-> {"ok", "error"}; screen coordinates, origin top-left."""

    @abc.abstractmethod
    def type(self, text):  # noqa: A003 - interface name fixed by task
        """-> {"ok", "error"}; type text into the focused element."""

    @abc.abstractmethod
    def read_tree(self, window_id=None, max_depth=6):
        """-> {"ok", "tree": TreeNode | None, "error"} (accessibility tree)."""

    def describe(self):
        ok, reason = self.available()
        return {
            "platform": self.platform_name,
            "tested_status": self.tested_status,
            "tested_note": self.tested_note,
            "available": bool(ok),
            "reason": reason,
        }


# ----------------------------------------------------------------------
# Linux: file operator (Wave 1, tested) + xdotool/AT-SPI GUI (untested here)
# ----------------------------------------------------------------------
class LinuxPlatformOperator(Operator):
    """Linux adapter.

    File half: wraps sarix.linux_op.LinuxOperator (sandbox-jailed,
    Wave 1 tested) -- ``execute(action)`` passthrough and ``.files``.
    GUI half: xdotool subprocess (X11) for list/focus/click/type and
    optional pyatspi for read_tree. GUI half is untested on the build
    machine (headless, no DISPLAY, no xdotool installed).
    """

    platform_name = "linux"
    tested_status = "partially-tested"
    tested_note = ("file operator (linux_op) tested Wave 1; GUI "
                   "(xdotool/AT-SPI) untested -- build machine headless "
                   "Linux, no DISPLAY/xdotool")

    def __init__(self, sandbox_dir=None):
        self.sandbox_dir = sandbox_dir
        self._files = None
        if sandbox_dir is not None:
            # Imported here (not top level) so this module stays
            # importable even if linux_op is absent in some checkout.
            from sarix.linux_op import LinuxOperator
            self._files = LinuxOperator(sandbox_dir)

    @property
    def files(self):
        """The wrapped Wave 1 LinuxOperator, or None if no sandbox given."""
        return self._files

    def execute(self, action):
        """File-action passthrough to linux_op (StepResult shape)."""
        if self._files is None:
            return {"ok": False, "action": action, "output": "",
                    "data": {}, "seconds": 0.0,
                    "error": "no sandbox_dir diya gaya; file operator band hai"}
        return self._files.execute(action)

    # -- capability ----------------------------------------------------
    def _display(self):
        if os.environ.get("WAYLAND_DISPLAY"):
            return "wayland"
        if os.environ.get("DISPLAY"):
            return "x11"
        return None

    def available(self):
        """GUI availability. (File half sirf sandbox_dir par nirbhar hai.)"""
        if not sys.platform.startswith("linux"):
            return False, f"yeh Linux adapter hai, machine {sys.platform} hai"
        display = self._display()
        if display is None:
            return False, ("koi display nahi (DISPLAY/WAYLAND_DISPLAY khaali) "
                           "-- headless machine, GUI operator band")
        if display == "wayland":
            return False, ("Wayland session hai; xdotool native Wayland "
                           "windows ko dekh/control nahi kar sakta")
        if shutil.which("xdotool") is None:
            return False, "xdotool install nahi hai (apt install xdotool)"
        return True, "X11 display + xdotool maujood (GUI path phir bhi untested)"

    def _gui_gate(self):
        ok, reason = self.available()
        return None if ok else _fail(f"Linux GUI unavailable: {reason}")

    def _xdotool(self, *args, timeout=10):
        proc = subprocess.run(
            ["xdotool", *args], capture_output=True, text=True,
            timeout=timeout, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"xdotool {' '.join(args)} fail: {proc.stderr.strip()}")
        return proc.stdout.strip()

    # -- interface ------------------------------------------------------
    def list_windows(self):
        gate = self._gui_gate()
        if gate:
            return _fail(gate["error"], windows=[])
        try:
            ids = self._xdotool("search", "--onlyvisible",
                                "--name", ".*").split()
            try:
                active = self._xdotool("getactivewindow")
            except RuntimeError:
                active = None
            windows = []
            for wid in ids:
                try:
                    title = self._xdotool("getwindowname", wid)
                except RuntimeError:
                    title = ""
                try:
                    pid = int(self._xdotool("getwindowpid", wid))
                except (RuntimeError, ValueError):
                    pid = None
                bounds = None
                try:
                    geo = dict(
                        line.split("=", 1) for line in
                        self._xdotool("getwindowgeometry", "--shell",
                                      wid).splitlines() if "=" in line)
                    bounds = _bounds(geo.get("X"), geo.get("Y"),
                                     geo.get("WIDTH"), geo.get("HEIGHT"))
                except RuntimeError:
                    pass
                windows.append({
                    "id": str(wid), "title": title, "app": "",
                    "pid": pid, "bounds": bounds,
                    "focused": wid == active,
                })
            return _ok(windows=windows)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            return _fail(str(exc), windows=[])

    def focus(self, window_id):
        err = _validate_window_id(window_id)
        if err:
            return _fail(err)
        gate = self._gui_gate()
        if gate:
            return gate
        try:
            self._xdotool("windowactivate", "--sync", str(window_id))
            return _ok()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            return _fail(str(exc))

    def click(self, x, y):
        err = _validate_click(x, y)
        if err:
            return _fail(err)
        gate = self._gui_gate()
        if gate:
            return gate
        try:
            self._xdotool("mousemove", str(int(x)), str(int(y)),
                          "click", "1")
            return _ok()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            return _fail(str(exc))

    def type(self, text):  # noqa: A003
        err = _validate_type(text)
        if err:
            return _fail(err)
        gate = self._gui_gate()
        if gate:
            return gate
        try:
            self._xdotool("type", "--delay", "10", "--", text, timeout=60)
            return _ok()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            return _fail(str(exc))

    def read_tree(self, window_id=None, max_depth=6):
        gate = self._gui_gate()
        if gate:
            return _fail(gate["error"], tree=None)
        if importlib.util.find_spec("pyatspi") is None:
            return _fail("read_tree ke liye pyatspi (AT-SPI) chahiye; "
                         "install nahi hai", tree=None)
        try:
            return _ok(tree=self._atspi_tree(window_id, max_depth))
        except Exception as exc:  # AT-SPI bus errors, app vanished, ...
            return _fail(f"AT-SPI read fail: {type(exc).__name__}: {exc}",
                         tree=None)

    def _atspi_tree(self, window_id, max_depth):
        # UNTESTED path (pyatspi absent on build machine).
        import pyatspi  # optional, Linux-only; guarded by caller

        def node(acc, depth):
            bounds = None
            try:
                ext = acc.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                bounds = _bounds(ext.x, ext.y, ext.width, ext.height)
            except Exception:
                pass
            children = []
            if depth < max_depth:
                for i in range(acc.childCount):
                    child = acc.getChildAtIndex(i)
                    if child is not None:
                        children.append(node(child, depth + 1))
            return {"role": acc.getRoleName() or "", "name": acc.name or "",
                    "bounds": bounds, "children": children}

        desktop = pyatspi.Registry.getDesktop(0)
        if window_id is None:
            return node(desktop, 0)
        # window_id yahan app/window ke naam se match hota hai (AT-SPI
        # ke paas X window id seedha nahi hota) -- seema docs me hai.
        for i in range(desktop.childCount):
            app = desktop.getChildAtIndex(i)
            if app is not None and (app.name or "") == str(window_id):
                return node(app, 0)
        raise LookupError(f"AT-SPI app nahi mila: {window_id!r}")


# ----------------------------------------------------------------------
# Windows: UI Automation via pywinauto (optional). UNTESTED -- no Windows.
# ----------------------------------------------------------------------
class WindowsUIAOperator(Operator):
    """Windows UIA adapter. **UNTESTED**: koi Windows machine nahi thi.

    Optional import only: pywinauto (jo comtypes laata hai). Linux/macOS
    par construct + available() + har method saaf unavailable bolega,
    crash nahi karega. Asli Windows par bhi pehle community beta chahiye
    (WAVE2.md item 3: guess code nahi -- isliye label untested hai).
    """

    platform_name = "windows"
    tested_status = "untested"
    tested_note = ("untested -- Windows machine nahi thi; pywinauto UIA "
                   "documented API par likha, kabhi Windows par chala nahi")

    def available(self):
        if sys.platform != "win32":
            return False, (f"yeh Windows UIA adapter hai, machine "
                           f"{sys.platform} hai -- yahan chal hi nahi sakta")
        if importlib.util.find_spec("pywinauto") is None:
            extra = (" (comtypes hai par akela kaafi nahi; pywinauto chahiye)"
                     if importlib.util.find_spec("comtypes") else "")
            return False, f"pywinauto install nahi hai: pip install pywinauto{extra}"
        return True, "Windows + pywinauto maujood (adapter phir bhi untested)"

    def _gate(self):
        ok, reason = self.available()
        return None if ok else _fail(f"Windows UIA unavailable: {reason}")

    def _desktop(self):
        from pywinauto import Desktop  # optional, Windows-only
        return Desktop(backend="uia")

    def _window_by_id(self, window_id):
        for win in self._desktop().windows():
            if str(win.handle) == str(window_id):
                return win
        return None

    @staticmethod
    def _rect_bounds(rect):
        return _bounds(rect.left, rect.top,
                       rect.right - rect.left, rect.bottom - rect.top)

    def list_windows(self):
        gate = self._gate()
        if gate:
            return _fail(gate["error"], windows=[])
        try:
            windows = []
            for win in self._desktop().windows():
                try:
                    bounds = self._rect_bounds(win.rectangle())
                except Exception:
                    bounds = None
                windows.append({
                    "id": str(win.handle),
                    "title": win.window_text() or "",
                    "app": "",
                    "pid": getattr(win.element_info, "process_id", None),
                    "bounds": bounds,
                    "focused": bool(win.is_active()) if hasattr(
                        win, "is_active") else False,
                })
            return _ok(windows=windows)
        except Exception as exc:
            return _fail(f"UIA list_windows fail: {type(exc).__name__}: {exc}",
                         windows=[])

    def focus(self, window_id):
        err = _validate_window_id(window_id)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            win = self._window_by_id(window_id)
            if win is None:
                return _fail(f"window nahi mili: {window_id!r}")
            win.set_focus()
            return _ok()
        except Exception as exc:
            return _fail(f"UIA focus fail: {type(exc).__name__}: {exc}")

    def click(self, x, y):
        err = _validate_click(x, y)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            from pywinauto import mouse  # optional, Windows-only
            mouse.click(coords=(int(x), int(y)))
            return _ok()
        except Exception as exc:
            return _fail(f"UIA click fail: {type(exc).__name__}: {exc}")

    def type(self, text):  # noqa: A003
        err = _validate_type(text)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            from pywinauto import keyboard  # optional, Windows-only
            # send_keys me {}()+^%~ special hain; literal text ke liye
            # braces escape karo taaki user ka text shortcut na ban jaye.
            escaped = text.replace("{", "{{").replace("}", "}}")
            keyboard.send_keys(escaped, with_spaces=True)
            return _ok()
        except Exception as exc:
            return _fail(f"UIA type fail: {type(exc).__name__}: {exc}")

    def read_tree(self, window_id=None, max_depth=6):
        gate = self._gate()
        if gate:
            return _fail(gate["error"], tree=None)
        try:
            if window_id is None:
                wins = self._desktop().windows()
                if not wins:
                    return _fail("koi window nahi mili", tree=None)
                root = wins[0]
            else:
                root = self._window_by_id(window_id)
                if root is None:
                    return _fail(f"window nahi mili: {window_id!r}",
                                 tree=None)
            return _ok(tree=self._uia_node(root, 0, max_depth))
        except Exception as exc:
            return _fail(f"UIA read_tree fail: {type(exc).__name__}: {exc}",
                         tree=None)

    def _uia_node(self, element, depth, max_depth):
        info = element.element_info
        try:
            bounds = self._rect_bounds(element.rectangle())
        except Exception:
            bounds = None
        children = []
        if depth < max_depth:
            for child in element.children():
                children.append(self._uia_node(child, depth + 1, max_depth))
        return {
            "role": getattr(info, "control_type", "") or "",
            "name": getattr(info, "name", "") or "",
            "bounds": bounds,
            "children": children,
        }


# ----------------------------------------------------------------------
# macOS: Accessibility (AX) + Quartz via pyobjc (optional). UNTESTED.
# ----------------------------------------------------------------------
class MacOSAXOperator(Operator):
    """macOS AX adapter. **UNTESTED**: koi Mac nahi tha.

    Optional import only: pyobjc (Quartz/AppKit/ApplicationServices).
    Linux/Windows par construct + har method saaf unavailable bolega.
    Asli Mac par Python process ko Accessibility permission chahiye
    (System Settings > Privacy & Security > Accessibility), warna AX
    calls khaali/fail hongi -- woh error yahan chhupaya nahi jayega.
    Window id shape: "<pid>:<CGWindowNumber>".
    """

    platform_name = "macos"
    tested_status = "untested"
    tested_note = ("untested -- Mac machine nahi thi; pyobjc Quartz/AX "
                   "documented API par likha, kabhi macOS par chala nahi")

    def available(self):
        if sys.platform != "darwin":
            return False, (f"yeh macOS AX adapter hai, machine "
                           f"{sys.platform} hai -- yahan chal hi nahi sakta")
        missing = [m for m in ("Quartz", "AppKit", "ApplicationServices")
                   if importlib.util.find_spec(m) is None]
        if missing:
            return False, ("pyobjc frameworks missing: "
                           + ", ".join(missing)
                           + " (pip install pyobjc-framework-Quartz "
                             "pyobjc-framework-Cocoa "
                             "pyobjc-framework-ApplicationServices)")
        return True, ("macOS + pyobjc maujood (Accessibility permission "
                      "phir bhi chahiye; adapter untested)")

    def _gate(self):
        ok, reason = self.available()
        return None if ok else _fail(f"macOS AX unavailable: {reason}")

    @staticmethod
    def _parse_id(window_id):
        pid, _, number = str(window_id).partition(":")
        return int(pid), int(number) if number else None

    def list_windows(self):
        gate = self._gate()
        if gate:
            return _fail(gate["error"], windows=[])
        try:
            import Quartz  # optional, macOS-only
            infos = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly
                | Quartz.kCGWindowListExcludeDesktopElements,
                Quartz.kCGNullWindowID) or []
            windows = []
            for info in infos:
                if info.get(Quartz.kCGWindowLayer, 0) != 0:
                    continue  # sirf normal app windows
                pid = info.get(Quartz.kCGWindowOwnerPID)
                number = info.get(Quartz.kCGWindowNumber)
                rect = info.get(Quartz.kCGWindowBounds) or {}
                windows.append({
                    "id": f"{pid}:{number}",
                    "title": info.get(Quartz.kCGWindowName) or "",
                    "app": info.get(Quartz.kCGWindowOwnerName) or "",
                    "pid": pid,
                    "bounds": _bounds(rect.get("X"), rect.get("Y"),
                                      rect.get("Width"), rect.get("Height")),
                    # Frontmost app ka pata AX se lagta hai; yahan jhooth
                    # nahi -- focused hamesha False jab tak verify na ho.
                    "focused": False,
                })
            return _ok(windows=windows)
        except Exception as exc:
            return _fail(f"Quartz list_windows fail: "
                         f"{type(exc).__name__}: {exc}", windows=[])

    def focus(self, window_id):
        err = _validate_window_id(window_id)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            pid, _number = self._parse_id(window_id)
            from AppKit import NSRunningApplication  # optional, macOS-only
            app = NSRunningApplication.\
                runningApplicationWithProcessIdentifier_(pid)
            if app is None:
                return _fail(f"pid {pid} ka app nahi mila")
            # 1 << 1 = NSApplicationActivateIgnoringOtherApps
            if not app.activateWithOptions_(1 << 1):
                return _fail(f"app activate nahi hua (pid {pid})")
            return _ok()
        except (ValueError, TypeError):
            return _fail(f"galat window_id (pid:number chahiye): {window_id!r}")
        except Exception as exc:
            return _fail(f"AX focus fail: {type(exc).__name__}: {exc}")

    def click(self, x, y):
        err = _validate_click(x, y)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            import Quartz  # optional, macOS-only
            point = Quartz.CGPointMake(float(x), float(y))
            for kind in (Quartz.kCGEventLeftMouseDown,
                         Quartz.kCGEventLeftMouseUp):
                event = Quartz.CGEventCreateMouseEvent(
                    None, kind, point, Quartz.kCGMouseButtonLeft)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            return _ok()
        except Exception as exc:
            return _fail(f"Quartz click fail: {type(exc).__name__}: {exc}")

    def type(self, text):  # noqa: A003
        err = _validate_type(text)
        if err:
            return _fail(err)
        gate = self._gate()
        if gate:
            return gate
        try:
            import Quartz  # optional, macOS-only
            for down in (True, False):
                event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventKeyboardSetUnicodeString(
                    event, len(text), text)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            return _ok()
        except Exception as exc:
            return _fail(f"Quartz type fail: {type(exc).__name__}: {exc}")

    def read_tree(self, window_id=None, max_depth=6):
        gate = self._gate()
        if gate:
            return _fail(gate["error"], tree=None)
        try:
            if window_id is None:
                listed = self.list_windows()
                if not listed["ok"] or not listed["windows"]:
                    return _fail("koi window nahi mili", tree=None)
                window_id = listed["windows"][0]["id"]
            pid, _number = self._parse_id(window_id)
            import ApplicationServices as AX  # optional, macOS-only
            app_el = AX.AXUIElementCreateApplication(pid)
            err, windows = AX.AXUIElementCopyAttributeValue(
                app_el, AX.kAXWindowsAttribute, None)
            if err != 0 or not windows:
                return _fail(
                    f"AX windows nahi mile (AXError {err}); Accessibility "
                    "permission check karo", tree=None)
            return _ok(tree=self._ax_node(AX, windows[0], 0, max_depth))
        except (ValueError, TypeError):
            return _fail(f"galat window_id (pid:number chahiye): {window_id!r}",
                         tree=None)
        except Exception as exc:
            return _fail(f"AX read_tree fail: {type(exc).__name__}: {exc}",
                         tree=None)

    def _ax_node(self, ax, element, depth, max_depth):
        def attr(name):
            err, value = ax.AXUIElementCopyAttributeValue(
                element, name, None)
            return value if err == 0 else None

        bounds = None
        pos, size = attr(ax.kAXPositionAttribute), attr(ax.kAXSizeAttribute)
        if pos is not None and size is not None:
            ok_p, point = ax.AXValueGetValue(
                pos, ax.kAXValueCGPointType, None)
            ok_s, dims = ax.AXValueGetValue(
                size, ax.kAXValueCGSizeType, None)
            if ok_p and ok_s:
                bounds = _bounds(point.x, point.y, dims.width, dims.height)
        children = []
        if depth < max_depth:
            for child in attr(ax.kAXChildrenAttribute) or []:
                children.append(self._ax_node(ax, child, depth + 1,
                                              max_depth))
        return {
            "role": attr(ax.kAXRoleAttribute) or "",
            "name": attr(ax.kAXTitleAttribute) or "",
            "bounds": bounds,
            "children": children,
        }


# ----------------------------------------------------------------------
# Capability detection + factory + contract check
# ----------------------------------------------------------------------
_ADAPTERS = (LinuxPlatformOperator, WindowsUIAOperator, MacOSAXOperator)


def detect_capabilities():
    """Is machine ki sachchi capability report. Kuch assume nahi hota:
    platform sys.platform se, display env se, tools shutil.which se,
    packages find_spec se (import kiye bina)."""
    if os.environ.get("WAYLAND_DISPLAY"):
        display = "wayland"
    elif os.environ.get("DISPLAY"):
        display = "x11"
    else:
        display = None
    adapters = {}
    current = None
    for cls in _ADAPTERS:
        info = cls().describe()
        adapters[cls.platform_name] = info
        if info["available"]:
            current = cls.platform_name
    return {
        "platform": sys.platform,
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "display_server": display,
        "tools": {name: shutil.which(name)
                  for name in ("xdotool", "wmctrl")},
        "optional_packages": {
            name: importlib.util.find_spec(name) is not None
            for name in _OPTIONAL_PACKAGES
        },
        "adapters": adapters,
        # Sirf tab naam, jab GUI adapter sach me available ho.
        "current_gui_operator": current,
    }


def get_operator(sandbox_dir=None):
    """Is OS ka adapter do. GUI unavailable ho sakta hai (headless) --
    tab bhi adapter milega aur har method saaf wajah bolega; sirf
    bilkul unsupported platform par OperatorUnavailable uthega."""
    if sys.platform.startswith("linux"):
        return LinuxPlatformOperator(sandbox_dir)
    if sys.platform == "win32":
        return WindowsUIAOperator()
    if sys.platform == "darwin":
        return MacOSAXOperator()
    raise OperatorUnavailable(
        f"unsupported platform: {sys.platform} "
        "(linux/windows/macos hi supported hain)")


def check_contract(operator):
    """Interface contract ki jaanch. -> list[str] problems (khaali = pass).

    Har method chalakar shape check hota hai. Dhyaan: available adapter
    par yeh asli click/type bhej dega -- sirf mock/unavailable par chalao.
    """
    problems = []
    for name in ("list_windows", "focus", "click", "type", "read_tree",
                 "available", "describe"):
        if not callable(getattr(operator, name, None)):
            problems.append(f"{name} missing/not callable")
    if problems:
        return problems
    if operator.tested_status not in ("tested", "partially-tested",
                                      "untested"):
        problems.append(f"tested_status galat: {operator.tested_status!r}")
    ok, reason = operator.available()
    if not isinstance(ok, bool) or not isinstance(reason, str) or not reason:
        problems.append("available() -> (bool, non-empty str) chahiye")

    def shape(label, result, extra_key=None):
        if not isinstance(result, dict):
            problems.append(f"{label} dict nahi lautata")
            return
        if not isinstance(result.get("ok"), bool):
            problems.append(f"{label}.ok bool nahi")
        if result["ok"] and result.get("error") is not None:
            problems.append(f"{label} ok=True par error khaali nahi")
        if not result["ok"] and not result.get("error"):
            problems.append(f"{label} ok=False par error khaali hai")
        if extra_key and extra_key not in result:
            problems.append(f"{label} me {extra_key!r} key nahi")

    listed = operator.list_windows()
    shape("list_windows", listed, "windows")
    if isinstance(listed.get("windows"), list):
        for win in listed["windows"]:
            for key in ("id", "title", "app", "pid", "bounds", "focused"):
                if key not in win:
                    problems.append(f"window me {key!r} key nahi: {win!r}")
    else:
        problems.append("list_windows.windows list nahi")
    shape("focus", operator.focus("contract-probe-id"))
    shape("click", operator.click(0, 0))
    shape("type", operator.type("contract-probe"))
    tree_result = operator.read_tree()
    shape("read_tree", tree_result, "tree")
    tree = tree_result.get("tree")
    if tree is not None:
        for key in ("role", "name", "bounds", "children"):
            if key not in tree:
                problems.append(f"tree node me {key!r} key nahi")
    return problems
