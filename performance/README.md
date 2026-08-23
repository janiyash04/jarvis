# Performance and resource management

Milestone 18 adds bounded, in-memory measurement rather than a background
profiler. `PerformanceTracker` retains at most 2,000 samples, and OS resource
snapshots occur only when requested. Runtime hooks cover startup/imports, idle
CPU/RAM, wake word, STT, planner, provider, audio backend start, active audio
stop, screen capture, camera one-shot/FPS, UI transitions, memory search, and
plugin discovery/install/enable. Values have explicit units and tags.

## Reproducible benchmark

Run:

```powershell
python scripts\benchmark_performance.py --label local
```

The 2026-07-14 measurements used bundled Python 3.12.13 on the same Windows
host and the unchanged harness. Each Plugin panel trial performed 1,000 reads;
the cold import probe used five fresh Python subprocesses.

| Probe | Before mean | After mean | Change |
|---|---:|---:|---:|
| Plugin panel read | 0.297106 ms | 0.003080 ms | 98.96% faster |
| Cold core imports | 301.929780 ms | 299.336660 ms | 0.86% faster (noise-level) |

The measured bottleneck was repeated manifest parsing whenever the Plugin panel
was requested. A bounded two-second, one-entry cache now serves repeat reads;
`invalidate("plugins")` forces an immediate refresh. No other behavior is
claimed as optimized without a before/after result. The lazy public package
surface keeps instrumentation from materially regressing cold imports.

## Hardware measurements

Microphone, actual audible-first-sample time, network provider latency, camera
FPS, DPI/UI rendering, idle process CPU, and RAM must be sampled while the
installed app runs on the user's hardware. The audio metric records queue-to-
backend-call time, not sound-card output. The runtime hooks make those checks
observable but do not fabricate results when devices or dependencies are absent.
