/* Core + Ambient behaviour (2026-11-08): greeting, live caption, ask box,
   tap-the-orb-to-talk, ambient wake-on-mouse, and a gentle drift to Ambient
   when nobody has used the full window for a while. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const J = window.jarvis || {};
  const api = () => (window.pywebview && window.pywebview.api) || null;
  const mode = () => document.body.dataset.mode;
  const full = () => document.body.dataset.layout === "full";
  let name = "";

  function greet() {
    const h = new Date().getHours();
    const part = h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
    if ($("core-title")) $("core-title").textContent = part + (name ? ", " + name : "") + ".";
  }
  greet(); setInterval(greet, 60000);
  const origName = J.setUserName;
  J.setUserName = function (n) { name = String(n || "").trim(); greet(); return origName ? origName.apply(this, arguments) : undefined; };

  // live caption under the orb in Core
  const cap = $("core-caption");
  function caption(you, reply) {
    if (!cap) return;
    if (you != null) { $("core-you").textContent = you; $("core-reply").textContent = ""; }
    if (reply != null) $("core-reply").textContent = reply;
    cap.classList.toggle("on", Boolean($("core-you").textContent || $("core-reply").textContent));
  }
  const origUser = J.user, origSay = J.say;
  J.user = function (t) { caption(String(t || "").replace(/^>\s*/, ""), null); return origUser ? origUser.apply(this, arguments) : undefined; };
  J.say = function (t) { caption(null, String(t || "")); return origSay ? origSay.apply(this, arguments) : undefined; };

  // ask box: same path as the dashboard's box
  const ask = $("core-cmd");
  if (ask) ask.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const v = ask.value.trim(); if (!v) return;
    ask.value = "";
    caption(v, null);
    const cmd = $("cmd");
    if (cmd) { cmd.value = v; cmd.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); }
  });
  document.querySelectorAll("[data-local-mode]").forEach((b) =>
    b.addEventListener("click", () => J.setMode && J.setMode(b.dataset.localMode)));

  // tap the orb to talk; in Ambient a tap wakes to Core
  const talk = () => { const a = api(); if (a && a.on_ui) a.on_ui("talk", ""); };
  if ($("core-orb")) $("core-orb").addEventListener("click", talk);
  if ($("amb-orb")) $("amb-orb").addEventListener("click", () => J.setMode && J.setMode("core"));

  // Ambient: chrome and cursor sleep until the mouse moves
  let awakeTimer = null, lastUse = Date.now();
  function awake() {
    lastUse = Date.now();
    document.body.classList.add("j-awake");
    clearTimeout(awakeTimer);
    awakeTimer = setTimeout(() => document.body.classList.remove("j-awake"), 3000);
  }
  ["mousemove", "mousedown", "keydown", "wheel"].forEach((ev) => document.addEventListener(ev, awake, { passive: true }));
  document.addEventListener("keydown", (e) => {
    if (mode() === "ambient" && full() && e.key !== "Escape") J.setMode && J.setMode("core");
  });

  // voice activity counts as use; any voice turn wakes Ambient into Core
  const origState = J.setState;
  J.setState = function (v) {
    if (v && v !== "idle") { lastUse = Date.now(); if (mode() === "ambient" && full() && J.setMode) J.setMode("core"); }
    return origState ? origState.apply(this, arguments) : undefined;
  };

  // drift: 5 quiet minutes in Core -> Ambient (the Dashboard is never left on its own)
  setInterval(() => {
    if (full() && mode() === "core" && Date.now() - lastUse > 5 * 60 * 1000 && !document.hidden && J.setMode) J.setMode("ambient");
  }, 15000);

  window.jarvis = J;
})();
