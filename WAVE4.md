# Sarix Wave 4 — taiyaar list (24h cycle, agli baari turant)
Wave 3 verified 26 Dec 2026: 771 test pass, 1 skip, bench 171/171. Hindi voice (Piper TTS + Vosk STT) aur Hindi+English OCR (tesseract 5.3.4) asli live is VM par.
1. Asli machine test kit chalao: Windows UIA + macOS AX + Android phone (docs/MACHINE-TEST-KIT.md ek command), label tabhi badle jab critical probe sab pass.
2. Voice live mic: Sir ke phone/PC par mic+speaker, wake-word, streaming STT, Roman Hinglish uchchaaran sudhaar.
3. CDP asli Chrome: docs/CDP-DEEP.md manual checklist pass karo, screenshot/PDF/network asli page par.
4. SQLCipher/AES-GCM vetted encryption (dependency approval par), memory.py SQLite plain se encrypted.
5. Model live: key milte hi `python3 -m sarix.model_live verify` ek chhoti call, cost/latency asli number README me.
6. Mail live: OAuth consent/refresh flow + pehla asli send Sir ki approval se.
7. Tauri asli build Rust+WebKitGTK machine par (scripts/build-desktop.sh check se shuru), approval channel core me.
8. OCR deskew/rotation (osd pack pipeline me), PNG/JPEG preprocessing, screenshot X11/Wayland live.
9. Skills: Tally live import test company me, marketplace remote registry design, paid skills baad me.
10. Benchmark dusre agent head-to-head wahi 171 task par, compare report public.
11. Naam faisla Sir ka: Option B salah (brand rakho + getsarix/sarix-operator pattern) + India trademark Class 9/42 professional jaanch publish se pehle.
12. Publish Sir ki alag haan par hi: GitHub repo, CI, release v0.1.0, Show HN/Product Hunt launch pack se.
