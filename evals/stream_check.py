"""Time-to-first-audio: streamed vs whole-reply Piper TTS. Writes evals/results/stream.md."""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
import pygame, voice

TEXT = ("Your calendar is clear tomorrow, sir. The weather looks mild, around eighteen degrees. "
        "I'd suggest using the free morning for that assignment. Shall I set a reminder?")
first = {}
_orig_play = pygame.mixer.music.play
def _play(*a, **k):
    first.setdefault("t", time.time())
    return _orig_play(*a, **k)
pygame.mixer.music.play = _play
pygame.mixer.music.set_volume(0.25)

rows = []
for label, stream in (("whole reply (old)", False), ("streamed (new)", True)):
    voice._STREAM_TTS = stream
    first.clear(); t = time.time()
    voice.speak(TEXT)
    total = time.time() - t
    rows.append(f"| {label} | {first.get('t', t) - t:.2f}s | {total:.2f}s |")
    print(rows[-1], flush=True)
    time.sleep(0.5)
os.makedirs("evals/results", exist_ok=True)
open("evals/results/stream.md", "w").write("| Mode | First audio | Total |\n|---|---|---|\n" + "\n".join(rows) + "\n")
