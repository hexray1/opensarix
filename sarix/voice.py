"""Sarix voice interface (Wave 2, Lane 1) — STT/TTS + barge-in.

Sach ye hai:
- Koi dependency install nahi hoti, koi model download nahi hota. Sirf
  system par pehle se maujood tools runtime par ``shutil.which`` se
  dhoondhe jate hain: whisper / whisper-cli (STT), piper / espeak-ng /
  espeak (TTS), arecord / sox (mic record), ffmpeg (audio convert).
- Tool na mile to result saaf ``ok=False``, ``engine="none"`` aur
  unavailable wala error deta hai. Jhootha transcript ya jhoothi awaaz
  kabhi nahi ghadi jati.
- Offline fallback hamesha hai: STT na ho to typed text
  (``transcribe_text``), TTS na ho to saaf kiya hua text display ke liye
  (``spoken_text`` + ``fallback="text-display"``).
- whisper binary local chalta hai, lekin uska model cache me na ho to
  pehli baar download ho sakta hai — isliye status me ye note saaf
  likha hai, "poora offline" ka jhootha daava nahi.
- piper aur whisper-cli ko model file chahiye; binary ho par model na
  diya gaya ho to engine unavailable hi mana jata hai, wajah ke saath.
- Barge-in state machine: idle / listening / thinking / speaking /
  interrupted. Bolte/sochte/sunte hue "ruk" (ya koi bhi nayi speech)
  aate hi turant ``interrupted`` aur chalti TTS process band.
- Hinglish transcript ``sarix.intent.parse`` se intent me badalta hai.
- TTS se pehle text bolne layak saaf hota hai: numbers Hinglish shabdon
  me (lakh/crore system), ₹/%/@/URL/email/file-naam shabdon me,
  markdown/emoji hata kar.

Python 3.12 stdlib only.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from enum import Enum

from .intent import parse as _parse_intent

__all__ = [
    "VoiceState",
    "InvalidTransition",
    "VoiceSession",
    "SpeechToText",
    "TextToSpeech",
    "AudioRecorder",
    "VoiceEngine",
    "detect_tools",
    "convert_audio",
    "clean_transcript",
    "is_stop_command",
    "transcript_to_intent",
    "speakable_text",
    "clean_for_tts",
    "number_to_hinglish",
]

# --------------------------------------------------------------------------
# system tool detection (runtime, jhootha claim kabhi nahi)
# --------------------------------------------------------------------------

_TOOL_ROLES = {
    "whisper": "stt",
    "whisper-cli": "stt",
    "piper": "tts",
    "espeak-ng": "tts",
    "espeak": "tts",
    "arecord": "record",
    "sox": "record",
    "ffmpeg": "audio-convert",
    "aplay": "playback",
    "paplay": "playback",
}


def detect_tools(which=None) -> dict:
    """Har voice tool ki asli haalat: ``{tool: {available, path, role}}``.

    ``which`` test ke liye inject ho sakta hai; default ``shutil.which``.
    Jo tool system par nahi hai, uska ``available=False, path=None``
    saaf labelled milega.
    """
    finder = which or shutil.which
    tools = {}
    for name, role in _TOOL_ROLES.items():
        path = finder(name)
        tools[name] = {
            "available": bool(path),
            "path": path or None,
            "role": role,
        }
    return tools


def _default_runner(cmd, input=None, timeout=60):
    return subprocess.run(
        cmd, input=input, capture_output=True, text=True, timeout=timeout
    )


def _run(runner, cmd, input=None, timeout=60):
    """Runner chalao; timeout/OSError ko (None, error-str) me badlo."""
    try:
        proc = runner(cmd, input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"{os.path.basename(cmd[0])} {timeout}s me poora nahi hua (timeout)"
    except OSError as exc:
        return None, f"{os.path.basename(cmd[0])} chal nahi paya: {exc}"
    if proc.returncode != 0:
        detail = (getattr(proc, "stderr", "") or "").strip()
        return proc, (
            f"{os.path.basename(cmd[0])} fail hua (exit {proc.returncode})"
            + (f": {detail}" if detail else "")
        )
    return proc, None


# --------------------------------------------------------------------------
# Hinglish numbers + TTS text safai
# --------------------------------------------------------------------------

# 0-99 ke roman Hinglish shabd (Hindi numbers irregular hote hain,
# isliye poori table hai, formula nahi).
_ONES = [
    "shunya", "ek", "do", "teen", "chaar", "paanch", "chhah", "saat",
    "aath", "nau", "das", "gyaarah", "baarah", "terah", "chaudah",
    "pandrah", "solah", "satrah", "athaarah", "unnees", "bees",
    "ikkees", "baaees", "teees", "chaubees", "pachchees", "chhabbees",
    "sattaaees", "athaaees", "untees", "tees", "iktees", "battees",
    "taintees", "chauntees", "paintees", "chhattees", "saintees",
    "adtees", "untaalees", "chaalees", "iktaalees", "bayaalees",
    "taintaalees", "chavaalees", "paintaalees", "chhiyaalees",
    "saintaalees", "adtaalees", "unchaas", "pachaas", "ikyaavan",
    "baavan", "tirpan", "chauvan", "pachpan", "chhappan", "sattaavan",
    "athaavan", "unsath", "saath", "iksath", "baasath", "tirsath",
    "chaunsath", "painsath", "chhiyaasath", "sadsath", "adsath",
    "unhattar", "sattar", "ikhattar", "bahattar", "tihattar",
    "chauhattar", "pachhattar", "chhihattar", "sathattar", "athhattar",
    "unaasi", "assi", "ikyaasi", "bayaasi", "tiraasi", "chauraasi",
    "pachaasi", "chhiyaasi", "sattaasi", "athaasi", "navaasi", "nabbe",
    "ikyaanve", "baanve", "tiraanve", "chauraanve", "pachaanve",
    "chhiyaanve", "sattaanve", "athaanve", "ninyaanve",
]

# Indian system: sau, hazaar, lakh, crore, arab.
_SCALES = [
    (10**9, "arab"),
    (10**7, "crore"),
    (10**5, "lakh"),
    (10**3, "hazaar"),
    (10**2, "sau"),
]

_ORDINALS = {
    1: "pehla", 2: "dusra", 3: "teesra", 4: "chautha", 5: "paanchva",
    6: "chhatha", 7: "saatva", 8: "aathva", 9: "nauva", 10: "dasva",
}


def number_to_hinglish(n: int) -> str:
    """Integer ko roman Hinglish shabdon me (Indian lakh/crore system).

    1500 -> "ek hazaar paanch sau", 100000 -> "ek lakh",
    12345678 -> "ek crore teees lakh paintaalees hazaar chhah sau athhattar".
    """
    n = int(n)
    if n < 0:
        return "minus " + number_to_hinglish(-n)
    if n < 100:
        return _ONES[n]
    parts = []
    rest = n
    for value, word in _SCALES:
        if rest >= value:
            count, rest = divmod(rest, value)
            # sau/hazaar ke aage count 99 tak ja sakta hai (jaise 99999 =
            # ninyaanve hazaar ...), lakh/crore par bhi wahi niyam.
            parts.append(f"{number_to_hinglish(count)} {word}")
    if rest:
        parts.append(_ONES[rest])
    return " ".join(parts)


def _digits_to_words(digits: str) -> str:
    """Digit-by-digit: phone/PIN/OTP ke liye (98765 -> nau aath saat...)."""
    return " ".join(_ONES[int(d)] for d in digits if d.isdigit())


def _number_token_to_words(token: str) -> str:
    """Ek number token (comma/decimal/version/long-digit) -> shabd."""
    token = token.strip()
    negative = token.startswith("-")
    if negative:
        token = token[1:]
    if re.fullmatch(r"\d+(?:\.\d+){2,}", token):
        # version jaisa 5.1.0 -> "paanch dot ek dot shunya"
        words = " dot ".join(number_to_hinglish(int(p)) for p in token.split("."))
    elif "." in token:
        whole, frac = token.replace(",", "").split(".", 1)
        words = (
            f"{number_to_hinglish(int(whole or 0))} dashamlav "
            f"{_digits_to_words(frac)}"
        )
    else:
        digits = token.replace(",", "")
        if "," not in token and (len(digits) >= 7 or (len(digits) > 1 and digits.startswith("0"))):
            # lamba number / aage zero: phone ya code hai, ank-ank bolo
            words = _digits_to_words(digits)
        else:
            words = number_to_hinglish(int(digits))
    return ("minus " + words) if negative else words


_NUM = r"-?\d[\d,]*(?:\.\d+)*"
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def speakable_text(text: str) -> str:
    """Text ko TTS ke bolne layak saaf karo (Hinglish numbers/symbols).

    "₹1,500 ka 50% discount, report.pdf dekho" ->
    "ek hazaar paanch sau rupaye ka pachaas pratishat discount,
     report dot pdf dekho."
    Khaali text par khaali string. Ant me full-stop judta hai taaki TTS
    saans le sake (agar pehle se . ! ? na ho).
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFC", str(text)).translate(_DEVANAGARI_DIGITS)

    # markdown link [text](url) -> sirf text; code/bold/heading ke nishan hatao
    out = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", out)
    out = re.sub(r"^\s{0,3}#{1,6}\s+", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*[-*+]\s+", "", out, flags=re.MULTILINE)
    out = out.replace("**", "").replace("__", "").replace("`", "")
    # emoji / pictograph hatao (TTS unhe ajeeb padhta hai)
    out = re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", " ", out
    )

    # aam abbreviation
    out = re.sub(r"\be\.g\.", "jaise", out, flags=re.IGNORECASE)
    out = re.sub(r"\bi\.e\.", "matlab", out, flags=re.IGNORECASE)
    out = re.sub(r"\betc\.", "vageraah", out, flags=re.IGNORECASE)
    out = re.sub(r"\bDr\.", "doctor", out)
    out = re.sub(r"\bapprox\.", "lagbhag", out, flags=re.IGNORECASE)

    # URL -> "example dot com slash report" (scheme/www nahi bolna)
    def _url_words(m):
        url = re.sub(r"^https?://", "", m.group(0), flags=re.IGNORECASE)
        url = re.sub(r"^www\.", "", url, flags=re.IGNORECASE)
        url = url.rstrip(").,;!?\"'")
        url = url.replace(".", " dot ").replace("/", " slash ")
        url = url.replace("-", " ").replace("_", " ")
        return " " + re.sub(r"\s+", " ", url).strip() + " "

    out = re.sub(r"https?://[^\s<>\"']+", _url_words, out, flags=re.IGNORECASE)

    # email -> "rahul at example dot com"
    def _email_words(m):
        local, domain = m.group(0).split("@", 1)
        local = local.replace(".", " dot ").replace("_", " ").replace("-", " ")
        domain = domain.replace(".", " dot ").replace("-", " ")
        return f" {local} at {domain} "

    out = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", _email_words, out)

    # currency: ₹1,500 / Rs. 500 / $20 -> shabd + mudra ka naam
    for symbol, word in (("₹", "rupaye"), (r"Rs\.?", "rupaye"),
                         (r"\$", "dollar"), ("€", "euro"), ("£", "pound")):
        out = re.sub(
            rf"{symbol}\s*({_NUM})",
            lambda m, w=word: f" {_number_token_to_words(m.group(1))} {w} ",
            out,
        )

    # percent: 50% -> pachaas pratishat
    out = re.sub(
        rf"({_NUM})\s*%",
        lambda m: f" {_number_token_to_words(m.group(1))} pratishat ",
        out,
    )

    # time: 10:30 -> dus bajkar tees minute; 10:00 -> dus baje
    def _time_words(m):
        hour, minute = int(m.group(1)), int(m.group(2))
        if minute == 0:
            return f" {number_to_hinglish(hour)} baje "
        return (
            f" {number_to_hinglish(hour)} bajkar "
            f"{number_to_hinglish(minute)} minute "
        )

    out = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?\b", _time_words, out)
    out = re.sub(r"\b(minute|baje)\s+baje\b", r"\1", out)  # "10:30 baje" dohra na ho

    # ordinal: 1st -> pehla, 21st -> ikkeesva
    def _ordinal_words(m):
        n = int(m.group(1))
        return " " + _ORDINALS.get(n, number_to_hinglish(n) + "va") + " "

    out = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", _ordinal_words, out, flags=re.IGNORECASE)

    # bache hue saare numbers
    out = re.sub(rf"(?<![\w.])({_NUM})(?![\w])",
                 lambda m: " " + _number_token_to_words(m.group(1)) + " ", out)

    # file-naam / dot wale shabd: report.pdf -> report dot pdf
    out = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z])", " dot ", out)
    out = re.sub(r"#(?=[A-Za-z])", " hashtag ", out)
    out = re.sub(r"#(?=\d)", " number ", out)

    # symbols shabdon me
    for symbol, word in (
        ("@", " at "), ("&", " aur "), ("+", " plus "), ("=", " barabar "),
        ("*", " guna "), ("/", " slash "), ("~", " lagbhag "),
        ("<", " chhota "), (">", " bada "), ("%", " pratishat "),
        ("₹", " rupaye "), ("$", " dollar "), ("€", " euro "), ("£", " pound "),
    ):
        out = out.replace(symbol, word)
    out = out.replace("_", " ").replace("\\", " ").replace("|", ", ")
    out = out.replace("^", " ").replace("~", " ")
    out = re.sub(r"[\"'“”‘’()\[\]{}]", " ", out)
    out = out.replace(";", ",").replace(":", ",")
    out = re.sub(r"\.{2,}", ".", out)
    out = re.sub(r"\s+-\s+", ", ", out)          # dash = saans
    out = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", out)  # hyphen jod

    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"\s+([,.!?])", r"\1", out)
    out = re.sub(r",\s*([.!?])", r"\1", out)
    out = out.strip(" ,")
    if out and out[-1] not in ".!?":
        out += "."
    return out


