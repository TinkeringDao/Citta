"""End-to-end AudioPipeline orchestrating decode -> VAD -> speaker ID -> ASR -> extraction -> persistence."""

from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from citta.audio.asr_router import AsrRouter
from citta.audio.opus_decoder import (
    SAMPLE_RATE_HZ,
    OpusFS320Decoder,
    decode_audio_bytes,
)
from citta.audio.speaker_gate import SpeakerGate
from citta.audio.speech_gate import SileroVadSegmenter
from citta.config import SettingsStore
from citta.intelligence import extract_with_llm
from citta.memory import CittaStore, MemoryBackendRegistry
from citta.protocol.packet_assembler import AssembledOpusFrame


@dataclass
class AudioIngestResult:
    """Structured result returned by AudioPipeline after processing uploaded or streamed audio."""

    status: str  # processed | no_asr_engine | no_speech | quarantined_media | empty_transcript | undecodable
    source: str
    audio_format: str
    duration_seconds: float
    speech_seconds: float
    speaker: str
    owner_present: bool
    quarantined_media: bool
    language: str = "en"
    transcript: str = ""
    english_reading: str = ""
    engine: str = ""
    episode: dict[str, Any] | None = None
    memories: list[dict[str, Any]] = field(default_factory=list)
    todos: list[dict[str, Any]] = field(default_factory=list)
    waiting_on: list[dict[str, Any]] = field(default_factory=list)
    wake_command: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AudioPipeline:
    """Deep module orchestrating raw Opus frames or WAV/PCM16 into grounded Citta memories and todos."""

    def __init__(
        self,
        *,
        store: CittaStore,
        settings_store: SettingsStore,
        backend_registry: MemoryBackendRegistry,
        models_dir: Path | str,
        local_llm_url: str = "",
        allow_private_egress: bool = False,
        asr_router: AsrRouter | None = None,
        speaker_gate: SpeakerGate | None = None,
        vad_segmenter: SileroVadSegmenter | None = None,
    ) -> None:
        self.store = store
        self.settings_store = settings_store
        self.backend_registry = backend_registry
        self.models_dir = Path(models_dir)
        self.local_llm_url = local_llm_url.strip()
        self.allow_private_egress = allow_private_egress

        self.vad_segmenter = vad_segmenter or SileroVadSegmenter(models_dir=self.models_dir)
        self.speaker_gate = speaker_gate or SpeakerGate(models_dir=self.models_dir)
        self.asr_router = asr_router or AsrRouter(
            models_dir=self.models_dir,
            settings=self.settings_store.get(),
            local_llm_url=self.local_llm_url,
            vad_segmenter=self.vad_segmenter,
        )

    def reload_models(self) -> dict[str, Any]:
        """Reload speaker and ASR/translation engines from `models_dir` and current settings."""
        cfg = self.settings_store.get()
        speaker_loaded = self.speaker_gate.reload()
        asr_status = self.asr_router.reload(cfg)
        return {
            "speaker_backend": self.speaker_gate.backend_name,
            "speaker_neural_loaded": speaker_loaded,
            "asr": asr_status,
        }

    def status(self) -> dict[str, Any]:
        return {
            "speaker_backend": self.speaker_gate.backend_name,
            "asr": self.asr_router.status(),
        }

    async def process_pcm(
        self,
        pcm_16k: np.ndarray,
        *,
        source: str = "phone_mic",
        audio_format: str = "pcm16",
        started_at: float | None = None,
        ended_at: float | None = None,
        lang_hint: str | None = None,
        is_bookmarked: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> AudioIngestResult:
        """Process 16 kHz mono float32 PCM through VAD -> Speaker ID -> ASR -> LLM extraction -> storage."""
        cfg = self.settings_store.get()
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        duration_sec = round(float(arr.size) / float(SAMPLE_RATE_HZ), 3)
        now = time.time()
        s_at = started_at if started_at is not None else max(0.0, now - duration_sec)
        e_at = ended_at if ended_at is not None else now

        if arr.size == 0:
            return AudioIngestResult(
                status="no_speech",
                source=source,
                audio_format=audio_format,
                duration_seconds=0.0,
                speech_seconds=0.0,
                speaker=cfg.owner_name,
                owner_present=True,
                quarantined_media=False,
                engine="none",
            )

        # 1. Silero VAD chunking (<= 18s chunks, silence removal)
        vad_res = self.vad_segmenter.segment(arr)
        speech_sec = round(vad_res.speech_seconds, 3)
        if not vad_res.chunks or speech_sec <= 0.0:
            return AudioIngestResult(
                status="no_speech",
                source=source,
                audio_format=audio_format,
                duration_seconds=duration_sec,
                speech_seconds=0.0,
                speaker=cfg.owner_name,
                owner_present=True,
                quarantined_media=False,
                engine="none",
            )

        # 2. CAM++ Voiceprint verification & ambient media quarantine
        enrolled_profiles = self.store.load_voiceprints()
        voice_verdict = self.speaker_gate.verify_speaker(
            arr,
            enrolled_profiles,
            owner_name=cfg.owner_name,
            is_bookmarked=is_bookmarked,
        )
        speaker = "Listening" if voice_verdict.quarantined_media else (voice_verdict.primary_speaker or cfg.owner_name)

        # 3. ASR readiness check
        self.asr_router._ensure_loaded(cfg)
        if not self.asr_router.has_engine:
            return AudioIngestResult(
                status="no_asr_engine",
                source=source,
                audio_format=audio_format,
                duration_seconds=duration_sec,
                speech_seconds=speech_sec,
                speaker=speaker,
                owner_present=voice_verdict.owner_present,
                quarantined_media=voice_verdict.quarantined_media,
                engine="none",
            )

        # 4. Multilingual ASR (+ optional offline IndicTrans2 translation)
        seg = self.asr_router.transcribe_segment(
            arr,
            start_utc=int(s_at),
            end_utc=int(e_at),
            speaker=speaker,
            lang_hint=lang_hint,
            settings=cfg,
            speech_chunks=vad_res.chunks,
        )
        if not seg.text:
            return AudioIngestResult(
                status="empty_transcript",
                source=source,
                audio_format=audio_format,
                duration_seconds=duration_sec,
                speech_seconds=speech_sec,
                speaker=speaker,
                owner_present=voice_verdict.owner_present,
                quarantined_media=voice_verdict.quarantined_media,
                language=seg.lang,
                engine=seg.engine,
            )

        # 5. Grounded intelligence extraction (quarantined 'Listening' clips create zero todos/memories)
        english_reading = seg.english_reading or ""
        accepted_tasks, rejected_tasks = self.store.get_task_feedback_examples()
        ext = await extract_with_llm(
            seg.text,
            settings=cfg,
            local_llm_url=self.local_llm_url,
            allow_private_egress=self.allow_private_egress,
            speaker=speaker,
            english_reading=english_reading,
            accepted_tasks=accepted_tasks,
            rejected_tasks=rejected_tasks,
        )

        # 6. Persist episode, memories, todos, waiting-on & sync external memory backends
        ep_meta: dict[str, Any] = dict(metadata or {})
        ep_meta.update(
            {
                "audio_format": audio_format,
                "duration_seconds": duration_sec,
                "speech_seconds": speech_sec,
                "asr_engine": seg.engine,
                "owner_present": voice_verdict.owner_present,
                "quarantined_media": voice_verdict.quarantined_media,
            }
        )
        speakers_list = (
            sorted(set(voice_verdict.speaker_labels))
            if voice_verdict.speaker_labels and not voice_verdict.quarantined_media
            else [speaker]
        )
        ep = self.store.add_episode(
            transcript=seg.text,
            english_reading=english_reading,
            summary=ext.summary,
            language=seg.lang,
            source=source,
            speakers=speakers_list,
            started_at=s_at,
            ended_at=e_at,
            metadata=ep_meta,
        )

        created_memories: list[dict[str, Any]] = []
        for m in ext.memories:
            mem, embedding = self.store.add_memory_with_embedding(
                content=m["content"],
                category=m.get("category", "fact"),
                speaker=speaker,
                episode_id=ep["id"],
            )
            created_memories.append(mem)
            await self.backend_registry.sync_memory_all(cfg, mem, embedding=embedding)

        created_todos = [
            self.store.add_todo(
                title=t["title"],
                owner_name=t.get("owner_name", cfg.owner_name),
                due_hint=t.get("due_hint", ""),
                source_quote=t.get("source_quote", ""),
                episode_id=ep["id"],
            )
            for t in ext.todos
        ]
        created_waiting = [
            self.store.add_waiting_on(
                person=w["person"],
                item=w["item"],
                source_quote=w.get("source_quote", ""),
                episode_id=ep["id"],
            )
            for w in ext.waiting_on
        ]

        if not voice_verdict.quarantined_media:
            await self.backend_registry.sync_episode_all(cfg, ep)

        return AudioIngestResult(
            status="quarantined_media" if voice_verdict.quarantined_media else "processed",
            source=source,
            audio_format=audio_format,
            duration_seconds=duration_sec,
            speech_seconds=speech_sec,
            speaker=speaker,
            owner_present=voice_verdict.owner_present,
            quarantined_media=voice_verdict.quarantined_media,
            language=seg.lang,
            transcript=seg.text,
            english_reading=english_reading,
            engine=seg.engine,
            episode=ep,
            memories=created_memories,
            todos=created_todos,
            waiting_on=created_waiting,
            wake_command=ext.wake_command,
        )

    async def process_audio_bytes(
        self,
        raw: bytes,
        *,
        source: str = "phone_mic",
        format_hint: str = "",
        started_at: float | None = None,
        ended_at: float | None = None,
        lang_hint: str | None = None,
        is_bookmarked: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> AudioIngestResult:
        """Decode WAV/PCM16/Opus upload bytes and run through the audio pipeline."""
        cfg = self.settings_store.get()
        try:
            pcm, detected_format = decode_audio_bytes(raw, format_hint=format_hint)
        except Exception:
            return AudioIngestResult(
                status="undecodable",
                source=source,
                audio_format=format_hint or "unknown",
                duration_seconds=0.0,
                speech_seconds=0.0,
                speaker=cfg.owner_name,
                owner_present=True,
                quarantined_media=False,
                engine="none",
            )
        return await self.process_pcm(
            pcm,
            source=source,
            audio_format=detected_format,
            started_at=started_at,
            ended_at=ended_at,
            lang_hint=lang_hint,
            is_bookmarked=is_bookmarked,
            metadata=metadata,
        )

    async def process_opus_frames(
        self,
        frames: Iterable[AssembledOpusFrame | bytes],
        *,
        source: str = "omi_ble",
        started_at: float | None = None,
        ended_at: float | None = None,
        lang_hint: str | None = None,
        is_bookmarked: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> AudioIngestResult:
        """Decode Omi CV1 OpusFS320 frames and run through the audio pipeline."""
        with OpusFS320Decoder() as decoder:
            pcm = decoder.decode_frames(frames)
        return await self.process_pcm(
            pcm,
            source=source,
            audio_format="opus",
            started_at=started_at,
            ended_at=ended_at,
            lang_hint=lang_hint,
            is_bookmarked=is_bookmarked,
            metadata=metadata,
        )
