"""Silero VAD segmentation (18s max chunking), acoustic speech gate, and pendant peak gain normalization."""

from __future__ import annotations

import contextlib
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE_HZ = 16000
PASSIVE_MIN_DURATION_S = 8.0
COMMAND_MIN_DURATION_S = 3.0
MIN_RMS_DBFS = -50.0
MIN_SPEECH_RATIO = 0.15

MIN_ONNX_CHUNK_SAMPLES = int(SAMPLE_RATE_HZ * 0.40)  # Prevents Conv2d shape crash on tiny clips
MAX_ONNX_CHUNK_SECONDS = 18.0  # Parakeet v3 degrades & bloats RSS above ~20s continuous audio


@dataclass(frozen=True)
class SpeechGateVerdict:
    passed: bool
    reason: str
    rms_dbfs: float
    speech_ratio: float


@dataclass(frozen=True)
class VadSegmentationResult:
    chunks: list[np.ndarray]
    speech_seconds: float
    total_seconds: float
    backend: str  # silero_sherpa | silero_faster_whisper | energy_fallback


def normalize_chunk_gain(
    chunk: np.ndarray,
    *,
    target_peak: float = 0.85,
    max_gain: float = 12.0,
    min_peak: float = 0.005,
) -> np.ndarray:
    """Gently peak-normalize quiet pendant audio to avoid low-amplitude ASR drops (sherpa-onnx#4024).

    Leaves near-silent noise floors (`peak <= min_peak`) unamplified and bounds gain at `max_gain`.
    """
    arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr
    peak = float(np.max(np.abs(arr)))
    if peak > min_peak:
        gain = min(target_peak / peak, max_gain)
        return np.clip(arr * gain, -1.0, 1.0).astype(np.float32)
    return arr


def split_fixed_chunks(
    arr: np.ndarray,
    *,
    max_seconds: float = MAX_ONNX_CHUNK_SECONDS,
    min_samples: int = MIN_ONNX_CHUNK_SAMPLES,
    sample_rate: int = SAMPLE_RATE_HZ,
) -> list[np.ndarray]:
    """Split a 1D float32 PCM waveform into <= `max_seconds` chunks, dropping tiny tail slivers."""
    pcm = np.asarray(arr, dtype=np.float32).reshape(-1)
    step = max(min_samples, int(sample_rate * max_seconds))
    chunks = [pcm[i : i + step] for i in range(0, pcm.size, step)]
    return [c for c in chunks if c.size >= min_samples]


def evaluate_speech_gate(
    pcm_16k: np.ndarray,
    vad_speech_seconds: float,
    is_command: bool = False,
) -> SpeechGateVerdict:
    """Evaluate 3-stage acoustic speech gate on 16 kHz mono float32 PCM audio.

    Stages:
    1. Minimum total segment duration (`3.0s` if `is_command` else `8.0s`).
    2. Minimum acoustic RMS energy (`-50.0 dBFS`).
    3. Minimum VAD speech density ratio (`0.15`).
    """
    arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
    duration_s = float(arr.size) / float(SAMPLE_RATE_HZ)
    min_duration_s = COMMAND_MIN_DURATION_S if is_command else PASSIVE_MIN_DURATION_S

    rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64)))) if arr.size > 0 else 0.0
    rms_dbfs = float(20.0 * math.log10(max(rms, 1e-10)))
    speech_ratio = float(vad_speech_seconds / duration_s) if duration_s > 0.0 else 0.0

    if duration_s < min_duration_s:
        return SpeechGateVerdict(
            passed=False,
            reason="below_min_duration",
            rms_dbfs=rms_dbfs,
            speech_ratio=speech_ratio,
        )

    if rms_dbfs < MIN_RMS_DBFS:
        return SpeechGateVerdict(
            passed=False,
            reason="below_min_dbfs",
            rms_dbfs=rms_dbfs,
            speech_ratio=speech_ratio,
        )

    if speech_ratio < MIN_SPEECH_RATIO:
        return SpeechGateVerdict(
            passed=False,
            reason="below_min_speech_ratio",
            rms_dbfs=rms_dbfs,
            speech_ratio=speech_ratio,
        )

    return SpeechGateVerdict(
        passed=True,
        reason="ok",
        rms_dbfs=rms_dbfs,
        speech_ratio=speech_ratio,
    )


