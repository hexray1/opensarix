"""Wave 3 Lane 2 tests: sarix.voice_live — asli TTS/STT raasta.

Run from repo root:  python3 -m unittest tests.test_voice_live -v

Machine par piper/vosk ho ya na ho, tests fake voice-home/runner/popen
injection se dono raste (available aur unavailable) chalate hain. Asli
engine wala test sirf SARIX_VOICE_LIVE_TEST=1 par chalta hai (piper
synthesis shared CPU par ~19 s le sakta hai) — baaki suite tez rehti hai.
"""

import json
import os
import struct
import tempfile
import unittest
import wave

from sarix.voice_live import (
    LiveVoice,
    detect_live_tools,
    prepare_text,
    voice_home,
    wav_info,
)


def which_none(name):
    return None


def write_wav(path, rate=16000, seconds=0.5, amplitude=8000):
    frames = int(rate * seconds)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<%dh" % frames,
                                   *([amplitude] * frames)))


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakePopen:
    def __init__(self, cmd, stdin=None, stdout=None, stderr=None,
                 text=None):
        self.cmd = cmd
        self.terminated = False
        self._alive = True
        self.stdin = _FakeStdin() if stdin is not None else None

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated = True
        self._alive = False

    def kill(self):
        self._alive = False

    def wait(self, timeout=None):
        self._alive = False
        return 0


class _FakeStdin:
    def __init__(self):
        self.written = ""

    def write(self, data):
        self.written += data

    def close(self):
        pass


def make_fake_home(root, piper=True, voice=True, vosk=True, model=True):
    """Tmp voice-home jisme nakli piper/vosk install dikhe."""
    if piper:
        os.makedirs(os.path.join(root, "piper"), exist_ok=True)
        path = os.path.join(root, "piper", "piper")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(path, 0o755)
    if voice:
        os.makedirs(os.path.join(root, "voices"), exist_ok=True)
        with open(os.path.join(root, "voices",
                               "hi_IN-pratham-medium.onnx"), "wb") as fh:
            fh.write(b"fake-model")
    if vosk:
        os.makedirs(os.path.join(root, "venv", "bin"), exist_ok=True)
        path = os.path.join(root, "venv", "bin", "python")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(path, 0o755)
    if model:
        os.makedirs(os.path.join(root, "models",
                                 "vosk-model-small-hi-0.22"),
                    exist_ok=True)
    return root


class TestDetection(unittest.TestCase):
    def test_empty_home_all_unavailable_labelled(self):
        with tempfile.TemporaryDirectory() as home:
            tools = detect_live_tools(home, which=which_none)
        for name in ("piper", "espeak-ng", "ffmpeg-flite", "vosk",
                     "whisper-cli", "whisper"):
            self.assertIn(name, tools)
            self.assertFalse(tools[name]["available"], name)
        self.assertIsNone(tools["piper"]["model"])
        self.assertIsNone(tools["vosk"]["model"])

    def test_fake_install_detected_without_path(self):
        # ~/.local/bin PATH me na ho tab bhi voice-home se mile
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            tools = detect_live_tools(home, which=which_none)
        self.assertTrue(tools["piper"]["available"])
        self.assertTrue(tools["piper"]["path"].endswith("piper/piper"))
        self.assertTrue(tools["piper"]["model"].endswith(".onnx"))
        self.assertTrue(tools["vosk"]["available"])
        self.assertIn("vosk-model-small-hi", tools["vosk"]["model"])
        self.assertFalse(tools["espeak-ng"]["available"])

    def test_binary_without_model_unavailable(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home, voice=False, model=False)
            tools = detect_live_tools(home, which=which_none)
        self.assertFalse(tools["piper"]["available"])
        self.assertIn("model", tools["piper"]["note"])
        self.assertFalse(tools["vosk"]["available"])
        self.assertIn("model", tools["vosk"]["note"])

    def test_voice_home_env_override(self):
        old = os.environ.get("SARIX_VOICE_HOME")
        os.environ["SARIX_VOICE_HOME"] = "/tmp/kahi-voice"
        try:
            self.assertEqual(voice_home(), "/tmp/kahi-voice")
            self.assertEqual(voice_home("/explicit"), "/explicit")
        finally:
            if old is None:
                del os.environ["SARIX_VOICE_HOME"]
            else:
                os.environ["SARIX_VOICE_HOME"] = old

    def test_real_runtime_shape(self):
        for name, info in detect_live_tools().items():
            self.assertIn("available", info, name)
            if info["available"]:
                self.assertTrue(info["path"], name)


