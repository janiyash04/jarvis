"""Command line: agentos serve | run | ps | logs | kill | memory | timer"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time

from .config import Config
from .kernel import Kernel


async def _ask_terminal(info: dict) -> bool:
    print(f"\n[approval] pid {info['pid']} wants to run {info['tool']}:")
    print(json.dumps(info["args"], indent=2, ensure_ascii=False))
    answer = await asyncio.to_thread(input, "Allow? [y/N] ")
    return answer.strip().lower() in ("y", "yes")


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .api import create_app

    cfg = Config()
    if args.host not in ("127.0.0.1", "localhost") and not cfg.api_token:
        sys.exit("Refusing to listen on a public interface without AGENTOS_TOKEN set (agents can run shell commands).")
    kernel = Kernel(cfg)
    print(f"AgentOS dashboard: http://{args.host}:{args.port}   home: {cfg.home}   model: {cfg.model}")
    uvicorn.run(create_app(kernel), host=args.host, port=args.port, log_level="warning")


def cmd_run(args: argparse.Namespace) -> None:
    async def main() -> int:
        kernel = Kernel(Config(), approval_handler=_ask_terminal)
        async with kernel:
            pid = kernel.spawn(args.goal, args.profile)
            print(f"spawned pid {pid} ({args.profile}); Ctrl+C to stop")
            seen = 0

            def show(entry: dict) -> None:
                nonlocal seen
                if args.quiet:
                    return
                d = entry["data"]
                if entry["kind"] == "spawn" and entry["pid"] != pid:
                    print(f"  + pid {entry['pid']} [{d['profile']}] {d['goal'][:100]}")
                elif entry["kind"] == "syscall":
                    print(f"  pid {entry['pid']} → {d['tool']}({json.dumps(d['args'], ensure_ascii=False)[:120]})")
                elif entry["kind"] == "exit" and entry["pid"] != pid:
                    print(f"  ✓ pid {entry['pid']} {d['state']}")
                elif entry["kind"] == "review":
                    print(f"  {'✓ approved' if d['approved'] else '✗ changes requested'} by reviewer: {d['verdict'][:150]}")
                elif entry["kind"] == "merge":
                    print(f"  merged {d['applied']}" + (f"  conflicts {d['conflicts']}" if d["conflicts"] else ""))
                elif entry["kind"] == "model_error":
                    print(f"  ! model error (attempt {d['attempt']}): {d['error'][:200]}")
                seen += 1

            kernel.subscribe(show)
            try:
                proc = await kernel.wait(pid)
            except (KeyboardInterrupt, asyncio.CancelledError):
                kernel.kill(pid, "interrupted")
                return 130
            print(f"\n=== pid {pid} {proc['state']} ===")
            print(proc["result"] or proc["error"] or "")
            return 0 if proc["state"] == "done" else 1

    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(130)


def cmd_ps(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    rows = k.ps(state=args.state, limit=args.limit)
    print(f"{'PID':>5} {'PARENT':>6} {'PROFILE':<13} {'STATE':<8} {'STEPS':>5}  GOAL")
    for p in rows:
        print(f"{p['pid']:>5} {p['parent'] or '':>6} {p['profile']:<13} {p['state']:<8} {p['steps']:>5}  {p['goal'][:70]}")


def cmd_show(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    p = k.get(args.pid, with_messages=args.full)
    if not p:
        sys.exit("no such process")
    print(json.dumps(p, indent=2, ensure_ascii=False, default=str))


def cmd_logs(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    for e in k.logs(pid=args.pid, limit=args.limit):
        ts = time.strftime("%H:%M:%S", time.localtime(e["ts"]))
        print(f"{ts} {('pid ' + str(e['pid'])) if e['pid'] else '':<8} {e['kind']:<18} {json.dumps(e['data'], ensure_ascii=False)[:200]}")


def cmd_kill(args: argparse.Namespace) -> None:
    # Marks it killed in the process table; a running server notices on its next step.
    k = Kernel(Config())
    print("killed" if k.kill(args.pid, "killed from CLI") else "not running")


def cmd_diff(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    ch, text = k.changes(args.pid)
    print(ch.summary())
    print(text)


def cmd_clean(args: argparse.Namespace) -> None:
    cleaned = Kernel(Config()).clean_sandboxes()
    print(f"removed private workspaces of: {cleaned}" if cleaned else "nothing to clean")


def cmd_memory(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    if args.add:
        print(f"saved #{k.memory.remember(args.add, args.tags)}")
        return
    rows = k.memory.recall(args.query, 20) if args.query else k.memory.recent(20)
    for m in rows:
        print(f"#{m['id']} [{m['tags']}] {m['content']}")


def cmd_timer(args: argparse.Namespace) -> None:
    k = Kernel(Config())
    if args.action == "add":
        tid = k.add_timer(args.name, args.goal, args.every, args.profile, once=args.once)
        print(f"timer #{tid} added (runs while `agentos serve` is up)")
    elif args.action == "rm":
        print("removed" if k.remove_timer(args.id) else "no such timer")
    else:
        for t in k.timers():
            nxt = time.strftime("%Y-%m-%d %H:%M", time.localtime(t["next_run"]))
            print(f"#{t['id']} {t['name']} every {t['interval']:.0f}s next {nxt} [{t['profile']}] "
                  f"{'(disabled)' if not t['enabled'] else ''} {t['goal'][:60]}")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="agentos", description="An operating system layer for AI agents.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="start the kernel + dashboard/API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("run", help="run one goal in the terminal (approvals asked here)")
    s.add_argument("goal")
    s.add_argument("-p", "--profile", default="orchestrator")
    s.add_argument("-q", "--quiet", action="store_true")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("ps", help="list processes")
    s.add_argument("--state")
    s.add_argument("-n", "--limit", type=int, default=30)
    s.set_defaults(func=cmd_ps)

    s = sub.add_parser("show", help="show one process")
    s.add_argument("pid", type=int)
    s.add_argument("--full", action="store_true", help="include the transcript")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("logs", help="audit log")
    s.add_argument("--pid", type=int)
    s.add_argument("-n", "--limit", type=int, default=50)
    s.set_defaults(func=cmd_logs)

    s = sub.add_parser("kill", help="kill a process and its children")
    s.add_argument("pid", type=int)
    s.set_defaults(func=cmd_kill)

    s = sub.add_parser("diff", help="pending changes of a coding agent's private workspace")
    s.add_argument("pid", type=int)
    s.set_defaults(func=cmd_diff)

    s = sub.add_parser("clean", help="delete private workspaces of finished agents")
    s.set_defaults(func=cmd_clean)

    s = sub.add_parser("memory", help="search or add long-term memory")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--add")
    s.add_argument("--tags", default="")
    s.set_defaults(func=cmd_memory)

    s = sub.add_parser("timer", help="scheduled agents")
    s.add_argument("action", choices=["add", "rm", "ls"])
    s.add_argument("--name", default="job")
    s.add_argument("--goal", default="")
    s.add_argument("--every", type=float, default=3600, help="seconds")
    s.add_argument("--profile", default="orchestrator")
    s.add_argument("--once", action="store_true")
    s.add_argument("--id", type=int)
    s.set_defaults(func=cmd_timer)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
