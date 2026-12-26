// Command relay is the OpenSarix device-mesh cloud relay.
//
// Devices (phone, laptop, desktop) register with the relay, then exchange
// messages through per-device queues: a sender posts a message addressed to
// a device ID, and the recipient long-polls its queue and acknowledges what
// it has processed. Delivery is at-least-once: polling peeks, only an
// explicit ack removes a message, and unacknowledged messages expire after
// a configurable TTL.
//
// The server is standard-library only (net/http). State is in memory: a
// restart drops queued messages and device registrations, and devices
// simply register again. See README.md for the API and configuration.
package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unicode/utf8"
)

const version = "0.1.0"

// deviceIDPattern keeps device IDs URL- and log-safe: 1-64 characters,
// starting alphanumeric, then alphanumerics, dot, underscore or hyphen.
var deviceIDPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)

type config struct {
	addr                  string
	enrollToken           string
	allowOpenRegistration bool
	tlsCert               string
	tlsKey                string
	messageTTL            time.Duration
	maxQueuePerDevice     int
	maxBodyBytes          int64
	maxPollWait           time.Duration
}

func defaultConfig() config {
	return config{
		addr:              ":8787",
		messageTTL:        time.Hour,
		maxQueuePerDevice: 1000,
		maxBodyBytes:      256 << 10, // 256 KiB
		maxPollWait:       30 * time.Second,
	}
}

func configFromEnv() (config, error) {
	cfg := defaultConfig()
	if v := os.Getenv("RELAY_ADDR"); v != "" {
		cfg.addr = v
	}
	cfg.enrollToken = os.Getenv("RELAY_ENROLL_TOKEN")
	cfg.allowOpenRegistration = envBool("RELAY_ALLOW_OPEN_REGISTRATION")
	cfg.tlsCert = os.Getenv("RELAY_TLS_CERT")
	cfg.tlsKey = os.Getenv("RELAY_TLS_KEY")
	if v := os.Getenv("RELAY_MESSAGE_TTL"); v != "" {
		d, err := time.ParseDuration(v)
		if err != nil || d <= 0 {
			return cfg, fmt.Errorf("RELAY_MESSAGE_TTL %q: want a positive duration such as 1h or 30m", v)
		}
		cfg.messageTTL = d
	}
	if v := os.Getenv("RELAY_MAX_QUEUE"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 {
			return cfg, fmt.Errorf("RELAY_MAX_QUEUE %q: want a positive integer", v)
		}
		cfg.maxQueuePerDevice = n
	}
	if v := os.Getenv("RELAY_MAX_BODY_BYTES"); v != "" {
		n, err := strconv.ParseInt(v, 10, 64)
		if err != nil || n < 1 {
			return cfg, fmt.Errorf("RELAY_MAX_BODY_BYTES %q: want a positive integer", v)
		}
		cfg.maxBodyBytes = n
	}
	return cfg, nil
}

func envBool(name string) bool {
	v := os.Getenv(name)
	return v == "1" || strings.EqualFold(v, "true")
}

// message is one queued relay message. Payload is opaque JSON chosen by the
// sender; the relay never interprets it.
type message struct {
	ID        string          `json:"id"`
	From      string          `json:"from"`
	To        string          `json:"to"`
	Type      string          `json:"type"`
	Payload   json.RawMessage `json:"payload,omitempty"`
	SentAt    time.Time       `json:"sent_at"`
	ExpiresAt time.Time       `json:"expires_at"`
}

type device struct {
	id           string
	name         string
	tokenHash    string // SHA-256 of the device token; the token itself is never stored
	registeredAt time.Time
	lastSeen     time.Time
	queue        []*message
	notify       chan struct{} // closed (and replaced) to wake long-pollers
}

type server struct {
	cfg       config
	log       *slog.Logger
	startedAt time.Time
	now       func() time.Time

	mu      sync.Mutex
	devices map[string]*device
	byToken map[string]string // token hash -> device ID
}

