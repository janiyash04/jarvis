import os, sys, time, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = []
from desktop.runtime import get_desktop_manager
dm = get_desktop_manager()
apps = dm.applications
def snap():
    return [(w.handle, w.process_id, w.title) for w in apps.windows.list_windows()]
for name in ("notepad", "calculator"):
    rec = apps.resolver.resolve(name)
    out.append(f"== {name}: record={rec}")
    before = snap()
    t = time.time()
    res = apps.open(name, timeout=12)
    out.append(f"status={res.status} took={time.time()-t:.1f}s data={json.dumps(res.data, default=str)}")
    time.sleep(2)
    after = snap()
    new = [w for w in after if w not in before]
    out.append(f"new windows after: {new}")
    act = apps.windows.get_active_window()
    out.append(f"active: {act}")
    import ctypes
    for handle, pid, title in after:
        is_target = (title == "Calculator") if name == "calculator" else (title == "Notepad" or title.endswith(" - Notepad"))
        if is_target:
            ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0)
    time.sleep(2)
    left = [w for w in snap() if w[2] in ("Calculator", "Notepad") or w[2].endswith(" - Notepad")]
    out.append(f"left open after close: {left}")
open("evals/results/debug_open.txt", "w").write("\n".join(map(str, out)))
