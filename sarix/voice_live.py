"""Sarix voice LIVE raasta (Wave 3, Lane 2) — asli TTS/STT, file-based.

Wave 2 ka ``sarix.voice`` interface tha (tool mile to chalao, na mile to
sachha unavailable). Ye module usi ke upar asli install kiye gaye halke
tools ko jodta hai. 26 Dec 2026 ko is machine par asli test hua:

- TTS: Piper (binary tarball 26.5 MB) + Hindi voice
  ``hi_IN-pratham-medium`` (63.5 MB) — Devanagari text se WAV bana,
  189,204 bytes / 4.29 s / 22050 Hz. Real-time factor 1.54 tha
  (shared CPU dheema hai; awaaz banne me bolne se zyada time laga).
- TTS fallback bina install: ffmpeg ke andar ka ``flite`` filter
  (English voices awb/kal/kal16/rms/slt) — WAV 147,278 bytes / 4.6 s.
- STT: Vosk small-Hindi model (44.5 MB zip) + vosk wheel (7.2 MB)
  user-space venv me. Piper ki Hindi WAV ko suna:
  "नमस्ते मैं सारिक सौ पाँच सौ रुपये का काम हो गया है"
  (asli text: "नमस्ते, मैं सारिक्स हूँ। पाँच सौ रुपये का काम हो गया है।"
  — "सारिक्स हूँ" galat suna, baaki sahi. Model load 2.61 s.)
- Whisper install NAHI hua: openai-whisper torch ke saath 2 GB+ hai
  (RAM/download seema ke bahar), whisper.cpp ka raasta
  ``scripts/install-voice.sh --whisper`` me hai par untested hai.
- espeak-ng standalone binary nahi mila (apt lists khaali, sudo nahi);
  Piper bundle ke andar sirf libespeak-ng phonemizer hai.
- Mic/speaker is VM par hai hi nahi (``/dev/snd`` absent, arecord/aplay
  nahi) — isliye sab kuch file-based hai: speak-to-file aur
  transcribe-file. Live mic test asli machine par hi hoga.

Install jagah (user-space, sudo kabhi nahi):
``~/.local/share/sarix-voice/`` (``SARIX_VOICE_HOME`` se badal sakte ho)
jisme ``piper/``, ``voices/``, ``models/``, ``venv/`` hain.
Detection PATH par bharosa nahi karta — ``~/.local/bin`` aksar PATH me
nahi hota — isliye voice-home aur ``~/.local/bin`` seedha dekhe jate hain.

Barge-in: ``LiveVoice`` Wave 2 ke ``VoiceSession`` state machine ko
async synthesis process se jodta hai; "ruk" transcript ya
``interrupt()`` aate hi process terminate + state interrupted.

Python 3.12 stdlib only. Koi model yahan download nahi hota.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import wave

from .voice import VoiceSession, VoiceState, speakable_text

__all__ = [
    "voice_home",
    "detect_live_tools",
    "wav_info",
    "prepare_text",
    "LiveVoice",
    "main",
]

_DEFAULT_VOICE = "hi_IN-pratham-medium.onnx"
_DEFAULT_STT_MODEL = "vosk-model-small-hi-0.22"
_FLITE_VOICES = ("awb", "kal", "kal16", "rms", "slt")


def voice_home(explicit=None) -> str:
    """Voice install ki jad: explicit > SARIX_VOICE_HOME > ~/.local/share."""
    if explicit:
        return os.fspath(explicit)
    env = os.environ.get("SARIX_VOICE_HOME")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".local", "share",
                        "sarix-voice")


def _first_existing(paths):
    for path in paths:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def detect_live_tools(home=None, which=None) -> dict:
    """Har live voice tool ki asli haalat, path ke saath.

    Return: ``{tool: {available, path, role, note}}``. Jo nahi hai wo
    ``available=False, path=None`` — jhootha claim kabhi nahi.
    """
    home = voice_home(home)
    finder = which or shutil.which
    local_bin = os.path.join(os.path.expanduser("~"), ".local", "bin")

    def find(name, extra=()):
        return _first_existing(list(extra) + [
            os.path.join(local_bin, name), finder(name)])

    piper = find("piper", [os.path.join(home, "piper", "piper")])
    voice_model = os.path.join(home, "voices", _DEFAULT_VOICE)
    if not os.path.isfile(voice_model):
        # koi aur .onnx voice padi ho to wahi
        voices_dir = os.path.join(home, "voices")
        found = []
        if os.path.isdir(voices_dir):
            found = sorted(f for f in os.listdir(voices_dir)
                           if f.endswith(".onnx"))
        voice_model = (os.path.join(voices_dir, found[0])
                       if found else None)
    vosk_python = _first_existing(
        [os.path.join(home, "venv", "bin", "python")])
    stt_model = os.path.join(home, "models", _DEFAULT_STT_MODEL)
    if not os.path.isdir(stt_model):
        models_dir = os.path.join(home, "models")
        found = []
        if os.path.isdir(models_dir):
            found = sorted(d for d in os.listdir(models_dir)
                           if d.startswith("vosk-model")
                           and os.path.isdir(os.path.join(models_dir, d)))
        stt_model = os.path.join(models_dir, found[0]) if found else None
    ffmpeg = find("ffmpeg")

    tools = {
        "piper": {
            "available": bool(piper and voice_model),
            "path": piper, "role": "tts",
            "note": ("piper binary + voice model" if piper and voice_model
                     else "piper binary hai par voice model nahi"
                     if piper else "piper installed nahi"),
            "model": voice_model,
        },
        "espeak-ng": {
            "available": bool(find("espeak-ng")),
            "path": find("espeak-ng"), "role": "tts",
            "note": "standalone espeak-ng (robotic, offline)",
        },
        "espeak": {
            "available": bool(find("espeak")),
            "path": find("espeak"), "role": "tts",
            "note": "standalone espeak (robotic, offline)",
        },
        "ffmpeg-flite": {
            "available": bool(ffmpeg), "path": ffmpeg, "role": "tts",
            "note": ("ffmpeg flite filter; binary hai, filter ki asli "
                     "jaanch speak_to_file par hoti hai"
                     if ffmpeg else "ffmpeg nahi hai"),
        },
        "vosk": {
            "available": bool(vosk_python and stt_model),
            "path": vosk_python, "role": "stt",
            "note": ("vosk venv + model" if vosk_python and stt_model
                     else "vosk venv hai par model nahi" if vosk_python
                     else "vosk installed nahi"),
            "model": stt_model,
        },
        "whisper-cli": {
            "available": bool(find("whisper-cli")),
            "path": find("whisper-cli"), "role": "stt",
            "note": "whisper.cpp binary (model alag se chahiye)",
        },
        "whisper": {
            "available": bool(find("whisper")),
            "path": find("whisper"), "role": "stt",
            "note": "openai-whisper (torch, bhaari — is machine par nahi)",
        },
        "ffmpeg": {
            "available": bool(ffmpeg), "path": ffmpeg,
            "role": "audio-convert",
            "note": "16kHz mono convert ke liye",
        },
    }
    return tools


def wav_info(path) -> dict:
    """WAV file ki asli jaanch: size, duration, rate, sabse tez awaaz.

    File na ho / WAV na ho to ``ok=False`` + wajah. ``max_amplitude``
    0 ho to file khaali/sannata hai — "awaaz bani" ka jhootha claim nahi.
    """
    result = {"ok": False, "path": os.fspath(path), "bytes": 0,
              "duration_s": 0.0, "sample_rate": 0, "channels": 0,
              "max_amplitude": 0, "error": None}
    if not os.path.isfile(result["path"]):
        result["error"] = f"WAV file nahi mili: {result['path']}"
        return result
    result["bytes"] = os.path.getsize(result["path"])
    try:
        with wave.open(result["path"], "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            width = wf.getsampwidth()
            result["channels"] = wf.getnchannels()
            result["sample_rate"] = rate
            result["duration_s"] = round(frames / rate, 3) if rate else 0.0
            raw = wf.readframes(frames)
    except (wave.Error, EOFError, OSError) as exc:
        result["error"] = f"WAV padh nahi paya: {exc}"
        return result
    if width == 2 and len(raw) >= 2:
        samples = struct.unpack("<%dh" % (len(raw) // 2),
                                raw[:len(raw) - len(raw) % 2])
        result["max_amplitude"] = max((abs(s) for s in samples), default=0)
    result["ok"] = bool(result["bytes"] > 44
                        and result["duration_s"] > 0
                        and result["max_amplitude"] > 0)
    if not result["ok"]:
        result["error"] = ("WAV bani par khaali/sannata hai "
                           f"(bytes={result['bytes']}, "
                           f"duration={result['duration_s']}s, "
                           f"max_amplitude={result['max_amplitude']})")
    return result


_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def prepare_text(text: str, engine: str) -> str:
    """Engine ke hisaab se bolne layak text.

    Piper Hindi voice Devanagari sahi padhti hai, isliye Devanagari
    text par sirf markdown/emoji safai hoti hai (numbers shabdon me
    badalna "rupaye" jaisi roman milawat la dega). Baaki sab par
    Wave 2 ka ``speakable_text`` (Hinglish numbers/symbols shabdon me).
    """
    if not text:
        return ""
    if engine == "piper" and _DEVANAGARI.search(str(text)):
        out = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", str(text))
        out = out.replace("**", "").replace("__", "").replace("`", "")
        out = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]",
                     " ", out)
        return re.sub(r"\s+", " ", out).strip()
    return speakable_text(text)


def _default_runner(cmd, input=None, timeout=180):
    return subprocess.run(cmd, input=input, capture_output=True,
                          text=True, timeout=timeout)


# Vosk ko venv ke python se chalane wala chhota program. stdin se WAV
# path + model path argv me aate hain; stdout par ek JSON line.
_VOSK_PROGRAM = (
    "import json,sys,wave\n"
    "from vosk import Model,KaldiRecognizer,SetLogLevel\n"
    "SetLogLevel(-1)\n"
    "model=Model(sys.argv[1])\n"
    "wf=wave.open(sys.argv[2])\n"
    "rec=KaldiRecognizer(model,wf.getframerate())\n"
    "while True:\n"
    "    data=wf.readframes(4000)\n"
    "    if not data: break\n"
    "    rec.AcceptWaveform(data)\n"
    "print(json.dumps(json.loads(rec.FinalResult())))\n"
)


class LiveVoice:
    """Asli voice: speak-to-file + transcribe-file + barge-in.

    ``home``/``which``/``runner``/``popen_factory`` test ke liye inject
    ho sakte hain. Har result me engine aur seema labelled rehti hai;
    ``played`` hamesha False hai kyunki is machine par speaker hai hi
    nahi — file banti hai, bajti nahi.
    """

    def __init__(self, home=None, which=None, runner=None,
                 popen_factory=None, flite_voice="slt"):
        self.home = voice_home(home)
        self.tools = detect_live_tools(self.home, which=which)
        self._runner = runner or _default_runner
        self._popen = popen_factory or subprocess.Popen
        self.flite_voice = (flite_voice if flite_voice in _FLITE_VOICES
                            else "slt")
        self._proc = None
        # VoiceSession interrupt par tts.stop() bulata hai — adapter hum hi.
        self.session = VoiceSession(tts=self)

    # -- haalat -----------------------------------------------------------
    @property
    def tts_engine(self) -> str:
        for name in ("piper", "espeak-ng", "espeak", "ffmpeg-flite"):
            if self.tools[name]["available"]:
                return name
        return "none"

    @property
    def stt_engine(self) -> str:
        for name in ("vosk", "whisper-cli", "whisper"):
            if self.tools[name]["available"]:
                return name
        return "none"

    def status(self) -> dict:
        return {
            "name": "Sarix",
            "voice_home": self.home,
            "state": self.session.state.value,
            "tts_engine": self.tts_engine,
            "stt_engine": self.stt_engine,
            "tools": self.tools,
            "mic_speaker": ("is module se nahi — file-based hai; live "
                            "mic/speaker asli machine par test hoga"),
            "install_hint": "scripts/install-voice.sh",
        }

    # -- TTS --------------------------------------------------------------
    def _tts_command(self, engine, spoken, out_path):
        """(cmd, stdin_text) — engine ke hisaab se asli command."""
        if engine == "piper":
            return ([self.tools["piper"]["path"], "-m",
                     self.tools["piper"]["model"], "-f", out_path],
                    spoken)
        if engine in ("espeak-ng", "espeak"):
            voice = "hi" if _DEVANAGARI.search(spoken) else "en"
            return ([self.tools[engine]["path"], "-v", voice,
                     "-w", out_path, spoken], None)
        if engine == "ffmpeg-flite":
            # flite filter ke khaas akshar escape karo
            safe = (spoken.replace("\\", "\\\\").replace("'", "\\'")
                    .replace(":", "\\:"))
            return ([self.tools["ffmpeg"]["path"], "-hide_banner", "-y",
                     "-f", "lavfi",
                     "-i", f"flite=text='{safe}':voice={self.flite_voice}",
                     "-ar", "16000", "-ac", "1", out_path], None)
        return None, None

    def speak_to_file(self, text, out_path, engine=None) -> dict:
        """Text se WAV file banao aur ``wav_info`` se verify karo.

        Return: ``{ok, engine, spoken_text, audio_path, played, wav,
        error, fallback}``. Engine na ho to sachha unavailable +
        text-display fallback; file khaali bane to ok=False.
        """
        engine = engine or self.tts_engine
        spoken = prepare_text(text, engine)
        result = {"ok": False, "engine": engine, "spoken_text": spoken,
                  "audio_path": None, "played": False, "wav": None,
                  "error": None, "fallback": "text-display"}
        if not spoken:
            result["error"] = "bolne ke liye text khaali hai"
            return result
        if engine == "none" or not self.tools.get(engine, {}).get(
                "available"):
            result["engine"] = "none" if engine == "none" else engine
            result["error"] = (
                f"TTS unavailable (engine={engine}): piper/espeak-ng/"
                "ffmpeg-flite kuch nahi mila — "
                "scripts/install-voice.sh chalao")
            return result
        out_path = os.fspath(out_path)
        cmd, stdin_text = self._tts_command(engine, spoken, out_path)
        try:
            proc = self._runner(cmd, input=stdin_text, timeout=180)
        except subprocess.TimeoutExpired:
            result["error"] = f"{engine} 180s me poora nahi hua (timeout)"
            return result
        except OSError as exc:
            result["error"] = f"{engine} chal nahi paya: {exc}"
            return result
        if proc.returncode != 0:
            detail = (getattr(proc, "stderr", "") or "").strip()[-300:]
            result["error"] = (f"{engine} fail hua "
                               f"(exit {proc.returncode})"
                               + (f": {detail}" if detail else ""))
            return result
        info = wav_info(out_path)
        result["wav"] = info
        if not info["ok"]:
            result["error"] = info["error"]
            return result
        result["ok"] = True
        result["audio_path"] = out_path
        result["fallback"] = None
        return result

    def speak_async(self, text, out_path, engine=None) -> dict:
        """Synthesis background process me shuru karo (barge-in ke liye).

        File banegi; speaker nahi hai isliye ``played`` False hi rehta
        hai. ``interrupt()``/``stop()`` process ko turant kaat deta hai.
        """
        engine = engine or self.tts_engine
        spoken = prepare_text(text, engine)
        result = {"ok": False, "engine": engine, "spoken_text": spoken,
                  "audio_path": os.fspath(out_path), "played": False,
                  "error": None, "fallback": "text-display"}
        if not spoken:
            result["error"] = "bolne ke liye text khaali hai"
            return result
        if engine == "none" or not self.tools.get(engine, {}).get(
                "available"):
            result["error"] = (f"async TTS unavailable (engine={engine})"
                               " — scripts/install-voice.sh chalao")
            return result
        self.stop()
        cmd, stdin_text = self._tts_command(engine, spoken,
                                            result["audio_path"])
        try:
            self._proc = self._popen(
                cmd,
                stdin=subprocess.PIPE if stdin_text else None,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                text=True)
            if stdin_text:
                self._proc.stdin.write(stdin_text)
                self._proc.stdin.close()
        except OSError as exc:
            result["error"] = f"{engine} chal nahi paya: {exc}"
            return result
        result["ok"] = True
        result["fallback"] = None
        return result

    @property
    def is_speaking(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> bool:
        """Chalta synthesis process turant band karo. Band hua to True."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return False
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        return True

    # -- STT --------------------------------------------------------------
    def _to_16k_mono(self, path):
        """(path, temp_path_or_None, error) — Vosk ko 16kHz mono chahiye."""
        info = wav_info(path)
        if info["sample_rate"] == 16000 and info["channels"] == 1:
            return path, None, None
        if not self.tools["ffmpeg"]["available"]:
            return None, None, (
                f"audio {info['sample_rate']}Hz/{info['channels']}ch hai "
                "aur ffmpeg nahi hai — 16kHz mono convert nahi ho sakta")
        fd, tmp = tempfile.mkstemp(prefix="sarix-stt-", suffix=".wav")
        os.close(fd)
        try:
            proc = self._runner(
                [self.tools["ffmpeg"]["path"], "-hide_banner", "-y",
                 "-i", path, "-ar", "16000", "-ac", "1", tmp],
                timeout=120)
        except (subprocess.TimeoutExpired, OSError) as exc:
            os.unlink(tmp)
            return None, None, f"ffmpeg convert fail: {exc}"
        if proc.returncode != 0:
            os.unlink(tmp)
            return None, None, f"ffmpeg convert fail (exit {proc.returncode})"
        return tmp, tmp, None

    def transcribe_file(self, audio_path, engine=None) -> dict:
        """Audio file suno. Tool na ho to sachha error, ghada text kabhi nahi.

        Return: ``{ok, text, engine, error, fallback}``.
        """
        engine = engine or self.stt_engine
        result = {"ok": False, "text": "", "engine": engine,
                  "error": None, "fallback": "typed-text"}
        if engine == "none" or not self.tools.get(engine, {}).get(
                "available"):
            result["error"] = (
                f"STT unavailable (engine={engine}): vosk/whisper kuch "
                "installed nahi — scripts/install-voice.sh chalao, "
                "tab tak typed fallback")
            return result
        path = os.fspath(audio_path)
        if not os.path.isfile(path):
            result["error"] = f"audio file nahi mili: {path}"
            return result
        if engine == "vosk":
            return self._transcribe_vosk(path, result)
        if engine == "whisper-cli":
            model = os.environ.get("SARIX_WHISPER_MODEL")
            if not model or not os.path.isfile(model):
                result["error"] = (
                    "whisper-cli hai par SARIX_WHISPER_MODEL me model "
                    "file nahi di — STT unavailable, typed fallback")
                return result
            return self._transcribe_whisper_cli(path, model, result)
        result["error"] = (
            "whisper binary hai par ye module use nahi chalata "
            "(torch bhaari hai) — vosk ya whisper-cli use karo")
        return result

    def _transcribe_vosk(self, path, result):
        ready, tmp, error = self._to_16k_mono(path)
        if error:
            result["error"] = error
            return result
        try:
            proc = self._runner(
                [self.tools["vosk"]["path"], "-c", _VOSK_PROGRAM,
                 self.tools["vosk"]["model"], ready],
                timeout=300)
        except subprocess.TimeoutExpired:
            result["error"] = "vosk 300s me poora nahi hua (timeout)"
            return result
        except OSError as exc:
            result["error"] = f"vosk chal nahi paya: {exc}"
            return result
        finally:
            if tmp and os.path.isfile(tmp):
                os.unlink(tmp)
        if proc.returncode != 0:
            detail = (getattr(proc, "stderr", "") or "").strip()[-300:]
            result["error"] = (f"vosk fail hua (exit {proc.returncode})"
                               + (f": {detail}" if detail else ""))
            return result
        try:
            payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            result["error"] = "vosk chala par JSON result nahi mila"
            return result
        result["text"] = (payload.get("text") or "").strip()
        result["ok"] = True
        result["fallback"] = None
        if not result["text"]:
            result["error"] = ("vosk chala par kuch suna nahi "
                               "(khaali transcript — sannata ya "
                               "dusri bhasha ho sakti hai)")
        return result

    def _transcribe_whisper_cli(self, path, model, result):
        ready, tmp, error = self._to_16k_mono(path)
        if error:
            result["error"] = error
            return result
        try:
            proc = self._runner(
                [self.tools["whisper-cli"]["path"], "-m", model,
                 "-f", ready, "-l", "hi", "-nt"],
                timeout=300)
        except subprocess.TimeoutExpired:
            result["error"] = "whisper-cli 300s me poora nahi hua (timeout)"
            return result
        except OSError as exc:
            result["error"] = f"whisper-cli chal nahi paya: {exc}"
            return result
        finally:
            if tmp and os.path.isfile(tmp):
                os.unlink(tmp)
        if proc.returncode != 0:
            detail = (getattr(proc, "stderr", "") or "").strip()[-300:]
            result["error"] = (f"whisper-cli fail hua "
                               f"(exit {proc.returncode})"
                               + (f": {detail}" if detail else ""))
            return result
        result["text"] = (proc.stdout or "").strip()
        result["ok"] = True
        result["fallback"] = None
        return result

    # -- barge-in jod -------------------------------------------------------
    def handle_transcript(self, text) -> dict:
        """Transcript -> intent + barge-in (Wave 2 state machine)."""
        return self.session.handle_transcript(text)

    def interrupt(self, reason="barge_in") -> bool:
        """Chalti awaaz/soch turant roko (process + state dono)."""
        return self.session.interrupt(reason=reason)

    def speak_response_async(self, text, out_path) -> dict:
        """Jawab async bolo; bolte hue "ruk" aaye to interrupt kaatega."""
        state = self.session.state
        if state is VoiceState.INTERRUPTED:
            return {"ok": False, "engine": self.tts_engine,
                    "spoken_text": prepare_text(text, self.tts_engine),
                    "audio_path": None, "played": False,
                    "error": "interrupted hai — pehle reset karo, phir bolo",
                    "fallback": "text-display", "state": state.value}
        if state is VoiceState.LISTENING:
            self.session.finish_listening(reason="jawab_dena_hai")
        elif state is VoiceState.IDLE:
            self.session.begin_thinking(reason="jawab_dena_hai")
        self.session.start_speaking()
        result = self.speak_async(text, out_path)
        if not result["ok"] and self.session.state is VoiceState.SPEAKING:
            self.session.finish_speaking(reason="tts_fail")
        result["state"] = self.session.state.value
        return result

    def finish_speaking(self) -> dict:
        """Async synthesis poora hone par state idle + WAV verify."""
        if self._proc is not None:
            try:
                self._proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                self.stop()
            self._proc = None
        if self.session.state is VoiceState.SPEAKING:
            self.session.finish_speaking()
        return {"state": self.session.state.value}


def main(argv=None) -> int:
    """CLI: status | speak <text> <out.wav> | transcribe <file.wav>"""
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    voice = LiveVoice()
    if not argv or argv[0] == "status":
        print(json.dumps(voice.status(), indent=2, ensure_ascii=False))
        return 0
    if argv[0] == "speak" and len(argv) == 3:
        result = voice.speak_to_file(argv[1], argv[2])
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if argv[0] == "transcribe" and len(argv) == 2:
        result = voice.transcribe_file(argv[1])
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 1
    print("use: python3 -m sarix.voice_live "
          "status|speak <text> <out.wav>|transcribe <file.wav>",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
