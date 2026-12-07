"""Built-in system calls available to agents (each profile chooses a subset)."""
from __future__ import annotations

import asyncio
import html
import os
import re
import shutil
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from .sandbox import run_command
from .tools import APPROVAL, ToolContext, ToolRegistry

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 AgentOS/1.0"


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr)>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n\n", raw).strip()


def register_builtin_tools(reg: ToolRegistry) -> None:
    # ---------------------------------------------------------------- process control
    @reg.tool(long_running=True)
    async def spawn_agent(ctx: ToolContext, goal: str, profile: str = "general", wait: bool = True,
                          priority: int = 5) -> dict[str, Any]:
        """Start a sub-agent process with a self-contained goal. With wait=true, blocks and returns its result;
        with wait=false, returns its pid immediately (collect it later with wait_agent)."""
        k = ctx.kernel
        child = k.spawn(goal, profile, parent=ctx.pid, priority=priority)
        if not wait:
            return {"pid": child, "state": "pending"}
        proc = await k.wait(child, timeout=None, waiter=ctx.pid)
        return {"pid": child, "state": proc["state"], "result": proc["result"], "error": proc["error"]}

    @reg.tool(long_running=True)
    async def wait_agent(ctx: ToolContext, pid: int, timeout: float = 900) -> dict[str, Any]:
        """Wait for a sub-agent to finish and return its result."""
        proc = await ctx.kernel.wait(int(pid), timeout=float(timeout), waiter=ctx.pid)
        return {"pid": proc["pid"], "state": proc["state"], "result": proc["result"], "error": proc["error"]}

    @reg.tool()
    def list_agents(ctx: ToolContext) -> list[dict[str, Any]]:
        """List the sub-agents this process has started and their states."""
        return [{"pid": p["pid"], "profile": p["profile"], "state": p["state"], "goal": p["goal"][:200]}
                for p in ctx.kernel.ps(parent=ctx.pid)]

    @reg.tool()
    def finish(ctx: ToolContext, result: str) -> str:
        """End this process and return `result` (the complete final answer) to the caller."""
        return result

    # ---------------------------------------------------------------- files (workspace-jailed)
    @reg.tool()
    def read_file(ctx: ToolContext, path: str) -> str:
        """Read a text file from your workspace."""
        return ctx.kernel.workspace_for(ctx.pid).read(path)

    @reg.tool()
    def write_file(ctx: ToolContext, path: str, content: str, append: bool = False) -> str:
        """Write (or append to) a text file in your workspace. Creates folders as needed."""
        n = ctx.kernel.workspace_for(ctx.pid).write(path, content, append=append)
        return f"wrote {n} chars to {path}"

    @reg.tool()
    def list_files(ctx: ToolContext, path: str = ".") -> list[str]:
        """List files in your workspace (recursively)."""
        return ctx.kernel.workspace_for(ctx.pid).list(path)

    # ---------------------------------------------------------------- memory
    @reg.tool()
    def remember(ctx: ToolContext, content: str, tags: str = "") -> str:
        """Save a fact to long-term memory, shared by all agents and kept across restarts."""
        mid = ctx.kernel.memory.remember(content, tags, pid=ctx.pid)
        return f"saved memory #{mid}"

    @reg.tool()
    def recall(ctx: ToolContext, query: str, k: int = 5) -> list[dict[str, Any]]:
        """Search long-term memory by keywords."""
        return [{"id": m["id"], "content": m["content"], "tags": m["tags"]}
                for m in ctx.kernel.memory.recall(query, k=int(k))]

    # ---------------------------------------------------------------- web
    @reg.tool()
    async def web_fetch(ctx: ToolContext, url: str) -> str:
        """Download a web page and return its readable text."""
        if urlparse(url).scheme not in ("http", "https"):
            return "error: only http(s) URLs are allowed"
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(url)
        ctype = r.headers.get("content-type", "")
        body = html_to_text(r.text) if "html" in ctype or r.text.lstrip()[:1] == "<" else r.text
        return f"[HTTP {r.status_code}] {r.url}\n\n{body[:15000]}"

    @reg.tool()
    async def web_search(ctx: ToolContext, query: str, k: int = 8) -> list[dict[str, str]] | str:
        """Search the web (DuckDuckGo, no API key). Returns titles, URLs and snippets."""
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(f"https://html.duckduckgo.com/html/?q={quote_plus(query)}")
        if r.status_code != 200:
            return f"error: search returned HTTP {r.status_code}"
        results = []
        blocks = re.findall(r'(?s)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                            r.text)
        for href, title, rest in blocks:
            if "uddg=" in href:
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
            snip = re.search(r'(?s)class="result__snippet"[^>]*>(.*?)</a>', rest)
            results.append({"title": html_to_text(title), "url": href,
                            "snippet": html_to_text(snip.group(1)) if snip else ""})
            if len(results) >= int(k):
                break
        return results or "no results (the search page may have changed or blocked the request; try web_fetch)"

    # ---------------------------------------------------------------- execution (need approval)
    @reg.tool()
    def edit_file(ctx: ToolContext, path: str, old: str, new: str, replace_all: bool = False) -> str:
        """Replace exact text in a file. `old` must match exactly once unless replace_all=true.
        Use this for small, precise edits instead of rewriting the whole file."""
        ws = ctx.kernel.workspace_for(ctx.pid)
        p = ws.resolve(path)
        if not p.is_file():
            return f"error: {path} does not exist (use write_file to create it)"
        text = p.read_text(encoding="utf-8")
        n = text.count(old)
        if not old or n == 0:
            return "error: `old` text not found; read the file again and copy the exact text"
        if n > 1 and not replace_all:
            return f"error: `old` matches {n} places; include more surrounding lines or set replace_all=true"
        p.write_text(text.replace(old, new) if replace_all else text.replace(old, new, 1), encoding="utf-8")
        return f"edited {path} ({n if replace_all else 1} replacement{'s' if replace_all and n > 1 else ''})"

    @reg.tool()
    def search_files(ctx: ToolContext, pattern: str, path: str = ".", regex: bool = False) -> list[str] | str:
        """Search text files for a string (or regex). Returns up to 200 'file:line: text' matches."""
        ws = ctx.kernel.workspace_for(ctx.pid)
        base = ws.resolve(path)
        try:
            rx = re.compile(pattern if regex else re.escape(pattern))
        except re.error as e:
            return f"error: bad regex: {e}"
        hits: list[str] = []
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for f in files:
            rel = f.relative_to(ws.root)
            if not f.is_file() or any(part.startswith(".") or part in ("node_modules", "__pycache__", "venv")
                                      for part in rel.parts):
                continue
            try:
                if f.stat().st_size > 2_000_000:
                    continue
                for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{rel.as_posix()}:{i}: {line.strip()[:200]}")
                        if len(hits) >= 200:
                            return hits + ["...[more matches truncated]"]
            except (UnicodeDecodeError, OSError):
                continue
        return hits or "no matches"

    @reg.tool(risk=APPROVAL, safe_in_sandbox=True)
    async def run_shell(ctx: ToolContext, command: str, timeout: int = 60) -> dict[str, Any]:
        """Run a shell command in your workspace folder. Needs approval unless the Docker sandbox is on."""
        cfg = ctx.kernel.config
        return await run_command(command, ctx.kernel.workspace_for(ctx.pid).root,
                                 timeout=min(float(timeout), cfg.shell_timeout * 10),
                                 max_output=cfg.tool_output_limit, docker_image=cfg.docker_image)

    @reg.tool(risk=APPROVAL, long_running=True)
    async def claude_code(ctx: ToolContext, task: str, timeout: int = 900) -> str:
        """Hand a coding task to Claude Code (the `claude` CLI) running in the workspace. Requires approval."""
        exe = shutil.which("claude")
        if not exe:
            return "error: Claude Code CLI ('claude') is not installed or not on PATH"
        proc = await asyncio.create_subprocess_exec(
            exe, "-p", task, "--output-format", "text",
            cwd=str(ctx.kernel.workspace_for(ctx.pid).root), env=dict(os.environ),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=float(timeout))
        except asyncio.TimeoutError:
            proc.kill()
            return f"error: Claude Code timed out after {timeout}s"
        text = out.decode("utf-8", "replace")
        if proc.returncode != 0:
            text += "\n[stderr]\n" + err.decode("utf-8", "replace")[-3000:]
        return text

    # ---------------------------------------------------------------- misc
    @reg.tool()
    def get_time(ctx: ToolContext) -> str:
        """Current local date and time."""
        return datetime.now().astimezone().isoformat(timespec="seconds")
