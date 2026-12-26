package main

import (
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

const testEnrollToken = "test-enroll-token"

// newTestRelay starts a relay on a loopback test server. mutate may adjust
// the config before the server is built.
func newTestRelay(t *testing.T, mutate func(*config)) (*server, *httptest.Server) {
	t.Helper()
	cfg := defaultConfig()
	cfg.enrollToken = testEnrollToken
	if mutate != nil {
		mutate(&cfg)
	}
	srv := newServer(cfg, slog.New(slog.NewTextHandler(io.Discard, nil)))
	ts := httptest.NewServer(srv.handler())
	t.Cleanup(ts.Close)
	return srv, ts
}

// request performs one HTTP call and decodes the JSON-object response.
// body may be nil (no body), a string (sent raw), or any JSON-marshalable value.
func request(t *testing.T, base, method, path string, headers map[string]string, body any) (int, map[string]any) {
	t.Helper()
	status, decoded, err := doRequest(base, method, path, headers, body)
	if err != nil {
		t.Fatalf("%s %s: %v", method, path, err)
	}
	return status, decoded
}

func doRequest(base, method, path string, headers map[string]string, body any) (int, map[string]any, error) {
	var reader io.Reader
	switch b := body.(type) {
	case nil:
	case string:
		reader = strings.NewReader(b)
	default:
		raw, err := json.Marshal(b)
		if err != nil {
			return 0, nil, err
		}
		reader = bytes.NewReader(raw)
	}
	req, err := http.NewRequest(method, base+path, reader)
	if err != nil {
		return 0, nil, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return resp.StatusCode, nil, err
	}
	decoded := map[string]any{}
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &decoded); err != nil {
			return resp.StatusCode, nil, err
		}
	}
	return resp.StatusCode, decoded, nil
}

func bearer(token string) map[string]string {
	return map[string]string{"Authorization": "Bearer " + token}
}

// registerDevice registers a device with the enrollment token and returns
// its device token.
func registerDevice(t *testing.T, base, deviceID string) string {
	t.Helper()
	status, body := request(t, base, http.MethodPost, "/v1/devices/register",
		map[string]string{"X-Enroll-Token": testEnrollToken},
		map[string]any{"device_id": deviceID})
	if status != http.StatusCreated {
		t.Fatalf("register %s: status %d, body %v", deviceID, status, body)
	}
	token, _ := body["token"].(string)
	if token == "" {
		t.Fatalf("register %s: no token in response %v", deviceID, body)
	}
	return token
}

func pollMessages(t *testing.T, base, token string) []any {
	t.Helper()
	status, body := request(t, base, http.MethodGet, "/v1/messages", bearer(token), nil)
	if status != http.StatusOK {
		t.Fatalf("poll: status %d, body %v", status, body)
	}
	msgs, _ := body["messages"].([]any)
	if msgs == nil {
		t.Fatalf("poll: messages is not an array: %v", body)
	}
	return msgs
}

func TestHealth(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	status, body := request(t, ts.URL, http.MethodGet, "/healthz", nil, nil)
	if status != http.StatusOK {
		t.Fatalf("healthz: status %d", status)
	}
	if body["status"] != "ok" || body["service"] != "opensarix-relay" {
		t.Fatalf("healthz: unexpected body %v", body)
	}
	if body["devices"] != float64(0) || body["queued_messages"] != float64(0) {
		t.Fatalf("healthz: expected zero counts, got %v", body)
	}
}

func TestRegisterRequiresEnrollToken(t *testing.T) {
	_, ts := newTestRelay(t, nil)

	status, _ := request(t, ts.URL, http.MethodPost, "/v1/devices/register", nil,
		map[string]any{"device_id": "phone-1"})
	if status != http.StatusUnauthorized {
		t.Fatalf("register without enroll token: status %d, want 401", status)
	}

	status, _ = request(t, ts.URL, http.MethodPost, "/v1/devices/register",
		map[string]string{"X-Enroll-Token": "wrong"},
		map[string]any{"device_id": "phone-1"})
	if status != http.StatusUnauthorized {
		t.Fatalf("register with wrong enroll token: status %d, want 401", status)
	}

	token := registerDevice(t, ts.URL, "phone-1")
	if len(token) != 64 { // 32 random bytes, hex-encoded
		t.Fatalf("device token length %d, want 64", len(token))
	}
}