func newServer(cfg config, log *slog.Logger) *server {
	s := &server{
		cfg:     cfg,
		log:     log,
		now:     time.Now,
		devices: make(map[string]*device),
		byToken: make(map[string]string),
	}
	s.startedAt = s.now()
	return s
}

func (s *server) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /{$}", s.handleIndex)
	mux.HandleFunc("GET /healthz", s.handleHealth)
	mux.HandleFunc("POST /v1/devices/register", s.handleRegister)
	mux.HandleFunc("GET /v1/devices", s.requireAuth(s.handleListDevices))
	mux.HandleFunc("DELETE /v1/devices/{id}", s.requireAuth(s.handleDeleteDevice))
	mux.HandleFunc("POST /v1/messages", s.requireAuth(s.handleSend))
	mux.HandleFunc("GET /v1/messages", s.requireAuth(s.handlePoll))
	mux.HandleFunc("POST /v1/messages/ack", s.requireAuth(s.handleAck))
	return mux
}

// authedHandler receives the authenticated device's ID. Handlers re-look-up
// the device under s.mu, so no device state is read outside the lock.
type authedHandler func(w http.ResponseWriter, r *http.Request, deviceID string)

func (s *server) requireAuth(next authedHandler) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		deviceID, ok := s.authenticate(r)
		if !ok {
			writeError(w, http.StatusUnauthorized, "missing or invalid device token")
			return
		}
		next(w, r, deviceID)
	}
}

// authenticate resolves the token auth header: "Authorization: Bearer
// <token>", or "X-Device-Token: <token>" for clients that cannot set
// Authorization.
func (s *server) authenticate(r *http.Request) (string, bool) {
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || token == "" {
		token = r.Header.Get("X-Device-Token")
	}
	if token == "" {
		return "", false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	id, ok := s.byToken[hashToken(token)]
	if !ok {
		return "", false
	}
	if d := s.devices[id]; d != nil {
		d.lastSeen = s.now()
	}
	return id, true
}

func hashToken(token string) string {
	sum := sha256.Sum256([]byte(token))
	return hex.EncodeToString(sum[:])
}

func randomHex(bytes int) (string, error) {
	buf := make([]byte, bytes)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return hex.EncodeToString(buf), nil
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeError(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]string{"error": msg})
}

// decodeJSON reads one JSON object with a size cap. On failure it writes the
// error response itself and returns false.
func (s *server) decodeJSON(w http.ResponseWriter, r *http.Request, dst any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, s.cfg.maxBodyBytes)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			writeError(w, http.StatusRequestEntityTooLarge, "request body too large")
		} else {
			writeError(w, http.StatusBadRequest, "invalid JSON body")
		}
		return false
	}
	if dec.Decode(&struct{}{}) != io.EOF {
		writeError(w, http.StatusBadRequest, "request body must be a single JSON object")
		return false
	}
	return true
}

// purgeLocked drops expired messages from a device queue. Caller holds s.mu.
func (s *server) purgeLocked(d *device, now time.Time) {
	kept := d.queue[:0]
	for _, m := range d.queue {
		if m.ExpiresAt.After(now) {
			kept = append(kept, m)
		}
	}
	// Clear the tail so expired messages can be garbage-collected.
	for i := len(kept); i < len(d.queue); i++ {
		d.queue[i] = nil
	}
	d.queue = kept
}

// notifyLocked wakes any long-pollers waiting on this device. Caller holds s.mu.
func (s *server) notifyLocked(d *device) {
	close(d.notify)
	d.notify = make(chan struct{})
}

func (s *server) handleIndex(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"service": "opensarix-relay",
		"version": version,
		"endpoints": []string{
			"GET /healthz",
			"POST /v1/devices/register",
			"GET /v1/devices",
			"DELETE /v1/devices/{id}",
			"POST /v1/messages",
			"GET /v1/messages?limit=50&wait=25",
			"POST /v1/messages/ack",
		},
	})
}

