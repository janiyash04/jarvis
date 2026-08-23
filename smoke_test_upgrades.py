"""
Smoke test for the 2026-07-21 capability-audit upgrades.

Run once on the real machine after installing the deps:
    python smoke_test_upgrades.py

It only READS and probes -- it never clicks, types, or changes anything. Each
line is a green [ OK ] or red [FAIL]/[warn] with a short detail, so you can see
at a glance which of the new features are live and which need attention.
"""

import sys
import time

_G = "\033[92m"; _R = "\033[91m"; _Y = "\033[93m"; _0 = "\033[0m"


def ok(label, detail=""):
    print(f"  [{_G} OK {_0}] {label}" + (f"  -- {detail}" if detail else ""))


def warn(label, detail=""):
    print(f"  [{_Y}warn{_0}] {label}" + (f"  -- {detail}" if detail else ""))


def fail(label, detail=""):
    print(f"  [{_R}FAIL{_0}] {label}" + (f"  -- {detail}" if detail else ""))


def section(t):
    print(f"\n=== {t} ===")


def main():
    print("JARVIS upgrade smoke test\n" + "-" * 40)

    section("1. New modules import cleanly")
    mods = ["critic", "ocr_tools", "stt_whisper", "skill_forge", "demo_recorder",
            "ui_task_runner", "workflow_predictor", "vitals_monitor",
            "panic_hotkey", "semantic_memory", "router"]
    for m in mods:
        try:
            __import__(m)
            ok(m)
        except Exception as e:
            fail(m, f"{type(e).__name__}: {e}")

    section("2. Optional dependencies")
    for name, mod in [("pynput (kill-hotkey + demo recorder)", "pynput"),
                      ("rapidocr-onnxruntime (OCR)", "rapidocr_onnxruntime"),
                      ("faster-whisper (accented STT)", "faster_whisper")]:
        try:
            __import__(mod)
            ok(name)
        except Exception as e:
            warn(name, f"not importable: {e}")

    section("3. Local OCR engine")
    try:
        import ocr_tools
        if ocr_tools._load_engine() is not None:
            ok("OCR engine loaded", ocr_tools._engine_kind)
            t0 = time.time()
            txt = ocr_tools.read_screen_text()
            ok("read_screen_text ran", f"{len(txt)} chars in {time.time()-t0:.1f}s")
        else:
            warn("OCR engine not available", "install rapidocr-onnxruntime")
    except Exception as e:
        fail("OCR", f"{type(e).__name__}: {e}")

    section("4. Whisper STT")
    try:
        import stt_whisper
        ok("faster-whisper importable" if stt_whisper.available() else "not available",
           "model loads lazily on first real transcription")
    except Exception as e:
        fail("Whisper", f"{type(e).__name__}: {e}")

    section("5. Ollama-backed features")
    try:
        import semantic_memory
        v = semantic_memory.embed("smoke test sentence")
        if v:
            ok("semantic memory embeddings", f"nomic-embed-text -> {len(v)}-dim vector")
        else:
            warn("embeddings returned nothing", "is `ollama pull nomic-embed-text` done + Ollama running?")
    except Exception as e:
        fail("semantic memory", f"{type(e).__name__}: {e}")
    try:
        import router
        ok("router local tier ready" if router._ollama_ready() else "Ollama chat model not reachable",
           "for the free local answer tier")
    except Exception as e:
        fail("router", f"{type(e).__name__}: {e}")

    section("6. Logic checks (no hardware)")
    try:
        import critic
        a1, _ = critic._parse("APPROVE")
        a2, _ = critic._parse("REJECT: bad")
        ok("critic verdict parsing", "APPROVE/REJECT correct") if (a1 and not a2) else fail("critic parsing")
    except Exception as e:
        fail("critic", f"{type(e).__name__}: {e}")
    try:
        import workflow_predictor
        n = len(workflow_predictor.analyze())
        ok("workflow predictor reads history", f"{n} recurring pattern(s) so far")
    except Exception as e:
        fail("workflow predictor", f"{type(e).__name__}: {e}")

    section("7. Full tool wiring (imports gemini_client -> all tools)")
    try:
        import gemini_client  # noqa: F401
        n = len(getattr(gemini_client, "_TOOLS", []))
        ok("gemini_client imports", f"{n} tools registered")
    except Exception as e:
        fail("gemini_client", f"{type(e).__name__}: {e}  (this one blocks startup -- fix first)")

    print("\n" + "-" * 40)
    print("Done. Green = live, yellow = optional/needs a pull, red = needs a fix.")
    print("If everything above is green, try in a live session:")
    print('  "find the Save button and click it"  (OCR + muscle executor together)')


if __name__ == "__main__":
    sys.exit(main())
