import cProfile, io, os, pstats, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
out = []
def t(label, fn):
    s = time.time()
    try: r = fn()
    except Exception as e: r = f"ERR {e}"
    out.append(f"{label}: {time.time()-s:.2f}s")
    return r
import gemini_client as gc, conversation_log, context
conversation_log.log_turn = lambda *a, **k: None
q = "What's the capital of Australia?"
t("context.snapshot", lambda: context.snapshot(q))
t("compose prompt", lambda: gc._prompt_composer.compose(q))
t("seed history", lambda: gc._seed_history())
t("router.try_local", lambda: __import__("router").try_local(q))
t("router.try_local_model", lambda: __import__("router").try_local_model(q))
t("escalate.try_local_command", lambda: __import__("escalate").try_local_command(q, gc._run_turn))
prof = cProfile.Profile()
prof.enable(); s = time.time(); gc.ask(q); total = time.time() - s; prof.disable()
out.append(f"ask total: {total:.2f}s")
buf = io.StringIO()
pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(45)
out.append(buf.getvalue())
open(os.path.join(ROOT, "evals", "results", "latency_deep.txt"), "w", encoding="utf-8").write("\n".join(out))
