# Sarix — Demo Script (60s) + Replay Clip Storyboard (15s)

> **Status:** Taiyaari script. Video abhi bana nahi, post to bilkul nahi —
> banana/post karna Sir ki alag haan par.
> **Hook (Hinglish):** **"Bolte hi ho gaya"** — par permission, proof aur
> kill switch ke saath. Hook ke saath ye dusri line hamesha rahegi, warna
> hook jhootha vaada ban jata hai.
> **Sachhe number jo screen par dikh sakte hain:** Wave 2 verified
> (26 Dec 2026) — 472 test pass, 2 skip; benchmark 125/125.
> Wave 3 number (leader verified): `771 pass, 1 skip (772 ran)`,
> `171/171 pass`. Number leader-verified hai.

## Demo ke niyam (pehle ye, phir script)

1. **Asal terminal, asal command.** Koi mockup, koi fake output, koi
   chhupaya hua speed-up nahi. Command slow hai to wahi dikhega; cut
   lage to caption me "cut" likha hoga.
2. **Sirf sandbox folder.** Demo files pehle se taiyaar test files hongi
   (`report.txt`, `purana.txt` jaisi). Personal file, asal mail, asal
   naam-pata screen par kabhi nahi.
3. **Jo nahi chalta, wo demo me nahi.** Voice, Windows/macOS/Android,
   desktop clicking — jab tak asli verified nahi, video me dikhana to
   door, ishara bhi nahi. Neeche ka script sirf aaj chalne wali cheezon
   par hai (CLI, sandbox, policy, audit, kill switch, bench).
4. **Approval wala pal zaroor dikhe.** Send/delete par Sarix rukta hai —
   yahi Sarix ka sabse mazboot point hai, chhupana nahi hai.
5. **Number wahi jo repo me hai.** Screen par bench/test number aaye to
   asal run ka output ho, caption me date ke saath.

## Taiyaari (shoot se pehle, 2 minute)

```bash
cd sarix
mkdir -p sandbox
printf 'Q4 report draft\n' > sandbox/report.txt
printf 'purani file\n'    > sandbox/purana.txt
python3 -m sarix.cli --help   # ek baar chala kar dekho, sab theek hai
```

Terminal font bada rakho (phone par padha jaye), dark background,
notification band. Ek rehearsal take pehle — galti ho to script nahi,
take badlo.

---

## 60-second demo script

| Time | Screen par | Bolna / caption |
|------|-----------|-----------------|
| 0–5s | Kaala screen, bada text: **"Bolte hi ho gaya?"** phir neeche chhota: "Sarix — Rule Every Screen 👑" | "Bolte hi ho gaya — par bina permission ke nahi. Ye hai Sarix." |
| 5–15s | Terminal. Type karo: `python3 -m sarix.cli do "report file dhundho" --dry-run` — plan + policy tier (T0) dikhe | "Pehle plan. Har step policy se check hota hai. Dry-run me kuch badalta nahi." |
| 15–25s | Wahi command bina `--dry-run`: `python3 -m sarix.cli do "report file dhundho"` — file mili, audit entry bani | "Ab asal kaam — sandbox ke andar, aur har step audit log me. Receipts hamesha." |
| 25–38s | `python3 -m sarix.cli do "naam badlo purana.txt se naya.txt"` chale; phir mail wala: `python3 -m sarix.cli do "mail draft karo dost@example.com ko subject: Hello"` — draft bane, send par approval maange | "Rename reversible hai, auto ho gaya. Par mail bhejna? Draft banega, send tumhari approval ke bina kabhi nahi. Model propose karta hai, policy decide karti hai." |
| 38–48s | `python3 -m sarix.cli do "ruk jao"` — kill switch trip dikhe. Phir overlay UI (`ui/overlay.html`) ka kill-switch button ek jhalak | "Aur 'ruk' bolte hi sab band. Kill switch hamesha tumhare haath me." |
| 48–57s | `python3 -m sarix.bench2` ka asal output — 125/125 line par zoom. Caption: "Wave 2, 26 Dec 2026 — khud chala kar dekho" | "Number bhi receipts ke saath: benchmark 125 by 125, 472 test pass. Khud chala kar verify karo." |
| 57–60s | End card: "Sarix — Sovereign Screen Operator. Apache-2.0. `[REPO-URL]`" + chhoti line: "Alpha hai — jo nahi chalta, README me saaf likha hai." | "Bolte hi ho gaya — permission, proof, kill switch ke saath." |

**Bolne ka andaaz:** Hinglish, seedha, bina chillaye. "Quantum" / "ASI"
shabd video me claim ke roop me bilkul nahi. "Sabse best / sabse tez"
jaisa daava nahi — tulna ki hi nahi hai.

**Caption/subtitle:** Har boli line ka caption (mute par dekhne wale
zyada hain). Command caption me bhi likho taaki log khud try kar saken.

---

## 15-second replay clip storyboard

Ye clip bench ke asal **replay export** se banta hai — animation haath se
nahi banani, asal run ka timeline hi clip hai:

```bash
python3 -m sarix.bench2 --export /tmp/sarix-replay
# /tmp/sarix-replay/replay.html kholo — step-by-step player, timer ke saath
```

| Time | Frame | Caption (bada, phone-readable) |
|------|-------|-------------------------------|
| 0–3s | Replay player khula, pehla task pending. Upar hook text | **"Bolte hi ho gaya"** |
| 3–9s | Tasks ek-ek karke pass hote hue (asal timeline, asal timer). Beech me ek policy-block wala task rukta dikhe | "Har step: plan → policy → kaam → audit" |
| 9–12s | Aakhri task pass, counter pura: asal output ka number (Wave 2: 125/125) | "125/125 — Wave 2, 26 Dec 2026" |
| 12–15s | End card: naam + hook ki dusri line + `[REPO-URL]` | "Permission. Proof. Kill switch. — Sarix" |

Niyam is clip par bhi wahi: timer asal run ka ho; clip chhota karne ke
liye speed badhani pade to caption me "2x speed" saaf likho. Fail wala
task kabhi kaat kar chhupana nahi — fail ho to pehle fix, phir shoot.

## Shoot ke baad checklist

- [ ] Har command asal me chala tha, output kata/chhupaya nahi gaya
- [ ] Screen par koi personal file/mail/naam nahi aaya
- [ ] Number caption me date ke saath hai, placeholder bhara hai ya
      Wave 2 number hi bola gaya hai
- [ ] Hook ke saath "permission, proof, kill switch" line hai
- [ ] Video post karne se pehle Sir ki haan (ye script haan nahi hai)

---

*Lane 12, Wave 3 taiyaari. Script hai — video bana/post nahi hua.*