func TestRegisterValidation(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	enroll := map[string]string{"X-Enroll-Token": testEnrollToken}

	for _, badID := range []string{"", "-leading-hyphen", "has space", "slash/id", strings.Repeat("a", 65)} {
		status, _ := request(t, ts.URL, http.MethodPost, "/v1/devices/register", enroll,
			map[string]any{"device_id": badID})
		if status != http.StatusBadRequest {
			t.Errorf("register device_id %q: status %d, want 400", badID, status)
		}
	}

	status, _ := request(t, ts.URL, http.MethodPost, "/v1/devices/register", enroll, "{not json")
	if status != http.StatusBadRequest {
		t.Errorf("register malformed JSON: status %d, want 400", status)
	}

	status, _ = request(t, ts.URL, http.MethodPost, "/v1/devices/register", enroll,
		map[string]any{"device_id": "phone-1", "surprise": true})
	if status != http.StatusBadRequest {
		t.Errorf("register unknown field: status %d, want 400", status)
	}
}

func TestReRegisterRotatesTokenAndKeepsQueue(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	sender := registerDevice(t, ts.URL, "laptop-1")
	oldToken := registerDevice(t, ts.URL, "phone-1")

	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(sender),
		map[string]any{"to": "phone-1", "type": "ping", "payload": map[string]any{"n": 1}})
	if status != http.StatusAccepted {
		t.Fatalf("send: status %d, want 202", status)
	}

	// Re-registering the same device ID rotates the token.
	status, body := request(t, ts.URL, http.MethodPost, "/v1/devices/register",
		map[string]string{"X-Enroll-Token": testEnrollToken},
		map[string]any{"device_id": "phone-1", "name": "Phone"})
	if status != http.StatusOK || body["rotated"] != true {
		t.Fatalf("re-register: status %d, body %v", status, body)
	}
	newToken, _ := body["token"].(string)
	if newToken == "" || newToken == oldToken {
		t.Fatalf("re-register: token not rotated")
	}

	// Old token is dead, new token sees the queued message.
	status, _ = request(t, ts.URL, http.MethodGet, "/v1/messages", bearer(oldToken), nil)
	if status != http.StatusUnauthorized {
		t.Fatalf("poll with rotated-out token: status %d, want 401", status)
	}
	if msgs := pollMessages(t, ts.URL, newToken); len(msgs) != 1 {
		t.Fatalf("poll after rotation: %d messages, want 1 (queue kept)", len(msgs))
	}
}

func TestSendPollAckFlow(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	phone := registerDevice(t, ts.URL, "phone-1")
	laptop := registerDevice(t, ts.URL, "laptop-1")

	status, sent := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "type": "command", "payload": map[string]any{"action": "open", "target": "notes"}})
	if status != http.StatusAccepted {
		t.Fatalf("send: status %d, body %v", status, sent)
	}
	msgID, _ := sent["id"].(string)
	if msgID == "" {
		t.Fatalf("send: no message id in %v", sent)
	}

	msgs := pollMessages(t, ts.URL, laptop)
	if len(msgs) != 1 {
		t.Fatalf("poll: %d messages, want 1", len(msgs))
	}
	msg, _ := msgs[0].(map[string]any)
	if msg["id"] != msgID || msg["from"] != "phone-1" || msg["to"] != "laptop-1" || msg["type"] != "command" {
		t.Fatalf("poll: unexpected message %v", msg)
	}
	payload, _ := msg["payload"].(map[string]any)
	if payload["action"] != "open" || payload["target"] != "notes" {
		t.Fatalf("poll: payload not preserved: %v", payload)
	}

	// Polling peeks: without an ack the message is still there.
	if msgs := pollMessages(t, ts.URL, laptop); len(msgs) != 1 {
		t.Fatalf("second poll: %d messages, want 1 (peek, not pop)", len(msgs))
	}

	status, acked := request(t, ts.URL, http.MethodPost, "/v1/messages/ack", bearer(laptop),
		map[string]any{"ids": []string{msgID}})
	if status != http.StatusOK || acked["acked"] != float64(1) {
		t.Fatalf("ack: status %d, body %v", status, acked)
	}
	if msgs := pollMessages(t, ts.URL, laptop); len(msgs) != 0 {
		t.Fatalf("poll after ack: %d messages, want 0", len(msgs))
	}

	// Acking again is a no-op, not an error.
	status, acked = request(t, ts.URL, http.MethodPost, "/v1/messages/ack", bearer(laptop),
		map[string]any{"ids": []string{msgID, "never-existed"}})
	if status != http.StatusOK || acked["acked"] != float64(0) {
		t.Fatalf("re-ack: status %d, body %v", status, acked)
	}
}