clean_for_tts = speakable_text

# --------------------------------------------------------------------------
# transcript safai + intent pipeline
# --------------------------------------------------------------------------

_STT_ARTIFACTS = re.compile(
    r"\[(?:inaudible|noise|silence|music|blank_audio|laughter)\]"
    r"|\((?:inaudible|noise|silence|music)\)",
    re.IGNORECASE,
)
_LEADING_FILLER = re.compile(r"^(?:um+|uh+|erm+|hmm+|aa+)[\s,]+", re.IGNORECASE)


def clean_transcript(text: str) -> str:
    """STT transcript ki halki safai — matlab nahi badalta.

    [inaudible]/[noise] jaise artifact, shuru ka "um/uh", extra space aur
    aas-paas ke quote hat-te hain. Case waisa ka waisa rehta hai taaki
    naam/file slot sahi banein.
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFC", str(text))
    out = _STT_ARTIFACTS.sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip().strip("\"'“”‘’").strip()
    out = _LEADING_FILLER.sub("", out).strip()
    return out


_STOP_EXACT = {
    "ruk", "ruko", "ruk jao", "rukja", "ruk ja", "stop", "halt",
    "band karo", "band kar do", "band kar", "cancel", "cancel karo",
    "रुक", "रुको", "रुक जाओ", "बंद करो", "रोको",
}
_STOP_LEADING = {"ruk", "ruko", "stop", "रुक", "रुको"}


def is_stop_command(text: str) -> bool:
    """Ye transcript "ruk" wala hukm hai kya?

    Barge-in me suraksha pehle: shuru me ruk/ruko/stop aate hi True,
    chahe vaakya adhoora ho ("ruk, wo wala..."). "rukna hai" par False.
    """
    cleaned = clean_transcript(text)
    if not cleaned:
        return False
    low = re.sub(r"\s+", " ", cleaned.lower()).strip(" .!?,;:।")
    low = re.sub(r"^(?:sarix|please)[\s,!:]+", "", low).strip(" .!?,;:।")
    if low in _STOP_EXACT:
        return True
    first = low.split(" ", 1)[0].strip(",.!?")
    if first in _STOP_LEADING:
        return True
    return _parse_intent(cleaned)["intent"] == "stop"


def transcript_to_intent(text: str) -> dict:
    """Hinglish transcript -> intent (``sarix.intent.parse`` se).

    Return: ``{transcript, cleaned, intent, is_stop}`` jahan intent wahi
    contract shape hai: ``{intent, slots, confidence, raw}``.
    """
    cleaned = clean_transcript(text)
    intent = _parse_intent(cleaned)
    return {
        "transcript": text,
        "cleaned": cleaned,
        "intent": intent,
        "is_stop": is_stop_command(cleaned),
    }


# --------------------------------------------------------------------------
# barge-in state machine
# --------------------------------------------------------------------------

class VoiceState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"


class InvalidTransition(ValueError):
    """State machine me na-mumkin badlaav (jaise idle se seedha rukna)."""


_TRANSITIONS = {
    VoiceState.IDLE: {VoiceState.LISTENING, VoiceState.THINKING,
                      VoiceState.SPEAKING},
    VoiceState.LISTENING: {VoiceState.THINKING, VoiceState.INTERRUPTED,
                           VoiceState.IDLE},
    VoiceState.THINKING: {VoiceState.SPEAKING, VoiceState.INTERRUPTED,
                          VoiceState.IDLE},
    VoiceState.SPEAKING: {VoiceState.IDLE, VoiceState.INTERRUPTED},
    VoiceState.INTERRUPTED: {VoiceState.IDLE, VoiceState.LISTENING},
}
_ACTIVE = {VoiceState.LISTENING, VoiceState.THINKING, VoiceState.SPEAKING}


class VoiceSession:
    """Barge-in state machine.

    idle -> listening -> thinking -> speaking -> idle, aur kisi bhi
    active state (listening/thinking/speaking) se "ruk" ya nayi speech
    par turant interrupted. Interrupted se reset (idle) ya seedha nayi
    listening shuru ho sakti hai. ``tts`` diya jaye to interrupt par
    chalti awaaz bhi band hoti hai.
    """

    def __init__(self, tts=None):
        self._state = VoiceState.IDLE
        self._tts = tts
        self.history = []
        self.last_transcript = ""
        self.last_intent = None
        self.interrupt_count = 0

    @property
    def state(self) -> VoiceState:
        return self._state

    def _go(self, new_state: VoiceState, reason: str) -> VoiceState:
        if new_state not in _TRANSITIONS[self._state]:
            raise InvalidTransition(
                f"{self._state.value} se {new_state.value} nahi ja sakte"
            )
        old = self._state
        self._state = new_state
        self.history.append({
            "seq": len(self.history) + 1,
            "from": old.value,
            "to": new_state.value,
            "reason": reason,
        })
        return self._state

    def _require(self, allowed, action: str) -> None:
        # Table akeli kaafi nahi: listening->idle table me hai, par
        # finish_speaking sirf speaking se hi chalni chahiye.
        if self._state not in allowed:
            raise InvalidTransition(
                f"{action} {self._state.value} state me nahi ho sakta"
            )

    def start_listening(self, reason: str = "mic_on") -> VoiceState:
        self._require({VoiceState.IDLE, VoiceState.INTERRUPTED},
                      "start_listening")
        return self._go(VoiceState.LISTENING, reason)

    def finish_listening(self, reason: str = "transcript_mila") -> VoiceState:
        self._require({VoiceState.LISTENING}, "finish_listening")
        return self._go(VoiceState.THINKING, reason)

    def begin_thinking(self, reason: str = "command_mila") -> VoiceState:
        self._require({VoiceState.IDLE, VoiceState.LISTENING},
                      "begin_thinking")
        return self._go(VoiceState.THINKING, reason)

    def start_speaking(self, reason: str = "jawab_tayyar") -> VoiceState:
        self._require({VoiceState.THINKING, VoiceState.IDLE},
                      "start_speaking")
        return self._go(VoiceState.SPEAKING, reason)

    def finish_speaking(self, reason: str = "jawab_poora") -> VoiceState:
        self._require({VoiceState.SPEAKING}, "finish_speaking")
        return self._go(VoiceState.IDLE, reason)

    def cancel_listening(self, reason: str = "mic_band") -> VoiceState:
        self._require({VoiceState.LISTENING}, "cancel_listening")
        return self._go(VoiceState.IDLE, reason)

    def reset(self, reason: str = "reset") -> VoiceState:
        """Interrupted se idle. Idle par reset no-op hai.

        Active state se reset mana hai — pehle interrupt karo, taaki
        chalti awaaz/soch bina roke gayab na ho.
        """
        if self._state is VoiceState.IDLE:
            return self._state
        self._require({VoiceState.INTERRUPTED}, "reset")
        return self._go(VoiceState.IDLE, reason)

    def interrupt(self, reason: str = "barge_in") -> bool:
        """Active state se turant interrupted; chalti TTS bhi band.

        Idle/interrupted par kuch nahi hota (pehle se ruka hai) aur
        False milta hai — jhootha "roka" claim nahi.
        """
        if self._state not in _ACTIVE:
            return False
        self._go(VoiceState.INTERRUPTED, reason)
        self.interrupt_count += 1
        if self._tts is not None:
            try:
                self._tts.stop()
            except Exception:
                pass  # awaaz band karne ki koshish hui; state ruk gaya hai
        return True

    def handle_transcript(self, text: str) -> dict:
        """Transcript aaya: intent banao + state sahi jagah le jao.

        - "ruk" active state me -> turant interrupted (barge-in).
        - bolte/sochte hue koi bhi nayi speech -> interrupted, intent
          phir bhi milta hai taaki naya hukm chal sake.
        - sunte hue aam hukm -> thinking. Idle me aam hukm (typed
          fallback) -> thinking. Idle me "ruk" -> idle hi (pehle se ruka).
        - interrupted me transcript par state nahi badalta; caller
          reset/start_listening kare.
        Return: transcript_to_intent wala dict + {interrupted,
        previous_state, state}.
        """
        previous = self._state
        result = transcript_to_intent(text)
        self.last_transcript = result["cleaned"]
        self.last_intent = result["intent"]
        interrupted = False
        if result["cleaned"]:
            if result["is_stop"]:
                interrupted = self.interrupt(reason="ruk")
            elif self._state is VoiceState.LISTENING:
                self.finish_listening()
            elif self._state in (VoiceState.THINKING, VoiceState.SPEAKING):
                interrupted = self.interrupt(reason="barge_in_speech")
            elif self._state is VoiceState.IDLE:
                self.begin_thinking()
            # INTERRUPTED: state waisa hi, intent upar mil gaya hai
        result.update({
            "interrupted": interrupted,
            "previous_state": previous.value,
            "state": self._state.value,
        })
        return result


# --------------------------------------------------------------------------
# STT interface + offline (typed) fallback
# --------------------------------------------------------------------------

class SpeechToText:
    """Local STT: whisper, phir whisper-cli (model ke saath), warna none.

    ``which``/``runner`` test ke liye inject ho sakte hain.
    ``whisper_model``: whisper ke liye model naam/path, whisper-cli ke
    liye .bin model file ka path (bina iske whisper-cli unavailable).
    """

    def __init__(self, which=None, runner=None, whisper_model=None,
                 language="hi"):
        self._tools = detect_tools(which)
        self._runner = runner or _default_runner
        self._model = whisper_model
        self.language = language

    @property
    def engine(self) -> str:
        if self._tools["whisper"]["available"]:
            return "whisper"
        if self._tools["whisper-cli"]["available"] and self._model:
            return "whisper-cli"
        return "none"

    @property
    def available(self) -> bool:
        return self.engine != "none"

    def status(self) -> dict:
        engine = self.engine
        if engine == "whisper":
            note = ("local whisper binary; model cache me na ho to pehli "
                    "baar download ho sakta hai")
        elif engine == "whisper-cli":
            note = "local whisper-cli + diya gaya model file"
        elif self._tools["whisper-cli"]["available"]:
            note = ("whisper-cli hai par model file nahi di gayi — "
                    "STT unavailable, typed fallback use karo")
        else:
            note = ("whisper/whisper-cli installed nahi — STT unavailable, "
                    "typed fallback use karo")
        return {
            "available": self.available,
            "engine": engine,
            "language": self.language,
            "offline_capable": self.available,
            "fallback": "typed-text",
            "note": note,
        }

    def transcribe(self, audio_path, language=None) -> dict:
        """Audio file -> transcript. Engine na ho to saaf unavailable.

        Return: ``{ok, text, engine, error, fallback}``. Text kabhi
        ghada nahi jata.
        """
        engine = self.engine
        result = {"ok": False, "text": "", "engine": engine,
                  "error": None, "fallback": "typed-text"}
        if engine == "none":
            result["error"] = (
                "STT unavailable: " + self.status()["note"]
            )
            return result
        path = os.fspath(audio_path)
        if not os.path.isfile(path):
            result["error"] = f"audio file nahi mili: {path}"
            return result
        lang = language or self.language
        if engine == "whisper":
            return self._transcribe_whisper(path, lang, result)
        return self._transcribe_whisper_cli(path, lang, result)

    def _transcribe_whisper(self, path, lang, result):
        binary = self._tools["whisper"]["path"]
        with tempfile.TemporaryDirectory(prefix="sarix-stt-") as tmp:
            cmd = [binary, path, "--language", lang,
                   "--output_format", "txt", "--output_dir", tmp,
                   "--fp16", "False"]
            if self._model:
                cmd += ["--model", str(self._model)]
            proc, error = _run(self._runner, cmd, timeout=300)
            if error:
                result["error"] = error
                return result
            stem = os.path.splitext(os.path.basename(path))[0]
            txt_path = os.path.join(tmp, stem + ".txt")
            if not os.path.isfile(txt_path):
                result["error"] = "whisper chala par transcript file nahi bani"
                return result
            with open(txt_path, encoding="utf-8", errors="replace") as fh:
                result["text"] = clean_transcript(fh.read())
        result["ok"] = True
        result["fallback"] = None
        return result

    def _transcribe_whisper_cli(self, path, lang, result):
        binary = self._tools["whisper-cli"]["path"]
        cmd = [binary, "-m", str(self._model), "-f", path,
               "-l", lang, "-nt"]
        proc, error = _run(self._runner, cmd, timeout=300)
        if error:
            result["error"] = error
            return result
        result["text"] = clean_transcript(getattr(proc, "stdout", "") or "")
        result["ok"] = True
        result["fallback"] = None
        return result

    def transcribe_text(self, text: str) -> dict:
        """Offline fallback: typed text hi transcript hai, labelled."""
        cleaned = clean_transcript(text)
        return {
            "ok": bool(cleaned),
            "text": cleaned,
            "engine": "text-fallback",
            "error": None if cleaned else "typed text khaali hai",
            "fallback": "typed-text",
        }

    def transcribe_or_fallback(self, audio_path=None, typed_text=None) -> dict:
        """Pehle asli STT (audio diya ho to), fail par typed fallback.

        Fallback use ho to asli STT ki wajah ``stt_error`` me rehti hai,
        chhupayi nahi jati.
        """
        if audio_path:
            result = self.transcribe(audio_path)
            if result["ok"]:
                return result
            if typed_text:
                fallback = self.transcribe_text(typed_text)
                fallback["stt_error"] = result["error"]
                return fallback
            return result
        if typed_text:
            return self.transcribe_text(typed_text)
        return {"ok": False, "text": "", "engine": self.engine,
                "error": "na audio diya, na typed text — kuch sunne ko nahi",
                "fallback": "typed-text"}


# --------------------------------------------------------------------------
# TTS interface + offline (text-display) fallback
# --------------------------------------------------------------------------

class TextToSpeech:
    """Local TTS: piper (model ke saath), phir espeak-ng, phir espeak.

    ``speak`` blocking hai; ``speak_async`` espeak ko background process
    me chalata hai taaki barge-in par ``stop`` turant awaaz kaat sake.
    Engine na ho to ``ok=False`` + saaf kiya ``spoken_text`` display
    fallback ke liye milta hai.
    """

    def __init__(self, which=None, runner=None, popen_factory=None,
                 piper_model=None, voice=None):
        self._tools = detect_tools(which)
        self._runner = runner or _default_runner
        self._popen = popen_factory or subprocess.Popen
        self._piper_model = piper_model
        self._voice = voice
        self._proc = None

    @property
    def engine(self) -> str:
        if self._tools["piper"]["available"] and self._piper_model:
            return "piper"
        if self._tools["espeak-ng"]["available"]:
            return "espeak-ng"
        if self._tools["espeak"]["available"]:
            return "espeak"
        return "none"

    @property
    def available(self) -> bool:
        return self.engine != "none"

    @property
    def is_speaking(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict:
        engine = self.engine
        if engine == "piper":
            note = "local piper + diya gaya model file"
        elif engine in ("espeak-ng", "espeak"):
            note = f"local {engine} (robotic awaaz, poora offline)"
        elif self._tools["piper"]["available"]:
            note = ("piper hai par model file nahi di gayi aur espeak "
                    "bhi nahi — TTS unavailable, text-display fallback")
        else:
            note = ("piper/espeak-ng/espeak installed nahi — TTS "
                    "unavailable, text-display fallback use karo")
        return {
            "available": self.available,
            "engine": engine,
            "offline_capable": self.available,
            "fallback": "text-display",
            "note": note,
        }

    def _espeak_voice(self, spoken: str, lang=None) -> str:
        if self._voice:
            return self._voice
        if lang:
            return lang
        # Devanagari ho to Hindi voice, roman Hinglish par English voice
        # zyada saaf padhti hai.
        return "hi" if re.search(r"[\u0900-\u097F]", spoken) else "en"

    def speak(self, text: str, out_path=None, lang=None) -> dict:
        """Text bolo (ya ``out_path`` diya ho to wav file banao).

        Return: ``{ok, engine, spoken_text, audio_path, played, error,
        fallback}``. ``played`` sirf tab True jab awaaz asli me baji ho;
        file bani ho to ``audio_path`` milega, played jhootha nahi hoga.
        """
        spoken = speakable_text(text)
        engine = self.engine
        result = {"ok": False, "engine": engine, "spoken_text": spoken,
                  "audio_path": None, "played": False, "error": None,
                  "fallback": "text-display"}
        if not spoken:
            result["error"] = "bolne ke liye text khaali hai"
            return result
        if engine == "none":
            result["error"] = "TTS unavailable: " + self.status()["note"]
            return result
        if engine == "piper":
            return self._speak_piper(spoken, out_path, result)
        return self._speak_espeak(spoken, out_path, lang, result)

    def _speak_espeak(self, spoken, out_path, lang, result):
        binary = self._tools[result["engine"]]["path"]
        cmd = [binary, "-v", self._espeak_voice(spoken, lang)]
        if out_path:
            cmd += ["-w", os.fspath(out_path)]
        cmd.append(spoken)
        proc, error = _run(self._runner, cmd, timeout=120)
        if error:
            result["error"] = error
            return result
        result["ok"] = True
        result["fallback"] = None
        if out_path:
            result["audio_path"] = os.fspath(out_path)
        else:
            result["played"] = True
        return result

    def _speak_piper(self, spoken, out_path, result):
        binary = self._tools["piper"]["path"]
        target = os.fspath(out_path) if out_path else None
        if target is None:
            fd, target = tempfile.mkstemp(prefix="sarix-tts-", suffix=".wav")
            os.close(fd)
        cmd = [binary, "-m", str(self._piper_model), "-f", target]
        proc, error = _run(self._runner, cmd, input=spoken, timeout=120)
        if error:
            result["error"] = error
            return result
        result["ok"] = True
        result["fallback"] = None
        result["audio_path"] = target
        if not out_path:
            # file bani hai; player ho to bajao, warna saaf bolo ki
            # sirf file bani, awaaz nahi baji.
            player = (self._tools["aplay"]["path"]
                      or self._tools["paplay"]["path"])
            if player:
                _, play_error = _run(self._runner, [player, target],
                                     timeout=120)
                if play_error:
                    result["error"] = play_error
                else:
                    result["played"] = True
            else:
                result["error"] = ("piper se wav file bani, par aplay/paplay "
                                   "nahi hai — awaaz baji nahi, file suno")
        return result

    def speak_async(self, text: str, lang=None) -> dict:
        """Awaaz background me shuru karo (barge-in ``stop`` ke liye).

        Abhi sirf espeak/espeak-ng async hai; piper/none par saaf
        unavailable milega, ``speak`` use karne ki salah ke saath.
        """
        spoken = speakable_text(text)
        engine = self.engine
        result = {"ok": False, "engine": engine, "spoken_text": spoken,
                  "audio_path": None, "played": False, "error": None,
                  "fallback": "text-display"}
        if not spoken:
            result["error"] = "bolne ke liye text khaali hai"
            return result
        if engine not in ("espeak-ng", "espeak"):
            result["error"] = (
                f"async TTS unavailable (engine={engine}): "
                + self.status()["note"] + "; blocking speak() use karo"
            )
            return result
        self.stop()
        binary = self._tools[engine]["path"]
        cmd = [binary, "-v", self._espeak_voice(spoken, lang), spoken]
        try:
            self._proc = self._popen(cmd)
        except OSError as exc:
            result["error"] = f"{engine} chal nahi paya: {exc}"
            return result
        result["ok"] = True
        result["played"] = True
        result["fallback"] = None
        return result

    def stop(self) -> bool:
        """Chalti async awaaz turant band karo. Band hui to True."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return False
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        return True


