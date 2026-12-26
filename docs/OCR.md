# Sarix OCR — Hindi + English, bina sudo (Wave 3, Lane 8)

Sach pehle: OCR sirf asli `tesseract` binary se hota hai. Binary ya
language pack na ho to `ok=False`, khaali text aur install raasta
milta hai — jhootha OCR text kabhi nahi banta. Sarix khud kabhi
install ya sudo nahi chalata.

## 26 Dec 2026 ko is VM par jo sach me hua

- `which tesseract` → nahi mila. System par installed nahi tha.
- User-space raasta chala: apt list/cache temp folder me, package
  **download-only** (install nahi, sudo nahi), phir `dpkg-deb -x`
  se extract `~/.local/opt/sarix-tesseract/` me.
  - 7 package: `tesseract-ocr`, `tesseract-ocr-eng`,
    `tesseract-ocr-hin`, `tesseract-ocr-osd`, `libtesseract5`,
    `liblept5`, `libgif7`
  - Download: **9,336 kB** · extract ke baad: **~23 MB**
  - Version: **tesseract 5.3.4** (leptonica-1.82.0)
  - Languages: **eng, hin, osd**
- Yahi kaam ek command me: `scripts/install-ocr.sh`
  (pehle se ho to sirf verify karke ruk jata hai).
- `sarix/ocr_live.py` ka `find_tesseract()` is prefix ko khud
  dhoondhta hai aur subprocess ke liye `LD_LIBRARY_PATH` +
  `TESSDATA_PREFIX` khud set karta hai. PATH par tesseract ho to
  wahi pehle use hota hai; `SARIX_TESSERACT=/path` se zabardasti
  ek binary, `SARIX_TESSERACT=''` se OCR band (test ke liye).

### Ek bada naap: OMP_THREAD_LIMIT=1

Shared/chhoti CPU par tesseract ke OpenMP thread aapas me takra kar
OCR ko bahut dheema kar dete hain. Is VM par naapa gaya:

| Setting | Ek OCR ka samay |
|---|---|
| default (thread limit nahi) | ~15–20 s |
| `OMP_THREAD_LIMIT=1` | ~0.1 s (poora test suite 29 test, ~5 s) |

Isliye `ocr_live` har subprocess me `OMP_THREAD_LIMIT=1` default
set karta hai (caller ne pehle se set kiya ho to wahi rehta hai).

## Asli Hindi+English test (stdlib image par)

Test image kisi package se nahi banti: `render_sample_image()`
5x7 bitmap font se English (`HELLO SARIX / 12345`) aur ek
Devanagari bitmap strip (`नमस्ते भारत`, 265x52; Noto Sans
Devanagari Bold — OFL font — se ek baar capture kiya fixture)
draw karta hai. Image 422x204, syahi 30, background 235.

1% salt-and-pepper noise ke saath, preprocessing ke baad asli
result (`lang="hin+eng"`, psm 6):

```
नमस्ते भारत
HELLO SARIX
2345
```

Hindi aur English dono sahi. Ek seema saaf dikhi: `12345` ka `1`
bitmap font me patla hai, tesseract use chhod deta hai (`2345`
padha). Ye chhupaya nahi gaya — test sirf Hindi + `HELLO SARIX`
ka daava karta hai.

Tulna ke liye wahi noise wali image **bina preprocessing** ke:
`नमस्ते भारत / HELLO SARI* / T27345` — preprocessing ne English
aur number dono sudhaare.

## Preprocessing pipeline (`preprocess_live`)

Parse (Netpbm) → grayscale → percentile contrast stretch →
(noise ho tabhi) 3x3 median → Otsu binarize → speckle saaf →
upscale → safed border. Har stage ke pixel stats report me aate
hain. 1% noise wali test image par asli number:

| Stage | Size | Mean | Stdev | Min–Max | Unique | Black ratio |
|---|---|---|---|---|---|---|
| grayscale | 422x204 | 204.28 | 73.56 | 0–255 | 4 | 0.1496 |
| contrast_percentile | 422x204 | 216.85 | 90.95 | 0–255 | 2 | 0.1496 |
| median_denoise | 422x204 | 218.14 | 89.67 | 0–255 | 2 | 0.1445 |
| otsu_binarize | 422x204 | 218.14 | 89.67 | 0–255 | 2 | 0.1445 |
| upscale_1x | 422x204 | 218.14 | 89.67 | 0–255 | 2 | 0.1445 |
| border | 446x228 | 223.79 | 83.57 | 0–255 | 2 | 0.1224 |

- Akele noise pixel: **350** mile (ratio 0.0041), isliye median
  chala aur **709 pixel** badle. Saaf image par isolated = 0,
  median **nahi** chalta (patle stroke bigadne ka khatra).
- Otsu threshold 0 aaya kyunki contrast ke baad image me sirf
  0 aur 255 bache the — do-rang image par yahi sahi hai
  (0 = kaala, baaki safed).
- Percentile stretch (1%–99%) Wave 2 ke min-max stretch se behtar
  hai: ek outlier pixel poora range nahi khaata.

### Upscale ka naap — hamesha fayda nahi

| Image | 1x | 2x | 3x |
|---|---|---|---|
| Sample (422x204) | `HELLO SARIX` | `HELLU SHRI` | `HELLU 'SARI 7` |
| Hindi strip (265x52) | `नमस्ते भारत` | `नमस्ते भारत` | `नमस्ते भारत` |
| English chhota (211x37) | `HELLO SARIX` | `HELLO SAR IX` | `HELLO SHRIX` |
| English bahut chhota (142x26) | `HELLO SARIX` | `HELLO SARIX` | `HELLO SAR IX` |

Isliye `scale="auto"` (default) sirf height ≤ 40 wali image ko
2x karta hai, warna 1x. `scale=2` dekar zabardasti upscale ho
sakta hai; report me `scale_used` hamesha aata hai. Dhyaan rahe:
ye naap bitmap-font test image ka hai; asli anti-aliased chhote
screenshot text par upscale ka asar alag ho sakta hai — isliye
factor caller ke haath me bhi hai.

## Install raaste (sab OS)

User-space (Debian/Ubuntu, bina sudo) — pehle ye try karo:

```sh
scripts/install-ocr.sh
# jagah badalni ho to: SARIX_OCR_PREFIX=/path scripts/install-ocr.sh
```

System install (sudo tumhara apna faisla, Sarix nahi chalata):

```sh
sudo apt install tesseract-ocr tesseract-ocr-hin   # Debian/Ubuntu
sudo dnf install tesseract tesseract-langpack-hin  # Fedora
sudo pacman -S tesseract tesseract-data-hin        # Arch
brew install tesseract tesseract-lang              # macOS
```

Jaanch: `tesseract --list-langs` me `eng` aur `hin` dikhne
chahiye. Sirf `eng` ho to Hindi OCR chalega hi nahi —
`run_ocr_bytes` ghayab language ka naam lekar saaf mana karta hai.

## Seema (sach)

- Preprocessing sirf Netpbm (PGM/PPM/PBM) input par hai; stdlib
  PNG/JPEG decode nahi karta. PNG/JPEG seedha tesseract ko jata
  hai (wo khud decode karta hai) aur report me
  `preprocessed=False` + wajah saaf aati hai.
- Bitmap font sirf bade English akshar (A-Z, 0-9, kuch nishaan)
  draw karta hai; ye test fixture hai, general text renderer nahi.
- Devanagari strip ek hi vaakya (`नमस्ते भारत`) ka fixture hai;
  Hindi OCR ki asal jaanch asli screenshot/document par hi hogi.
- User-space prefix home ke andar hai (`~/.local/...`), isliye VM
  badalne par bhi rehta hai; `/tmp` ka apt cache nahi rehta, uski
  zaroorat bhi nahi.
- Deskew/rotation sudhaar abhi nahi hai; tedhi photo par OCR
  kamzor padega. `osd` pack installed hai, chaaho to psm 0/1 se
  orientation jaanch sakte ho — pipeline me joda nahi gaya hai.
