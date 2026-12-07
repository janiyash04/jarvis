"""Manager + specialist AIs (specialists.py, 2026-11-07)."""
import types

import pytest

import specialists


def _prov(name):
    return types.SimpleNamespace(name=name, model=f"{name}-m", api_key="k", base_url="https://x.invalid",
                                 extra_headers=())


def test_role_order_and_fallthrough(monkeypatch):
    import free_brain
    monkeypatch.setattr(free_brain, "available", lambda: [_prov("groq"), _prov("nvidia"), _prov("cerebras")])
    calls = []

    def chat(p, prompt, system, max_tokens, timeout):
        calls.append(p.name)
        if p.name == "nvidia":
            raise RuntimeError("429 quota")
        return f"answer from {p.name}"
    monkeypatch.setattr(specialists, "_chat", chat)
    monkeypatch.setattr(free_brain, "mark_failure", lambda *a, **k: 0)
    text, who = specialists.ask("research", "q")
    assert calls[:2] == ["nvidia", "cerebras"] and text == "answer from cerebras"
    calls.clear()
    assert specialists.ask("quick", "q")[0] == "answer from groq"


def test_gemini_is_last_resort(monkeypatch):
    import free_brain
    monkeypatch.setattr(free_brain, "available", lambda: [])
    monkeypatch.setattr(specialists, "_gemini", lambda p, s: "gemini text")
    assert specialists.ask("writing", "q") == ("gemini text", "gemini (fallback)")
    with pytest.raises(RuntimeError):
        specialists.ask("writing", "q", allow_gemini=False)


def test_citation_check():
    assert specialists.has_citations("Laptops got cheaper [2].", 3)
    assert not specialists.has_citations("No sources here.", 3)
    assert not specialists.has_citations("Bogus [9].", 3)


def test_research_retries_without_citations(monkeypatch):
    monkeypatch.setattr(specialists, "_gather", lambda t: [("A", "https://a", "text " * 80)])
    replies = iter([("no cites", "nvidia"), ("cited [1]", "nvidia")])
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: next(replies))
    out = specialists.research_brief("laptops")
    assert out["ok"] and out["cited"] and out["brief"] == "cited [1]"


def test_delegate_runs_in_background(monkeypatch):
    done = []
    monkeypatch.setattr(specialists, "_run_research_job", lambda *a: done.append(a))
    out = specialists.delegate_research("best laptops under $1000")
    assert out["status"] == "ok"
    import time; time.sleep(0.05)
    assert done and done[0][1] == "best laptops under $1000"
    assert specialists.delegate_research("")["status"] == "needs_user"


def test_catalog_has_delegate_tool():
    from agent import catalog
    assert catalog.get("research.delegate") is not None