# --------------------------------------------------------------------------
# mic record + ffmpeg convert
# --------------------------------------------------------------------------

class AudioRecorder:
    """Mic record: arecord, phir sox, warna saaf unavailable."""

    def __init__(self, which=None, runner=None):
        self._tools = detect_tools(which)
        self._runner = runner or _default_runner

    @property
    def engine(self) -> str:
        if self._tools["arecord"]["available"]:
            return "arecord"
        if self._tools["sox"]["available"]:
            return "sox"
        return "none"

    @property
    def available(self) -> bool:
        return self.engine != "none"

    def status(self) -> dict:
        return {
            "available": self.available,
            "engine": self.engine,
            "fallback": "typed-text",
            "note": ("mic record local tool se" if self.available else
                     "arecord/sox installed nahi — mic record unavailable, "
                     "typed fallback use karo"),
        }

    def record(self, out_path, seconds=5) -> dict:
        """``seconds`` second ki 16kHz mono wav record karo."""
        if not (0 < seconds <= 300):
            raise ValueError("seconds 0 se bada aur 300 tak hona chahiye")
        engine = self.engine
        result = {"ok": False, "engine": engine,
                  "audio_path": None, "error": None,
                  "fallback": "typed-text"}
        if engine == "none":
            result["error"] = "record unavailable: " + self.status()["note"]
            return result
        target = os.fspath(out_path)
        if engine == "arecord":
            cmd = [self._tools["arecord"]["path"], "-d", str(int(seconds)),
                   "-f", "S16_LE", "-r", "16000", "-c", "1", target]
        else:
            cmd = [self._tools["sox"]["path"], "-d", "-r", "16000",
                   "-c", "1", target, "trim", "0", str(seconds)]
        proc, error = _run(self._runner, cmd, timeout=int(seconds) + 30)
        if error:
            result["error"] = error
            return result
        result["ok"] = True
        result["audio_path"] = target
        result["fallback"] = None
        return result


