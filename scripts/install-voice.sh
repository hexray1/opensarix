#!/bin/sh
# Sarix voice LIVE install — user-space only, sudo kabhi nahi.
#
# 26 Dec 2026 ko is machine (Ubuntu 24.04, x86_64, ~0.97 GiB RAM
# available) par yehi raasta asli chala aur test hua:
#   TTS: Piper binary tarball (26.5 MB) + Hindi voice
#        hi_IN-pratham-medium (63.5 MB)
#   STT: Vosk small-Hindi model (44.5 MB zip) + vosk wheel (7.2 MB)
#        user-space venv me (deps ke saath ~10 MB aur)
#   Kul download ~145 MB. Disk par kul ~223 MB.
# Bina install wala fallback pehle se hai: ffmpeg ka flite filter
# (English TTS) — sarix.voice_live use khud dhoondh leta hai.
#
# Seema sach:
# - Whisper yahan install NAHI hota. openai-whisper torch ke saath
#   2 GB+ download aur bhaari RAM hai — is machine ke liye mana.
#   whisper.cpp ka raasta neeche --whisper me hai par UNTESTED hai
#   (source build + ggml-tiny model 77.7 MB).
# - espeak-ng standalone binary is raaste se nahi aata (apt lists
#   khaali thi, sudo mana hai). Piper bundle me sirf libespeak-ng
#   phonemizer hai. System par espeak-ng pehle se ho to voice_live
#   use piper ke baad fallback ke roop me use karega.
# - Mic/speaker is script se nahi banta; VM par /dev/snd hai hi nahi.
#   Voice file-based hai: speak-to-file + transcribe-file.
#
# Use:  sh scripts/install-voice.sh [--whisper]
set -eu

VOICE_HOME="${SARIX_VOICE_HOME:-$HOME/.local/share/sarix-voice}"
mkdir -p "$VOICE_HOME/voices" "$VOICE_HOME/models" "$HOME/.local/bin"
cd "$VOICE_HOME"
echo "Sarix voice home: $VOICE_HOME"

# --- TTS: Piper binary (26.5 MB) -------------------------------------------
if [ -x "$VOICE_HOME/piper/piper" ]; then
    echo "piper pehle se hai, skip"
else
    curl -fL -o piper.tar.gz \
        https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_x86_64.tar.gz
    tar xzf piper.tar.gz
    rm piper.tar.gz
fi
ln -sf "$VOICE_HOME/piper/piper" "$HOME/.local/bin/piper"

# --- TTS voice: Hindi hi_IN-pratham-medium (63.5 MB + 5 KB json) -----------
if [ -f "$VOICE_HOME/voices/hi_IN-pratham-medium.onnx" ]; then
    echo "Hindi voice pehle se hai, skip"
else
    curl -fL -o voices/hi_IN-pratham-medium.onnx \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx
    curl -fL -o voices/hi_IN-pratham-medium.onnx.json \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx.json
fi

# --- STT model: Vosk small-Hindi (44.5 MB zip, khulne par ~79 MB) ----------
if [ -d "$VOICE_HOME/models/vosk-model-small-hi-0.22" ]; then
    echo "vosk Hindi model pehle se hai, skip"
else
    curl -fL -o models/vosk-hi.zip \
        https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip
    python3 -c "import zipfile; zipfile.ZipFile('models/vosk-hi.zip').extractall('models')"
    rm models/vosk-hi.zip
fi

# --- STT engine: vosk wheel (7.2 MB) user-space venv me --------------------
# pip --user PEP 668 se band ho sakta hai; uv venv sabse saaf raasta hai.
if [ -x "$VOICE_HOME/venv/bin/python" ] && \
   "$VOICE_HOME/venv/bin/python" -c "import vosk" 2>/dev/null; then
    echo "vosk venv pehle se hai, skip"
elif command -v uv >/dev/null 2>&1 || [ -x "$HOME/.local/bin/uv" ]; then
    UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
    [ -x "$VOICE_HOME/venv/bin/python" ] || "$UV" venv "$VOICE_HOME/venv" --python 3.12
    "$UV" pip install --python "$VOICE_HOME/venv/bin/python" vosk
else
    python3 -m venv "$VOICE_HOME/venv"
    "$VOICE_HOME/venv/bin/pip" install vosk
fi

# --- Optional: whisper.cpp (UNTESTED — build + 77.7 MB tiny model) ---------
if [ "${1:-}" = "--whisper" ]; then
    echo "whisper.cpp raasta UNTESTED hai; build me RAM/CPU lagega"
    if [ ! -x "$VOICE_HOME/whisper.cpp/build/bin/whisper-cli" ]; then
        git clone --depth 1 https://github.com/ggml-org/whisper.cpp \
            "$VOICE_HOME/whisper.cpp"
        cmake -S "$VOICE_HOME/whisper.cpp" -B "$VOICE_HOME/whisper.cpp/build" \
            -DCMAKE_BUILD_TYPE=Release
        cmake --build "$VOICE_HOME/whisper.cpp/build" -j2 --target whisper-cli
    fi
    if [ ! -f "$VOICE_HOME/models/ggml-tiny.bin" ]; then
        curl -fL -o models/ggml-tiny.bin \
            https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin
    fi
    ln -sf "$VOICE_HOME/whisper.cpp/build/bin/whisper-cli" \
        "$HOME/.local/bin/whisper-cli"
    echo "chalane se pehle: export SARIX_WHISPER_MODEL=$VOICE_HOME/models/ggml-tiny.bin"
fi

echo ""
echo "Ho gaya. Jaanch (repo root se):"
echo "  python3 -m sarix.voice_live status"
echo "  python3 -m sarix.voice_live speak 'नमस्ते, मैं सारिक्स हूँ।' /tmp/sarix.wav"
echo "  python3 -m sarix.voice_live transcribe /tmp/sarix.wav"
echo "Note: ~/.local/bin PATH me na ho to bhi voice_live voice-home se"
echo "seedha dhoondh leta hai."
