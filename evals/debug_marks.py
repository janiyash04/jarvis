import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
import ui_targets
from PIL import ImageGrab
out = []
t = time.time()
targets, space = ui_targets.collect()
out.append(f"collect: {len(targets)} targets in {time.time()-t:.2f}s, uia space={space}")
img = ImageGrab.grab()
out.append(f"screenshot size={img.size}")
import pyautogui
out.append(f"input size={pyautogui.size()}")
for tg in targets[:40]:
    out.append(tg.label() + f" rect=({tg.left},{tg.top},{tg.right},{tg.bottom})")
marked = ui_targets.draw_marks(img, targets, space)
marked.thumbnail((1600, 1000))
marked.save(os.path.join(ROOT, "evals", "results", "marks_preview.png"))
open(os.path.join(ROOT, "evals", "results", "marks_debug.txt"), "w", encoding="utf-8").write("\n".join(out))
