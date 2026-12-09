"""3D-Speaker CAM++ voiceprint enrollment, cosine verification, and ambient media quarantine."""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE_HZ = 16000
VOICEPRINT_DIM = 192
DEFAULT_VOICEPRINT_THRESHOLD = 0.48
DEFAULT_CLUSTER_THRESHOLD = 0.70
DEFAULT_MARGIN = 0.05


@dataclass(frozen=True)
class SessionVoiceVerdict:
    speaker_labels: list[str]
    owner_present: bool
    quarantined_media: bool
    primary_speaker: str = ""
    backend: str = "unverified"


@dataclass(frozen=True)
class EnrollmentResult:
    speaker_name: str
    embedding: np.ndarray
    sample_seconds: float
    backend: str  # campp-onnx | spectral-fallback


def l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        return np.zeros_like(arr, dtype=np.float32)
    return (arr / norm).astype(np.float32)


def compute_spectral_fallback_embedding(pcm_16k: np.ndarray, dim: int = VOICEPRINT_DIM) -> np.ndarray:
    """Deterministic 192-dim spectral summary used ONLY when CAM++ ONNX weights are not installed yet."""
    arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return np.zeros(dim, dtype=np.float32)

    n_fft = 512
    hop = 256
    if arr.size >= n_fft:
        window = np.hanning(n_fft).astype(np.float32)
        n_frames = min(400, 1 + (arr.size - n_fft) // hop)
        acc = np.zeros(n_fft // 2 + 1, dtype=np.float64)
        for i in range(n_frames):
            frame = arr[i * hop : i * hop + n_fft] * window
            mag = np.abs(np.fft.rfft(frame))
            acc += np.log1p(mag)
        mean_spec = acc / float(max(1, n_frames))
        # Resample 257 FFT bins evenly into `dim` (192) summary bins
        bins = np.array_split(mean_spec, dim)
        vec = np.array([float(np.mean(b)) if b.size > 0 else 0.0 for b in bins], dtype=np.float32)
        return l2_normalize(vec)

    chunks = np.array_split(arr, dim)
    vec = np.array([float(np.sqrt(np.mean(c * c))) if c.size > 0 else 0.0 for c in chunks], dtype=np.float32)
    return l2_normalize(vec)


def resolve_campp_model_path(
    models_dir: Path | str | None = None,
    explicit_path: Path | str | None = None,
) -> Path | None:
    """Locate installed CAM++ ONNX weights inside `models_dir` or via explicit override."""
    if explicit_path is not None:
        p = Path(explicit_path)
        if p.is_file():
            return p
    env_path = os.getenv("CITTA_SPEAKER_MODEL_PATH", "").strip()
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p
    if models_dir is not None:
        base = Path(models_dir)
        search_dirs = (
            base / "voiceprint" / "campp-voiceprint",
            base / "voiceprint",
            base / "speaker",
        )
        preferred_names = (
            "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
            "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
        )
        for d in search_dirs:
            if not d.is_dir():
                continue
            for name in preferred_names:
                cand = d / name
                if cand.is_file():
                    return cand
            first_onnx = next(sorted(d.glob("*.onnx")), None) if list(d.glob("*.onnx")) else None
            if first_onnx is not None and first_onnx.is_file():
                return first_onnx
    return None


class SherpaSpeakerExtractor:
    """Thin deep-module wrapper around sherpa-onnx CAM++ 192-dim CPU speaker embeddings."""

    def __init__(self, model_path: str | Path, num_threads: int = 2) -> None:
        import sherpa_onnx  # type: ignore[import-not-found]

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path),
            num_threads=int(num_threads),
            provider="cpu",
        )
        self._ext = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.dim = int(self._ext.dim)

    def compute_from_pcm(self, pcm_16k: np.ndarray, sr: int = SAMPLE_RATE_HZ) -> np.ndarray | None:
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        if arr.size < int(sr * 0.8):
            return None
        stream = self._ext.create_stream()
        stream.accept_waveform(int(sr), arr.tolist())
        stream.input_finished()
        if not self._ext.is_ready(stream):
            return None
        vec = np.asarray(self._ext.compute(stream), dtype=np.float32)
        return l2_normalize(vec)


