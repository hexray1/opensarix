# OpenSarix Relay

The device-mesh cloud relay for OpenSarix: a small Go server that lets your
devices (phone, laptop, desktop) exchange messages through per-device
queues when they cannot reach each other directly. A sender posts a message
addressed to a device ID; the recipient long-polls its queue and
acknowledges what it has processed.

- **Standard library only** (`net/http`) — no third-party dependencies.
- **At-least-once delivery** — polling peeks, only an explicit ack removes
  a message, and unacknowledged messages expire after a TTL.
- **Token auth** — each device gets its own token at registration; only the
  token's SHA-256 hash is kept server-side.

> **Build status: untested.** This code was written on a machine without a
> Go toolchain, so it has not been compiled or test-run yet. It is written
> as plain, idiomatic Go (1.22+) with a full test suite in
> `relay_test.go`; the first step on any machine with Go installed is:
>
> ```sh
> cd services/relay
> go vet ./...
> go test ./...
> ```
>
> Until that passes somewhere, treat this service as unverified.

## Run

```sh
cd services/relay
RELAY_ENROLL_TOKEN='choose-a-long-random-secret' go run .
# or: go build -o relay . && RELAY_ENROLL_TOKEN='...' ./relay
```

The relay **refuses to start without `RELAY_ENROLL_TOKEN`**: registration
requires that secret, so an internet-facing relay cannot be joined (and its
queues flooded) by strangers. For local development only, you can instead
set `RELAY_ALLOW_OPEN_REGISTRATION=true`.

### Configuration (environment variables)

| Variable | Default | Meaning |
| --- | --- | --- |
| `RELAY_ADDR` | `:8787` | Listen address |
| `RELAY_ENROLL_TOKEN` | — (required) | Secret a device must present to register |
| `RELAY_ALLOW_OPEN_REGISTRATION` | `false` | Local-dev escape hatch: register without the enroll token |
| `RELAY_TLS_CERT` / `RELAY_TLS_KEY` | — | Serve HTTPS directly with this cert/key pair (set both) |
| `RELAY_MESSAGE_TTL` | `1h` | How long an unacknowledged message stays queued |
| `RELAY_MAX_QUEUE` | `1000` | Max queued messages per device (further sends get `429`) |
| `RELAY_MAX_BODY_BYTES` | `262144` | Max request body size (further sends get `413`) |

In production, terminate TLS either with `RELAY_TLS_CERT`/`RELAY_TLS_KEY`
or with a reverse proxy in front of the relay. Tokens travel in headers —
never run this over plain HTTP on an untrusted network.

## API

All request/response bodies are JSON. Errors are `{"error": "..."}`.

| Endpoint | Auth | Purpose |
| --- | --- | --- |
| `GET /healthz` | none | Liveness: status, device count, queued count, uptime |
| `GET /` | none | Service name, version, endpoint list |
| `POST /v1/devices/register` | enroll token | Register a device (or rotate its token); returns the device token **once** |
| `GET /v1/devices` | device token | List registered devices with queue depth and last-seen |
| `DELETE /v1/devices/{id}` | device token | Deregister your own device (drops its queue, kills its token) |
| `POST /v1/messages` | device token | Queue a message for another device |
| `GET /v1/messages?limit=50&wait=25` | device token | Poll your queue; `wait` long-polls up to 30s |
| `POST /v1/messages/ack` | device token | Remove processed messages by ID (idempotent) |

**Auth header:** `Authorization: Bearer <device-token>`
(`X-Device-Token: <device-token>` is also accepted for clients that cannot
set `Authorization`). Registration uses `X-Enroll-Token: <enroll-token>`
(or the enroll token as a Bearer token).

### Example flow

```sh
# 1. Register two devices (enroll token required)
curl -s -X POST localhost:8787/v1/devices/register \
  -H 'X-Enroll-Token: choose-a-long-random-secret' \
  -d '{"device_id":"phone-1","name":"Phone"}'
# -> {"device_id":"phone-1","token":"<64 hex chars>","registered_at":"...","rotated":false}

curl -s -X POST localhost:8787/v1/devices/register \
  -H 'X-Enroll-Token: choose-a-long-random-secret' \
  -d '{"device_id":"laptop-1","name":"Laptop"}'
# -> {"device_id":"laptop-1","token":"<laptop token>", ...}

# 2. Phone sends a message to the laptop (payload is opaque JSON)
curl -s -X POST localhost:8787/v1/messages \
  -H 'Authorization: Bearer <phone token>' \
  -d '{"to":"laptop-1","type":"command","payload":{"action":"open","target":"notes"}}'
# -> 202 {"id":"...","to":"laptop-1","sent_at":"...","expires_at":"..."}

# 3. Laptop long-polls its queue (blocks up to 25s for a message)
curl -s 'localhost:8787/v1/messages?wait=25' \
  -H 'Authorization: Bearer <laptop token>'
# -> {"messages":[{"id":"...","from":"phone-1","to":"laptop-1","type":"command",
#      "payload":{"action":"open","target":"notes"},"sent_at":"...","expires_at":"..."}]}

# 4. Laptop acknowledges; the message leaves the queue
curl -s -X POST localhost:8787/v1/messages/ack \
  -H 'Authorization: Bearer <laptop token>' \
  -d '{"ids":["<message id>"]}'
# -> {"acked":1}
```

### Semantics worth knowing

- **Device IDs** are 1–64 characters: letters, digits, dot, underscore or
  hyphen, starting alphanumeric (e.g. `phone-1`, `laptop.home`).
- **Re-registering** an existing device ID rotates its token (the old token
  stops working immediately) and keeps its queue. This is how a device
  recovers after losing its token — it still needs the enroll token.
- **Sending to an unregistered device** returns `404`; to a full queue,
  `429`; an oversized body, `413`. Nothing is queued in those cases.
- **Polling peeks.** Until acked (or expired), a message is returned by
  every poll — clients must handle redelivery, e.g. by remembering
  processed message IDs.
- **`last_seen`** updates on any authenticated request, so a long-polling
  device always looks alive in `GET /v1/devices`.

## State and limits (honest list)

- **In-memory only.** Restarting the relay drops registrations and queued
  messages; devices register again and senders re-send. Durable storage is
  future work, not present here.
- **Single instance.** Queues live in one process; there is no clustering
  or shared store.
- **No rate limiting** beyond queue/body caps and the enroll-token gate.
  Put a reverse proxy with rate limits in front for public deployments.
- **Payloads are not end-to-end encrypted** by the relay; it stores and
  forwards them as given. Clients that need confidentiality from the relay
  operator should encrypt payloads themselves.
- Long-poll `wait` is capped at 30 seconds; `limit` at 200 messages.

## Tests

`relay_test.go` covers the health endpoint, enrollment gating, registration
validation, token rotation with queue retention, the send → poll → ack flow
(including peek/redelivery and idempotent ack), auth failures, unknown
recipients, queue-full `429`, TTL expiry (fake clock), long-poll wake-up on
send, device listing/deregistration rules, oversized bodies, and poll
parameter validation.

```sh
go test ./...
```

(See the build-status note at the top: these tests have not been run yet —
no Go toolchain was available where this was written.)
