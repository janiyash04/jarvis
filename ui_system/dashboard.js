/* Dashboard redesign helpers (2026-11-07): greeting, date, voice chip,
   assignments card, quick-action tiles. Hooks the existing bridge. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const J = window.jarvis || {};
  let name = "";
  function greet() {
    const h = new Date().getHours();
    const part = h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
    if ($("d2-hello")) $("d2-hello").textContent = part + (name ? ", " + name : "");
    if ($("d2-date")) $("d2-date").textContent = new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  }
  greet(); setInterval(greet, 60000);
  J.setUserName = (n) => { name = String(n || "").trim(); greet(); };

  const LABEL = { idle: "Ready", listening: "Listening", thinking: "Thinking", speaking: "Speaking", error: "Error" };
  const origState = J.setState;
  J.setState = function (v) {
    const r = origState ? origState.apply(this, arguments) : undefined;
    ["listening", "thinking", "speaking", "error"].forEach((k) => document.body.classList.toggle("d2-" + k, v === k));
    if (window.jarvis && window.jarvis.kickOrb) window.jarvis.kickOrb();
    const chip = $("d2-voice-chip");
    if (chip) { chip.textContent = LABEL[v] || "Ready"; chip.style.color = v === "idle" || !LABEL[v] ? "" : "var(--j-" + v + ")"; }  // the orb's colour for this state
    return r;
  };
  const origAssign = J.setAssignments;
  J.setAssignments = function (text) {
    const r = origAssign ? origAssign.apply(this, arguments) : undefined;
    if ($("d2-assign")) $("d2-assign").textContent = (text || "").trim() || "No assignments found.";
    return r;
  };
  const origChart = J.setChart;
  J.setChart = function (series, label, delta, up) {
    const r = origChart ? origChart.apply(this, arguments) : undefined;
    const t = $("chart-title"); if (t && label) t.textContent = String(label).replace(/\b\w/g, (c) => c.toUpperCase());
    if (Array.isArray(series) && series.length > 1 && $("chart-box")) $("chart-box").classList.add("has-data");
    return r;
  };
  // (tiles use data-command, which shell.html already wires to the ask box)
  window.jarvis = J;
})();