def resolve_silero_vad_path(
    models_dir: Path | str | None = None,
    explicit_path: Path | str | None = None,
) -> Path | None:
    """Locate a local Silero VAD ONNX model inside `models_dir` or via explicit override."""
    if explicit_path is not None:
        p = Path(explicit_path)
        if p.is_file():
            return p
    env_path = os.getenv("CITTA_SILERO_VAD_PATH", "").strip()
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p
    if models_dir is not None:
        base = Path(models_dir)
        candidates = (
            base / "vad" / "silero_vad.onnx",
            base / "vad" / "silero-vad" / "silero_vad.onnx",
            base / "silero_vad.onnx",
        )
        for cand in candidates:
            if cand.is_file():
                return cand
    return None


def _pack_speech_segments(
    segments: list[np.ndarray],
    *,
    max_samples: int,
    min_samples: int,
) -> list[np.ndarray]:
    """Pack voiced segments into contiguous chunks no longer than `max_samples`."""
    packed: list[np.ndarray] = []
    cur: list[np.ndarray] = []
    cur_len = 0

    def _flush() -> None:
        nonlocal cur, cur_len
        if cur_len >= min_samples:
            packed.append(np.concatenate(cur).astype(np.float32))
        cur = []
        cur_len = 0

    for seg in segments:
        s = np.asarray(seg, dtype=np.float32).reshape(-1)
        if s.size == 0:
            continue
        if s.size > max_samples:
            _flush()
            for i in range(0, s.size, max_samples):
                part = s[i : i + max_samples]
                if part.size >= min_samples:
                    packed.append(part.astype(np.float32))
            continue
        if cur_len + s.size > max_samples:
            _flush()
        cur.append(s)
        cur_len += s.size

    _flush()
    return packed