def extract_window_embeddings(
    pcm_16k: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE_HZ,
    window_sec: float = 4.0,
    step_sec: float = 3.0,
    min_rms: float = 0.008,
    extractor: Any | None = None,
    allow_spectral_fallback: bool = False,
) -> list[np.ndarray]:
    """Extract L2-normalized speaker embeddings across voiced sliding windows of a clip."""
    if extractor is None and not allow_spectral_fallback:
        return []
    arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
    win = max(int(sample_rate * 1.5), int(sample_rate * window_sec))
    step = max(int(sample_rate * 1.0), int(sample_rate * step_sec))
    if arr.size < int(sample_rate * 0.8):
        if allow_spectral_fallback and arr.size > 0:
            rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64))))
            if rms >= min_rms:
                vec = compute_spectral_fallback_embedding(arr)
                if float(np.linalg.norm(vec)) > 1e-6:
                    return [vec]
        return []

    chunks: list[np.ndarray] = []
    if arr.size <= win:
        chunks.append(arr)
    else:
        for start in range(0, arr.size - int(sample_rate * 1.2) + 1, step):
            chunk = arr[start : start + win]
            if chunk.size >= int(sample_rate * 1.5):
                chunks.append(chunk)
            if start + win >= arr.size:
                break

    out: list[np.ndarray] = []
    for chunk in chunks[:12]:
        rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64))))
        if rms < min_rms:
            continue
        if extractor is not None:
            with contextlib.suppress(Exception):
                vec = extractor.compute_from_pcm(chunk, sample_rate)
                if vec is not None and float(np.linalg.norm(vec)) > 1e-6:
                    out.append(l2_normalize(vec))
        elif allow_spectral_fallback:
            vec = compute_spectral_fallback_embedding(chunk)
            if float(np.linalg.norm(vec)) > 1e-6:
                out.append(vec)
    return out


def verify_speaker_and_quarantine(
    utterance_embeddings: list[np.ndarray],
    enrolled_profiles: dict[str, np.ndarray],
    *,
    is_bookmarked: bool = False,
    threshold: float = DEFAULT_CLUSTER_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
    owner_name: str = "Owner",
    backend: str = "campp-onnx",
) -> SessionVoiceVerdict:
    """Match utterance embeddings against enrolled voiceprints and quarantine ambient media.

    - Uses L2-normalized cosine similarity with `threshold` and inter-profile `margin`.
    - Clusters unmatched utterances online into `Speaker_1..Speaker_N`.
    - Quarantines sessions (`quarantined_media=True`) when `enrolled_profiles` is non-empty,
      the configured `owner_name` never spoke (`owner_present=False`), and `is_bookmarked=False`.
    """
    clean_owner = (owner_name or "Owner").strip() or "Owner"
    normalized_profiles: dict[str, np.ndarray] = {
        name: l2_normalize(vec) for name, vec in enrolled_profiles.items()
    }
    unknown_clusters: list[tuple[str, np.ndarray]] = []
    speaker_labels: list[str] = []

    for emb in utterance_embeddings:
        u = l2_normalize(emb)
        matched_label: str | None = None

        if normalized_profiles:
            ranked = sorted(
                ((name, float(np.dot(u, prof_vec))) for name, prof_vec in normalized_profiles.items() if prof_vec.shape == u.shape),
                key=lambda item: item[1],
                reverse=True,
            )
            if ranked:
                best_name, best_score = ranked[0]
                second_score = ranked[1][1] if len(ranked) >= 2 else -1.0
                if best_score >= threshold and (len(ranked) == 1 or (best_score - second_score) >= margin):
                    matched_label = best_name

        if matched_label is None:
            best_cluster_idx = -1
            best_cluster_sim = -1.0
            for idx, (_, centroid) in enumerate(unknown_clusters):
                if centroid.shape != u.shape:
                    continue
                sim = float(np.dot(u, centroid))
                if sim > best_cluster_sim:
                    best_cluster_sim = sim
                    best_cluster_idx = idx

            if best_cluster_idx >= 0 and best_cluster_sim >= threshold:
                cluster_label, centroid = unknown_clusters[best_cluster_idx]
                updated_centroid = l2_normalize(centroid + u)
                unknown_clusters[best_cluster_idx] = (cluster_label, updated_centroid)
                matched_label = cluster_label
            else:
                cluster_label = f"Speaker_{len(unknown_clusters) + 1}"
                unknown_clusters.append((cluster_label, u))
                matched_label = cluster_label

        speaker_labels.append(matched_label)

    if not normalized_profiles or not utterance_embeddings:
        return SessionVoiceVerdict(
            speaker_labels=speaker_labels,
            owner_present=False,
            quarantined_media=False,
            primary_speaker=speaker_labels[0] if speaker_labels else clean_owner,
            backend=backend,
        )

    owner_key = clean_owner if clean_owner in normalized_profiles else next(iter(normalized_profiles))
    owner_present = owner_key in speaker_labels
    quarantined_media = (not owner_present) and (not is_bookmarked)
    if owner_present:
        primary = owner_key
    elif quarantined_media:
        primary = "Listening"
    else:
        primary = speaker_labels[0] if speaker_labels else clean_owner

    return SessionVoiceVerdict(
        speaker_labels=speaker_labels,
        owner_present=owner_present,
        quarantined_media=quarantined_media,
        primary_speaker=primary,
        backend=backend,
    )


