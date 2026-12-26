# Sarix Model Live — doctor + ek tiny asli call (Wave 3, Lane 5)

## Sach abhi (26 Dec 2026)

**Key pending.** Is machine ke environment me koi provider key set nahi hai —
sirf present/absent check hua, value kabhi padhi/print nahi hui:

| Env var | Provider | Status |
|---|---|---|
| `NVIDIA_API_KEY` | nvidia | absent |
| `GEMINI_API_KEY` | gemini | absent |
| `OPENAI_API_KEY` | openai | absent |
| `OPENROUTER_API_KEY` | openrouter | absent |
| `OLLAMA_HOST` | ollama (local) | absent |

Isliye **koi live call nahi hua, koi cost/latency number asli nahi hai** —
neeche ke number sirf worst-case estimate hain. Pura raasta fake-opener
tests se verified hai (`tests/test_model_live.py`, 24 test), taaki key
aate hi **ek command** me asli number mile.

## Key aate hi: ek command

```bash
cd ~/workspace/sarix
export NVIDIA_API_KEY=...        # ya GEMINI_API_KEY / OPENAI_API_KEY /
                                 # OPENROUTER_API_KEY / OLLAMA_HOST=localhost:11434
python3 -m sarix.model_live verify
```

`verify` = doctor (presence + choice + budget) phir **exactly ek** tiny
live call. Machine-readable chahiye to `--json` jodo.

## Commands

```bash
python3 -m sarix.model_live            # doctor hi default hai (no network)
python3 -m sarix.model_live doctor     # presence, model, host, estimate
python3 -m sarix.model_live live       # sirf ek tiny call
python3 -m sarix.model_live verify --json --budget-usd 0.01
python3 -m sarix.model_live live --provider gemini   # provider fix karo
```

Exit code: `0` ready/live-ok, `2` key pending / budget-blocked / not-ready,
`1` live call hua par fail (HTTP/network/empty).

## Safety rails (order me)

1. **Presence only.** Doctor sirf present/absent dikhata hai. Key value
   kabhi print/log/result me nahi jaati; call ke time key seedha auth
   header me jaati hai (Gemini: `x-goog-api-key` header, URL me kabhi
   nahi), aur har error string key-scrubbed hoti hai.
2. **Exactly ek call, fallback nahi.** `ModelRouter.complete` failure par
   agla provider try karta hai; verify nahi karta — number ek hi
   provider/model ke hote hain.
3. **Tiny hard cap.** Fixed prompt `Reply with exactly: OK`, output cap
   **max 20 token** (`max_tokens` / `maxOutputTokens` / `num_predict`).
   20 se zyada maango to call se pehle refuse.
4. **Budget cap pehle.** Worst-case estimate (prompt + pure 20 output
   token, `sarix/meters.py` rate table) cap ke andar ho tabhi network.
   Default cap **USD 0.01**; `--budget-usd` se badlo.
5. **Sabse sasta configured provider** estimate se chuna jaata hai,
   jab tak `SARIX_PROVIDER` explicit order na de (user intent > price)
   ya `--provider` fix na karo. Ollama local hai, cost 0.

## Worst-case estimate (tiny call, 20 output token)

| Provider | Default model | Worst-case est. |
|---|---|---|
| openrouter | meta-llama/llama-3.1-8b-instruct | ~$0.000001 |
| nvidia | meta/llama-3.1-8b-instruct | ~$0.000003 |
| gemini | gemini-2.0-flash-lite | ~$0.000006 |
| openai | gpt-4o-mini | ~$0.000013 |
| ollama | llama3.2:3b (local) | $0 |

Model override wahi purane env vars se: `SARIX_MODEL`,
`SARIX_<PROVIDER>_MODEL` (router wala raasta, `sarix/router.py`).

## Number kitne sach hain

- **Latency** asli measured hai (request se jawab parse tak, ms).
- **Token** provider usage block se aaye to `tokens_source:
  "provider-usage"` (asli count); na aaye to `local-estimate`
  (~4 char/token) — label hamesha saath.
- **Cost hamesha estimate hai** (`cost_is_estimate: true`), rate table
  se; provider billing nahi. Free-tier key par asli bill $0 ho sakta hai.
- Jawab ka sirf pehla chhota hissa (max 60 char) report hota hai.

## Code

- `sarix/model_live.py` — `doctor()`, `live_call()`, `verify()`, CLI.
  Router ke endpoint/model/presence logic aur meters ke rate/budget ko
  reuse karta hai; apna transport isliye hai taaki ek-call + 20-token
  cap + usage parsing pakka ho (router 1024 token + fallback karta hai).
- `tests/test_model_live.py` — 24 test, fake opener + fake key:
  key-pending no-call, cheapest choice, `SARIX_PROVIDER` override,
  budget/max-token block pre-network, teeno payload shape
  (OpenAI-compat/Gemini/Ollama), usage vs estimate, HTTP error me key
  redaction, CLI exit code. Koi asli network/key nahi.
- Purana `sarix.meters.live_verify` waise ka waisa hai; yeh lane uska
  sakht (one-call, capped, doctor-first) roop hai.