func (s *server) handleHealth(w http.ResponseWriter, r *http.Request) {
	now := s.now()
	s.mu.Lock()
	queued := 0
	for _, d := range s.devices {
		s.purgeLocked(d, now)
		queued += len(d.queue)
	}
	devices := len(s.devices)
	s.mu.Unlock()
	writeJSON(w, http.StatusOK, map[string]any{
		"status":           "ok",
		"service":          "opensarix-relay",
		"version":          version,
		"devices":          devices,
		"queued_messages":  queued,
		"uptime_seconds":   int64(now.Sub(s.startedAt).Seconds()),
	})
}

type registerRequest struct {
	DeviceID string `json:"device_id"`
	Name     string `json:"name"`
}

// handleRegister registers a device, or rotates its token if the device ID
// is already registered (the queue is kept). Registration requires the
// enrollment token when one is configured: header "X-Enroll-Token", or
// "Authorization: Bearer <enroll-token>".
func (s *server) handleRegister(w http.ResponseWriter, r *http.Request) {
	if s.cfg.enrollToken != "" {
		presented := r.Header.Get("X-Enroll-Token")
		if presented == "" {
			presented, _ = strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		}
		if subtle.ConstantTimeCompare([]byte(presented), []byte(s.cfg.enrollToken)) != 1 {
			writeError(w, http.StatusUnauthorized, "missing or invalid enrollment token")
			return
		}
	}
	var req registerRequest
	if !s.decodeJSON(w, r, &req) {
		return
	}
	if !deviceIDPattern.MatchString(req.DeviceID) {
		writeError(w, http.StatusBadRequest, "device_id must be 1-64 characters: letters, digits, dot, underscore or hyphen, starting alphanumeric")
		return
	}
	req.Name = strings.TrimSpace(req.Name)
	if utf8.RuneCountInString(req.Name) > 128 {
		writeError(w, http.StatusBadRequest, "name must be at most 128 characters")
		return
	}
	token, err := randomHex(32)
	if err != nil {
		s.log.Error("generate device token", "error", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}

	now := s.now()
	s.mu.Lock()
	d, exists := s.devices[req.DeviceID]
	if exists {
		delete(s.byToken, d.tokenHash) // old token stops working immediately
	} else {
		d = &device{id: req.DeviceID, registeredAt: now, notify: make(chan struct{})}
		s.devices[req.DeviceID] = d
	}
	d.tokenHash = hashToken(token)
	if req.Name != "" {
		d.name = req.Name
	}
	d.lastSeen = now
	s.byToken[d.tokenHash] = d.id
	registeredAt := d.registeredAt
	s.mu.Unlock()

	status := http.StatusCreated
	if exists {
		status = http.StatusOK
	}
	s.log.Info("device registered", "device_id", req.DeviceID, "rotated", exists)
	// The token is returned exactly once, here. Only its hash is kept.
	writeJSON(w, status, map[string]any{
		"device_id":     req.DeviceID,
		"token":         token,
		"registered_at": registeredAt,
		"rotated":       exists,
	})
}

type deviceInfo struct {
	DeviceID     string    `json:"device_id"`
	Name         string    `json:"name,omitempty"`
	RegisteredAt time.Time `json:"registered_at"`
	LastSeen     time.Time `json:"last_seen"`
	Queued       int       `json:"queued"`
}

func (s *server) handleListDevices(w http.ResponseWriter, r *http.Request, _ string) {
	now := s.now()
	s.mu.Lock()
	infos := make([]deviceInfo, 0, len(s.devices))
	for _, d := range s.devices {
		s.purgeLocked(d, now)
		infos = append(infos, deviceInfo{
			DeviceID:     d.id,
			Name:         d.name,
			RegisteredAt: d.registeredAt,
			LastSeen:     d.lastSeen,
			Queued:       len(d.queue),
		})
	}
	s.mu.Unlock()
	sort.Slice(infos, func(i, j int) bool { return infos[i].DeviceID < infos[j].DeviceID })
	writeJSON(w, http.StatusOK, map[string]any{"devices": infos})
}

// handleDeleteDevice deregisters the caller's own device, dropping its
// queue and invalidating its token. A device cannot delete another device.
func (s *server) handleDeleteDevice(w http.ResponseWriter, r *http.Request, deviceID string) {
	id := r.PathValue("id")
	if id != deviceID {
		writeError(w, http.StatusForbidden, "a device can only deregister itself")
		return
	}
	s.mu.Lock()
	if d, ok := s.devices[id]; ok {
		s.notifyLocked(d) // wake long-pollers so they observe the deletion
		delete(s.byToken, d.tokenHash)
		delete(s.devices, id)
	}
	s.mu.Unlock()
	s.log.Info("device deregistered", "device_id", id)
	writeJSON(w, http.StatusOK, map[string]any{"deleted": id})
}

type sendRequest struct {
	To      string          `json:"to"`
	Type    string          `json:"type"`
	Payload json.RawMessage `json:"payload"`
}

func (s *server) handleSend(w http.ResponseWriter, r *http.Request, from string) {
	var req sendRequest
	if !s.decodeJSON(w, r, &req) {
		return
	}
	if !deviceIDPattern.MatchString(req.To) {
		writeError(w, http.StatusBadRequest, "to must be a valid device_id")
		return
	}
	if req.Type == "" {
		req.Type = "message"
	}
	if utf8.RuneCountInString(req.Type) > 64 {
		writeError(w, http.StatusBadRequest, "type must be at most 64 characters")
		return
	}
	if len(req.Payload) > 0 && !json.Valid(req.Payload) {
		writeError(w, http.StatusBadRequest, "payload must be valid JSON")
		return
	}
	id, err := randomHex(16)
	if err != nil {
		s.log.Error("generate message id", "error", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	now := s.now()
	msg := &message{
		ID:        id,
		From:      from,
		To:        req.To,
		Type:      req.Type,
		Payload:   req.Payload,
		SentAt:    now,
		ExpiresAt: now.Add(s.cfg.messageTTL),
	}

	s.mu.Lock()
	recipient, ok := s.devices[req.To]
	if !ok {
		s.mu.Unlock()
		writeError(w, http.StatusNotFound, "recipient device is not registered")
		return
	}
	s.purgeLocked(recipient, now)
	if len(recipient.queue) >= s.cfg.maxQueuePerDevice {
		s.mu.Unlock()
		writeError(w, http.StatusTooManyRequests, "recipient queue is full")
		return
	}
	recipient.queue = append(recipient.queue, msg)
	s.notifyLocked(recipient)
	s.mu.Unlock()

	writeJSON(w, http.StatusAccepted, map[string]any{
		"id":         msg.ID,
		"to":         msg.To,
		"sent_at":    msg.SentAt,
		"expires_at": msg.ExpiresAt,
	})
}

// handlePoll returns up to limit queued messages for the caller without
// removing them (ack removes). With wait > 0 it long-polls: it blocks until
// a message arrives or the wait elapses, whichever comes first.
func (s *server) handlePoll(w http.ResponseWriter, r *http.Request, deviceID string) {
	q := r.URL.Query()
	limit := 50
	if v := q.Get("limit"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 {
			writeError(w, http.StatusBadRequest, "limit must be a positive integer")
			return
		}
		limit = min(n, 200)
	}
	var wait time.Duration
	if v := q.Get("wait"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 0 {
			writeError(w, http.StatusBadRequest, "wait must be a non-negative integer number of seconds")
			return
		}
		wait = min(time.Duration(n)*time.Second, s.cfg.maxPollWait)
	}

	// The wait deadline uses the real clock; message expiry uses s.now.
	deadline := time.Now().Add(wait)
	for {
		s.mu.Lock()
		d, ok := s.devices[deviceID]
		if !ok {
			s.mu.Unlock()
			writeError(w, http.StatusUnauthorized, "device no longer registered")
			return
		}
		now := s.now()
		d.lastSeen = now
		s.purgeLocked(d, now)
		if len(d.queue) > 0 {
			n := min(limit, len(d.queue))
			msgs := make([]message, n)
			for i := 0; i < n; i++ {
				msgs[i] = *d.queue[i]
			}
			s.mu.Unlock()
			writeJSON(w, http.StatusOK, map[string]any{"messages": msgs})
			return
		}
		remaining := time.Until(deadline)
		if remaining <= 0 {
			s.mu.Unlock()
			writeJSON(w, http.StatusOK, map[string]any{"messages": []message{}})
			return
		}
		wake := d.notify
		s.mu.Unlock()

		timer := time.NewTimer(remaining)
		select {
		case <-wake:
			timer.Stop()
		case <-timer.C:
		case <-r.Context().Done():
			timer.Stop()
			return
		}
	}
}

type ackRequest struct {
	IDs []string `json:"ids"`
}

// handleAck removes acknowledged messages from the caller's queue. Unknown
// or already-acked IDs are ignored, so acking is idempotent.
func (s *server) handleAck(w http.ResponseWriter, r *http.Request, deviceID string) {
	var req ackRequest
	if !s.decodeJSON(w, r, &req) {
		return
	}
	if len(req.IDs) > 1000 {
		writeError(w, http.StatusBadRequest, "ids must contain at most 1000 entries")
		return
	}
	ack := make(map[string]bool, len(req.IDs))
	for _, id := range req.IDs {
		ack[id] = true
	}

	s.mu.Lock()
	d, ok := s.devices[deviceID]
	if !ok {
		s.mu.Unlock()
		writeError(w, http.StatusUnauthorized, "device no longer registered")
		return
	}
	s.purgeLocked(d, s.now())
	kept := d.queue[:0]
	acked := 0
	for _, m := range d.queue {
		if ack[m.ID] {
			acked++
		} else {
			kept = append(kept, m)
		}
	}
	for i := len(kept); i < len(d.queue); i++ {
		d.queue[i] = nil
	}
	d.queue = kept
	s.mu.Unlock()

	writeJSON(w, http.StatusOK, map[string]any{"acked": acked})
}

func main() {
	log := slog.New(slog.NewTextHandler(os.Stderr, nil))

	cfg, err := configFromEnv()
	if err != nil {
		log.Error("invalid configuration", "error", err)
		os.Exit(1)
	}
	// Fail closed: an internet-facing relay with open registration would let
	// anyone join the mesh and flood device queues.
	if cfg.enrollToken == "" && !cfg.allowOpenRegistration {
		log.Error("RELAY_ENROLL_TOKEN is not set; refusing to start with open registration " +
			"(set RELAY_ALLOW_OPEN_REGISTRATION=true only for local development)")
		os.Exit(1)
	}
	if (cfg.tlsCert == "") != (cfg.tlsKey == "") {
		log.Error("RELAY_TLS_CERT and RELAY_TLS_KEY must be set together")
		os.Exit(1)
	}

	srv := newServer(cfg, log)
	httpSrv := &http.Server{
		Addr:              cfg.addr,
		Handler:           srv.handler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      60 * time.Second, // must exceed the max long-poll wait
		IdleTimeout:       120 * time.Second,
	}

	ln, err := net.Listen("tcp", cfg.addr)
	if err != nil {
		log.Error("listen", "addr", cfg.addr, "error", err)
		os.Exit(1)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	errCh := make(chan error, 1)
	go func() {
		var err error
		if cfg.tlsCert != "" {
			err = httpSrv.ServeTLS(ln, cfg.tlsCert, cfg.tlsKey)
		} else {
			err = httpSrv.Serve(ln)
		}
		errCh <- err
	}()
	log.Info("opensarix relay listening",
		"addr", ln.Addr().String(),
		"version", version,
		"tls", cfg.tlsCert != "",
		"open_registration", cfg.enrollToken == "")

	select {
	case err := <-errCh:
		if err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Error("server failed", "error", err)
			os.Exit(1)
		}
	case <-ctx.Done():
		log.Info("shutting down")
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if err := httpSrv.Shutdown(shutdownCtx); err != nil {
			log.Error("graceful shutdown failed", "error", err)
			os.Exit(1)
		}
	}
}