class SileroVadSegmenter:
    """Segments 16 kHz mono PCM into <=18s voiced chunks using Silero VAD with energy fallback.

    Resolution order:
    1. Configured `silero_vad.onnx` inside `models_dir` via `sherpa-onnx` VoiceActivityDetector.
    2. Bundled Silero VAD in `faster-whisper` when installed.
    3. Pure-NumPy windowed RMS energy gate + 18s fixed-chunk fallback for lightweight installs.
    """

    def __init__(
        self,
        *,
        models_dir: Path | str | None = None,
        model_path: Path | str | None = None,
        max_chunk_seconds: float = MAX_ONNX_CHUNK_SECONDS,
        threshold: float = 0.45,
        min_speech_duration_ms: int = 250,
        min_silence_duration_ms: int = 300,
        min_chunk_samples: int = MIN_ONNX_CHUNK_SAMPLES,
        energy_dbfs_threshold: float = MIN_RMS_DBFS,
    ) -> None:
        self.models_dir = Path(models_dir) if models_dir is not None else None
        self.model_path = Path(model_path) if model_path is not None else None
        self.max_chunk_seconds = float(max_chunk_seconds)
        self.threshold = float(threshold)
        self.min_speech_duration_ms = int(min_speech_duration_ms)
        self.min_silence_duration_ms = int(min_silence_duration_ms)
        self.min_chunk_samples = int(min_chunk_samples)
        self.energy_dbfs_threshold = float(energy_dbfs_threshold)

    def _segment_with_sherpa_silero(self, arr: np.ndarray) -> list[np.ndarray] | None:
        vad_path = resolve_silero_vad_path(self.models_dir, self.model_path)
        if vad_path is None:
            return None
        try:
            import sherpa_onnx  # type: ignore[import-not-found]

            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = str(vad_path)
            cfg.silero_vad.threshold = self.threshold
            cfg.silero_vad.min_silence_duration = self.min_silence_duration_ms / 1000.0
            cfg.silero_vad.min_speech_duration = self.min_speech_duration_ms / 1000.0
            cfg.silero_vad.window_size = 512
            cfg.sample_rate = SAMPLE_RATE_HZ
            cfg.num_threads = 1
            cfg.provider = "cpu"

            vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=max(30.0, self.max_chunk_seconds + 10.0))
            window = 512
            segments: list[np.ndarray] = []
            for start in range(0, arr.size, window):
                frame = arr[start : start + window]
                if frame.size < window:
                    padded = np.zeros(window, dtype=np.float32)
                    padded[: frame.size] = frame
                    frame = padded
                vad.accept_waveform(frame.tolist())
                while not vad.empty():
                    seg_samples = np.asarray(vad.front.samples, dtype=np.float32)
                    vad.pop()
                    if seg_samples.size > 0:
                        segments.append(seg_samples)
            vad.flush()
            while not vad.empty():
                seg_samples = np.asarray(vad.front.samples, dtype=np.float32)
                vad.pop()
                if seg_samples.size > 0:
                    segments.append(seg_samples)
            max_samples = int(SAMPLE_RATE_HZ * self.max_chunk_seconds)
            return _pack_speech_segments(segments, max_samples=max_samples, min_samples=self.min_chunk_samples)
        except Exception:
            return None

    def _segment_with_faster_whisper_silero(self, arr: np.ndarray) -> list[np.ndarray] | None:
        try:
            from faster_whisper.vad import (  # type: ignore[import-not-found]
                VadOptions,
                collect_chunks,
                get_speech_timestamps,
            )

            stamps = get_speech_timestamps(
                arr,
                VadOptions(
                    threshold=self.threshold,
                    min_speech_duration_ms=self.min_speech_duration_ms,
                    min_silence_duration_ms=self.min_silence_duration_ms,
                ),
            )
            if not stamps:
                return []
            collected: Any = collect_chunks(arr, stamps, max_duration=self.max_chunk_seconds)
            raw_chunks = collected[0] if isinstance(collected, tuple) else collected
            max_samples = int(SAMPLE_RATE_HZ * self.max_chunk_seconds)
            normalized_chunks: list[np.ndarray] = []
            for c in raw_chunks:
                carr = np.asarray(c, dtype=np.float32).reshape(-1)
                if carr.size > max_samples:
                    normalized_chunks.extend(
                        split_fixed_chunks(carr, max_seconds=self.max_chunk_seconds, min_samples=self.min_chunk_samples)
                    )
                elif carr.size >= self.min_chunk_samples:
                    normalized_chunks.append(carr)
            return normalized_chunks
        except Exception:
            return None

    def _segment_with_energy_fallback(self, arr: np.ndarray) -> list[np.ndarray]:
        """Pure-NumPy RMS frame VAD fallback preserving <=18s chunking and silence rejection."""
        frame_len = int(SAMPLE_RATE_HZ * 0.05)  # 50 ms analysis frames
        min_rms = 10.0 ** (self.energy_dbfs_threshold / 20.0)
        hangover_frames = max(1, int(round(self.min_silence_duration_ms / 50.0)))
        min_run_frames = max(1, int(round(self.min_speech_duration_ms / 50.0)))

        n_frames = max(1, math.ceil(arr.size / frame_len))
        voiced_flags: list[bool] = []
        for idx in range(n_frames):
            seg = arr[idx * frame_len : (idx + 1) * frame_len]
            rms = float(np.sqrt(np.mean(np.square(seg, dtype=np.float64)))) if seg.size > 0 else 0.0
            voiced_flags.append(rms >= min_rms)

        # Merge voiced runs separated by short silences <= hangover_frames
        spans: list[tuple[int, int]] = []
        start: int | None = None
        silent_run = 0
        for idx, is_voiced in enumerate(voiced_flags):
            if is_voiced:
                if start is None:
                    start = idx
                silent_run = 0
            elif start is not None:
                silent_run += 1
                if silent_run > hangover_frames:
                    end = idx - silent_run + 1
                    if end - start >= min_run_frames:
                        spans.append((start, end))
                    start = None
                    silent_run = 0
        if start is not None:
            end = n_frames - silent_run
            if end - start >= min_run_frames:
                spans.append((start, end))

        if not spans:
            return []

        segments = [arr[s * frame_len : min(arr.size, e * frame_len)] for s, e in spans]
        max_samples = int(SAMPLE_RATE_HZ * self.max_chunk_seconds)
        return _pack_speech_segments(segments, max_samples=max_samples, min_samples=self.min_chunk_samples)

    def segment(
        self,
        pcm_16k: np.ndarray,
        *,
        normalize_chunks: bool = False,
    ) -> VadSegmentationResult:
        """Segment 16 kHz mono float32 PCM into voiced chunks of at most `max_chunk_seconds`."""
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        total_seconds = float(arr.size) / float(SAMPLE_RATE_HZ)
        if arr.size < self.min_chunk_samples:
            return VadSegmentationResult(chunks=[], speech_seconds=0.0, total_seconds=total_seconds, backend="none")

        chunks: list[np.ndarray] | None = None
        backend = "energy_fallback"

        with contextlib.suppress(Exception):
            chunks = self._segment_with_sherpa_silero(arr)
            if chunks is not None:
                backend = "silero_sherpa"

        if chunks is None:
            with contextlib.suppress(Exception):
                chunks = self._segment_with_faster_whisper_silero(arr)
                if chunks is not None:
                    backend = "silero_faster_whisper"

        if chunks is None:
            chunks = self._segment_with_energy_fallback(arr)
            backend = "energy_fallback"

        if normalize_chunks and chunks:
            chunks = [normalize_chunk_gain(c) for c in chunks]

        speech_seconds = sum(c.size for c in chunks) / float(SAMPLE_RATE_HZ)
        return VadSegmentationResult(
            chunks=chunks,
            speech_seconds=speech_seconds,
            total_seconds=total_seconds,
            backend=backend,
        )