func TestAuthRequired(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	registerDevice(t, ts.URL, "phone-1")

	for name, headers := range map[string]map[string]string{
		"no header":   nil,
		"bogus token": bearer("deadbeef"),
		"wrong scheme": {"Authorization": "Basic abc"},
	} {
		status, _ := request(t, ts.URL, http.MethodGet, "/v1/messages", headers, nil)
		if status != http.StatusUnauthorized {
			t.Errorf("poll with %s: status %d, want 401", name, status)
		}
		status, _ = request(t, ts.URL, http.MethodGet, "/v1/devices", headers, nil)
		if status != http.StatusUnauthorized {
			t.Errorf("list devices with %s: status %d, want 401", name, status)
		}
	}
}

func TestSendToUnknownDevice(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	phone := registerDevice(t, ts.URL, "phone-1")

	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "ghost-1", "payload": map[string]any{}})
	if status != http.StatusNotFound {
		t.Fatalf("send to unregistered device: status %d, want 404", status)
	}
}

func TestQueueFull(t *testing.T) {
	_, ts := newTestRelay(t, func(cfg *config) { cfg.maxQueuePerDevice = 2 })
	phone := registerDevice(t, ts.URL, "phone-1")
	registerDevice(t, ts.URL, "laptop-1")

	for i := 0; i < 2; i++ {
		status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
			map[string]any{"to": "laptop-1", "payload": map[string]any{"i": i}})
		if status != http.StatusAccepted {
			t.Fatalf("send %d: status %d, want 202", i, status)
		}
	}
	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "payload": map[string]any{"i": 2}})
	if status != http.StatusTooManyRequests {
		t.Fatalf("send beyond queue cap: status %d, want 429", status)
	}
}

func TestMessageExpiry(t *testing.T) {
	srv, ts := newTestRelay(t, func(cfg *config) { cfg.messageTTL = time.Minute })

	// Fake clock, mutex-guarded because handlers run on other goroutines.
	var mu sync.Mutex
	fakeNow := time.Now()
	srv.now = func() time.Time {
		mu.Lock()
		defer mu.Unlock()
		return fakeNow
	}
	advance := func(d time.Duration) {
		mu.Lock()
		defer mu.Unlock()
		fakeNow = fakeNow.Add(d)
	}

	phone := registerDevice(t, ts.URL, "phone-1")
	laptop := registerDevice(t, ts.URL, "laptop-1")
	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "payload": map[string]any{"n": 1}})
	if status != http.StatusAccepted {
		t.Fatalf("send: status %d, want 202", status)
	}
	if msgs := pollMessages(t, ts.URL, laptop); len(msgs) != 1 {
		t.Fatalf("poll before expiry: %d messages, want 1", len(msgs))
	}

	advance(2 * time.Minute) // past the 1-minute TTL
	if msgs := pollMessages(t, ts.URL, laptop); len(msgs) != 0 {
		t.Fatalf("poll after expiry: %d messages, want 0", len(msgs))
	}
}

