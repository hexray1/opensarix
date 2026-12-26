"""Sarix machine-test kit (Wave 3, Lane 1) -- asli machine par ek command.

Maqsad: Windows UIA / macOS AX / Android companion ke "untested" label ko
sach me badalna, jab asli machine mile. Kit platform detect karta hai,
capability probes chalata hai, har probe ka pass/fail/skip + saboot
(evidence) likhta hai, aur JSON + Markdown report banata hai.

Label ka niyam (fail-closed, koi shortcut nahi):
  * "tested" tabhi, jab target ke SAARE critical probe PASS hon,
    har critical pass ke paas khaali-nahi saboot ho, koi critical
    probe missing/duplicate/unknown na ho, aur report simulated na ho.
  * Ek bhi critical fail/skip/missing -> label nahi badalta.
  * Simulated report (fake probe results) label KABHI nahi badalti,
    chahe saare probe pass dikhen. Woh sirf report-format ki jaanch hai.
  * Kit khud code me label edit nahi karta. Report "eligible" bole to
    insaan adapter ka ``tested_status`` + ``tested_note`` report ke
    hawale ke saath badalta hai (docs/MACHINE-TEST-KIT.md).

Suraksha (asli machine par chalega, isliye):
  * Default run koi asli input nahi bhejta: focus/click/type, companion
    approval/command, aur kill-switch trip sirf explicit flag par.
  * Click sirf tester ke diye coordinates par, type sirf diye text ka --
    pehle khaali Notepad/TextEdit kholo (docs me pura tareeka hai).
  * Companion token sirf env ``SARIX_COMPANION_TOKEN`` se aata hai aur
    report/evidence/print me kabhi nahi jata. Window titles default
    report me nahi aate (``--include-titles`` par hi).
  * ``platform_ops.check_contract`` yahan nahi chalaya jata, kyunki woh
    available adapter par asli click/type bhej deta hai. Shape ki jaanch
    bina-input wale probes se hoti hai.

Ek command (tafseel docs/MACHINE-TEST-KIT.md me):
    python3 -m sarix.machine_kit --target windows --out machine-report
    python3 -m sarix.machine_kit --target macos --out machine-report
    python3 -m sarix.machine_kit --target android \
        --companion-url http://<computer-LAN-IP>:8766 --out machine-report

Exit code: 0 = label "tested" ke liye eligible, 1 = nahi (fail/skip/
simulated), 2 = istemal ki galti. Stdlib only.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import platform
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "ProbeDef",
    "ProbeResult",
    "TARGETS",
    "all_probe_definitions",
    "build_report",
    "decide_label",
    "detect_platform",
    "main",
    "probes_for",
    "render_markdown",
    "run_kit",
    "simulated_results",
    "write_report",
]

TARGETS = ("windows", "macos", "android", "linux")
STATUSES = ("pass", "fail", "skip")
SCHEMA_VERSION = 1
TOKEN_ENV = "SARIX_COMPANION_TOKEN"

# sys.platform -> kit target naam.
_PLATFORM_MAP = {"win32": "windows", "darwin": "macos"}


def detect_platform(sys_platform=None, environ=None):
    """Is machine ka platform: windows | macos | android | linux | unknown.

    Android pehchan: Python 3.13+ ka ``sys.platform == "android"`` ya
    Termux jaisa mahaul (``ANDROID_ROOT`` env). Dhyaan: Android companion
    ka test aam taur par desktop se chalta hai (phone remote hai), isliye
    wahan ``--target android`` explicit dena hota hai -- auto-detect
    desktop ko android nahi bolega.
    """
    plat = sys.platform if sys_platform is None else sys_platform
    env = os.environ if environ is None else environ
    if plat in _PLATFORM_MAP:
        return _PLATFORM_MAP[plat]
    if plat == "android" or env.get("ANDROID_ROOT"):
        return "android"
    if plat.startswith("linux"):
        return "linux"
    return "unknown"


# ----------------------------------------------------------------------
# Probe definitions
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class ProbeDef:
    id: str
    target: str
    title: str
    critical: bool
    kind: str  # auto | action | input | manual | network
    hint: str = ""  # fail/skip par tester ko agla kadam


@dataclass
class ProbeResult:
    id: str
    status: str  # pass | fail | skip
    evidence: str = ""
    detail: dict = field(default_factory=dict)
    duration_ms: float = 0.0

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"probe status galat hai: {self.status!r} "
                             f"({STATUSES} me se ek chahiye)")


def _desktop_probes(target):
    probes = [
        ProbeDef("platform_match", target,
                 "Machine ka platform target se milta hai", True, "auto",
                 "Kit usi OS ki machine par chalao jis ka label badalna hai."),
    ]
    if target == "windows":
        probes.append(ProbeDef(
            "pywinauto_import", target,
            "pywinauto + comtypes import hote hain", True, "auto",
            "pip install pywinauto chalao, phir kit dobara chalao."))
    elif target == "macos":
        probes.append(ProbeDef(
            "pyobjc_imports", target,
            "pyobjc frameworks (Quartz/AppKit/ApplicationServices) import "
            "hote hain", True, "auto",
            "pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa "
            "pyobjc-framework-ApplicationServices"))
        probes.append(ProbeDef(
            "accessibility_permission", target,
            "Python process ko Accessibility permission mili hai",
            True, "auto",
            "System Settings > Privacy & Security > Accessibility me "
            "Python/Terminal ko allow karo, phir kit dobara chalao."))
    elif target == "linux":
        probes.append(ProbeDef(
            "xdotool_and_display", target,
            "X11 display + xdotool maujood hai", True, "auto",
            "X11 session me chalao aur xdotool install karo "
            "(Wayland par GUI adapter band rehta hai)."))
    probes += [
        ProbeDef("adapter_available", target,
                 "Adapter available() True bolta hai", True, "auto",
                 "Evidence me wajah hai; woh setup poora karke dobara chalao."),
        ProbeDef("list_windows", target,
                 "list_windows() asli windows laata hai", True, "auto",
                 "Ek test app (Notepad/TextEdit) kholo taaki window mile."),
        ProbeDef("window_shape", target,
                 "Har WindowInfo ka shape sahi hai (id/title/app/pid/"
                 "bounds/focused)", True, "auto"),
        ProbeDef("read_tree", target,
                 "read_tree() accessibility tree laata hai", True, "auto",
                 "Windows: UIA tree; macOS: AX permission check karo."),
        ProbeDef("tree_roles", target,
                 "Tree me asli role naam aate hain", True, "auto"),
        ProbeDef("error_handling", target,
                 "Galat argument (negative click, khaali type/focus) "
                 "saaf reject hote hain, bina side-effect", True, "auto"),
        ProbeDef("focus_roundtrip", target,
                 "focus(window_id) test window ko focus karta hai",
                 True, "action",
                 "--allow-actions ke saath chalao."),
        ProbeDef("click_input", target,
                 "click(x, y) diye coordinates par click bhejta hai",
                 True, "input",
                 "Khaali test app kholo, uske andar ke coordinates do: "
                 "--allow-input --click-x N --click-y N"),
        ProbeDef("type_input", target,
                 "type(text) focused test app me marker text type karta hai",
                 True, "input",
                 "--allow-input --type-text SARIX-TEST-123 (khaali "
                 "document me; baad me mita do)."),
        ProbeDef("input_visually_confirmed", target,
                 "Tester ne aankh se dekha: focus/click/type test app me "
                 "sach me pahuncha", True, "manual",
                 "--interactive chalao ya --manual-pass "
                 "input_visually_confirmed='<jo dekha>' do."),
    ]
    if target == "windows":
        probes.append(ProbeDef(
            "elevated_window_note", target,
            "Elevated/admin window par vyavhaar note kiya gaya",
            False, "manual",
            "Optional: admin Notepad par koshish karke result likho; "
            "bypass kabhi nahi."))
    if target == "macos":
        probes.append(ProbeDef(
            "focused_flag_note", target,
            "focused flag ki seema note ki gayi (adapter hamesha False "
            "deta hai)", False, "manual",
            "Optional: report me seema likho; jhootha focused kabhi nahi."))
    probes.append(ProbeDef(
        "final_list_windows", target,
        "Aakhir me list_windows() phir chalta hai (adapter zinda hai)",
        False, "auto"))
    return probes


def _android_probes():
    t = "android"
    return [
        ProbeDef("companion_health", t,
                 "Companion /api/health token ke saath jawab deta hai",
                 True, "network",
                 "Companion chalao aur --companion-url + env "
                 "SARIX_COMPANION_TOKEN do."),
        ProbeDef("companion_auth_reject", t,
                 "Bina token API 401 deta hai (khula server nahi)",
                 True, "network"),
        ProbeDef("companion_status", t,
                 "/api/status sahi shape deta hai (killswitch, pending, "
                 "audit)", True, "network"),
        ProbeDef("companion_approval_roundtrip", t,
                 "Approval banta hai, phone par dikhne ka waqt milta hai, "
                 "faisla record hota hai, executed=False rehta hai",
                 True, "action",
                 "--allow-actions --approval-wait-seconds 45 ke saath "
                 "chalao aur phone dekho."),
        ProbeDef("companion_command_intent", t,
                 "Voice-text command ka intent banta hai, execution "
                 "companion nahi karta", True, "action",
                 "--allow-actions ke saath chalao; kill switch reset "
                 "rakho."),
        ProbeDef("companion_killswitch_roundtrip", t,
                 "Kill switch trip -> status tripped -> reset -> status "
                 "saaf", True, "action",
                 "--allow-killswitch-trip ke saath chalao. Pehle se "
                 "tripped ho to kit chhoota nahi (skip)."),
        ProbeDef("phone_page_loads", t,
                 "Asli phone browser me companion page khulta hai, token "
                 "lagta hai", True, "manual",
                 "--interactive me phone par dekh kar jawab do, ya "
                 "--manual-pass phone_page_loads='<phone/browser, jo "
                 "dekha>'"),
        ProbeDef("phone_approval_card", t,
                 "Approval card asli phone par dikha aur approve/reject "
                 "tap kaam kiya", True, "manual",
                 "Approval wait ke dauraan phone par card dekho/tap karo."),
        ProbeDef("phone_killswitch_button", t,
                 "Phone se kill-switch trip + reset dono kaam kiye",
                 True, "manual",
                 "Phone par trip karo, status dekho, phir reset karo."),
        ProbeDef("phone_voice_text", t,
                 "Phone par voice-text command gaya aur intent dikha",
                 False, "manual",
                 "Optional: mic permission/disclosure note karo."),
        ProbeDef("lan_warning_seen", t,
                 "LAN plain-HTTP warning tester ne padhi/samjhi",
                 False, "manual",
                 "Optional: sirf bharose wala network, internet kabhi nahi."),
        ProbeDef("companion_final_status", t,
                 "Manual probes ke baad companion zinda hai aur kill "
                 "switch tripped nahi bacha", True, "network"),
    ]


def probes_for(target):
    """Target ke probe definitions, chalane ke kram me (manual aakhir ke
    paas, taaki --interactive me pehle automated saboot ikattha ho)."""
    if target == "android":
        return _android_probes()
    if target in ("windows", "macos", "linux"):
        return _desktop_probes(target)
    raise ValueError(f"target galat hai: {target!r} ({TARGETS} me se ek)")


def all_probe_definitions():
    return {target: probes_for(target) for target in TARGETS}


# ----------------------------------------------------------------------
# Label ka niyam
# ----------------------------------------------------------------------
def _as_result(item):
    if isinstance(item, ProbeResult):
        return item
    return ProbeResult(
        id=item["id"], status=item["status"],
        evidence=item.get("evidence", "") or "",
        detail=item.get("detail") or {},
        duration_ms=float(item.get("duration_ms") or 0.0))


def decide_label(results, definitions, simulated=False,
                 label_before="untested"):
    """Label badle ya nahi -- ek hi jagah, fail-closed.

    "tested" sirf tab, jab: report simulated na ho, saare critical probe
    maujood hon (missing/duplicate/unknown na hon), saare critical PASS
    hon, aur har critical pass ke paas khaali-nahi saboot ho.
    Non-critical fail/skip label nahi rokte, par reasons me note hote hain.
    """
    results = [_as_result(r) for r in results]
    reasons = []
    by_id = {}
    for result in results:
        if result.id in by_id:
            reasons.append(f"duplicate probe result: {result.id}")
        by_id[result.id] = result
    known = {d.id for d in definitions}
    for result in results:
        if result.id not in known:
            reasons.append(f"unknown probe result: {result.id} "
                           "(is target ka probe nahi hai)")
    critical = [d for d in definitions if d.critical]
    if not critical:
        reasons.append("koi critical probe hi nahi hai -- khaali report "
                       "par label nahi badalta")
    for definition in critical:
        result = by_id.get(definition.id)
        if result is None:
            reasons.append(f"critical probe missing hai: {definition.id}")
        elif result.status == "fail":
            reasons.append(f"critical probe FAIL: {definition.id}")
        elif result.status == "skip":
            reasons.append(f"critical probe SKIP: {definition.id} "
                           "(skip = saboot nahi)")
        elif not str(result.evidence).strip():
            reasons.append(f"critical probe pass hai par saboot khaali "
                           f"hai: {definition.id}")
    if simulated:
        reasons.append("report SIMULATED hai (fake probe results) -- "
                       "label kabhi nahi badalta")
    notes = [f"non-critical {by_id[d.id].status}: {d.id}"
             for d in definitions
             if not d.critical and d.id in by_id
             and by_id[d.id].status != "pass"]
    eligible = not reasons
    return {
        "before": label_before,
        "after": "tested" if eligible else label_before,
        "eligible": eligible,
        "reasons": reasons,
        "notes": notes,
        "rule": "saare critical probe pass + har pass ka saboot + "
                "simulated nahi, tabhi 'tested'",
    }


# ----------------------------------------------------------------------
# Report banana (JSON dict + Markdown)
# ----------------------------------------------------------------------
def _machine_info(detected):
    return {
        "detected_platform": detected,
        "sys_platform": sys.platform,
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        # Hostname jaan-bujh kar nahi: report baantne ke liye hai.
    }


def build_report(target, results, simulated=False, label_before="untested",
                 detected=None, adapter=None, generated_at=None):
    """Probe results se poori report (dict). JSON me seedha ja sakti hai."""
    definitions = probes_for(target)
    results = [_as_result(r) for r in results]
    titles = {d.id: d for d in definitions}
    label = decide_label(results, definitions, simulated=simulated,
                         label_before=label_before)
    summary = {
        "total": len(results),
        "pass": sum(1 for r in results if r.status == "pass"),
        "fail": sum(1 for r in results if r.status == "fail"),
        "skip": sum(1 for r in results if r.status == "skip"),
        "critical_total": sum(1 for d in definitions if d.critical),
        "critical_pass": sum(
            1 for r in results
            if r.status == "pass" and r.id in titles
            and titles[r.id].critical),
        "critical_fail": sum(
            1 for r in results
            if r.status == "fail" and r.id in titles
            and titles[r.id].critical),
        "critical_skip": sum(
            1 for r in results
            if r.status == "skip" and r.id in titles
            and titles[r.id].critical),
    }
    probe_rows = []
    for result in results:
        definition = titles.get(result.id)
        probe_rows.append({
            "id": result.id,
            "title": definition.title if definition else "(unknown probe)",
            "critical": bool(definition.critical) if definition else False,
            "kind": definition.kind if definition else "unknown",
            "status": result.status,
            "evidence": result.evidence,
            "detail": result.detail,
            "duration_ms": round(result.duration_ms, 1),
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "app": "Sarix",
        "kit": "machine-test-kit",
        "generated_at": generated_at or datetime.now(
            timezone.utc).isoformat(timespec="seconds"),
        "simulated": bool(simulated),
        "target": target,
        "machine": _machine_info(detected or detect_platform()),
        "adapter": adapter or {},
        "summary": summary,
        "label": label,
        "probes": probe_rows,
    }


def _md_cell(text):
    return str(text).replace("|", "\\|").replace("\r", " ").replace(
        "\n", " ").strip()


def render_markdown(report):
    lines = []
    lines.append(f"# Sarix machine-test report -- {report['target']}")
    lines.append("")
    if report["simulated"]:
        lines.append("> **SIMULATED REPORT** -- fake probe results, sirf "
                     "format ki jaanch. Isse label kabhi nahi badalta.")
        lines.append("")
    label = report["label"]
    summary = report["summary"]
    machine = report["machine"]
    lines.append(f"- Generated: {report['generated_at']}")
    lines.append(f"- Machine: {machine['system']} {machine['release']} "
                 f"({machine['machine']}), Python {machine['python']}, "
                 f"detected platform: {machine['detected_platform']}")
    if report.get("adapter"):
        adapter = report["adapter"]
        lines.append(f"- Adapter: {adapter.get('platform', '?')} "
                     f"(label pehle: {adapter.get('tested_status', '?')})"
                     + (f" -- {adapter['tested_note']}"
                        if adapter.get("tested_note") else ""))
    lines.append(f"- Probes: {summary['pass']} pass / {summary['fail']} "
                 f"fail / {summary['skip']} skip "
                 f"(critical: {summary['critical_pass']}/"
                 f"{summary['critical_total']} pass)")
    verdict = ("TESTED ke liye eligible" if label["eligible"]
               else "label NAHI badlega")
    lines.append(f"- **Label: {label['before']} -> {label['after']}** "
                 f"({verdict})")
    lines.append(f"- Niyam: {label['rule']}")
    lines.append("")
    if label["reasons"]:
        lines.append("## Label kyun nahi badla")
        lines.append("")
        for reason in label["reasons"]:
            lines.append(f"- {reason}")
        lines.append("")
    if label["notes"]:
        lines.append("## Non-critical notes")
        lines.append("")
        for note in label["notes"]:
            lines.append(f"- {note}")
        lines.append("")
    lines.append("## Probes")
    lines.append("")
    lines.append("| Probe | Critical | Status | Saboot (evidence) |")
    lines.append("|---|---|---|---|")
    for probe in report["probes"]:
        lines.append(
            f"| `{probe['id']}` {_md_cell(probe['title'])} "
            f"| {'haan' if probe['critical'] else 'nahi'} "
            f"| **{probe['status'].upper()}** "
            f"| {_md_cell(probe['evidence']) or '(khaali)'} |")
    lines.append("")
    hints = []
    definitions = {d.id: d for d in probes_for(report["target"])}
    for probe in report["probes"]:
        definition = definitions.get(probe["id"])
        if (definition and definition.critical
                and probe["status"] != "pass" and definition.hint):
            hints.append(f"- `{probe['id']}`: {definition.hint}")
    if hints:
        lines.append("## Agla kadam (critical fail/skip)")
        lines.append("")
        lines.extend(hints)
        lines.append("")
    lines.append("Seema: 'tested' ka matlab sirf is machine + is OS "
                 "version + is report ke probes tak hai. Kit code me "
                 "label khud nahi badalta; eligible report ke baad "
                 "insaan adapter ka tested_status/tested_note is report "
                 "ke hawale se badalta hai.")
    lines.append("")
    return "\n".join(lines)


def write_report(report, out_prefix):
    """<prefix>.json + <prefix>.md likho. (json_path, md_path) wapas."""
    prefix = Path(out_prefix)
    if prefix.parent and str(prefix.parent) not in ("", "."):
        prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = prefix.with_suffix(".json")
    md_path = prefix.with_suffix(".md")
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def simulated_results(target, status="pass"):
    """Fake results -- sirf contract/format test ke liye.

    Evidence me SIMULATED saaf likha hai, aur build_report(simulated=True)
    ke saath label kabhi nahi badalta.
    """
    if status not in STATUSES:
        raise ValueError(f"status galat hai: {status!r}")
    return [ProbeResult(
        id=d.id, status=status,
        evidence=f"SIMULATED {status} -- asli machine par nahi chala",
        detail={"simulated": True})
        for d in probes_for(target)]


# ----------------------------------------------------------------------
# Asli probes -- desktop (windows/macos/linux)
# ----------------------------------------------------------------------
def _truncate(text, limit=300):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "..."


def _adapter_for(target):
    from sarix import platform_ops
    return {
        "windows": platform_ops.WindowsUIAOperator,
        "macos": platform_ops.MacOSAXOperator,
        "linux": platform_ops.LinuxPlatformOperator,
    }[target]()


def _tree_stats(tree):
    count, max_depth, roles = 0, 0, set()
    stack = [(tree, 0)]
    while stack and count < 10000:
        node, depth = stack.pop()
        if not isinstance(node, dict):
            continue
        count += 1
        max_depth = max(max_depth, depth)
        if node.get("role"):
            roles.add(str(node["role"]))
        for child in node.get("children") or []:
            stack.append((child, depth + 1))
    return count, max_depth, sorted(roles)


class _DesktopRunner:
    def __init__(self, target, operator, detected, allow_actions,
                 allow_input, click_xy, type_text, include_titles):
        self.target = target
        self.operator = operator
        self.detected = detected
        self.allow_actions = allow_actions
        self.allow_input = allow_input
        self.click_xy = click_xy
        self.type_text = type_text
        self.include_titles = include_titles
        self.windows = []
        self.tree = None
        self.available = None  # (bool, reason)

    @property
    def platform_ok(self):
        return self.detected == self.target

    def _wrong_platform(self):
        return ProbeResult(
            "", "skip",
            f"machine {self.detected} hai, target {self.target} hai -- "
            "yeh probe is machine par chal hi nahi sakta")

    def platform_match(self):
        if self.platform_ok:
            return ProbeResult("", "pass",
                               f"detected platform {self.detected} == "
                               f"target {self.target} "
                               f"(sys.platform={sys.platform})")
        return self._wrong_platform()

    def pywinauto_import(self):
        if not self.platform_ok:
            return self._wrong_platform()
        missing = [m for m in ("pywinauto", "comtypes")
                   if importlib.util.find_spec(m) is None]
        if missing:
            return ProbeResult("", "fail",
                               f"missing package: {', '.join(missing)} "
                               "(pip install pywinauto)")
        module = importlib.import_module("pywinauto")
        version = getattr(module, "__version__", "unknown")
        return ProbeResult("", "pass",
                           f"pywinauto {version} + comtypes import hue",
                           {"pywinauto_version": str(version)})

    def pyobjc_imports(self):
        if not self.platform_ok:
            return self._wrong_platform()
        names = ("Quartz", "AppKit", "ApplicationServices")
        missing = [m for m in names
                   if importlib.util.find_spec(m) is None]
        if missing:
            return ProbeResult("", "fail",
                               f"missing pyobjc framework: "
                               f"{', '.join(missing)}")
        for name in names:
            importlib.import_module(name)
        return ProbeResult("", "pass",
                           "Quartz, AppKit, ApplicationServices teeno "
                           "import hue")

    def accessibility_permission(self):
        if not self.platform_ok:
            return self._wrong_platform()
        if importlib.util.find_spec("ApplicationServices") is None:
            return ProbeResult("", "skip",
                               "ApplicationServices hi nahi hai -- pehle "
                               "pyobjc install karo")
        ax = importlib.import_module("ApplicationServices")
        trusted_fn = getattr(ax, "AXIsProcessTrusted", None)
        if trusted_fn is None:
            return ProbeResult("", "fail",
                               "AXIsProcessTrusted API nahi mili -- "
                               "pyobjc version check karo")
        trusted = bool(trusted_fn())
        if trusted:
            return ProbeResult("", "pass",
                               "AXIsProcessTrusted() == True (Accessibility "
                               "permission mili hai)")
        return ProbeResult("", "fail",
                           "AXIsProcessTrusted() == False -- System "
                           "Settings > Privacy & Security > Accessibility "
                           "me Python/Terminal allow karo")

    def xdotool_and_display(self):
        if not self.platform_ok:
            return self._wrong_platform()
        display = ("wayland" if os.environ.get("WAYLAND_DISPLAY")
                   else "x11" if os.environ.get("DISPLAY") else None)
        xdotool = shutil.which("xdotool")
        if display == "x11" and xdotool:
            return ProbeResult("", "pass",
                               f"DISPLAY set (x11), xdotool={xdotool}")
        return ProbeResult("", "fail",
                           f"display={display}, xdotool={xdotool} -- X11 "
                           "session + xdotool chahiye")

    def adapter_available(self):
        if not self.platform_ok:
            return self._wrong_platform()
        ok, reason = self.operator.available()
        self.available = (bool(ok), reason)
        if ok:
            return ProbeResult("", "pass", f"available(): {reason}")
        return ProbeResult("", "fail", f"available() False: {reason}")

    def _needs_available(self):
        if not self.platform_ok:
            return self._wrong_platform()
        if self.available is None:
            ok, reason = self.operator.available()
            self.available = (bool(ok), reason)
        if not self.available[0]:
            return ProbeResult("", "skip",
                               f"adapter available nahi hai: "
                               f"{self.available[1]}")
        return None

    def list_windows(self):
        gate = self._needs_available()
        if gate:
            return gate
        result = self.operator.list_windows()
        if not result.get("ok"):
            return ProbeResult("", "fail",
                               f"list_windows error: "
                               f"{_truncate(result.get('error'))}")
        self.windows = result.get("windows") or []
        if not self.windows:
            return ProbeResult("", "fail",
                               "list_windows ok par 0 window -- test app "
                               "(Notepad/TextEdit) kholo aur dobara chalao",
                               {"window_count": 0})
        detail = {"window_count": len(self.windows)}
        if self.include_titles:
            detail["titles"] = [_truncate(w.get("title", ""), 80)
                                for w in self.windows[:20]]
        return ProbeResult("", "pass",
                           f"{len(self.windows)} window mili"
                           + ("" if self.include_titles else
                              " (titles privacy ke liye report me nahi)"),
                           detail)

    def window_shape(self):
        if not self.windows:
            return ProbeResult("", "skip",
                               "koi window nahi mili -- shape jaanch "
                               "nahi ho sakti")
        problems = []
        with_bounds = 0
        for win in self.windows:
            for key in ("id", "title", "app", "pid", "bounds", "focused"):
                if key not in win:
                    problems.append(f"window me {key!r} key nahi")
            if not isinstance(win.get("id"), str) or not win["id"]:
                problems.append("window id khaali/string nahi")
            bounds = win.get("bounds")
            if bounds is not None:
                with_bounds += 1
                if not all(isinstance(bounds.get(k), int)
                           for k in ("x", "y", "width", "height")):
                    problems.append(f"bounds galat shape: {bounds!r}")
                elif bounds["width"] < 0 or bounds["height"] < 0:
                    problems.append(f"bounds negative size: {bounds!r}")
            if not isinstance(win.get("focused"), bool):
                problems.append("focused bool nahi hai")
        if problems:
            return ProbeResult("", "fail",
                               "; ".join(sorted(set(problems))[:5]),
                               {"window_count": len(self.windows)})
        return ProbeResult("", "pass",
                           f"{len(self.windows)} window ka shape sahi, "
                           f"{with_bounds} ke bounds mile, focused="
                           f"{sum(1 for w in self.windows if w['focused'])}",
                           {"window_count": len(self.windows),
                            "with_bounds": with_bounds})

    def read_tree(self):
        gate = self._needs_available()
        if gate:
            return gate
        if not self.windows:
            return ProbeResult("", "skip", "window hi nahi mili")
        result = self.operator.read_tree(self.windows[0]["id"])
        if not result.get("ok") or not isinstance(result.get("tree"), dict):
            return ProbeResult("", "fail",
                               f"read_tree error: "
                               f"{_truncate(result.get('error'))}")
        self.tree = result["tree"]
        count, depth, roles = _tree_stats(self.tree)
        return ProbeResult("", "pass",
                           f"tree mila: {count} node, gehrai {depth}, "
                           f"root role={self.tree.get('role')!r}",
                           {"node_count": count, "max_depth": depth,
                            "roles_sample": roles[:15]})

    def tree_roles(self):
        if self.tree is None:
            return ProbeResult("", "skip", "tree hi nahi mila")
        _count, _depth, roles = _tree_stats(self.tree)
        if not roles:
            return ProbeResult("", "fail",
                               "tree me ek bhi role naam nahi -- "
                               "accessibility tree khaali lagta hai")
        return ProbeResult("", "pass",
                           f"{len(roles)} alag role mile, misaal: "
                           f"{', '.join(roles[:8])}",
                           {"roles_sample": roles[:15]})

    def error_handling(self):
        if not self.platform_ok:
            return self._wrong_platform()
        checks = [
            ("click(-1, 0)", self.operator.click(-1, 0)),
            ("type('')", self.operator.type("")),
            ("focus('')", self.operator.focus("")),
        ]
        bad = [name for name, result in checks
               if result.get("ok") or not result.get("error")]
        if bad:
            return ProbeResult("", "fail",
                               f"galat argument reject nahi hue: "
                               f"{', '.join(bad)}")
        return ProbeResult("", "pass",
                           "click(-1,0), type(''), focus('') teeno saaf "
                           "error ke saath reject hue, koi input nahi gaya")

    def focus_roundtrip(self):
        gate = self._needs_available()
        if gate:
            return gate
        if not self.allow_actions:
            return ProbeResult("", "skip",
                               "--allow-actions nahi diya -- asli focus "
                               "bhejna band hai (default suraksha)")
        if not self.windows:
            return ProbeResult("", "skip", "window hi nahi mili")
        window_id = self.windows[0]["id"]
        result = self.operator.focus(window_id)
        if result.get("ok"):
            return ProbeResult("", "pass",
                               f"focus({window_id!r}) ok -- aankh se "
                               "tasdeeq manual probe me hai",
                               {"window_id": str(window_id)})
        return ProbeResult("", "fail",
                           f"focus error: {_truncate(result.get('error'))}")

    def click_input(self):
        gate = self._needs_available()
        if gate:
            return gate
        if not self.allow_input or self.click_xy is None:
            return ProbeResult("", "skip",
                               "click band hai: --allow-input --click-x N "
                               "--click-y N chahiye (khaali test app ke "
                               "andar ke coordinates)")
        x, y = self.click_xy
        result = self.operator.click(x, y)
        if result.get("ok"):
            return ProbeResult("", "pass",
                               f"click({x}, {y}) ok -- land hua ya nahi, "
                               "manual probe me aankh se tasdeeq hai",
                               {"x": x, "y": y})
        return ProbeResult("", "fail",
                           f"click error: {_truncate(result.get('error'))}")

    def type_input(self):
        gate = self._needs_available()
        if gate:
            return gate
        if not self.allow_input or not self.type_text:
            return ProbeResult("", "skip",
                               "type band hai: --allow-input --type-text "
                               "SARIX-TEST-123 chahiye (khaali document "
                               "focused rakho)")
        result = self.operator.type(self.type_text)
        if result.get("ok"):
            return ProbeResult("", "pass",
                               f"type({self.type_text!r}) ok -- document "
                               "me dikha ya nahi, manual probe me tasdeeq "
                               "hai", {"text_len": len(self.type_text)})
        return ProbeResult("", "fail",
                           f"type error: {_truncate(result.get('error'))}")

    def final_list_windows(self):
        gate = self._needs_available()
        if gate:
            return gate
        result = self.operator.list_windows()
        if result.get("ok"):
            return ProbeResult("", "pass",
                               f"aakhir me bhi {len(result.get('windows') or [])} "
                               "window mili")
        return ProbeResult("", "fail",
                           f"final list_windows error: "
                           f"{_truncate(result.get('error'))}")


# ----------------------------------------------------------------------
# Asli probes -- Android companion (desktop se HTTP, phone manual)
# ----------------------------------------------------------------------
def _default_http_client(method, url, token, body):
    """(status, json_dict) wapas. Token header me jata hai, log nahi hota."""
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read().decode("utf-8", "replace")
            return response.status, _parse_json(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, _parse_json(raw)


def _parse_json(raw):
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except ValueError:
        return {"raw": _truncate(raw, 200)}


class _AndroidRunner:
    def __init__(self, base_url, token, allow_actions,
                 allow_killswitch, approval_wait_seconds, http_client,
                 sleep_fn):
        self.base_url = (base_url or "").rstrip("/")
        self.token = token or ""
        self.allow_actions = allow_actions
        self.allow_killswitch = allow_killswitch
        self.approval_wait_seconds = approval_wait_seconds
        self.http = http_client or _default_http_client
        self.sleep = sleep_fn or time.sleep
        self.url_error = self._validate_url()

    def _validate_url(self):
        if not self.base_url:
            return "--companion-url nahi diya"
        parts = urllib.parse.urlsplit(self.base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return f"companion URL galat hai: {self.base_url!r}"
        if parts.username or parts.password:
            return "URL me username/password mat rakho -- token env se do"
        if parts.query:
            return "URL me query (?token=) mat rakho -- token env se do"
        return None

    def _call(self, method, path, token=True, body=None):
        return self.http(method, self.base_url + path,
                         self.token if token else None, body)

    def _needs_url(self):
        if self.url_error:
            return ProbeResult("", "skip",
                               f"{self.url_error} -- companion probe "
                               "nahi chal sakta")
        return None

    def _needs_token(self):
        gate = self._needs_url()
        if gate:
            return gate
        if not self.token:
            return ProbeResult("", "skip",
                               f"env {TOKEN_ENV} set nahi hai -- token "
                               "bina API probe nahi chalega (token report "
                               "me kabhi nahi jata)")
        return None

    def companion_health(self):
        gate = self._needs_token()
        if gate:
            return gate
        status, payload = self._call("GET", "/api/health")
        if status == 200 and payload.get("ok") and payload.get("companion"):
            return ProbeResult("", "pass",
                               f"GET /api/health -> 200, app="
                               f"{payload.get('app')!r}, companion=True")
        return ProbeResult("", "fail",
                           f"GET /api/health -> {status}: "
                           f"{_truncate(payload.get('error') or payload)}")

    def companion_auth_reject(self):
        gate = self._needs_url()
        if gate:
            return gate
        status, _payload = self._call("GET", "/api/status", token=False)
        if status == 401:
            return ProbeResult("", "pass",
                               "bina token GET /api/status -> 401 "
                               "(khula server nahi hai)")
        return ProbeResult("", "fail",
                           f"bina token GET /api/status -> {status}, "
                           "401 chahiye tha -- server khula to nahi?")

    def companion_status(self):
        gate = self._needs_token()
        if gate:
            return gate
        status, payload = self._call("GET", "/api/status")
        if status != 200 or not payload.get("ok"):
            return ProbeResult("", "fail",
                               f"GET /api/status -> {status}: "
                               f"{_truncate(payload.get('error') or payload)}")
        missing = [k for k in ("killswitch_tripped", "pending_approvals",
                               "audit") if k not in payload]
        if missing:
            return ProbeResult("", "fail",
                               f"status me key missing: {', '.join(missing)}")
        return ProbeResult(
            "", "pass",
            f"status ok: killswitch_tripped="
            f"{payload['killswitch_tripped']}, pending="
            f"{payload['pending_approvals']}, lan_exposed="
            f"{payload.get('lan_exposed')}",
            {"killswitch_tripped": payload["killswitch_tripped"],
             "pending_approvals": payload["pending_approvals"],
             "lan_exposed": payload.get("lan_exposed")})

    def companion_approval_roundtrip(self):
        gate = self._needs_token()
        if gate:
            return gate
        if not self.allow_actions:
            return ProbeResult("", "skip",
                               "--allow-actions nahi diya -- approval "
                               "banana band hai (audit me entry jayegi)")
        status, payload = self._call("POST", "/api/approvals", body={
            "title": "Sarix machine-test approval (test hai, reject karo)",
            "description": "Machine-test kit ka probe. Phone par card "
                           "dikhe to wahi saboot hai.",
            "tier": "T1",
        })
        approval = payload.get("approval") or {}
        approval_id = approval.get("id")
        if status != 201 or not approval_id:
            return ProbeResult("", "fail",
                               f"approval bana nahi: {status} "
                               f"{_truncate(payload.get('error') or payload)}")
        if self.approval_wait_seconds > 0:
            self.sleep(self.approval_wait_seconds)
        status, payload = self._call(
            "GET", f"/api/approvals/{approval_id}")
        current = (payload.get("approval") or {}).get("status")
        decided_via = "phone/API (kit ke reject se pehle faisla ho gaya)"
        if current == "pending":
            status, payload = self._call(
                "POST", f"/api/approvals/{approval_id}/reject", body={})
            decided = payload.get("approval") or {}
            current = decided.get("status")
            decided_via = "kit ne reject kiya"
            if decided.get("executed") is not False:
                return ProbeResult("", "fail",
                                   f"approval {approval_id} faisle ke baad "
                                   f"executed={decided.get('executed')!r} "
                                   "hai, False chahiye tha")
        if current in ("approved", "rejected"):
            return ProbeResult(
                "", "pass",
                f"approval {approval_id} bana, "
                f"{self.approval_wait_seconds}s wait ke baad status="
                f"{current} ({decided_via}), executed=False",
                {"approval_id": approval_id, "final_status": current})
        return ProbeResult("", "fail",
                           f"approval {approval_id} ka final status "
                           f"{current!r} hai (HTTP {status})")

    def companion_command_intent(self):
        gate = self._needs_token()
        if gate:
            return gate
        if not self.allow_actions:
            return ProbeResult("", "skip",
                               "--allow-actions nahi diya -- command "
                               "probe band hai")
        status, payload = self._call("POST", "/api/command",
                                     body={"text": "report dhundho"})
        intent = (payload.get("intent") or {}).get("intent")
        if (status == 200 and payload.get("ok")
                and payload.get("executed") is False and intent):
            return ProbeResult("", "pass",
                               f"command 'report dhundho' -> intent="
                               f"{intent!r}, executed=False")
        return ProbeResult("", "fail",
                           f"command probe fail: HTTP {status}, "
                           f"{_truncate(payload.get('error') or payload)} "
                           "(kill switch tripped to nahi?)")

    def companion_killswitch_roundtrip(self):
        gate = self._needs_token()
        if gate:
            return gate
        if not self.allow_killswitch:
            return ProbeResult("", "skip",
                               "--allow-killswitch-trip nahi diya -- "
                               "kill switch chhoona band hai")
        _status, payload = self._call("GET", "/api/status")
        if payload.get("killswitch_tripped"):
            return ProbeResult("", "skip",
                               "kill switch pehle se tripped hai -- kit "
                               "use reset nahi karega (kisi aur ka roka "
                               "hua kaam ho sakta hai); khud reset karke "
                               "dobara chalao")
        status, payload = self._call("POST", "/api/killswitch/trip",
                                     body={"reason": "machine-test kit"})
        if status != 200 or not payload.get("killswitch_tripped"):
            return ProbeResult("", "fail",
                               f"trip fail: HTTP {status} "
                               f"{_truncate(payload.get('error') or payload)}")
        _status, payload = self._call("GET", "/api/status")
        if not payload.get("killswitch_tripped"):
            return ProbeResult("", "fail",
                               "trip ke baad bhi status tripped nahi "
                               "dikha raha")
        status, payload = self._call("POST", "/api/killswitch/reset",
                                     body={"confirm": True})
        if status != 200 or payload.get("killswitch_tripped"):
            return ProbeResult("", "fail",
                               f"RESET FAIL (HTTP {status}) -- kill switch "
                               "tripped bacha ho sakta hai, haath se reset "
                               f"karo: {_truncate(payload.get('error') or payload)}")
        _status, payload = self._call("GET", "/api/status")
        if payload.get("killswitch_tripped"):
            return ProbeResult("", "fail",
                               "reset ke baad bhi status tripped hai -- "
                               "haath se check karo")
        return ProbeResult("", "pass",
                           "trip -> status tripped=True -> reset(confirm) "
                           "-> status tripped=False, teeno saboot ke saath")

    def companion_final_status(self):
        gate = self._needs_token()
        if gate:
            return gate
        status, payload = self._call("GET", "/api/status")
        if status != 200 or not payload.get("ok"):
            return ProbeResult("", "fail",
                               f"final status HTTP {status}")
        if payload.get("killswitch_tripped"):
            return ProbeResult("", "fail",
                               "aakhir me kill switch tripped bacha hai -- "
                               "reset karke dobara chalao")
        return ProbeResult("", "pass",
                           "manual probes ke baad companion zinda hai, "
                           "kill switch tripped nahi hai")


# ----------------------------------------------------------------------
# Runner
# ----------------------------------------------------------------------
def _manual_result(definition, manual_pass, manual_fail, interactive,
                   input_fn):
    if definition.id in manual_pass:
        return ProbeResult(definition.id, "pass",
                           str(manual_pass[definition.id]))
    if definition.id in manual_fail:
        return ProbeResult(definition.id, "fail",
                           str(manual_fail[definition.id]))
    if interactive:
        print(f"\n[manual] {definition.title}")
        if definition.hint:
            print(f"         {definition.hint}")
        try:
            answer = input_fn(
                "         pass/fail/skip [p/f/s]: ").strip().lower()
            if answer in ("p", "pass", "f", "fail"):
                evidence = input_fn(
                    "         saboot (jo dekha, ek line): ").strip()
            else:
                evidence = None
        except (EOFError, KeyboardInterrupt):
            return ProbeResult(definition.id, "skip",
                               "tester ne manual probe beech me chhoda "
                               "(EOF/Ctrl+C)")
        if evidence is not None:
            return ProbeResult(
                definition.id,
                "pass" if answer in ("p", "pass") else "fail", evidence)
        return ProbeResult(definition.id, "skip",
                           "tester ne manual probe skip kiya")
    return ProbeResult(
        definition.id, "skip",
        "manual probe hai -- --interactive chalao ya --manual-pass/"
        f"--manual-fail {definition.id}='<saboot>' do")


def run_kit(target="auto", operator=None, detected=None,
            allow_actions=False, allow_input=False, click_xy=None,
            type_text=None, include_titles=False,
            companion_url=None, companion_token=None,
            allow_killswitch=False, approval_wait_seconds=0,
            manual_pass=None, manual_fail=None, interactive=False,
            input_fn=input, http_client=None, sleep_fn=None,
            probe_runners=None, simulated=False, environ=None):
    """Kit chalao aur report dict wapas do. Kuch publish/edit nahi hota.

    ``probe_runners`` (id -> callable) test ke liye hai: fake runner do to
    ``simulated=True`` bhi do, warna report jhoothi lagegi -- isliye fake
    runner milte hi simulated apne aap True ho jata hai.
    """
    env = os.environ if environ is None else environ
    detected = detected or detect_platform(environ=env)
    if target == "auto":
        if detected not in TARGETS:
            raise ValueError(
                f"platform pehchana nahi gaya ({detected}); --target "
                f"explicit do {TARGETS}")
        target = detected
    definitions = probes_for(target)
    manual_pass = dict(manual_pass or {})
    manual_fail = dict(manual_fail or {})
    if probe_runners:
        simulated = True

    adapter_info = {}
    label_before = "untested"
    runner = None
    if target == "android":
        token = companion_token
        if token is None:
            token = env.get(TOKEN_ENV, "")
        runner = _AndroidRunner(
            companion_url, token, allow_actions, allow_killswitch,
            approval_wait_seconds, http_client, sleep_fn)
        adapter_info = {
            "platform": "android-companion",
            "tested_status": "untested",
            "tested_note": "companion asli phone par test nahi hua tha "
                           "(docs/ANDROID-COMPANION.md)",
        }
    else:
        if operator is None:
            operator = _adapter_for(target)
        label_before = getattr(operator, "tested_status", "untested")
        adapter_info = {
            "platform": getattr(operator, "platform_name", target),
            "tested_status": label_before,
            "tested_note": getattr(operator, "tested_note", ""),
        }
        runner = _DesktopRunner(
            target, operator, detected, allow_actions, allow_input,
            click_xy, type_text, include_titles)

    results = []
    for definition in definitions:
        started = time.monotonic()
        try:
            if probe_runners and definition.id in probe_runners:
                result = _as_result(probe_runners[definition.id]())
            elif definition.kind == "manual":
                result = _manual_result(definition, manual_pass,
                                        manual_fail, interactive, input_fn)
            else:
                method = getattr(runner, definition.id, None)
                if method is None:  # pragma: no cover - definition bug
                    result = ProbeResult(
                        definition.id, "skip",
                        "is probe ka runner hi nahi hai (kit bug)")
                else:
                    result = method()
        except Exception as exc:  # probe crash = fail, kit crash nahi
            result = ProbeResult(
                definition.id, "fail",
                f"probe crash: {type(exc).__name__}: {_truncate(exc)}")
        result.id = definition.id
        result.duration_ms = (time.monotonic() - started) * 1000.0
        results.append(result)

    return build_report(target, results, simulated=simulated,
                        label_before=label_before, detected=detected,
                        adapter=adapter_info)


# ----------------------------------------------------------------------
# CLI -- ek command
# ----------------------------------------------------------------------
def _parse_manual(items, flag):
    parsed = {}
    for item in items or []:
        probe_id, sep, evidence = item.partition("=")
        if not sep or not probe_id.strip():
            raise ValueError(
                f"{flag} ka format ID='saboot' hai, mila: {item!r}")
        parsed[probe_id.strip()] = evidence.strip()
    return parsed


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="sarix.machine_kit",
        description="Sarix machine-test kit: asli Windows/macOS/Android "
                    "machine par probes chalakar JSON+Markdown report "
                    "banao. Label tabhi 'tested' hoga jab saare critical "
                    "probe saboot ke saath pass hon (simulated kabhi nahi).")
    parser.add_argument("--target", default="auto",
                        choices=("auto",) + TARGETS,
                        help="kis ka test hai (default: auto-detect; "
                             "Android companion ke liye explicit 'android')")
    parser.add_argument("--out", default=None, metavar="PREFIX",
                        help="report prefix (PREFIX.json + PREFIX.md). "
                             "Na do to sarix-machine-report-<target>-"
                             "<samay> banta hai")
    parser.add_argument("--allow-actions", action="store_true",
                        help="asli focus / companion approval+command "
                             "probe chalao")
    parser.add_argument("--allow-input", action="store_true",
                        help="asli click/type probe chalao (coordinates "
                             "aur text ke saath)")
    parser.add_argument("--click-x", type=int, default=None)
    parser.add_argument("--click-y", type=int, default=None)
    parser.add_argument("--type-text", default=None,
                        help="khaali test document me type hone wala "
                             "marker, misaal SARIX-TEST-123")
    parser.add_argument("--include-titles", action="store_true",
                        help="window titles report me dalo (default: "
                             "privacy ke liye nahi)")
    parser.add_argument("--companion-url", default=None,
                        help="Android target: companion ka URL, misaal "
                             "http://192.168.1.10:8766 (token env "
                             "SARIX_COMPANION_TOKEN se)")
    parser.add_argument("--allow-killswitch-trip", action="store_true",
                        help="Android target: kill-switch trip/reset "
                             "probe chalao")
    parser.add_argument("--approval-wait-seconds", type=float, default=0,
                        help="Android target: approval card phone par "
                             "dekhne ke liye kit kitni der ruke")
    parser.add_argument("--interactive", action="store_true",
                        help="manual probes par terminal me pass/fail + "
                             "saboot poochho")
    parser.add_argument("--manual-pass", action="append", default=[],
                        metavar="ID=SABOOT",
                        help="manual probe pass, saboot ke saath "
                             "(dohra sakte ho)")
    parser.add_argument("--manual-fail", action="append", default=[],
                        metavar="ID=SABOOT",
                        help="manual probe fail, saboot ke saath "
                             "(dohra sakte ho)")
    parser.add_argument("--simulate-all-pass", action="store_true",
                        help="fake saare-pass report banao (sirf format "
                             "dekhne ke liye; label kabhi nahi badlega)")
    args = parser.parse_args(argv)

    try:
        manual_pass = _parse_manual(args.manual_pass, "--manual-pass")
        manual_fail = _parse_manual(args.manual_fail, "--manual-fail")
    except ValueError as exc:
        parser.error(str(exc))
    if (args.click_x is None) != (args.click_y is None):
        parser.error("--click-x aur --click-y dono do ya dono mat do")

    detected = detect_platform()
    target = detected if args.target == "auto" else args.target
    if target not in TARGETS:
        parser.error(f"platform pehchana nahi gaya ({detected}); "
                     "--target explicit do")

    if args.simulate_all_pass:
        adapter = {}
        label_before = "untested"
        if target != "android":
            operator = _adapter_for(target)
            label_before = operator.tested_status
            adapter = {"platform": operator.platform_name,
                       "tested_status": label_before,
                       "tested_note": operator.tested_note}
        report = build_report(
            target, simulated_results(target, "pass"), simulated=True,
            label_before=label_before, detected=detected, adapter=adapter)
    else:
        report = run_kit(
            target=target, detected=detected,
            allow_actions=args.allow_actions,
            allow_input=args.allow_input,
            click_xy=(args.click_x, args.click_y)
            if args.click_x is not None else None,
            type_text=args.type_text,
            include_titles=args.include_titles,
            companion_url=args.companion_url,
            allow_killswitch=args.allow_killswitch_trip,
            approval_wait_seconds=args.approval_wait_seconds,
            manual_pass=manual_pass, manual_fail=manual_fail,
            interactive=args.interactive)

    out = args.out or (
        f"sarix-machine-report-{target}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
    json_path, md_path = write_report(report, out)
    summary, label = report["summary"], report["label"]
    if report["simulated"]:
        print("SIMULATED report hai -- label nahi badlega.")
    print(f"Sarix machine-test ({target}): {summary['pass']} pass / "
          f"{summary['fail']} fail / {summary['skip']} skip "
          f"(critical {summary['critical_pass']}/"
          f"{summary['critical_total']} pass)")
    print(f"Label: {label['before']} -> {label['after']}"
          + ("" if label["eligible"]
             else f" ({len(label['reasons'])} wajah report me)"))
    print(f"Report: {json_path} + {md_path}")
    return 0 if label["eligible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
