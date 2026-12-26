"""Wave 2 Lane 1 tests: sarix.voice — STT/TTS, barge-in, Hinglish pipeline.

Run from repo root:  python3 -m unittest tests.test_voice -v

Asli machine par whisper/espeak/piper/arecord/sox ho ya na ho, tests
fake ``which``/``runner`` injection se dono raste (available aur
unavailable) sach me chalate hain. Ek test asli runtime detection ki
shape bhi check karta hai, bina ye maane ki kaun sa tool maujood hai.
"""

import os
import tempfile
import unittest

from sarix.voice import (
    AudioRecorder,
    InvalidTransition,
    SpeechToText,
    TextToSpeech,
    VoiceEngine,
    VoiceSession,
    VoiceState,
    clean_transcript,
    convert_audio,
    detect_tools,
    is_stop_command,
    number_to_hinglish,
    speakable_text,
    transcript_to_intent,
)


def which_none(name):
    return None


def which_from(mapping):
    return lambda name: mapping.get(name)


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakePopen:
    """Chalti hui process ka nakal; terminate par ruk jati hai."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.terminated = False
        self._alive = True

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


class TestDetectTools(unittest.TestCase):
    def test_none_available_labelled(self):
        tools = detect_tools(which_none)
        for name in ("whisper", "ffmpeg", "espeak", "piper",
                     "arecord", "sox"):
            self.assertIn(name, tools)
            self.assertFalse(tools[name]["available"], name)
            self.assertIsNone(tools[name]["path"], name)

    def test_available_path_reported(self):
        tools = detect_tools(which_from({"ffmpeg": "/usr/bin/ffmpeg"}))
        self.assertTrue(tools["ffmpeg"]["available"])
        self.assertEqual(tools["ffmpeg"]["path"], "/usr/bin/ffmpeg")
        self.assertEqual(tools["ffmpeg"]["role"], "audio-convert")
        self.assertFalse(tools["whisper"]["available"])

    def test_real_runtime_shape(self):
        # Asli machine: jo hai wahi dikhe, jo nahi hai unavailable —
        # available hamesha path se bandha ho, jhootha claim na ho.
        for name, info in detect_tools().items():
            self.assertEqual(info["available"], info["path"] is not None, name)
            if info["available"]:
                self.assertTrue(os.path.isabs(info["path"]), name)


class TestSpeechToText(unittest.TestCase):
    def test_unavailable_no_fabricated_text(self):
        stt = SpeechToText(which=which_none)
        self.assertFalse(stt.available)
        self.assertEqual(stt.engine, "none")
        result = stt.transcribe("kuch.wav")
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertEqual(result["engine"], "none")
        self.assertIn("unavailable", result["error"])
        self.assertEqual(result["fallback"], "typed-text")
        status = stt.status()
        self.assertFalse(status["available"])
        self.assertFalse(status["offline_capable"])

    def test_whisper_cli_without_model_unavailable(self):
        stt = SpeechToText(which=which_from({"whisper-cli": "/bin/whisper-cli"}))
        self.assertEqual(stt.engine, "none")
        self.assertIn("model", stt.status()["note"])
        self.assertFalse(stt.transcribe("a.wav")["ok"])

    def test_whisper_transcribes_via_runner(self):
        calls = []

        def runner(cmd, input=None, timeout=60):
            calls.append(cmd)
            out_dir = cmd[cmd.index("--output_dir") + 1]
            with open(os.path.join(out_dir, "awaaz.txt"), "w") as fh:
                fh.write("report file dhundho\n")
            return FakeProc()

        stt = SpeechToText(which=which_from({"whisper": "/bin/whisper"}),
                           runner=runner)
        self.assertTrue(stt.available)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            fh.write(b"RIFFfake")
            path = fh.name
        try:
            # whisper stem se txt banata hai; file ka naam awaaz.wav rakho
            renamed = os.path.join(os.path.dirname(path), "awaaz.wav")
            os.replace(path, renamed)
            result = stt.transcribe(renamed)
        finally:
            os.unlink(renamed)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["text"], "report file dhundho")
        self.assertEqual(result["engine"], "whisper")
        self.assertIn("--language", calls[0])
        self.assertIn("hi", calls[0])

    def test_whisper_cli_with_model(self):
        def runner(cmd, input=None, timeout=60):
            self.assertIn("-m", cmd)
            return FakeProc(stdout="  files dikhao \n")

        stt = SpeechToText(
            which=which_from({"whisper-cli": "/bin/whisper-cli"}),
            runner=runner, whisper_model="/models/ggml-base.bin")
        self.assertEqual(stt.engine, "whisper-cli")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            path = fh.name
        try:
            result = stt.transcribe(path)
        finally:
            os.unlink(path)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["text"], "files dikhao")

    def test_missing_audio_file(self):
        stt = SpeechToText(which=which_from({"whisper": "/bin/whisper"}),
                           runner=lambda *a, **k: FakeProc())
        result = stt.transcribe("/nonexistent/awaaz.wav")
        self.assertFalse(result["ok"])
        self.assertIn("nahi mili", result["error"])

    def test_typed_fallback_labelled(self):
        stt = SpeechToText(which=which_none)
        result = stt.transcribe_or_fallback(audio_path="a.wav",
                                            typed_text="ruk jao")
        self.assertTrue(result["ok"])
        self.assertEqual(result["engine"], "text-fallback")
        self.assertEqual(result["text"], "ruk jao")
        # asli STT fail ki wajah chhupti nahi
        self.assertIn("unavailable", result["stt_error"])
        self.assertFalse(stt.transcribe_text("   ")["ok"])
        self.assertFalse(stt.transcribe_or_fallback()["ok"])


class TestTextToSpeech(unittest.TestCase):
    def test_unavailable_text_display_fallback(self):
        tts = TextToSpeech(which=which_none)
        self.assertFalse(tts.available)
        result = tts.speak("₹500 mile")
        self.assertFalse(result["ok"])
        self.assertEqual(result["engine"], "none")
        self.assertFalse(result["played"])
        self.assertEqual(result["fallback"], "text-display")
        self.assertIn("unavailable", result["error"])
        # bolne layak text phir bhi milta hai display ke liye
        self.assertEqual(result["spoken_text"], "paanch sau rupaye mile.")

    def test_piper_without_model_falls_through(self):
        tts = TextToSpeech(which=which_from({"piper": "/bin/piper"}))
        self.assertEqual(tts.engine, "none")
        self.assertIn("model", tts.status()["note"])
        tts2 = TextToSpeech(which=which_from(
            {"piper": "/bin/piper", "espeak": "/bin/espeak"}))
        self.assertEqual(tts2.engine, "espeak")

    def test_espeak_speaks_cleaned_text(self):
        calls = []

        def runner(cmd, input=None, timeout=60):
            calls.append(cmd)
            return FakeProc()

        tts = TextToSpeech(which=which_from({"espeak-ng": "/bin/espeak-ng"}),
                           runner=runner)
        result = tts.speak("total ₹1,500 hai")
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["played"])
        self.assertIsNone(result["audio_path"])
        self.assertIn("ek hazaar paanch sau rupaye", calls[0][-1])
        # file mode: played jhootha True nahi hoga
        result = tts.speak("namaste", out_path="/tmp/sarix-test.wav")
        self.assertTrue(result["ok"])
        self.assertFalse(result["played"])
        self.assertEqual(result["audio_path"], "/tmp/sarix-test.wav")
        self.assertIn("-w", calls[1])

    def test_espeak_failure_reported(self):
        tts = TextToSpeech(
            which=which_from({"espeak": "/bin/espeak"}),
            runner=lambda *a, **k: FakeProc(returncode=1, stderr="no audio"))
        result = tts.speak("namaste")
        self.assertFalse(result["ok"])
        self.assertIn("no audio", result["error"])

    def test_piper_with_model_writes_wav(self):
        seen = {}

        def runner(cmd, input=None, timeout=60):
            seen["cmd"], seen["input"] = cmd, input
            return FakeProc()

        tts = TextToSpeech(which=which_from({"piper": "/bin/piper"}),
                           runner=runner, piper_model="/models/hi.onnx")
        self.assertEqual(tts.engine, "piper")
        result = tts.speak("50% kaam ho gaya", out_path="/tmp/sarix-p.wav")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["played"])
        self.assertEqual(result["audio_path"], "/tmp/sarix-p.wav")
        self.assertIn("pachaas pratishat", seen["input"])

    def test_piper_no_player_honest_not_played(self):
        tts = TextToSpeech(which=which_from({"piper": "/bin/piper"}),
                           runner=lambda *a, **k: FakeProc(),
                           piper_model="/models/hi.onnx")
        result = tts.speak("namaste")
        self.assertTrue(result["ok"])
        self.assertFalse(result["played"])
        self.assertTrue(result["audio_path"].endswith(".wav"))
        self.assertIn("baji nahi", result["error"])
        os.unlink(result["audio_path"])

    def test_async_speak_and_stop(self):
        procs = []

        def popen(cmd):
            proc = FakePopen(cmd)
            procs.append(proc)
            return proc

        tts = TextToSpeech(which=which_from({"espeak": "/bin/espeak"}),
                           popen_factory=popen)
        result = tts.speak_async("lambi kahani suno")
        self.assertTrue(result["ok"])
        self.assertTrue(tts.is_speaking)
        self.assertTrue(tts.stop())
        self.assertTrue(procs[0].terminated)
        self.assertFalse(tts.is_speaking)
        self.assertFalse(tts.stop())  # dobara stop: jhootha True nahi

    def test_async_unavailable_labelled(self):
        tts = TextToSpeech(which=which_none)
        result = tts.speak_async("namaste")
        self.assertFalse(result["ok"])
        self.assertIn("unavailable", result["error"])

    def test_empty_text(self):
        tts = TextToSpeech(which=which_from({"espeak": "/bin/espeak"}),
                           runner=lambda *a, **k: FakeProc())
        self.assertFalse(tts.speak("   ")["ok"])
        self.assertFalse(tts.speak("")["ok"])


class TestRecorderAndConvert(unittest.TestCase):
    def test_record_unavailable(self):
        rec = AudioRecorder(which=which_none)
        self.assertFalse(rec.available)
        result = rec.record("/tmp/x.wav", seconds=3)
        self.assertFalse(result["ok"])
        self.assertIn("unavailable", result["error"])
        self.assertEqual(result["fallback"], "typed-text")

    def test_record_arecord_and_sox(self):
        calls = []

        def runner(cmd, input=None, timeout=60):
            calls.append(cmd)
            return FakeProc()

        rec = AudioRecorder(which=which_from({"arecord": "/bin/arecord"}),
                            runner=runner)
        result = rec.record("/tmp/x.wav", seconds=4)
        self.assertTrue(result["ok"])
        self.assertEqual(result["engine"], "arecord")
        self.assertIn("16000", calls[0])
        rec2 = AudioRecorder(which=which_from({"sox": "/bin/sox"}),
                             runner=runner)
        self.assertEqual(rec2.record("/tmp/y.wav")["engine"], "sox")
        with self.assertRaises(ValueError):
            rec.record("/tmp/x.wav", seconds=0)

    def test_convert_ffmpeg(self):
        missing = convert_audio("a.mp3", "a.wav", which=which_none)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["engine"], "none")
        self.assertIn("unavailable", missing["error"])

        calls = []

        def runner(cmd, input=None, timeout=60):
            calls.append(cmd)
            return FakeProc()

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as fh:
            path = fh.name
        try:
            result = convert_audio(path, "/tmp/out.wav",
                                   which=which_from({"ffmpeg": "/bin/ffmpeg"}),
                                   runner=runner)
        finally:
            os.unlink(path)
        self.assertTrue(result["ok"], result)
        self.assertIn("16000", calls[0])


class TestBargeInStateMachine(unittest.TestCase):
    def test_happy_path_cycle(self):
        s = VoiceSession()
        self.assertEqual(s.state, VoiceState.IDLE)
        s.start_listening()
        s.finish_listening()
        self.assertEqual(s.state, VoiceState.THINKING)
        s.start_speaking()
        s.finish_speaking()
        self.assertEqual(s.state, VoiceState.IDLE)
        self.assertEqual(len(s.history), 4)
        self.assertEqual(s.history[0]["from"], "idle")
        self.assertEqual(s.history[0]["to"], "listening")

    def test_invalid_transition_raises(self):
        s = VoiceSession()
        with self.assertRaises(InvalidTransition):
            s.finish_speaking()
        with self.assertRaises(InvalidTransition):
            s.finish_listening()
        s.start_listening()
        with self.assertRaises(InvalidTransition):
            s.start_speaking()  # listening se seedha speaking nahi

    def test_ruk_interrupts_speaking_immediately(self):
        s = VoiceSession()
        s.start_listening()
        s.finish_listening()
        s.start_speaking()
        result = s.handle_transcript("ruk")
        self.assertTrue(result["is_stop"])
        self.assertTrue(result["interrupted"])
        self.assertEqual(s.state, VoiceState.INTERRUPTED)
        self.assertEqual(result["previous_state"], "speaking")
        self.assertEqual(result["intent"]["intent"], "stop")
        self.assertEqual(s.interrupt_count, 1)

    def test_ruk_interrupts_thinking_and_listening(self):
        for setup in ("thinking", "listening"):
            with self.subTest(setup=setup):
                s = VoiceSession()
                s.start_listening()
                if setup == "thinking":
                    s.finish_listening()
                result = s.handle_transcript("Sarix, ruk jao!")
                self.assertTrue(result["interrupted"])
                self.assertEqual(s.state, VoiceState.INTERRUPTED)

    def test_ruk_in_idle_stays_idle_honest(self):
        s = VoiceSession()
        result = s.handle_transcript("ruk")
        self.assertTrue(result["is_stop"])
        self.assertFalse(result["interrupted"])  # pehle se ruka tha
        self.assertEqual(s.state, VoiceState.IDLE)
        self.assertFalse(s.interrupt())

    def test_new_speech_barges_in_while_speaking(self):
        s = VoiceSession()
        s.start_listening()
        s.finish_listening()
        s.start_speaking()
        result = s.handle_transcript("report file dhundho")
        self.assertTrue(result["interrupted"])
        self.assertEqual(s.state, VoiceState.INTERRUPTED)
        # naya hukm phir bhi intent ke saath milta hai
        self.assertEqual(result["intent"]["intent"], "file_find")
        # interrupted se seedha nayi listening shuru ho sakti hai
        s.start_listening()
        result = s.handle_transcript("files dikhao")
        self.assertEqual(s.state, VoiceState.THINKING)
        self.assertEqual(result["intent"]["intent"], "file_list")

    def test_interrupt_stops_tts_process(self):
        procs = []

        def popen(cmd):
            proc = FakePopen(cmd)
            procs.append(proc)
            return proc

        tts = TextToSpeech(which=which_from({"espeak": "/bin/espeak"}),
                           popen_factory=popen)
        s = VoiceSession(tts=tts)
        s.start_listening()
        s.finish_listening()
        s.start_speaking()
        tts.speak_async("bahut lamba jawab")
        s.handle_transcript("ruk")
        self.assertEqual(s.state, VoiceState.INTERRUPTED)
        self.assertTrue(procs[0].terminated)
        self.assertFalse(tts.is_speaking)

    def test_reset_from_interrupted(self):
        s = VoiceSession()
        s.start_listening()
        self.assertTrue(s.interrupt())
        s.reset()
        self.assertEqual(s.state, VoiceState.IDLE)
        s.reset()  # idle par no-op, error nahi
        self.assertEqual(s.state, VoiceState.IDLE)


class TestTranscriptPipeline(unittest.TestCase):
    def test_hinglish_intents(self):
        cases = [
            ("report file dhundho", "file_find"),
            ("mail draft karo rahul ko kal meeting hai", "mail_draft"),
            ("naam badlo purana.txt se naya.txt", "file_rename"),
            ("files dikhao", "file_list"),
            ("website se data nikalo https://example.com", "web_extract"),
            ("ruk jao", "stop"),
            ("kal mausam kaisa hoga", "unknown"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                result = transcript_to_intent(text)
                self.assertEqual(result["intent"]["intent"], expected)
                self.assertEqual(result["is_stop"], expected == "stop")
                self.assertEqual(
                    set(result["intent"]),
                    {"intent", "slots", "confidence", "raw"})

    def test_slots_survive_pipeline(self):
        result = transcript_to_intent("mail draft karo rahul ko kal meeting hai")
        self.assertEqual(result["intent"]["slots"]["to"], "rahul")
        self.assertEqual(result["intent"]["slots"]["body"], "kal meeting hai")

    def test_clean_transcript_artifacts(self):
        self.assertEqual(
            clean_transcript("[inaudible] um, report   file dhundho"),
            "report file dhundho")
        self.assertEqual(clean_transcript("  'files dikhao'  "),
                         "files dikhao")
        self.assertEqual(clean_transcript(""), "")
        result = transcript_to_intent("[noise] files dikhao")
        self.assertEqual(result["intent"]["intent"], "file_list")

    def test_stop_command_detection(self):
        for text in ("ruk", "Ruko!", "sarix ruk", "stop", "band karo",
                     "ruk, wo wala kaam mat karo", "रुक जाओ"):
            with self.subTest(text=text):
                self.assertTrue(is_stop_command(text))
        for text in ("rukna hai mujhe", "report dhundho", "", "band karo ye file"):
            with self.subTest(text=text):
                self.assertFalse(is_stop_command(text))


class TestSpeakableText(unittest.TestCase):
    def test_numbers_indian_system(self):
        self.assertEqual(number_to_hinglish(0), "shunya")
        self.assertEqual(number_to_hinglish(21), "ikkees")
        self.assertEqual(number_to_hinglish(99), "ninyaanve")
        self.assertEqual(number_to_hinglish(100), "ek sau")
        self.assertEqual(number_to_hinglish(1500), "ek hazaar paanch sau")
        self.assertEqual(number_to_hinglish(100000), "ek lakh")
        self.assertEqual(number_to_hinglish(10000000), "ek crore")
        self.assertEqual(
            number_to_hinglish(12345678),
            "ek crore teees lakh paintaalees hazaar chhah sau athhattar")
        self.assertEqual(number_to_hinglish(-5), "minus paanch")

    def test_currency_percent_decimal(self):
        self.assertEqual(speakable_text("₹1,500 ka bill"),
                         "ek hazaar paanch sau rupaye ka bill.")
        self.assertEqual(speakable_text("Rs. 500 do"),
                         "paanch sau rupaye do.")
        self.assertEqual(speakable_text("50% ho gaya"),
                         "pachaas pratishat ho gaya.")
        self.assertEqual(speakable_text("3.5 lakh"),
                         "teen dashamlav paanch lakh.")
        self.assertEqual(speakable_text("$20 mile"), "bees dollar mile.")

    def test_time_email_url_filename(self):
        self.assertEqual(speakable_text("kal 10:30 baje aana"),
                         "kal das bajkar tees minute aana.")
        self.assertEqual(speakable_text("10:00 baje"), "das baje.")
        self.assertEqual(speakable_text("rahul@example.com ko bhejo"),
                         "rahul at example dot com ko bhejo.")
        self.assertEqual(speakable_text("https://example.com/report kholo"),
                         "example dot com slash report kholo.")
        self.assertEqual(speakable_text("report.pdf kholo"),
                         "report dot pdf kholo.")

    def test_symbols_markdown_emoji(self):
        self.assertEqual(speakable_text("**Total** 2*3=6 hai"),
                         "Total do guna teen barabar chhah hai.")
        self.assertEqual(speakable_text("ram & shyam"), "ram aur shyam.")
        self.assertNotIn("🎉", speakable_text("badhaai 🎉 ho"))
        self.assertEqual(speakable_text(""), "")
        self.assertEqual(speakable_text("namaste!"), "namaste!")

    def test_phone_digits_and_devanagari_digits(self):
        self.assertEqual(
            speakable_text("phone 9876543210 hai"),
            "phone nau aath saat chhah paanch chaar teen do ek shunya hai.")
        self.assertEqual(speakable_text("२५ files"), "pachchees files.")
        self.assertEqual(speakable_text("1st prize"), "pehla prize.")
        self.assertEqual(speakable_text("version 5.1.0"),
                         "version paanch dot ek dot shunya.")


class TestVoiceEngine(unittest.TestCase):
    def test_status_honest_when_nothing_installed(self):
        engine = VoiceEngine(which=which_none)
        status = engine.status()
        self.assertEqual(status["name"], "Sarix")
        self.assertEqual(status["state"], "idle")
        self.assertFalse(status["stt"]["available"])
        self.assertFalse(status["tts"]["available"])
        self.assertFalse(status["recorder"]["available"])
        self.assertIn("typed-text", status["offline_fallback"])

    def test_listen_once_typed_fallback_to_intent(self):
        engine = VoiceEngine(which=which_none)
        result = engine.listen_once(typed_text="report file dhundho")
        self.assertTrue(result["ok"])
        self.assertEqual(result["heard"]["engine"], "text-fallback")
        self.assertEqual(result["intent"]["intent"], "file_find")
        self.assertEqual(result["state"], "thinking")

    def test_listen_once_failure_no_fake_intent(self):
        engine = VoiceEngine(which=which_none)
        result = engine.listen_once(audio_path="awaaz.wav")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["intent"])
        self.assertEqual(result["state"], "idle")
        self.assertIn("unavailable", result["heard"]["error"])

    def test_speak_response_unavailable_back_to_idle(self):
        engine = VoiceEngine(which=which_none)
        result = engine.speak_response("₹500 ka kaam ho gaya")
        self.assertFalse(result["ok"])
        self.assertEqual(result["fallback"], "text-display")
        self.assertIn("paanch sau rupaye", result["spoken_text"])
        self.assertEqual(result["state"], "idle")
        self.assertEqual(engine.session.state, VoiceState.IDLE)

    def test_full_turn_and_barge_in(self):
        calls = []

        def runner(cmd, input=None, timeout=60):
            calls.append(cmd)
            return FakeProc()

        engine = VoiceEngine(which=which_from({"espeak": "/bin/espeak"}),
                             runner=runner)
        heard = engine.listen_once(typed_text="files dikhao")
        self.assertEqual(heard["state"], "thinking")
        spoken = engine.speak_response("paanch files mili")
        self.assertTrue(spoken["ok"])
        self.assertTrue(spoken["played"])
        self.assertEqual(spoken["state"], "idle")

        # bolte hue ruk: state interrupted, phir bolna mana jab tak reset na ho
        engine.session.start_listening()
        engine.session.finish_listening()
        engine.session.start_speaking()
        result = engine.handle_transcript("ruk")
        self.assertTrue(result["interrupted"])
        refused = engine.speak_response("aur suno")
        self.assertFalse(refused["ok"])
        self.assertIn("interrupted", refused["error"])
        engine.session.reset()
        self.assertTrue(engine.speak_response("theek hai")["ok"])


if __name__ == "__main__":
    unittest.main()
