"""Design-system lint (2026-11-08): keeps the UI on the jarvis-design rules."""
import re
import unittest
from pathlib import Path

import app_identity

UI = Path(__file__).resolve().parent.parent / "ui_system"
TOKENS = (UI / "tokens.css").read_text(encoding="utf-8")
STYLES = {n: (UI / n).read_text(encoding="utf-8") for n in ("companion.css", "dashboard.css", "modes.css", "widgets.css")}


def _rgb(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def _lum(rgb):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class DesignSystemTests(unittest.TestCase):
    def test_state_colours_match_the_orb(self):
        js = (UI / "companion.js").read_text(encoding="utf-8")
        for state in ("idle", "listening", "thinking", "speaking", "error"):
            m = re.search(state + r":\s*\[\[(\d+), (\d+), (\d+)\]", js)
            js_rgb = tuple(int(x) for x in m.groups())
            tok = re.search(r"--j-" + state + r":rgb\(([^)]*)\)", TOKENS)
            self.assertEqual(_rgb(tok.group(1)), js_rgb, state)
            self.assertEqual(app_identity.PALETTE[state][0], js_rgb, state)

    def test_no_raw_colours_or_sizes_outside_tokens(self):
        for name, css in STYLES.items():
            hexes = [h for h in re.findall(r"#[0-9a-fA-F]{3,6}\b", css) if h != "#000"]  # #000 = mask only
            self.assertEqual(hexes, [], name)
            self.assertEqual(re.findall(r"font-size:\s*\d", css), [], name)

    def test_aliases_only_in_root(self):
        for name, css in STYLES.items():
            m = re.search(r":root\{([\s\S]*?)\n\}", css)
            if not m:
                continue
            root = m.group(1)
            for decl in re.findall(r"--[\w-]+:([^;]+);", root):
                self.assertTrue(decl.strip().startswith("var(--j-"), f"{name}: {decl}")

    def test_spacing_on_grid(self):
        for name, css in STYLES.items():
            for prop, val in re.findall(r"\b(padding|margin|gap)(?:-\w+)?:([^;}]+)", css):
                for n in re.findall(r"(\d+(?:\.\d+)?)px", val):
                    v = float(n)
                    ok = v in (0, 1) or (v <= 8 and v % 2 == 0) or v % 4 == 0
                    self.assertTrue(ok, f"{name}: {prop}:{val}")

    def test_motion_is_short(self):
        for name, css in STYLES.items():
            for secs in re.findall(r"(?:transition|animation):[^;}]*?(\d*\.\d+)s", css):
                self.assertLessEqual(float(secs), 0.4, name)

    def test_text_contrast(self):
        bg = _rgb("11,15,23")  # --j-bg-raised #0b0f17
        for tok in ("--j-dim", "--j-faint"):
            r, g, b, a = (float(x) for x in re.search(tok + r":rgba\(([^)]*)\)", TOKENS).group(1).split(","))
            mixed = tuple(round(a * c + (1 - a) * k) for c, k in zip((r, g, b), bg))
            ratio = (_lum(mixed) + 0.05) / (_lum(bg) + 0.05)
            self.assertGreaterEqual(ratio, 4.5, tok)

    def test_reduced_motion_and_focus(self):
        self.assertIn("prefers-reduced-motion", TOKENS)
        self.assertIn(":focus-visible", TOKENS)

    def test_ui_scripts_parse(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for js in sorted(UI.glob("*.js")):
            r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{js.name}: {r.stderr[:300]}")
        import tempfile
        html = (UI.parent / "shell.html").read_text(encoding="utf-8")
        for i, m in enumerate(re.finditer(r"<script(?![^>]*src)[^>]*>([\s\S]*?)</script>", html)):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
                f.write(m.group(1))
            r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"shell.html script {i}: {r.stderr[:300]}")

    def test_widget_gallery_is_plain_language(self):
        html = (UI.parent / "shell.html").read_text(encoding="utf-8")
        block = html[html.index("const widgetDefs = {"):html.index("const W_ICONS")]
        for title in re.findall(r"title: '([^']+)'", block):
            self.assertNotIn("//", title)
            self.assertNotEqual(title, title.upper(), title)

    def test_tokens_load_first(self):
        html = (UI.parent / "shell.html").read_text(encoding="utf-8")
        t = html.index("ui_system/tokens.css")
        self.assertLess(t, html.index("ui_system/dashboard.css"))
        self.assertLess(t, html.index("ui_system/companion.css"))


if __name__ == "__main__":
    unittest.main()
