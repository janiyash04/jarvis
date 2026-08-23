"""
Semantic (vector) recall for long-term memory -- 2026-07-21 (capability audit
#2d: "is it a semantic search vector database?" -- it wasn't).

memory.py stored facts in SQLite and recalled them with a substring LIKE query,
so "what car do I drive" would never surface "my vehicle is a blue Civic" -- no
shared words, no match. This adds real content-addressable recall: each fact is
embedded into a vector, and a query is matched by cosine similarity to MEANING
rather than exact words.

Design choices that keep it light and consistent with v1:
- Embeddings come from OLLAMA (its /api/embeddings endpoint, stdlib urllib), so
  there is NO heavy pip dependency (no torch/sentence-transformers) -- it reuses
  the local model stack already wired in. Pull one embed model once:
  `ollama pull nomic-embed-text` (override via OLLAMA_EMBED_MODEL in .env).
- Vectors live in the same jarvis_memory.db, one row per fact id. Cosine is
  computed in pure Python -- fine for one person's few hundred facts.
- EVERYTHING degrades to None/[]: if Ollama or the embed model isn't available,
  memory.recall_facts silently falls back to the old LIKE search. Semantic
  recall is a strict upgrade, never a new failure mode.
"""

import json
import math
import sqlite3
import urllib.request
from pathlib import Path

_DB_PATH = Path(__file__).parent / "jarvis_memory.db"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS fact_vectors ("
        "fact_id INTEGER PRIMARY KEY, vec TEXT NOT NULL)"
    )
    return conn


def _settings():
    import config
    url = getattr(config, "OLLAMA_URL", "http://localhost:11434").rstrip("/")
    model = getattr(config, "OLLAMA_EMBED_MODEL", "nomic-embed-text")
    return url, model


def embed(text: str, *, timeout: float = 20.0):
    """Returns an embedding vector for `text`, or None on any failure (Ollama
    down, embed model not pulled, etc.). Never raises."""
    text = (text or "").strip()
    if not text:
        return None
    url, model = _settings()
    payload = json.dumps({"model": model, "prompt": text}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/api/embeddings", data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        vec = body.get("embedding")
        return vec if isinstance(vec, list) and vec else None
    except Exception:
        return None


def _cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return -1.0
    return dot / (na * nb)


def index_fact(fact_id: int, text: str) -> bool:
    """Best-effort: embed a fact and store its vector. Returns False (never
    raises) if embedding wasn't possible, so the caller can carry on."""
    vec = embed(text)
    if vec is None:
        return False
    try:
        conn = _conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO fact_vectors (fact_id, vec) VALUES (?, ?)",
                (int(fact_id), json.dumps(vec)),
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception:
        return False


def search_facts(query: str, limit: int = 5, min_score: float = 0.55):
    """Returns up to `limit` remembered fact strings most semantically similar
    to `query`, best first. Returns [] if embeddings are unavailable so the
    caller falls back to keyword search."""
    qvec = embed(query)
    if qvec is None:
        return []
    try:
        conn = _conn()
        try:
            rows = conn.execute(
                "SELECT fv.fact_id, fv.vec, f.fact "
                "FROM fact_vectors fv JOIN facts f ON f.id = fv.fact_id"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    scored = []
    for _fid, vec_json, fact in rows:
        try:
            score = _cosine(qvec, json.loads(vec_json))
        except Exception:
            continue
        if score >= min_score:
            scored.append((score, fact))
    scored.sort(reverse=True)
    return [fact for _score, fact in scored[:limit]]


def backfill() -> int:
    """Indexes any stored facts that don't yet have a vector (e.g. facts saved
    before this module existed). Returns how many were newly indexed. Safe to
    call at startup; a no-op if Ollama/embeddings aren't available."""
    if embed("warmup probe") is None:
        return 0  # embeddings unavailable -- don't churn
    try:
        conn = _conn()
        try:
            missing = conn.execute(
                "SELECT f.id, f.fact FROM facts f "
                "LEFT JOIN fact_vectors fv ON fv.fact_id = f.id "
                "WHERE fv.fact_id IS NULL"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return 0
    n = 0
    for fid, fact in missing:
        if index_fact(fid, fact):
            n += 1
    return n
