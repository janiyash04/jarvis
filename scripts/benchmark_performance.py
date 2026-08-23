"""Repeatable, hardware-neutral performance probes for Milestone 18.

The script is read-only: it prints JSON and never writes project or user data.
Hardware/network/audio metrics are recorded by runtime instrumentation instead.
"""

import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _repeat(operation, *, repeat: int, iterations: int = 1) -> dict[str, object]:
    trials: list[float] = []
    for _ in range(repeat):
        started = time.perf_counter()
        for _ in range(iterations):
            operation()
        trials.append((time.perf_counter() - started) * 1000 / iterations)
    return {
        "mean_ms": round(statistics.mean(trials), 6),
        "median_ms": round(statistics.median(trials), 6),
        "min_ms": round(min(trials), 6),
        "max_ms": round(max(trials), 6),
        "trials_ms": [round(value, 6) for value in trials],
        "iterations_per_trial": iterations,
    }


def plugin_panel_probe() -> dict[str, object]:
    from ui_system.panels import PanelDataProvider
    from ui_system.runtime import get_ui_settings_store

    provider = PanelDataProvider(settings_store=get_ui_settings_store())
    provider.data_for("plugins")
    return _repeat(lambda: provider.data_for("plugins"), repeat=7, iterations=1000)


def cold_core_import_probe() -> dict[str, object]:
    modules = "core,planner,security,memory_system,plugins,automation,ui_system"

    def operation() -> None:
        subprocess.run(
            [sys.executable, "-c", f"import {modules}"],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return _repeat(operation, repeat=5)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="measurement")
    args = parser.parse_args()
    report = {
        "label": args.label,
        "python": sys.version.split()[0],
        "plugin_panel": plugin_panel_probe(),
        "cold_core_imports": cold_core_import_probe(),
    }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
