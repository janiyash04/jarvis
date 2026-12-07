import sys, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
out = []
import game_mode
out.append(f"jarvis_memory_mb={game_mode.jarvis_memory_mb()}")
game_mode._trim_memory(); game_mode._set_priority(True); game_mode._set_priority(False)
out.append(f"after_trim_mb={game_mode.jarvis_memory_mb()}")
from release.crash_recovery import system_boot_time
out.append(f"boot_time={system_boot_time()}")
import vitals_monitor
out.append(f"idle_seconds={vitals_monitor._user_idle_seconds():.0f}")
import voice
shutil.rmtree(voice._TMP_DIR, ignore_errors=True)
out.append(f"tmp_recreated={voice._tmp_dir().is_dir()}")
(Path(__file__).resolve().parent / "results" / "probe_1114.txt").write_text("\n".join(out))
print("\n".join(out))
