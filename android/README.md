# Sarix Android Companion (native, Kotlin)

Naam spelling: **Sarix** (sirf pehla letter capital). Brand: OpenSarix.

Phone Sarix ka **remote** hai, operator nahi. Yeh app computer par chalte
`sarix/companion.py` server se HTTP par baat karti hai aur chaar cheezein
karti hai — **approval card approve/reject, kill switch, voice-text
command, status**. App khud koi action execute nahi karti: faisla server
par record hota hai, asli kaam core policy dobara check karke karta hai.
Ek hi exception hai — "ruk / band karo" command aur SAB ROKO button kill
switch trip karte hain, kyunki rukna hamesha safe hai.

## Sachhi haalat (pehle yeh padho)

- **Yeh code compile ya test NAHI hua hai.** Jis machine par yeh likha
  gaya wahan Java, Kotlin compiler, Gradle aur Android SDK hai hi nahi,
  isiliye APK bana hi nahi aur asli phone par kuch chala bhi nahi.
  Pehla kaam Android Studio me kholkar build karna aur jo error aaye woh
  theek karna hai — error aana mumkin hai, yeh "ready" daava nahi hai.
- Gradle wrapper ki sirf `gradle/wrapper/gradle-wrapper.properties` hai;
  `gradlew` script aur `gradle-wrapper.jar` nahi hain (binary haath se
  nahi banaya gaya). Android Studio project kholte hi wrapper bana dega,
  ya system Gradle ho to `gradle wrapper` chala lo.
- Release signing config nahi hai, icon sada placeholder hai
  (`assets/logo-mark.svg` se asli icon baki hai), Play Store par kuch
  gaya nahi hai.
- Push notification, biometric approve, QR pairing — **nahi** hai.
  Approval har 5 second polling se aata hai, sirf app khula ho tab.
- Aaj ka chalta hua raasta web companion hai (`ui/companion.html`);
  design aur policy ki poori baat `docs/ANDROID-COMPANION.md` me hai.

## Kya hai andar

| File | Kaam |
|---|---|
| `app/src/main/java/ai/opensarix/companion/MainActivity.kt` | Poori UI (code se bani, layout XML nahi): pairing, status, kill switch, approval card, voice-text |
| `app/src/main/java/ai/opensarix/companion/CompanionApi.kt` | `companion.py` API ka client (`HttpURLConnection` + `org.json`) |
| `app/src/main/java/ai/opensarix/companion/SecureTokenStore.kt` | Token AES-256-GCM + AndroidKeyStore se band karke rakhta hai |
| `app/src/main/AndroidManifest.xml` | Sirf `INTERNET` permission; AccessibilityService/mic/SMS/location kuch nahi |
| `app/build.gradle.kts` | compileSdk/targetSdk 35, minSdk 26, **koi external dependency nahi** |
| `build.gradle.kts` | AGP 8.7.3, Kotlin 2.0.21 (Gradle 8.9+, JDK 17 chahiye) |

Dependency zero jaan-bujh kar hai: UI Android framework se, HTTP
`HttpURLConnection` se, JSON Android ke built-in `org.json` se, voice
system ke `RecognizerIntent` se (isiliye `RECORD_AUDIO` permission bhi
nahi chahiye).

## API jo app use karti hai (sab token ke peeche)

Token har request me `Authorization: Bearer <token>` header se jata hai —
URL/query me kabhi nahi (server query token support hi nahi karta).

| Route | App me kahan |
|---|---|
| `GET /api/status` | Status card: kill switch, pending count, audit verify, LAN warning |
| `GET /api/approvals` | Pending approval card ki list (5 second polling) |
| `POST /api/approvals/<id>/approve` · `/reject` | Card ke button, confirm dialog ke baad; doosri baar faisla par server 409 deta hai |
| `POST /api/killswitch/trip` | SAB ROKO button — bina confirm, turant |
| `POST /api/killswitch/reset` | Reset button (sirf tripped ho tab dikhta hai), confirm ke baad `{"confirm": true}` |
| `POST /api/command` | Voice-text command → intent/confidence/slots; `executed` hamesha false |

## Chalao (build hone ke baad)

```bash
# Computer par, repo ke root se:
python3 -m sarix.companion --init-token-file ~/.sarix/companion-token
python3 -m sarix.companion --host 0.0.0.0 --allow-lan
```

Phir Android Studio me `android/` folder kholo, phone par run karo, app
me server URL `http://<computer-ka-LAN-IP>:8766` aur token file wala
token type karke "Save karke connect karo" dabao. Token saved rehta hai
(encrypted), dobara type nahi karna padta; "Saved token bhool jao" se
hata sakte ho.

## Security seema (sach, chhupaya nahi)

- **Plain HTTP:** companion server LAN par HTTP hai, isiliye
  `network_security_config.xml` me cleartext khula hai (Android private
  IP range ko wildcard se allow nahi kar sakta). Token aur approval
  traffic usi Wi-Fi par padha ja sakta hai. Sirf apne bharose wale ghar
  ke network par use karo — public Wi-Fi, port-forward, internet par
  **kabhi nahi**. Behtar: Tailscale/VPN ya HTTPS reverse proxy, tab
  server URL `https://` wala do.
- **Token:** phone par AndroidKeyStore ki chaabi se encrypted rakha jata
  hai, backup band hai (`allowBackup="false"`). Phir bhi phone unlock
  karke app kholne wala approve/kill kar sakta hai — phone chori ho to
  computer par token badal do, purana bekaar ho jayega.
- **Mic:** awaaz system ke voice-input service tak jati hai (jaise
  Google ke server). Private baat type karo. Bola hua text pehle box me
  aata hai; bhejna khud dabana padta hai, auto-send nahi hai.
- **Approval:** app sirf faisla bhejti hai. Execution core ka kaam hai,
  policy dobara check karke; khaaskar payment (T4) approval ke baad bhi
  asal payment rail ka apna confirm rahega.
- **Play policy:** is app me AccessibilityService nahi hai aur hoga bhi
  nahi — dusri apps chalane wala operator alag sideload-only build ki
  baat hai (`docs/ANDROID-COMPANION.md`). Dono ko ek APK me chhupakar
  milana kabhi nahi.