func TestLongPollWakesOnSend(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	phone := registerDevice(t, ts.URL, "phone-1")
	laptop := registerDevice(t, ts.URL, "laptop-1")

	type result struct {
		status int
		body   map[string]any
		err    error
	}
	results := make(chan result, 1)
	go func() {
		status, body, err := doRequest(ts.URL, http.MethodGet, "/v1/messages?wait=10", bearer(laptop), nil)
		results <- result{status, body, err}
	}()

	// Give the poll time to block, then send; it must return well before
	// the 10-second wait elapses.
	time.Sleep(150 * time.Millisecond)
	start := time.Now()
	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "type": "ping"})
	if status != http.StatusAccepted {
		t.Fatalf("send: status %d, want 202", status)
	}

	select {
	case res := <-results:
		if res.err != nil {
			t.Fatalf("long poll: %v", res.err)
		}
		if res.status != http.StatusOK {
			t.Fatalf("long poll: status %d, body %v", res.status, res.body)
		}
		msgs, _ := res.body["messages"].([]any)
		if len(msgs) != 1 {
			t.Fatalf("long poll: %d messages, want 1", len(msgs))
		}
		if elapsed := time.Since(start); elapsed > 5*time.Second {
			t.Fatalf("long poll took %v after send; it should wake immediately", elapsed)
		}
	case <-time.After(8 * time.Second):
		t.Fatal("long poll did not return after send")
	}
}

func TestListAndDeleteDevice(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	phone := registerDevice(t, ts.URL, "phone-1")
	laptop := registerDevice(t, ts.URL, "laptop-1")

	status, body := request(t, ts.URL, http.MethodGet, "/v1/devices", bearer(phone), nil)
	if status != http.StatusOK {
		t.Fatalf("list devices: status %d", status)
	}
	devices, _ := body["devices"].([]any)
	if len(devices) != 2 {
		t.Fatalf("list devices: %d entries, want 2: %v", len(devices), body)
	}
	first, _ := devices[0].(map[string]any)
	if first["device_id"] != "laptop-1" { // sorted by device ID
		t.Fatalf("list devices: first entry %v, want laptop-1", first)
	}
	if _, leaked := first["token"]; leaked {
		t.Fatalf("list devices leaks token material: %v", first)
	}

	// A device cannot deregister another device.
	status, _ = request(t, ts.URL, http.MethodDelete, "/v1/devices/laptop-1", bearer(phone), nil)
	if status != http.StatusForbidden {
		t.Fatalf("delete other device: status %d, want 403", status)
	}

	// Self-deregistration invalidates the token and the device ID.
	status, _ = request(t, ts.URL, http.MethodDelete, "/v1/devices/laptop-1", bearer(laptop), nil)
	if status != http.StatusOK {
		t.Fatalf("delete self: status %d, want 200", status)
	}
	status, _ = request(t, ts.URL, http.MethodGet, "/v1/messages", bearer(laptop), nil)
	if status != http.StatusUnauthorized {
		t.Fatalf("poll after deregister: status %d, want 401", status)
	}
	status, _ = request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "payload": map[string]any{}})
	if status != http.StatusNotFound {
		t.Fatalf("send to deregistered device: status %d, want 404", status)
	}
}

func TestBodyTooLarge(t *testing.T) {
	_, ts := newTestRelay(t, func(cfg *config) { cfg.maxBodyBytes = 64 })
	phone := registerDevice(t, ts.URL, "phone-1")
	registerDevice(t, ts.URL, "laptop-1")

	status, _ := request(t, ts.URL, http.MethodPost, "/v1/messages", bearer(phone),
		map[string]any{"to": "laptop-1", "payload": map[string]any{"blob": strings.Repeat("x", 256)}})
	if status != http.StatusRequestEntityTooLarge {
		t.Fatalf("oversized send: status %d, want 413", status)
	}
}

func TestPollParameterValidation(t *testing.T) {
	_, ts := newTestRelay(t, nil)
	phone := registerDevice(t, ts.URL, "phone-1")

	for _, path := range []string{"/v1/messages?limit=0", "/v1/messages?limit=abc", "/v1/messages?wait=-1", "/v1/messages?wait=soon"} {
		status, _ := request(t, ts.URL, http.MethodGet, path, bearer(phone), nil)
		if status != http.StatusBadRequest {
			t.Errorf("GET %s: status %d, want 400", path, status)
		}
	}
}
