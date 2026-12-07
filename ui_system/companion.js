/* Jarvis companion UI (2026-11-07). See companion.css for the four layouts.
   Python sets the layout and owns the window geometry:
     window.jarvis.setLayout('orb'|'pill'|'panel'|'full')
   Everything else hooks the existing bridge (setState/say/user/setInfo),
   so voice, typed and Telegram turns all show up here automatically.
   JS -> Python: pywebview.api.on_ui(action, value) and on_command(text). */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const api = () => (window.pywebview && window.pywebview.api) || null;
  const send = (action, value) => { const a = api(); if (a && a.on_ui) a.on_ui(action, value == null ? "" : value); };

  const root = document.createElement("div");
  root.id = "companion";
  root.dataset.voice = "idle";
  root.innerHTML = `
    <section id="cp-orb" class="pywebview-drag-region" title="Jarvis -- click to open, drag to move">
      <canvas id="cp-orb-canvas"></canvas>
      <button id="cp-orb-hit" aria-label="Open Jarvis"></button>
      <span class="cp-badge" aria-hidden="true"></span>
    </section>
    <section id="cp-pill">
      <canvas id="cp-pill-canvas" title="Open Jarvis"></canvas>
      <div id="cp-caption" title="Open the conversation">
        <div id="cp-you"></div>
        <div id="cp-reply" data-placeholder="Listening..."></div>
      </div>
      <div id="cp-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>
      <button class="cp-icon-btn" id="cp-pill-close" title="Dismiss" aria-label="Dismiss"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg></button>
    </section>
    <section id="cp-panel" role="dialog" aria-label="Jarvis">
      <div id="cp-head" class="pywebview-drag-region">
        <canvas id="cp-head-canvas"></canvas>
        <div id="cp-title"><b>Jarvis</b><div id="cp-status"><i></i><span id="cp-status-text">Ready</span></div></div>
        <button class="cp-icon-btn" id="cp-pin" title="Keep open" aria-label="Keep open" aria-pressed="false"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 3h6l-1 6 3 3v2H7v-2l3-3z"/></svg></button>
        <button class="cp-icon-btn" id="cp-full" title="Open the full dashboard" aria-label="Full dashboard"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/></svg></button>
        <button class="cp-icon-btn" id="cp-close" title="Close (Esc)" aria-label="Close"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg></button>
      </div>
      <div id="cp-thread" aria-live="polite">
        <div class="cp-empty" id="cp-empty"><b>How can I help?</b>Say "Hey Jarvis", or type below.<br>Try a suggestion to get started.</div>
      </div>
      <div id="cp-chips"></div>
      <div id="cp-input">
        <textarea id="cp-text" rows="1" placeholder="Ask Jarvis anything..."></textarea>
        <button class="cp-icon-btn" id="cp-mic" title="Talk instead" aria-label="Talk"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10a7 7 0 0 1-14 0"/><path d="M12 17v5"/></svg></button>
        <button id="cp-send" title="Send (Enter)" aria-label="Send" disabled><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg></button>
      </div>
      <div class="cp-kbd">Enter to send &middot; Shift+Enter for a new line &middot; Esc to close</div>
    </section>`;
  document.body.appendChild(root);

  const C = { layout: "full", voice: "idle", pinned: false, msgs: 0, sounds: true, lastReply: "" };
  const LABEL = { idle: "Ready", listening: "Listening", thinking: "Thinking", speaking: "Speaking", error: "Something went wrong" };
  const CHIPS = [
    ["What's on my calendar today?", "Calendar"], ["Check my email", "Email"], ["What's the weather?", "Weather"],
    ["What's on my screen?", "Screen"], ["Research ", "Research..."], ["Open ", "Open an app..."],
    ["Review your day", "Review day"],
  ];
  const chips = $("cp-chips");
  CHIPS.forEach(([text, label]) => {
    const b = document.createElement("button");
    b.className = "cp-chip"; b.textContent = label;
    b.addEventListener("click", () => {
      if (text.endsWith(" ")) { $("cp-text").value = text; $("cp-text").focus(); syncSend(); return; }
      submit(text);
    });
    chips.appendChild(b);
  });

  // ---------------- sounds (soft, optional) ----------------
  let actx = null;
  function tone(freqs, dur = 0.08, vol = 0.035) {
    if (!C.sounds) return;
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      let t = actx.currentTime;
      freqs.forEach((f) => {
        const o = actx.createOscillator(), g = actx.createGain();
        o.type = "sine"; o.frequency.value = f;
        g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(vol, t + 0.01);
        g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
        o.connect(g).connect(actx.destination); o.start(t); o.stop(t + dur + 0.02); t += dur * 0.7;
      });
    } catch (e) { /* audio is decoration */ }
  }

  // ---------------- orb renderer (Siri/Rose-style) ----------------
  const PALETTE = {
    idle:      [[70, 140, 255], [40, 210, 255], [130, 90, 255]],
    listening: [[40, 200, 255], [70, 140, 255], [120, 230, 255]],
    thinking:  [[140, 90, 255], [70, 120, 255], [220, 80, 220]],
    speaking:  [[255, 70, 110], [70, 150, 255], [40, 220, 255]],
    error:     [[255, 70, 90], [255, 120, 80], [160, 40, 60]],
  };
  const canvases = ["cp-orb-canvas", "cp-pill-canvas", "cp-head-canvas"].map((id) => $(id));
  let energy = 0.2, targetEnergy = 0.2, t0 = performance.now();
  function fit(cv) {
    const r = Math.min(window.devicePixelRatio || 1, 2), w = cv.clientWidth, h = cv.clientHeight;
    if (!w || !h) return false;
    if (cv.width !== Math.round(w * r) || cv.height !== Math.round(h * r)) { cv.width = Math.round(w * r); cv.height = Math.round(h * r); }
    return true;
  }
  function drawOrb(cv, t, ringed) {
    if (!fit(cv)) return;
    const ctx = cv.getContext("2d"), W = cv.width, H = cv.height, cx = W / 2, cy = H / 2;
    const R = Math.min(W, H) * (ringed ? 0.34 : 0.44);
    ctx.clearRect(0, 0, W, H);
    // glow
    const pal = PALETTE[C.voice] || PALETTE.idle;
    const glow = ctx.createRadialGradient(cx, cy, R * 0.6, cx, cy, R * (ringed ? 1.45 : 1.15));
    glow.addColorStop(0, `rgba(${pal[0].join(",")},${0.18 + energy * 0.25})`);
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(cx, cy, R * 1.5, 0, Math.PI * 2); ctx.fill();
    // sphere body
    ctx.save(); ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.clip();
    ctx.fillStyle = "#05070d"; ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
    ctx.globalCompositeOperation = "lighter";
    const speed = 0.25 + energy * 1.1;
    for (let i = 0; i < 3; i++) {
      const a = t * speed * (i % 2 ? -1 : 1) + i * 2.09;
      const wob = 0.32 + 0.1 * Math.sin(t * (0.7 + i * 0.3) + i);
      const bx = cx + Math.cos(a) * R * wob, by = cy + Math.sin(a * 1.13) * R * wob;
      const br = R * (0.62 + 0.18 * energy + 0.06 * Math.sin(t * 1.7 + i));
      const g = ctx.createRadialGradient(bx, by, 0, bx, by, br);
      const c = pal[i];
      g.addColorStop(0, `rgba(${c.join(",")},${0.55 + energy * 0.35})`);
      g.addColorStop(1, `rgba(${c.join(",")},0)`);
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(bx, by, br, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalCompositeOperation = "source-over";
    const shine = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.45, 0, cx - R * 0.35, cy - R * 0.45, R * 0.9);
    shine.addColorStop(0, "rgba(255,255,255,.22)"); shine.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = shine; ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
    ctx.restore();
    // rim
    ctx.lineWidth = Math.max(1, W / 140); ctx.strokeStyle = "rgba(255,255,255,.16)";
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.stroke();
    if (ringed) { // Rose-style orbit rings
      for (let k = 0; k < 2; k++) {
        const rr = R * (1.22 + k * 0.16), start = t * (k ? -0.6 : 0.9) * (0.6 + energy), len = Math.PI * (0.55 + 0.35 * energy);
        ctx.strokeStyle = `rgba(${pal[k].join(",")},${0.35 + energy * 0.4})`;
        ctx.lineWidth = Math.max(1, W / (k ? 160 : 110)); ctx.lineCap = "round";
        ctx.beginPath(); ctx.arc(cx, cy, rr, start, start + len); ctx.stroke();
        ctx.beginPath(); ctx.arc(cx, cy, rr, start + Math.PI, start + Math.PI + len * 0.5); ctx.stroke();
      }
    }
  }
  const bars = [...document.querySelectorAll("#cp-wave i")];
  let raf = null, lastFrame = 0;
  let frame = function (now) {
    raf = null;
    if (document.hidden) return;
    if (C.layout === "full") {
      // Every full-window mode has the same orb (one renderer): core = big and
      // centred, ambient = resting above the clock, dashboard = hero.
      const fullOrb = fullModeOrb();
      if (!fullOrb) return;
      const ambient = document.body.dataset.mode === "ambient";
      if (now - lastFrame >= 1000 / (C.voice === "idle" || ambient ? 20 : 45)) {
        lastFrame = now;
        energy += (targetEnergy - energy) * 0.08;
        drawOrb(fullOrb, (now - t0) / 1000, !ambient);
      }
      if (!document.body.classList.contains("reduced-motion")) raf = requestAnimationFrame(frame);
      return;
    }
    const fps = C.voice === "idle" ? 20 : 45;
    if (now - lastFrame >= 1000 / fps) {
      lastFrame = now;
      energy += (targetEnergy - energy) * 0.08;
      const t = (now - t0) / 1000;
      if (C.layout === "orb") drawOrb(canvases[0], t, true);
      if (C.layout === "pill") drawOrb(canvases[1], t, false);
      if (C.layout === "panel") drawOrb(canvases[2], t, false);
      if (C.layout === "pill") bars.forEach((b, i) => {
        const active = C.voice === "speaking" || C.voice === "listening";
        const h = active ? 4 + Math.abs(Math.sin(t * (5 + i * 1.3) + i)) * (C.voice === "speaking" ? 18 : 10) : 4;
        b.style.height = h + "px";
        b.style.background = C.voice === "thinking" ? "var(--j-thinking)" : C.voice === "speaking" ? "var(--j-speaking)" : "var(--j-listening)";
      });
    }
    if (!document.body.classList.contains("reduced-motion")) raf = requestAnimationFrame(frame);
  }
  function fullModeOrb() {
    const id = { dash: "d2-orb", core: "core-orb", ambient: "amb-orb" }[document.body.dataset.mode];
    return id ? document.getElementById(id) : null;
  }
  // Draw the current mode's orb right now (used inside a view transition so
  // the incoming orb is already painted when the morph is captured).
  function drawNow() {
    const cv = C.layout === "full" ? fullModeOrb() : null;
    if (cv) drawOrb(cv, (performance.now() - t0) / 1000, document.body.dataset.mode !== "ambient");
  }
  function kick() { if (!raf) raf = requestAnimationFrame(frame); }
  let frames = 0;
  const _frame = frame;
  frame = function (now) { frames++; return _frame(now); };
  setTimeout(() => send("debug", JSON.stringify({ w: innerWidth, h: innerHeight, hidden: document.hidden,
    frames, layout: C.layout, dpr: devicePixelRatio, rm: document.body.classList.contains("reduced-motion") })), 8000);
  document.addEventListener("visibilitychange", kick);

  // ---------------- thread ----------------
  function addMsg(kind, text) {
    if (!text) return;
    const th = $("cp-thread"), empty = $("cp-empty");
    if (empty) empty.remove();
    while (th.children.length > 120) th.removeChild(th.firstChild);
    const d = document.createElement("div");
    d.className = "cp-msg " + kind; d.textContent = text;
    th.appendChild(d); th.scrollTop = th.scrollHeight;
    if (kind === "ai" && C.layout !== "panel") root.dataset.unread = "true";
  }
  function linkify(el, text) {
    el.textContent = "";
    String(text).split(/(https?:\/\/[^\s)]+)/g).forEach((part) => {
      if (/^https?:\/\//.test(part)) {
        const a = document.createElement("a"); a.textContent = part; a.href = "#";
        a.addEventListener("click", (e) => { e.preventDefault(); send("open_url", part); });
        el.appendChild(a);
      } else el.appendChild(document.createTextNode(part));
    });
  }
  function addCard(title, tag, text) {
    const th = $("cp-thread"), empty = $("cp-empty");
    if (empty) empty.remove();
    const card = document.createElement("article");
    card.className = "cp-card" + (String(text).length > 600 ? " collapsed" : "");
    card.innerHTML = `<header><b></b><span></span><button class="cp-icon-btn" title="Copy" aria-label="Copy"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg></button></header><div class="cp-card-body"></div>`;
    card.querySelector("b").textContent = title || "Info";
    card.querySelector("span").textContent = tag || "";
    linkify(card.querySelector(".cp-card-body"), text || "");
    card.querySelector(".cp-card-body").addEventListener("click", () => card.classList.remove("collapsed"));
    card.querySelector("button").addEventListener("click", () => {
      try { navigator.clipboard.writeText(text || ""); } catch (e) { /* ignore */ }
    });
    th.appendChild(card); th.scrollTop = th.scrollHeight;
  }

  // ---------------- input ----------------
  const ta = $("cp-text");
  function syncSend() {
    $("cp-send").disabled = !ta.value.trim();
    ta.style.height = "auto"; ta.style.height = Math.min(110, ta.scrollHeight) + "px";
  }
  function submit(text) {
    text = (text || "").trim(); if (!text) return;
    addMsg("user", text); ta.value = ""; syncSend();
    const a = api();
    if (a && a.on_command) a.on_command(text);
    else setTimeout(() => addMsg("ai", "(No backend attached -- preview mode.) You said: " + text), 400);
  }
  ta.addEventListener("input", syncSend);
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(ta.value); }
  });
  ta.addEventListener("focus", () => send("typing", true));
  ta.addEventListener("blur", () => send("typing", false));
  $("cp-send").addEventListener("click", () => submit(ta.value));
  $("cp-mic").addEventListener("click", () => send("talk"));

  // ---------------- controls ----------------
  $("cp-orb-hit").addEventListener("click", () => send("open_panel"));
  $("cp-orb-hit").addEventListener("contextmenu", (e) => { e.preventDefault(); send("open_panel"); });
  $("cp-pill-canvas").addEventListener("click", () => send("open_panel"));
  $("cp-caption").addEventListener("click", () => send("open_panel"));
  $("cp-pill-close").addEventListener("click", () => send("collapse"));
  $("cp-close").addEventListener("click", () => send("collapse"));
  $("cp-full").addEventListener("click", () => send("open_dashboard"));
  $("cp-pin").addEventListener("click", () => {
    C.pinned = !C.pinned; $("cp-pin").setAttribute("aria-pressed", String(C.pinned)); send("pin", C.pinned);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (C.layout === "panel") send("collapse");
    else if (C.layout === "full" && !document.querySelector(".widget")) send("collapse");
  });
  const collapseBtn = document.getElementById("collapse-btn");
  if (collapseBtn) collapseBtn.addEventListener("click", () => send("collapse"));
  root.addEventListener("mouseenter", () => send("hover", true));
  root.addEventListener("mouseleave", () => send("hover", false));

  // ---------------- bridge ----------------
  const J = window.jarvis || {};
  const wrap = (name, after) => {
    const orig = J[name];
    J[name] = function () { const r = orig ? orig.apply(this, arguments) : undefined; try { after.apply(this, arguments); } catch (e) { console.error(e); } return r; };
  };
  wrap("setState", (v) => {
    C.voice = v; root.dataset.voice = v;
    $("cp-status-text").textContent = LABEL[v] || "Ready";
    targetEnergy = { idle: 0.15, listening: 0.55, thinking: 0.75, speaking: 1, error: 0.4 }[v] || 0.2;
    if (v === "listening") { $("cp-reply").textContent = ""; $("cp-reply").dataset.placeholder = "Listening..."; }
    if (v === "thinking") $("cp-reply").dataset.placeholder = "Thinking...";
    kick();
  });
  wrap("user", (text) => {
    const clean = String(text || "").replace(/^>\s*/, "");
    $("cp-you").textContent = clean;
    if (!C.justTyped) addMsg("user", clean);
  });
  wrap("say", (text) => { C.lastReply = text; $("cp-reply").textContent = text; addMsg("ai", text); });
  const origSetInfo = J.setInfo;
  J.setInfo = function (title, tag, text) {
    if (C.layout === "full") return origSetInfo ? origSetInfo.apply(this, arguments) : undefined;
    addCard(title, tag, text);
  };
  const origLayout = J.setLayout;
  J.setLayout = function (l) {
    const prev = C.layout;
    C.layout = l;
    document.body.dataset.layout = l;
    if (origLayout) origLayout.call(this, l === "full" ? "full" : (l === "orb" ? "mini-orb" : "full"));
    if (l === "panel") {
      root.dataset.unread = "false";
      setTimeout(() => { const th = $("cp-thread"); th.scrollTop = th.scrollHeight; }, 30);
      if (prev !== "panel") tone([660, 880]);
    } else if (prev === "panel" && l !== "full") tone([700, 520]);
    kick();
  };
  J.kickOrb = () => kick();
  J.drawOrbNow = () => drawNow();
  J.setCompanionPinned = (v) => { C.pinned = !!v; $("cp-pin").setAttribute("aria-pressed", String(C.pinned)); };
  J.setSounds = (v) => { C.sounds = !!v; };
  J.focusInput = () => setTimeout(() => ta.focus(), 60);
  J.addCard = (title, tag, text) => addCard(title, tag, text);
  window.jarvis = J;

  // preview: shell.html?layout=panel
  const q = new URLSearchParams(location.search);
  if (q.get("layout")) J.setLayout(q.get("layout"));
  if (q.get("voice")) J.setState(q.get("voice"));
  if (q.get("demo")) {
    J.user("what's on my calendar tomorrow?");
    J.say("You're clear until 2 pm, then Database Management at 2:30 in room 214.");
    addCard("Research", "3 sources", "Bottom line: the RTX 4060 laptops give the best value for local AI under $1,000 [1].\n\nKey findings: 8 GB VRAM runs 7-8B models comfortably [2]...\n\n[1] https://example.com/review\n[2] https://example.com/vram");
  }
})();