def convert_audio(in_path, out_path, which=None, runner=None) -> dict:
    """ffmpeg se audio ko 16kHz mono wav me badlo (whisper ke layak).

    ffmpeg na ho to saaf unavailable — convert hua jhootha claim nahi.
    """
    tools = detect_tools(which)
    result = {"ok": False, "engine": "ffmpeg" if tools["ffmpeg"]["available"]
              else "none", "audio_path": None, "error": None}
    if not tools["ffmpeg"]["available"]:
        result["error"] = "ffmpeg installed nahi — audio convert unavailable"
        return result
    if not os.path.isfile(os.fspath(in_path)):
        result["error"] = f"audio file nahi mili: {in_path}"
        return result
    cmd = [tools["ffmpeg"]["path"], "-y", "-i", os.fspath(in_path),
           "-ar", "16000", "-ac", "1", os.fspath(out_path)]
    proc, error = _run(runner or _default_runner, cmd, timeout=120)
    if error:
        result["error"] = error
        return result
    result["ok"] = True
    result["audio_path"] = os.fspath(out_path)
    return result


# --------------------------------------------------------------------------
# facade: STT + TTS + recorder + session ek jagah
# --------------------------------------------------------------------------

class VoiceEngine:
    """Sarix voice ka ek-darwaza interface.

    ``listen_once`` (audio ya typed) -> intent; ``speak_response`` ->
    TTS ya text-display fallback; ``interrupt`` -> barge-in stop.
    Har result me engine/available ki sachai labelled rehti hai.
    """

    def __init__(self, which=None, runner=None, popen_factory=None,
                 whisper_model=None, piper_model=None, language="hi"):
        self.stt = SpeechToText(which=which, runner=runner,
                                whisper_model=whisper_model,
                                language=language)
        self.tts = TextToSpeech(which=which, runner=runner,
                                popen_factory=popen_factory,
                                piper_model=piper_model)
        self.recorder = AudioRecorder(which=which, runner=runner)
        self._tools = detect_tools(which)
        self.session = VoiceSession(tts=self.tts)

    def status(self) -> dict:
        return {
            "name": "Sarix",
            "state": self.session.state.value,
            "stt": self.stt.status(),
            "tts": self.tts.status(),
            "recorder": self.recorder.status(),
            "tools": self._tools,
            "offline_fallback": "typed-text + text-display",
        }

    def handle_transcript(self, text: str) -> dict:
        """Transcript -> intent + barge-in state badlaav."""
        return self.session.handle_transcript(text)

    def listen_once(self, audio_path=None, typed_text=None) -> dict:
        """Ek baar suno (audio/typed) aur intent tak pahuncho.

        Sunna fail ho to state idle par wapas aur wajah saaf; intent
        ghada nahi jata (``intent=None``).
        """
        if self.session.state in (VoiceState.IDLE, VoiceState.INTERRUPTED):
            self.session.start_listening()
        heard = self.stt.transcribe_or_fallback(audio_path, typed_text)
        if not heard["ok"]:
            if self.session.state is VoiceState.LISTENING:
                self.session.cancel_listening(reason="sunna_fail")
            return {"ok": False, "heard": heard, "intent": None,
                    "state": self.session.state.value}
        handled = self.session.handle_transcript(heard["text"])
        return {"ok": True, "heard": heard, "intent": handled["intent"],
                "is_stop": handled["is_stop"],
                "interrupted": handled["interrupted"],
                "state": handled["state"]}

    def speak_response(self, text: str, out_path=None) -> dict:
        """Jawab bolo; TTS na ho to text-display fallback, state idle.

        Interrupted state me bolna mana hai — pehle reset/start_listening.
        """
        state = self.session.state
        if state is VoiceState.INTERRUPTED:
            return {"ok": False, "engine": self.tts.engine,
                    "spoken_text": speakable_text(text),
                    "audio_path": None, "played": False,
                    "error": "interrupted hai — pehle reset karo, phir bolo",
                    "fallback": "text-display", "state": state.value}
        if state is VoiceState.LISTENING:
            self.session.finish_listening(reason="jawab_dena_hai")
        elif state is VoiceState.IDLE:
            self.session.begin_thinking(reason="jawab_dena_hai")
        self.session.start_speaking()
        result = self.tts.speak(text, out_path=out_path)
        if self.session.state is VoiceState.SPEAKING:
            self.session.finish_speaking(
                reason="jawab_poora" if result["ok"] else "tts_fail")
        result["state"] = self.session.state.value
        return result

    def interrupt(self, reason: str = "barge_in") -> bool:
        """Barge-in: chalti awaaz/soch turant roko."""
        return self.session.interrupt(reason=reason)