class TestWavInfo(unittest.TestCase):
    def test_real_wav_measured(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.wav")
            write_wav(path, rate=16000, seconds=0.5, amplitude=8000)
            info = wav_info(path)
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["sample_rate"], 16000)
        self.assertEqual(info["channels"], 1)
        self.assertAlmostEqual(info["duration_s"], 0.5, places=2)
        self.assertEqual(info["max_amplitude"], 8000)
        self.assertGreater(info["bytes"], 44)

    def test_missing_and_silent_wav_honest(self):
        self.assertFalse(wav_info("/nonexistent/a.wav")["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sannata.wav")
            write_wav(path, amplitude=0)
            info = wav_info(path)
        self.assertFalse(info["ok"])  # sannata = awaaz nahi
        self.assertIn("sannata", info["error"])


class TestPrepareText(unittest.TestCase):
    def test_devanagari_kept_for_piper_hindi(self):
        out = prepare_text("**नमस्ते**, मैं सारिक्स हूँ।", "piper")
        self.assertEqual(out, "नमस्ते, मैं सारिक्स हूँ।")

    def test_roman_hinglish_numbers_spoken(self):
        out = prepare_text("₹500 ka kaam ho gaya", "piper")
        self.assertIn("paanch sau rupaye", out)
        out = prepare_text("₹500 ka kaam", "ffmpeg-flite")
        self.assertIn("paanch sau rupaye", out)

    def test_empty(self):
        self.assertEqual(prepare_text("", "piper"), "")


class TestSpeakToFile(unittest.TestCase):
    def test_unavailable_sachha_error(self):
        with tempfile.TemporaryDirectory() as home:
            voice = LiveVoice(home=home, which=which_none)
            result = voice.speak_to_file("namaste", "/tmp/x.wav")
        self.assertFalse(result["ok"])
        self.assertEqual(result["engine"], "none")
        self.assertFalse(result["played"])
        self.assertEqual(result["fallback"], "text-display")
        self.assertIn("install-voice.sh", result["error"])

    def test_piper_command_and_wav_verify(self):
        calls = []

        def runner(cmd, input=None, timeout=180):
            calls.append((cmd, input))
            write_wav(cmd[cmd.index("-f") + 1], rate=22050, seconds=1.0)
            return FakeProc()

        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(home=home, which=which_none, runner=runner)
            out = os.path.join(home, "jawab.wav")
            result = voice.speak_to_file("नमस्ते, मैं सारिक्स हूँ।", out)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["engine"], "piper")
        self.assertFalse(result["played"])  # speaker nahi, file bani
        self.assertEqual(result["wav"]["sample_rate"], 22050)
        self.assertIn("-m", calls[0][0])
        self.assertEqual(calls[0][1], "नमस्ते, मैं सारिक्स हूँ।")

    def test_flite_fallback_command(self):
        calls = []

        def runner(cmd, input=None, timeout=180):
            calls.append(cmd)
            write_wav(cmd[-1], rate=16000, seconds=0.5)
            return FakeProc()

        which = lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
        with tempfile.TemporaryDirectory() as home:
            voice = LiveVoice(home=home, which=which, runner=runner)
            self.assertEqual(voice.tts_engine, "ffmpeg-flite")
            result = voice.speak_to_file(
                "paanch sau rupaye", os.path.join(home, "f.wav"))
        self.assertTrue(result["ok"], result)
        self.assertIn("flite=text=", calls[0][calls[0].index("-i") + 1])

    def test_engine_failure_and_silent_file_reported(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(
                home=home, which=which_none,
                runner=lambda *a, **k: FakeProc(returncode=1,
                                                stderr="model kharab"))
            result = voice.speak_to_file("namaste",
                                         os.path.join(home, "x.wav"))
            self.assertFalse(result["ok"])
            self.assertIn("model kharab", result["error"])

            def silent_runner(cmd, input=None, timeout=180):
                write_wav(cmd[cmd.index("-f") + 1], amplitude=0)
                return FakeProc()

            voice2 = LiveVoice(home=home, which=which_none,
                               runner=silent_runner)
            result2 = voice2.speak_to_file("namaste",
                                           os.path.join(home, "y.wav"))
        self.assertFalse(result2["ok"])  # khaali file par ok jhooth nahi


class TestTranscribeFile(unittest.TestCase):
    def test_unavailable_sachha_error_no_fabricated_text(self):
        with tempfile.TemporaryDirectory() as home:
            voice = LiveVoice(home=home, which=which_none)
            result = voice.transcribe_file("awaaz.wav")
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertEqual(result["engine"], "none")
        self.assertIn("install-voice.sh", result["error"])
        self.assertEqual(result["fallback"], "typed-text")

    def test_vosk_round_trip_via_runner(self):
        calls = []

        def runner(cmd, input=None, timeout=300):
            calls.append(cmd)
            return FakeProc(stdout=json.dumps(
                {"text": "नमस्ते मैं सारिक्स हूँ"}, ensure_ascii=False))

        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(home=home, which=which_none, runner=runner)
            wav = os.path.join(home, "awaaz.wav")
            write_wav(wav, rate=16000)
            result = voice.transcribe_file(wav)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["engine"], "vosk")
        self.assertEqual(result["text"], "नमस्ते मैं सारिक्स हूँ")
        self.assertIn("-c", calls[0])

    def test_vosk_empty_transcript_labelled(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(
                home=home, which=which_none,
                runner=lambda *a, **k: FakeProc(
                    stdout=json.dumps({"text": ""})))
            wav = os.path.join(home, "sannata.wav")
            write_wav(wav)
            result = voice.transcribe_file(wav)
        self.assertTrue(result["ok"])       # engine chala
        self.assertEqual(result["text"], "")  # par kuch suna nahi
        self.assertIn("kuch suna nahi", result["error"])

    def test_missing_audio_file(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(home=home, which=which_none,
                              runner=lambda *a, **k: FakeProc())
            result = voice.transcribe_file("/nonexistent/awaaz.wav")
        self.assertFalse(result["ok"])
        self.assertIn("nahi mili", result["error"])

    def test_non_16k_without_ffmpeg_honest(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            voice = LiveVoice(home=home, which=which_none,
                              runner=lambda *a, **k: FakeProc())
            wav = os.path.join(home, "piper.wav")
            write_wav(wav, rate=22050)
            result = voice.transcribe_file(wav)
        self.assertFalse(result["ok"])
        self.assertIn("ffmpeg", result["error"])


class TestBargeInLive(unittest.TestCase):
    def _voice_with_fake_popen(self, home, procs):
        make_fake_home(home)

        def popen(cmd, **kwargs):
            proc = FakePopen(cmd, **kwargs)
            procs.append(proc)
            return proc

        return LiveVoice(home=home, which=which_none,
                         popen_factory=popen)

    def test_ruk_kills_synthesis_process(self):
        procs = []
        with tempfile.TemporaryDirectory() as home:
            voice = self._voice_with_fake_popen(home, procs)
            result = voice.speak_response_async(
                "bahut lamba jawab suno", os.path.join(home, "j.wav"))
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["state"], "speaking")
            self.assertTrue(voice.is_speaking)
            handled = voice.handle_transcript("ruk")
            self.assertTrue(handled["interrupted"])
            self.assertEqual(voice.session.state.value, "interrupted")
            self.assertTrue(procs[0].terminated)
            self.assertFalse(voice.is_speaking)
            # interrupted me bolna mana, reset ke baad chalega
            refused = voice.speak_response_async(
                "aur suno", os.path.join(home, "j2.wav"))
            self.assertFalse(refused["ok"])
            voice.session.reset()
            again = voice.speak_response_async(
                "theek hai", os.path.join(home, "j3.wav"))
            self.assertTrue(again["ok"])

    def test_interrupt_idle_honest_false(self):
        with tempfile.TemporaryDirectory() as home:
            voice = LiveVoice(home=home, which=which_none)
            self.assertFalse(voice.interrupt())
            self.assertFalse(voice.stop())

    def test_status_shape(self):
        with tempfile.TemporaryDirectory() as home:
            make_fake_home(home)
            status = LiveVoice(home=home, which=which_none).status()
        self.assertEqual(status["name"], "Sarix")
        self.assertEqual(status["tts_engine"], "piper")
        self.assertEqual(status["stt_engine"], "vosk")
        self.assertIn("file-based", status["mic_speaker"])


@unittest.skipUnless(os.environ.get("SARIX_VOICE_LIVE_TEST") == "1",
                     "asli engine test: SARIX_VOICE_LIVE_TEST=1 par hi")
class TestRealEngineRoundTrip(unittest.TestCase):
    def test_piper_hindi_to_vosk_hindi(self):
        voice = LiveVoice()
        if voice.tts_engine != "piper" or voice.stt_engine != "vosk":
            self.skipTest("piper/vosk installed nahi is machine par")
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "roundtrip.wav")
            spoken = voice.speak_to_file(
                "नमस्ते, मैं सारिक्स हूँ।", wav)
            self.assertTrue(spoken["ok"], spoken)
            self.assertGreater(spoken["wav"]["bytes"], 10000)
            heard = voice.transcribe_file(wav)
        self.assertTrue(heard["ok"], heard)
        self.assertIn("नमस्ते", heard["text"])


if __name__ == "__main__":
    unittest.main()