def assess_owner_voice_presence(
    pcm_16k: np.ndarray,
    enrolled_profiles: dict[str, np.ndarray],
    *,
    threshold: float | None = None,
    margin: float = DEFAULT_MARGIN,
    owner_name: str = "Owner",
    is_bookmarked: bool = False,
    extractor: Any | None = None,
    allow_spectral_fallback: bool = False,
) -> SessionVoiceVerdict:
    """Check whether the enrolled `owner_name` spoke in any voiced window of `pcm_16k`.

    Fails open (`owner_present=True, quarantined_media=False`) if no profiles are enrolled,
    no local speaker extractor is available (unless `allow_spectral_fallback=True`), or no voiced windows exceed `min_rms`.
    """
    clean_owner = (owner_name or "Owner").strip() or "Owner"
    backend = "campp-onnx" if extractor is not None else ("spectral-fallback" if allow_spectral_fallback else "unverified")
    if not enrolled_profiles:
        return SessionVoiceVerdict(
            speaker_labels=[],
            owner_present=True,
            quarantined_media=False,
            primary_speaker=clean_owner,
            backend=backend,
        )
    embs = extract_window_embeddings(
        pcm_16k,
        extractor=extractor,
        allow_spectral_fallback=allow_spectral_fallback,
    )
    if not embs:
        return SessionVoiceVerdict(
            speaker_labels=[],
            owner_present=True,
            quarantined_media=False,
            primary_speaker=clean_owner,
            backend=backend,
        )
    resolved_thresh = (
        float(threshold)
        if threshold is not None
        else float(os.getenv("CITTA_VOICEPRINT_THRESHOLD", str(DEFAULT_VOICEPRINT_THRESHOLD)))
    )
    return verify_speaker_and_quarantine(
        utterance_embeddings=embs,
        enrolled_profiles=enrolled_profiles,
        is_bookmarked=is_bookmarked,
        threshold=resolved_thresh,
        margin=margin,
        owner_name=clean_owner,
        backend=backend,
    )


