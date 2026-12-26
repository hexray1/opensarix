# Sarix Voice LIVE — asli raasta (Wave 3, Lane 2)

26 Dec 2026 ko is machine par jo asli chala, wahi yahan likha hai.
Jo nahi chala, uski seema bhi saaf likhi hai. Code: `sarix/voice_live.py`,
install: `scripts/install-voice.sh`, tests: `tests/test_voice_live.py`.
Wave 2 ka `sarix/voice.py` (interface + barge-in state machine + Hinglish
safai) waisa ka waisa hai; ye module uske upar asli engine jodta hai.

## Machine ki haalat (jaanch ke samay)

- Ubuntu 24.04.5, x86_64, Python 3.12.3
- RAM: 7.8 GiB kul, **available ~975 MiB**, free 165 MiB — bhaari model mana
- Pehle se maujood voice tool: **sirf ffmpeg** (9.1)
  (`espeak`, `espeak-ng`, `piper`, `whisper`, `sox`, `arecord`, `aplay`
  — kuch nahi tha; pip me bhi voice ka kuch nahi)
- **Mic/speaker hai hi nahi**: `/dev/snd` absent. Isliye voice
  file-based hai — speak-to-file aur transcribe-file. Live mic,
  wake-word aur streaming STT asli machine (Sir ka phone/PC) par hi
  test honge; yahan unka daava nahi hai.

## Jo asli chala (number ke saath)

### 1. TTS bina install — ffmpeg flite

ffmpeg ke andar `flite` filter pehle se tha (voices: awb, kal, kal16,
rms, slt — sab English). Roman Hinglish text se WAV bana:

- 147,278 bytes, 4.60 s, 16000 Hz mono, max amplitude 19,833
- Ye `voice_live` ka aakhri TTS fallback hai (`ffmpeg-flite` engine)

### 2. TTS asli Hindi — Piper (user-space install)

- Piper binary tarball 26.5 MB + Hindi voice `hi_IN-pratham-medium`
  63.5 MB, `~/.local/share/sarix-voice/` me, sudo nahi
- Devanagari "नमस्ते, मैं सारिक्स हूँ। पाँच सौ रुपये का काम हो गया है।"
  se WAV: **189,204 bytes, 4.29 s, 22050 Hz mono**
- **Seema**: real-time factor **1.54** — shared CPU par awaaz banne me
  bolne se zyada time laga (infer 5.99 s / audio 3.89 s). Tez machine
  par ye theek hoga, yahan dheema hai, sach yahi hai.
- Piper bundle me `libespeak-ng` phonemizer hai, par standalone
  `espeak-ng` binary nahi (bundle wali `espeak-ng` file 32 KB data
  file hai, executable nahi).

### 3. STT asli Hindi — Vosk small-Hindi (user-space install)

- Model zip 44.5 MB (khulne par ~79 MB) + vosk wheel 7.2 MB,
  `~/.local/share/sarix-voice/venv` me
- Piper ki Hindi WAV (ffmpeg se 16 kHz mono karke) suni:
  - Asli text: "नमस्ते, मैं सारिक्स हूँ। पाँच सौ रुपये का काम हो गया है।"
  - Vosk suna: **"नमस्ते मैं सारिक सौ पाँच सौ रुपये का काम हो गया है"**
  - Matlab: "सारिक्स हूँ" galat suna ("सारिक सौ"), baaki poora sahi.
    Chhota model hai — naam/ajnabee shabd par galti hogi.
- Model load 2.61 s, kul 5.13 s (4.29 s audio ke liye)

### Kul download / disk

Download ~145 MB (piper 26.5 + voice 63.5 + vosk model 44.5 + wheel
7.2 + deps ~3). Disk par `~/.local/share/sarix-voice/` kul ~223 MB
(piper 52 + voices 61 + models 79 + venv 31).

## Jo nahi chala / seema

| Cheez | Haalat |
|---|---|
| Whisper (openai) | Install nahi — torch ke saath 2 GB+, RAM/download seema ke bahar |
| whisper.cpp | Install nahi — `install-voice.sh --whisper` me raasta hai (build + ggml-tiny 77.7 MB), **untested** |
| espeak-ng standalone | Binary nahi mila — apt package lists khaali (`apt-get download` par "Unable to locate package"), sudo mana. System par pehle se ho to fallback banega |
| Live mic / speaker | VM par `/dev/snd` hi nahi — file-based hi test hua |
| Wake-word / streaming STT | Nahi bana — mic ke bina test nahi ho sakta |
| Roman Hinglish TTS | Piper Hindi voice Devanagari ke liye hai; roman text par `speakable_text` safai ke baad bhi uchchaaran angrezi-jaisa hoga. Devanagari do to sahi Hindi |
| English STT | Sirf Hindi model install hai; English audio par Hindi model garbar karega. English chahiye to vosk-model-small-en-us alag se (40 MB) |
| Playback | `played` hamesha False — file banti hai, bajti nahi (speaker nahi) |

## Use

```sh
sh scripts/install-voice.sh          # ek baar, user-space
python3 -m sarix.voice_live status
python3 -m sarix.voice_live speak 'नमस्ते, मैं सारिक्स हूँ।' /tmp/sarix.wav
python3 -m sarix.voice_live transcribe /tmp/sarix.wav
```

Code se:

```python
from sarix.voice_live import LiveVoice

voice = LiveVoice()                       # detection khud
voice.status()                            # engine + seema labelled
voice.speak_to_file("नमस्ते, मैं सारिक्स हूँ।", "jawab.wav")
voice.transcribe_file("jawab.wav")        # {'ok': True, 'text': 'नमस्ते ...'}
voice.speak_response_async("lamba jawab...", "jawab.wav")
voice.handle_transcript("ruk")            # barge-in: process band + interrupted
```

Engine kram — TTS: piper > espeak-ng > espeak > ffmpeg-flite > none
(sachha error + text-display fallback). STT: vosk > whisper-cli
(`SARIX_WHISPER_MODEL` chahiye) > none (sachha error + typed fallback).
Detection PATH par bharosa nahi karta: `SARIX_VOICE_HOME` >
`~/.local/share/sarix-voice` aur `~/.local/bin` seedha dekhe jate hain
(is machine par `~/.local/bin` PATH me nahi tha).

Har WAV `wav_info` se verify hoti hai (bytes/duration/rate/max
amplitude); khaali/sannata file par `ok=False` — "awaaz bani" ka
jhootha claim kabhi nahi. Transcript ghada kabhi nahi jata; khaali
transcript par wajah labelled milti hai.

## Tests

```sh
python3 -m unittest tests.test_voice_live -v
SARIX_VOICE_LIVE_TEST=1 python3 -m unittest tests.test_voice_live -v
```

Dusra wala asli piper->vosk round-trip chalata hai (shared CPU par
~30 s lag sakta hai), isliye default suite me skip rehta hai.
