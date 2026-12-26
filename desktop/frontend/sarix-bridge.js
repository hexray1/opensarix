/* Sarix frontend bridge — Wave 3, Lane 7 (Tauri IPC wiring).
 *
 * Ek hi API, do raaste:
 *   1. Tauri shell ke andar: window.__TAURI__.core.invoke(...)
 *      (tauri.conf.json me app.withGlobalTauri = true hai, isliye
 *       bina bundler ke seedha milta hai)
 *      Rust commands: desktop/src-tauri/src/main.rs
 *   2. Aam browser me: Python ui_server ke HTTP route
 *      (POST /api/do, POST /api/stop, GET /api/health).
 *      Policy check / ghost / kill-status ka HTTP route abhi nahi
 *      hai — browser me ye saaf Error dete hain, jhootha jawab nahi.
 *
 * IPC MAP:
 *   SarixBridge.doTask(task, {dryRun})      -> invoke("sarix_do")
 *                                              -> MCP tool sarix_do
 *   SarixBridge.policyCheck(kind, p, d)     -> invoke("sarix_policy_check")
 *                                              -> MCP tool sarix_policy_check
 *   SarixBridge.stop(reason)                -> invoke("sarix_stop")
 *                                              (kill-switch file, Rust se)
 *   SarixBridge.killStatus()                -> invoke("sarix_kill_status")
 *   SarixBridge.coreHealth()                -> invoke("core_health") (MCP ping)
 *   SarixBridge.ghostShow/Hide/Move(x,y,l)  -> invoke("ghost_show" ...)
 *   SarixBridge.approvalDecide(approved)    -> invoke("approval_decide")
 *                                              (abhi stub: hamesha reject,
 *                                               core me approval channel nahi)
 *   SarixBridge.onGhost(cb) / onKill(cb)    -> Tauri events
 *                                              "sarix:ghost" / "sarix:kill"
 *
 * Sach: ye bridge Tauri shell me abhi chala NAHI hai (build untested,
 * authoring VM par cargo/rustc nahi). Browser fallback wala hissa
 * ui_server ke maujooda route par hai. Static test:
 * tests/test_tauri_wiring.py (invoke naam Rust commands se milte hain).
 */
(function (global) {
  "use strict";

  var DEFAULT_TIMEOUT_MS = 190000; // Rust taraf 180s core timeout hai

  function tauriInvoke() {
    var t = global.__TAURI__;
    if (t && t.core && typeof t.core.invoke === "function") {
      return t.core.invoke;
    }
    return null;
  }

  function tauriListen() {
    var t = global.__TAURI__;
    if (t && t.event && typeof t.event.listen === "function") {
      return t.event.listen;
    }
    return null;
  }

  function mode() {
    return tauriInvoke() ? "tauri" : "browser";
  }

  function withTimeout(promise, ms, label) {
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () {
        reject(new Error(label + " " + Math.round(ms / 1000) + "s me jawab nahi diya"));
      }, ms);
      promise.then(
        function (v) { clearTimeout(timer); resolve(v); },
        function (e) { clearTimeout(timer); reject(e); }
      );
    });
  }

  /* Rust command JSON string deta hai; MCP jawab ke andar asli
   * payload result.content[0].text (JSON string) me hota hai.
   * Dono parat yahan khulti hain. isError ho to Error phenko. */
  function unwrap(raw) {
    var data = raw;
    if (typeof raw === "string") {
      try { data = JSON.parse(raw); } catch (e) { return raw; }
    }
    if (data && data.result && Array.isArray(data.result.content)) {
      var first = data.result.content[0];
      var payload = first && typeof first.text === "string" ? first.text : "";
      var parsed = payload;
      try { parsed = JSON.parse(payload); } catch (e) { /* text hi rakho */ }
      if (data.result.isError) {
        var msg = (parsed && parsed.error) || payload || "core tool error";
        throw new Error(String(msg));
      }
      return parsed;
    }
    return data;
  }

  function invoke(name, args) {
    var fn = tauriInvoke();
    if (!fn) {
      return Promise.reject(new Error(
        "Tauri shell nahi hai aur is command ka browser raasta nahi hai: " + name));
    }
    return withTimeout(
      Promise.resolve(fn(name, args || {})).then(unwrap),
      DEFAULT_TIMEOUT_MS, name);
  }

  function httpJson(path, options) {
    return withTimeout(
      fetch(path, options).then(function (r) {
        return r.json().then(function (data) {
          if (!r.ok) {
            throw new Error((data && data.error) || ("HTTP " + r.status));
          }
          return data;
        });
      }),
      DEFAULT_TIMEOUT_MS, path);
  }

  function doTask(task, opts) {
    opts = opts || {};
    if (!task || !String(task).trim()) {
      return Promise.reject(new Error("task khaali hai"));
    }
    if (tauriInvoke()) {
      return invoke("sarix_do", { task: String(task), dryRun: !!opts.dryRun });
    }
    if (opts.dryRun) {
      return Promise.reject(new Error(
        "dry_run browser raaste par nahi hai (ui_server /api/do me nahi) — Tauri shell chahiye"));
    }
    return httpJson("/api/do", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task: String(task) })
    });
  }

  function policyCheck(kind, params, description) {
    if (!kind || !String(kind).trim()) {
      return Promise.reject(new Error("kind khaali hai"));
    }
    return invoke("sarix_policy_check", {
      kind: String(kind),
      params: params || {},
      description: description || ""
    });
  }

  function stop(reason) {
    if (tauriInvoke()) {
      return invoke("sarix_stop", { reason: reason || "frontend se stop" });
    }
    return httpJson("/api/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    });
  }

  function killStatus() {
    return invoke("sarix_kill_status", {});
  }

  function coreHealth() {
    if (tauriInvoke()) {
      return invoke("core_health", {});
    }
    return httpJson("/api/health", { method: "GET" });
  }

  function ghostShow() { return invoke("ghost_show", {}); }
  function ghostHide() { return invoke("ghost_hide", {}); }
  function ghostMove(x, y, label) {
    return invoke("ghost_move", { x: Number(x), y: Number(y), label: label || "" });
  }

  /* Abhi stub hai: Rust taraf Err aayega aur ye promise reject hoga.
   * UI ko wahi sach dikhana hai, "approval mil gaya" kabhi nahi. */
  function approvalDecide(approved) {
    return invoke("approval_decide", { approved: !!approved });
  }

  function onEvent(name, cb) {
    var listen = tauriListen();
    if (!listen) {
      return Promise.reject(new Error("Tauri event raasta nahi hai: " + name));
    }
    return listen(name, function (event) {
      var payload = event ? event.payload : null;
      if (typeof payload === "string") {
        try { payload = JSON.parse(payload); } catch (e) { /* string rakho */ }
      }
      cb(payload);
    });
  }

  function onGhost(cb) { return onEvent("sarix:ghost", cb); }
  function onKill(cb) { return onEvent("sarix:kill", cb); }

  global.SarixBridge = {
    mode: mode,
    doTask: doTask,
    policyCheck: policyCheck,
    stop: stop,
    killStatus: killStatus,
    coreHealth: coreHealth,
    ghostShow: ghostShow,
    ghostHide: ghostHide,
    ghostMove: ghostMove,
    approvalDecide: approvalDecide,
    onGhost: onGhost,
    onKill: onKill,
    _unwrap: unwrap
  };
})(typeof window !== "undefined" ? window : globalThis);