class SpeakerGate:
    """Stateful voiceprint enrollment & verification engine backed by CAM++ ONNX with spectral fallback."""

    def __init__(
        self,
        *,
        models_dir: Path | str | None = None,
        model_path: Path | str | None = None,
        num_threads: int = 2,
        threshold: float | None = None,
        margin: float = DEFAULT_MARGIN,
        extractor: Any | None = None,
    ) -> None:
        self.models_dir = Path(models_dir) if models_dir is not None else None
        self.model_path = Path(model_path) if model_path is not None else None
        self.num_threads = max(1, int(num_threads))
        self.threshold = threshold
        self.margin = float(margin)
        self._injected_extractor = extractor
        self._extractor: Any | None = extractor
        self._probed = extractor is not None

    def _ensure_loaded(self) -> Any | None:
        if self._injected_extractor is not None:
            return self._injected_extractor
        if self._probed:
            return self._extractor
        self._probed = True
        target = resolve_campp_model_path(self.models_dir, self.model_path)
        if target is None:
            self._extractor = None
            return None
        with contextlib.suppress(Exception):
            threads = int(os.getenv("CITTA_SPEAKER_THREADS", str(self.num_threads)))
            self._extractor = SherpaSpeakerExtractor(target, num_threads=threads)
        return self._extractor

    def reload(self) -> bool:
        """Re-probe `models_dir` for newly downloaded CAM++ weights."""
        if self._injected_extractor is not None:
            return True
        self._probed = False
        self._extractor = None
        return self._ensure_loaded() is not None

    @property
    def has_neural_extractor(self) -> bool:
        return self._ensure_loaded() is not None

    @property
    def backend_name(self) -> str:
        return "campp-onnx" if self.has_neural_extractor else "spectral-fallback"

    def enroll_from_pcm(
        self,
        pcm_16k: np.ndarray,
        speaker_name: str,
        *,
        sample_rate: int = SAMPLE_RATE_HZ,
    ) -> EnrollmentResult:
        """Compute a normalized voiceprint embedding for `speaker_name` from 16 kHz mono float32 PCM."""
        clean_name = (speaker_name or "Owner").strip()[:64] or "Owner"
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        if arr.size < int(sample_rate * 0.1):
            raise ValueError("Audio clip too short for voiceprint enrollment.")
        duration_sec = round(float(arr.size) / float(sample_rate), 2)

        ext = self._ensure_loaded()
        if ext is not None:
            embs = extract_window_embeddings(arr, sample_rate=sample_rate, extractor=ext)
            if embs:
                centroid = l2_normalize(np.mean(np.stack(embs, axis=0), axis=0))
                return EnrollmentResult(
                    speaker_name=clean_name,
                    embedding=centroid,
                    sample_seconds=duration_sec,
                    backend="campp-onnx",
                )
            with contextlib.suppress(Exception):
                single = ext.compute_from_pcm(arr, sample_rate)
                if single is not None and float(np.linalg.norm(single)) > 1e-6:
                    return EnrollmentResult(
                        speaker_name=clean_name,
                        embedding=l2_normalize(single),
                        sample_seconds=duration_sec,
                        backend="campp-onnx",
                    )

        fallback_vec = compute_spectral_fallback_embedding(arr, dim=VOICEPRINT_DIM)
        return EnrollmentResult(
            speaker_name=clean_name,
            embedding=fallback_vec,
            sample_seconds=duration_sec,
            backend="spectral-fallback",
        )

    def verify_speaker(
        self,
        pcm_16k: np.ndarray,
        enrolled_profiles: dict[str, np.ndarray],
        *,
        owner_name: str = "Owner",
        is_bookmarked: bool = False,
        threshold: float | None = None,
        allow_spectral_fallback: bool = False,
    ) -> SessionVoiceVerdict:
        """Identify speaker(s) in `pcm_16k` and quarantine non-owner ambient media."""
        ext = self._ensure_loaded()
        return assess_owner_voice_presence(
            pcm_16k,
            enrolled_profiles,
            threshold=threshold if threshold is not None else self.threshold,
            margin=self.margin,
            owner_name=owner_name,
            is_bookmarked=is_bookmarked,
            extractor=ext,
            allow_spectral_fallback=allow_spectral_fallback,
        )
