"""Central voice/audio ownership layered over the existing voice backend."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Event, Lock, RLock, Thread
import time
from typing import Protocol
from uuid import uuid4

from core import StateManager, VoiceState
from performance.models import MetricName
from performance.runtime import performance_tracker


class VoiceBackend(Protocol):
    def wait_for_wake_word(self) -> None: ...
    def listen(self, *, timeout: float | None, phrase_time_limit: int) -> str: ...
    def speak(self, text: str) -> bool: ...
    def stop(self) -> None: ...


class LegacyVoiceBackend:
    """Adapter preserving the current wake word, STT, Piper, and fallback TTS."""

    def wait_for_wake_word(self) -> None:
        import voice
        voice.wait_for_wake_word()

    def listen(self, *, timeout: float | None, phrase_time_limit: int) -> str:
        import voice
        return voice.listen_raw(timeout=timeout, phrase_time_limit=phrase_time_limit)

    def speak(self, text: str) -> bool:
        import voice
        return voice.speak(text)

    def stop(self) -> None:
        import voice
        voice.stop_speaking()


@dataclass(frozen=True)
class VoiceLatencyTrace:
    operation: str
    duration_ms: float
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class _SpeechItem:
    text: str
    item_id: str = field(default_factory=lambda: f"speech_{uuid4().hex}")
    queued_at: float = field(default_factory=time.perf_counter)
    done: Event = field(default_factory=Event)
    interrupted: bool = False
    cancelled: bool = False


class MicrophoneManager:
    """Serializes microphone ownership across wake word and recognition."""

    def __init__(self, backend: VoiceBackend) -> None:
        self._backend = backend
        self._lock = Lock()

    def wait_for_wake_word(self) -> None:
        with self._lock:
            self._backend.wait_for_wake_word()

    def listen(self, *, timeout: float | None, phrase_time_limit: int) -> str:
        with self._lock:
            return self._backend.listen(
                timeout=timeout,
                phrase_time_limit=phrase_time_limit,
            )


class VoiceManager:
    def __init__(
        self,
        backend: VoiceBackend,
        state_manager: StateManager | None = None,
        *,
        queue_limit: int = 32,
    ) -> None:
        if queue_limit <= 0:
            raise ValueError("queue_limit must be positive")
        self._backend = backend
        self._state = state_manager
        self.microphone = MicrophoneManager(backend)
        self._queue: deque[_SpeechItem] = deque()
        self._queue_limit = queue_limit
        self._queue_event = Event()
        self._closed = Event()
        self._active: _SpeechItem | None = None
        self._last_error: str | None = None
        self._lock = RLock()
        self._latency: deque[VoiceLatencyTrace] = deque(maxlen=200)
        self._worker = Thread(target=self._run_audio_queue, daemon=True)
        self._worker.start()

    def wait_for_wake_word(self) -> None:
        self._set_state(VoiceState.SLEEPING, "wake_word_wait")
        started = time.perf_counter()
        try:
            self.microphone.wait_for_wake_word()
        except Exception as exc:
            self._remember_error("wake_word", exc)
            raise
        else:
            self._clear_error()
        finally:
            self._trace("wake_word", started)
        self._set_state(VoiceState.WAKING, "wake_word_detected")

    def listen(self, *, timeout: float | None, phrase_time_limit: int = 15) -> str:
        self._set_state(VoiceState.LISTENING, "speech_recognition_started")
        started = time.perf_counter()
        try:
            text = self.microphone.listen(
                timeout=timeout,
                phrase_time_limit=phrase_time_limit,
            )
            self._clear_error()
            return text
        except Exception as exc:
            self._remember_error("speech_recognition", exc)
            raise
        finally:
            self._trace("speech_recognition", started)

    def speak(self, text: str) -> bool:
        item = _SpeechItem(text)
        with self._lock:
            if self._closed.is_set():
                return False
            if len(self._queue) >= self._queue_limit:
                raise RuntimeError("Speech queue is full")
            self._queue.append(item)
            self._queue_event.set()
        # 2026-07-15 bug fix: this wait had no timeout, so if the audio worker
        # thread ever died the caller (the whole session loop) blocked forever.
        # Five minutes comfortably exceeds any real utterance; on timeout the
        # caller is released and the failure is observable via health().
        if not item.done.wait(timeout=300):
            self._remember_error("speech_playback", TimeoutError("speech item never completed"))
            return False
        return item.interrupted

    def stop(self) -> None:
        """Cancel active and queued speech without shutting down voice runtime."""
        with self._lock:
            had_active_audio = self._active is not None
        started = time.perf_counter()
        stop_error = None
        try:
            self._backend.stop()
        except Exception as exc:
            stop_error = exc
            self._remember_error("audio_stop", exc)
        if had_active_audio:
            performance_tracker.record_duration(
                MetricName.BARGE_IN, started, tags={"operation": "audio_stop"}
            )
        with self._lock:
            while self._queue:
                item = self._queue.popleft()
                item.cancelled = True
                item.done.set()
            self._queue_event.clear()
        self._set_state(
            VoiceState.ERROR if stop_error else VoiceState.INTERRUPTED,
            "speech_stop_failed" if stop_error else "speech_cancelled",
        )

    def close(self) -> None:
        self.stop()
        self._closed.set()
        self._queue_event.set()
        self._worker.join(timeout=1)

    def latency_traces(self) -> tuple[VoiceLatencyTrace, ...]:
        with self._lock:
            return tuple(self._latency)

    def queue_depth(self) -> int:
        with self._lock:
            return len(self._queue) + (1 if self._active else 0)

    def health(self) -> dict[str, object]:
        """Return non-sensitive voice runtime state without touching hardware."""
        with self._lock:
            return {
                "available": not self._closed.is_set() and self._worker.is_alive(),
                "closed": self._closed.is_set(),
                "worker_alive": self._worker.is_alive(),
                "queue_depth": len(self._queue) + (1 if self._active else 0),
                "active_audio": self._active is not None,
                "latency_samples": len(self._latency),
                "last_error": self._last_error,
            }

    def _run_audio_queue(self) -> None:
        while not self._closed.is_set():
            self._queue_event.wait()
            if self._closed.is_set():
                break
            with self._lock:
                if not self._queue:
                    self._queue_event.clear()
                    continue
                item = self._queue.popleft()
                self._active = item
                if not self._queue:
                    self._queue_event.clear()
            self._set_state(VoiceState.SPEAKING, "speech_playback_started")
            started = time.perf_counter()
            performance_tracker.record(
                MetricName.FIRST_AUDIO,
                (started - item.queued_at) * 1000,
                tags={"measurement_point": "backend_start"},
            )
            playback_failed = False
            try:
                item.interrupted = bool(self._backend.speak(item.text))
                self._clear_error()
            except Exception as exc:
                playback_failed = True
                item.cancelled = True
                self._remember_error("speech_playback", exc)
            finally:
                self._trace("speech_playback", started)
                with self._lock:
                    self._active = None
                    if item.interrupted:
                        while self._queue:
                            stale = self._queue.popleft()
                            stale.cancelled = True
                            stale.done.set()
                        self._queue_event.clear()
                if playback_failed:
                    self._set_state(VoiceState.ERROR, "speech_playback_failed")
                elif item.interrupted:
                    self._set_state(VoiceState.INTERRUPTED, "barge_in_detected")
                else:
                    next_state = (
                        VoiceState.LISTENING
                        if self._state and self._state.snapshot().session_id
                        else VoiceState.SLEEPING
                    )
                    self._set_state(next_state, "speech_playback_finished")
                item.done.set()

    def _set_state(self, state: VoiceState, reason: str) -> None:
        if self._state is not None:
            self._state.set_voice_state(state, reason=reason)

    def _remember_error(self, operation: str, exc: Exception) -> None:
        with self._lock:
            self._last_error = f"{operation}: {type(exc).__name__}: {exc}"

    def _clear_error(self) -> None:
        with self._lock:
            self._last_error = None

    def _trace(self, operation: str, started: float) -> None:
        trace = VoiceLatencyTrace(operation, (time.perf_counter() - started) * 1000)
        with self._lock:
            self._latency.append(trace)
        metric = {
            "wake_word": MetricName.WAKE_WORD,
            "speech_recognition": MetricName.STT,
        }.get(operation)
        if metric is not None:
            performance_tracker.record(metric, trace.duration_ms)
