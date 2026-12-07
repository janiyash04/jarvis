/* Widget behaviour (2026-11-08): Esc closes the widget you used last (before
   Esc collapses the window), and clicking outside the gallery closes it. */
(function () {
  "use strict";
  const J = window.jarvis || {};
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const menu = document.getElementById("wmenu");
    if (menu && menu.classList.contains("open")) {
      document.getElementById("menu-btn").click();
      e.stopImmediatePropagation(); e.preventDefault(); return;
    }
    const open = [...document.querySelectorAll("#widgets .widget:not(.w-leave)")];
    if (!open.length || document.body.dataset.layout !== "full") return;
    const top = open.reduce((a, b) => ((+b.style.zIndex || 0) > (+a.style.zIndex || 0) ? b : a));
    const btn = top.querySelector(".w-close");
    if (btn) { btn.click(); e.stopImmediatePropagation(); e.preventDefault(); }
  }, true);
  document.addEventListener("pointerdown", (e) => {
    const menu = document.getElementById("wmenu"), btn = document.getElementById("menu-btn");
    if (!menu || !menu.classList.contains("open")) return;
    if (menu.contains(e.target) || (btn && btn.contains(e.target))) return;
    btn.click();
  });
  window.jarvis = J;
})();
