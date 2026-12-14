"""Tests for the Citta audio decoding, VAD, speaker gate, multilingual ASR, and ring-batch pipeline."""

from __future__ import annotations

import base64
import io
import struct
import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.audio import (
    MAX_ONNX_CHUNK_SECONDS,
    SAMPLE_RATE_HZ,
    AsrRouter,
    OpusFS320Decoder,
    OpusFS320Encoder,
    SileroVadSegmenter,
    SpeakerGate,
    classify_language_from_probs,
    compute_nemo_log_mel_80,
    decode_audio_bytes,
    decode_pcm16_bytes,
    decode_wav_bytes,
    encode_wav_bytes,
    evaluate_speech_gate,
    indic_to_devanagari_for_indictrans2,
    malayalam_to_devanagari_for_indictrans2,
    normalize_chunk_gain,
    verify_speaker_and_quarantine,
)
from citta.config import NodeSettings, RuntimePaths
from citta.protocol.ring_custody import BUTTON_MARKER_SENTINEL, RING_RECORD_BYTES


def _sine_wave(freq_hz: float, duration_s: float, amplitude: float = 0.25, sr: int = SAMPLE_RATE_HZ) -> np.ndarray:
    t = np.arange(int(sr * duration_s), dtype=np.float32) / float(sr)
    return (amplitude * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def _make_ring_record_444b(
    timestamp_utc: int,
    opus_frames: list[bytes],
    *,
    button_code: int | None = None,
) -> bytes:
    """Build a valid 444-byte Gen-3 SD NAND ring record ([ts:u32 BE][len, frame...][0x00 pad])."""
    buf = bytearray(struct.pack(">I", timestamp_utc))
    if button_code is not None:
        buf.extend(struct.pack(">BBI", BUTTON_MARKER_SENTINEL, button_code, timestamp_utc))
    for frame in opus_frames:
        buf.append(len(frame))
        buf.extend(frame)
    assert len(buf) <= RING_RECORD_BYTES
    buf.extend(b"\x00" * (RING_RECORD_BYTES - len(buf)))
    return bytes(buf)


def _setup_app(tmp_path: Path):
    paths = RuntimePaths(
        data_dir=tmp_path,
        db_path=tmp_path / "citta.db",
        models_dir=tmp_path / "models",
    )
    return create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)


def _pair_admin(client: TestClient, app) -> str:
    code = app.state.bootstrap_challenge["challenge"].code
    resp = client.post("/v1/pair/claim", json={"code": code, "device_name": "Audio Test Phone"})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


# ------------------------------------------------------------------
# 1. PCM16 / WAV / Opus Decoding & Quiet-Pendant Peak Normalization
# ------------------------------------------------------------------
def test_pcm16_wav_decoding_resampling_and_opus_roundtrip() -> None:
    tone = _sine_wave(440.0, duration_s=0.5, amplitude=0.4)
    wav_bytes = encode_wav_bytes(tone, sample_rate=SAMPLE_RATE_HZ)
    decoded, fmt = decode_audio_bytes(wav_bytes)
    assert fmt == "wav"
    assert decoded.dtype == np.float32
    assert decoded.size == tone.size
    assert float(np.max(np.abs(decoded - tone))) < 1e-3

    # Stereo 8 kHz WAV should downmix to mono and resample to 16 kHz
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        mono_8k = (_sine_wave(300.0, duration_s=0.5, amplitude=0.3, sr=8000) * 32767.0).astype("<i2")
        stereo = np.stack([mono_8k, mono_8k], axis=1).reshape(-1)
        wf.writeframes(stereo.tobytes())
    resampled, out_sr = decode_wav_bytes(buf.getvalue(), target_sr=SAMPLE_RATE_HZ)
    assert out_sr == SAMPLE_RATE_HZ
    assert abs(resampled.size - int(SAMPLE_RATE_HZ * 0.5)) <= 2

    # Raw PCM16 with trailing odd byte still decodes cleanly
    raw_pcm = (tone * 32767.0).astype("<i2").tobytes() + b"\x7f"
    pcm_out = decode_pcm16_bytes(raw_pcm)
    assert pcm_out.size == tone.size

    # OpusFS320 encode/decode round-trip (works with native libopus or PCM16 fallback)
    with OpusFS320Encoder() as enc, OpusFS320Decoder() as dec:
        pkt = enc.encode_frame_20ms(tone[:320])
        assert len(pkt) > 0
        rec = dec.decode_frames([pkt])
        assert rec.size == 320
        assert rec.dtype == np.float32


def test_quiet_pendant_peak_normalization_and_18s_vad_chunking() -> None:
    # 1. Very quiet pendant signal (peak 0.02) boosted up to 12.0x cap -> 0.24
    quiet = _sine_wave(350.0, duration_s=0.5, amplitude=0.02)
    boosted = normalize_chunk_gain(quiet)
    assert abs(float(np.max(np.abs(boosted))) - 0.24) < 0.01

    # 2. Moderately quiet signal (peak 0.10) normalized to target peak 0.85
    medium = _sine_wave(350.0, duration_s=0.5, amplitude=0.10)
    normed = normalize_chunk_gain(medium)
    assert abs(float(np.max(np.abs(normed))) - 0.85) < 0.01

    # 3. Near-silent noise floor (peak 0.002 <= 0.005) must NOT be amplified
    noise = _sine_wave(350.0, duration_s=0.5, amplitude=0.002)
    unchanged = normalize_chunk_gain(noise)
    assert float(np.max(np.abs(unchanged))) <= 0.0021

    # 4. VAD segmentation enforces <= 18s chunks and rejects pure silence
    vad = SileroVadSegmenter()
    silence = np.zeros(SAMPLE_RATE_HZ * 3, dtype=np.float32)
    res_silent = vad.segment(silence)
    assert res_silent.chunks == []
    assert res_silent.speech_seconds == 0.0

    long_voiced = _sine_wave(440.0, duration_s=40.0, amplitude=0.2)
    res_long = vad.segment(long_voiced)
    assert len(res_long.chunks) >= 3
    max_samples = int(SAMPLE_RATE_HZ * MAX_ONNX_CHUNK_SECONDS)
    assert all(c.size <= max_samples for c in res_long.chunks)
    assert res_long.speech_seconds >= 39.0

    # 5. 3-stage acoustic speech gate
    short_verdict = evaluate_speech_gate(_sine_wave(440.0, 2.0), vad_speech_seconds=1.8, is_command=True)
    assert not short_verdict.passed and short_verdict.reason == "below_min_duration"
    ok_verdict = evaluate_speech_gate(_sine_wave(440.0, 4.0, 0.2), vad_speech_seconds=2.5, is_command=True)
    assert ok_verdict.passed and ok_verdict.reason == "ok"


# ------------------------------------------------------------------
# 2. Malayalam -> Devanagari Script Mapping & Multilingual ASR Routing
# ------------------------------------------------------------------
def test_malayalam_to_devanagari_preserves_atomic_chillus() -> None:
    # All 6 Malayalam atomic chillus (0x0D7A..0x0D7F): ൺ ൻ ർ ൽ ൾ ൿ
    chillus = "\u0D7A\u0D7B\u0D7C\u0D7D\u0D7E\u0D7F"
    # Sample Malayalam phrase with standard letters + chillus + spaced virama
    ml_text = f"ഞാൻ നാളെ വരും {chillus} ക \u0D4D ര"
    mapped = malayalam_to_devanagari_for_indictrans2(ml_text)

    # Every atomic chillu in 0x0D7A..0x0D7F MUST remain untouched
    for ch in chillus:
        assert ch in mapped, f"Atomic chillu U+{ord(ch):04X} was corrupted!"

    # Standard Malayalam letters (0x0D00..0x0D6F) must shift cleanly by -0x0400 into Devanagari (0x0900..0x096F)
    # ഞ (0x0D1E) -> झ (0x091E), ാ (0x0D3E) -> ा (0x093E)
    assert "\u091E\u093E\u0D7B" in mapped  # ഞാൻ -> झान(chillu-n preserved)
    # Spaced virama " \u0D4D " collapses cleanly to "\u094D"
    assert "\u0915\u094D\u0930" in mapped
    assert " \u094D " not in mapped

    # Other Brahmic scripts map cleanly (e.g. Tamil 0x0B80 -> 0x0900), while Hindi stays Devanagari
    assert indic_to_devanagari_for_indictrans2("नमस्ते", "hi") == "नमस्ते"
    ta_mapped = indic_to_devanagari_for_indictrans2("வணக்கம்", "ta")
    assert all((0x0900 <= ord(c) <= 0x096F) for c in ta_mapped)


def test_nemo_log_mel_and_multilingual_asr_routing() -> None:
    # Pure-NumPy NeMo 80-mel preprocessor constants & output shape
    pcm = _sine_wave(440.0, duration_s=1.0, amplitude=0.2)
    feats, flen = compute_nemo_log_mel_80(pcm)
    assert feats.shape[0] == 1 and feats.shape[1] == 80
    assert int(flen[0]) == pcm.size // 160 + 1
    assert np.isfinite(feats).all()

    # Calibrated language classification for configured European + Indic languages
    lang_de, _ = classify_language_from_probs(
        "nl", 0.30, [("nl", 0.30), ("de", 0.25), ("en", 0.10)],
        configured_languages=["en", "de", "ml"], indic_language="ml",
    )
    assert lang_de == "de"

    # Low-confidence Indic noise floor on English audio must NOT trigger Indic routing
    lang_en, _ = classify_language_from_probs(
        "en", 0.85, [("en", 0.85), ("ml", 0.04)],
        configured_languages=["en", "de", "ml"], indic_language="ml",
    )
    assert lang_en == "en"

    # Genuine Indic confidence routes cleanly to any configured Indian language (e.g. Tamil)
    lang_ta, _ = classify_language_from_probs(
        "ta", 0.72, [("ta", 0.72), ("en", 0.12)],
        configured_languages=["en", "ta"], indic_language="ta",
    )
    assert lang_ta == "ta"

    # AsrRouter routes configured Indic language to IndicConformer and European to Parakeet
    class _FakeStream:
        def __init__(self) -> None:
            self.result = type("Res", (), {"text": "", "lang": "", "confidence": 0.9})()

        def accept_waveform(self, sr: int, samples: np.ndarray) -> None:
            self.samples = samples

    class _FakeRecognizer:
        def __init__(self, text: str, lang: str = "") -> None:
            self.text = text
            self.lang = lang

        def create_stream(self) -> _FakeStream:
            return _FakeStream()

        def decode_stream(self, stream: _FakeStream) -> None:
            stream.result.text = self.text
            stream.result.lang = self.lang

    cfg = NodeSettings(owner_name="Priya", languages=["en", "de", "ta"], indic_language="ta")
    router = AsrRouter(
        settings=cfg,
        parakeet_recognizer=_FakeRecognizer("Please check the server logs.", "en"),
        indic_recognizer=_FakeRecognizer("நாளை காலை சந்திக்கலாம்", "ta"),
        language_detector=lambda _pcm: ("ta", 0.91),
        text_translator=lambda text, src: "Let us meet tomorrow morning." if src == "ta" else None,
    )
    seg_ta = router.transcribe_segment(pcm, start_utc=100, end_utc=101, speaker="Priya")
    assert seg_ta.lang == "ta"
    assert seg_ta.engine == "indicconformer-600m"
    assert seg_ta.english_reading == "Let us meet tomorrow morning."

    seg_en = router.transcribe_segment(pcm, start_utc=102, end_utc=103, speaker="Priya", lang_hint="en")
    assert seg_en.lang == "en"
    assert seg_en.engine == "parakeet-tdt-v3"
    assert "server logs" in seg_en.text


# ------------------------------------------------------------------
# 3. Dynamic owner_name Speaker Attribution & Zero Personal Names
# ------------------------------------------------------------------
def test_speaker_attribution_dynamic_owner_name_and_quarantine() -> None:
    # Deterministic orthogonal embeddings for distinct speakers
    owner_vec = np.zeros(192, dtype=np.float32)
    owner_vec[0] = 1.0
    other_vec = np.zeros(192, dtype=np.float32)
    other_vec[1] = 1.0

    # Dynamic owner_name='Priya' present -> not quarantined
    verdict_owner = verify_speaker_and_quarantine(
        utterance_embeddings=[owner_vec],
        enrolled_profiles={"Priya": owner_vec},
        owner_name="Priya",
        threshold=0.65,
    )
    assert verdict_owner.owner_present is True
    assert verdict_owner.quarantined_media is False
    assert verdict_owner.primary_speaker == "Priya"
    assert verdict_owner.speaker_labels == ["Priya"]

    # Non-owner background audio (TV/podcast) -> quarantined as 'Listening'
    verdict_tv = verify_speaker_and_quarantine(
        utterance_embeddings=[other_vec],
        enrolled_profiles={"Priya": owner_vec},
        owner_name="Priya",
        is_bookmarked=False,
        threshold=0.65,
    )
    assert verdict_tv.owner_present is False
    assert verdict_tv.quarantined_media is True
    assert verdict_tv.primary_speaker == "Listening"
    assert verdict_tv.speaker_labels == ["Speaker_1"]

    # Explicitly bookmarked audio -> never quarantined even when owner is silent
    verdict_bm = verify_speaker_and_quarantine(
        utterance_embeddings=[other_vec],
        enrolled_profiles={"Priya": owner_vec},
        owner_name="Priya",
        is_bookmarked=True,
        threshold=0.65,
    )
    assert verdict_bm.owner_present is False
    assert verdict_bm.quarantined_media is False

    # Spectral fallback enrollment when CAM++ weights aren't downloaded yet
    gate = SpeakerGate()
    assert gate.backend_name == "spectral-fallback"
    owner_clip = _sine_wave(320.0, duration_s=1.5, amplitude=0.3)
    other_clip = _sine_wave(2400.0, duration_s=1.5, amplitude=0.3)
    enrolled = gate.enroll_from_pcm(owner_clip, speaker_name="Lukas")
    assert enrolled.speaker_name == "Lukas"
    assert enrolled.backend == "spectral-fallback"
    assert enrolled.embedding.shape == (192,)
    assert abs(float(np.linalg.norm(enrolled.embedding)) - 1.0) < 1e-4

    # Spectral fallback separates distinct frequency signatures when explicitly enabled
    v_match = gate.verify_speaker(
        owner_clip,
        {"Lukas": enrolled.embedding},
        owner_name="Lukas",
        threshold=0.75,
        allow_spectral_fallback=True,
    )
    v_diff = gate.verify_speaker(
        other_clip,
        {"Lukas": enrolled.embedding},
        owner_name="Lukas",
        threshold=0.75,
        allow_spectral_fallback=True,
    )
    assert v_match.owner_present is True
    assert v_diff.owner_present is False


# ------------------------------------------------------------------
# 4. API Endpoints: /v1/audio/ring-batch, /v1/audio/ingest, WS, Enroll
# ------------------------------------------------------------------
def test_ring_batch_auth_ingestion_and_idempotent_deduplication(tmp_path: Path) -> None:
    app = _setup_app(tmp_path)
    with TestClient(app) as client:
        # 1. Unauthenticated /v1/audio/ring-batch MUST be rejected with 401
        unauth = client.post(
            "/v1/audio/ring-batch",
            json={"device_id": "omi-cv1", "ring_id": 7, "start_seq": 10, "end_seq": 12, "records_b64": []},
        )
        assert unauth.status_code == 401

        token = _pair_admin(client, app)
        hdr = {"Authorization": f"Bearer {token}"}

        # Configure dynamic owner name
        client.patch("/v1/settings", headers=hdr, json={"owner_name": "Ananya"})

        # Build valid 444B Gen-3 SD ring records containing encoded 20ms frames
        tone = _sine_wave(440.0, duration_s=1.0, amplitude=0.3)
        enc_frames: list[bytes] = []
        with OpusFS320Encoder() as enc:
            for offset in range(0, tone.size, 320):
                chunk = tone[offset : offset + 320]
                if chunk.size == 320:
                    pkt = enc.encode_frame_20ms(chunk)
                    # Cap individual frame size at 240 bytes for 444B record packing
                    if len(pkt) <= 240:
                        enc_frames.append(pkt)

        # Pack 4 frames per 444B record (or pass opus_frames_b64 directly if PCM fallback exceeded 240B)
        records_b64: list[str] = []
        opus_frames_b64: list[str] = []
        if enc_frames:
            for i in range(0, len(enc_frames), 4):
                rec = _make_ring_record_444b(1735689600 + i, enc_frames[i : i + 4])
                records_b64.append(base64.b64encode(rec).decode("ascii"))
        else:
            # Fallback if native libopus is absent and raw 640B PCM16 frames exceed 240B record slot
            for offset in range(0, tone.size, 320):
                raw_pcm = (tone[offset : offset + 320] * 32767.0).astype("<i2").tobytes()
                opus_frames_b64.append(base64.b64encode(raw_pcm).decode("ascii"))

        # 2. Invalid end_seq < start_seq -> 400 (does not pollute dedup table)
        bad_seq = client.post(
            "/v1/audio/ring-batch",
            headers=hdr,
            json={"device_id": "omi-cv1", "ring_id": 42, "start_seq": 20, "end_seq": 10},
        )
        assert bad_seq.status_code == 400

        # 3. Without ASR models downloaded, valid ring-batch returns clean 'no_asr_engine' status
        r_no_asr = client.post(
            "/v1/audio/ring-batch",
            headers=hdr,
            json={
                "device_id": "omi-cv1",
                "ring_id": 1,
                "start_seq": 0,
                "end_seq": 4,
                "records_b64": records_b64,
                "opus_frames_b64": opus_frames_b64,
            },
        )
        assert r_no_asr.status_code == 200, r_no_asr.text
        no_asr_data = r_no_asr.json()
        assert no_asr_data["accepted"] is True
        assert no_asr_data["deduplicated"] is False
        assert no_asr_data["status"] == "no_asr_engine"
        assert no_asr_data["speaker"] == "Ananya"

        # 4. Inject a local recognizer seam to exercise full extraction + persistence + deduplication
        app.state.asr_router.local_recognizer = lambda _pcm: (
            "Hey Citta, remind me to renew the transit pass on Friday. Noah promised to send the receipt.",
            "en",
            0.96,
            None,
        )

        payload = {
            "device_id": "omi-cv1",
            "ring_id": 42,
            "start_seq": 100,
            "end_seq": 112,
            "records_b64": records_b64,
            "opus_frames_b64": opus_frames_b64,
        }
        r1 = client.post("/v1/audio/ring-batch", headers=hdr, json=payload)
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["accepted"] is True
        assert d1["deduplicated"] is False
        assert d1["status"] == "processed"
        assert d1["episode"] is not None
        assert len(d1["todos"]) == 1
        assert d1["todos"][0]["owner_name"] == "Ananya"
        assert "renew the transit pass" in d1["todos"][0]["title"].lower()
        assert len(d1["waiting_on"]) == 1
        assert d1["waiting_on"][0]["person"] == "Noah"

        # 5. Exact replay of (ring_id=42, start_seq=100, end_seq=112) MUST deduplicate cleanly!
        r2 = client.post("/v1/audio/ring-batch", headers=hdr, json=payload)
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["accepted"] is True
        assert d2["deduplicated"] is True
        assert d2["status"] == "duplicate"
        assert d2["existing_episode_id"] == d1["episode"]["id"]

        # 6. Android relay hex format (ring_id + new_read_seq + records_hex) also ingests and deduplicates cleanly
        if enc_frames:
            records_hex = [
                _make_ring_record_444b(1735689700 + i, enc_frames[i : i + 4]).hex()
                for i in range(0, len(enc_frames), 4)
            ]
            android_payload = {
                "ring_id": 99,
                "new_read_seq": len(records_hex),
                "firmware_revision": "3.0.24",
                "connect_utc": 1735689800,
                "current_uptime_sec": 300,
                "records_hex": records_hex,
            }
            a1 = client.post("/v1/audio/ring-batch", headers=hdr, json=android_payload)
            assert a1.status_code == 200, a1.text
            assert a1.json()["deduplicated"] is False
            assert a1.json()["status"] == "processed"
            a2 = client.post("/v1/audio/ring-batch", headers=hdr, json=android_payload)
            assert a2.status_code == 200, a2.text
            assert a2.json()["deduplicated"] is True
            assert a2.json()["status"] == "duplicate"
            assert a2.json()["existing_episode_id"] == a1.json()["episode"]["id"]

        # Verify SQLite has zero duplicate episodes from replayed batches
        eps = client.get("/v1/episodes", headers=hdr).json()["episodes"]
        todos = client.get("/v1/todos", headers=hdr).json()["todos"]
        expected_eps = 2 if enc_frames else 1
        assert len(eps) == expected_eps
        assert len(todos) == expected_eps


def test_audio_ingest_voiceprint_enroll_and_ws_assembler(tmp_path: Path) -> None:
    app = _setup_app(tmp_path)
    with TestClient(app) as client:
        token = _pair_admin(client, app)
        hdr = {"Authorization": f"Bearer {token}"}
        client.patch("/v1/settings", headers=hdr, json={"owner_name": "Elena"})

        # 1. Voiceprint enrollment accepts WAV and uses dynamic owner_name
        wav = encode_wav_bytes(_sine_wave(380.0, duration_s=1.0, amplitude=0.3))
        vp = client.post(
            "/v1/voiceprint/enroll",
            headers=hdr,
            files={"file": ("voice.wav", wav, "audio/wav")},
        )
        assert vp.status_code == 200, vp.text
        vp_data = vp.json()
        assert vp_data["enrolled"] is True
        assert vp_data["speaker_name"] == "Elena"
        assert vp_data["backend"] == "spectral-fallback"
        assert vp_data["embedding_dim"] == 192

        # 2. /v1/audio/ingest returns clean 'no_asr_engine' before ASR weights are installed
        ing_idle = client.post(
            "/v1/audio/ingest",
            headers=hdr,
            params={"source": "phone_mic"},
            files={"file": ("clip.wav", wav, "audio/wav")},
        )
        assert ing_idle.status_code == 200, ing_idle.text
        assert ing_idle.json()["status"] == "no_asr_engine"
        assert ing_idle.json()["audio_format"] == "wav"

        # 3. With recognizer active, /v1/audio/ingest extracts & persists episode + todo
        app.state.asr_router.local_recognizer = lambda _pcm: (
            "Remind me to book train tickets for Monday.",
            "en",
            0.94,
            None,
        )
        ing_ok = client.post(
            "/v1/audio/ingest",
            headers=hdr,
            params={"source": "phone_mic"},
            files={"file": ("clip.wav", wav, "audio/wav")},
        )
        assert ing_ok.status_code == 200, ing_ok.text
        body = ing_ok.json()
        assert body["status"] == "processed"
        assert body["episode"] is not None
        assert len(body["todos"]) == 1
        assert body["todos"][0]["owner_name"] == "Elena"

        # 4. Authenticated WS /v1/audio/stream reassembles Omi 19B10001 packets and flushes cleanly
        raw_tone = _sine_wave(440.0, duration_s=0.6, amplitude=0.3)
        with client.websocket_connect("/v1/audio/stream", headers=hdr) as ws:
            ws.send_text("ping")
            assert ws.receive_json()["pong"] is True
            with OpusFS320Encoder() as enc:
                pkt_num = 1
                for offset in range(0, raw_tone.size, 320):
                    frame_bytes = enc.encode_frame_20ms(raw_tone[offset : offset + 320])
                    # Send as Omi 19B10001 BLE notification: [pkt_num:u16 LE][frag_idx:u8][payload]
                    if len(frame_bytes) < 160:
                        ws.send_bytes(struct.pack("<HB", pkt_num, 0) + frame_bytes)
                        pkt_num += 1
                    else:
                        # Split into multi-fragment notifications just like BLE MTU slicing
                        for frag_idx, i in enumerate(range(0, len(frame_bytes), 160)):
                            ws.send_bytes(struct.pack("<HB", pkt_num, frag_idx) + frame_bytes[i : i + 160])
                            pkt_num += 1
            ws.send_text("flush")
            # Consume any periodic ack frames before the flush response
            flushed = None
            for _ in range(5):
                msg = ws.receive_json()
                if msg.get("flushed"):
                    flushed = msg
                    break
            assert flushed is not None
            assert flushed["status"] == "processed"
            assert flushed["episode"] is not None


def test_citta_per_utterance_codeswitch_and_indictrans2_loop_guard():
    """Verify per-utterance EN+Indic routing and 3-token IndicTrans2 loop termination."""
    from citta.audio.asr_router import (
        AsrRouter,
        IndicTrans2Translator,
        dedupe_repeated_sentences,
    )
    from citta.config import NodeSettings

    chunk_en = np.full(16000 * 2, 0.25, dtype=np.float32)
    chunk_ml = np.full(16000 * 2, -0.25, dtype=np.float32)

    class _Stream:
        def __init__(self) -> None:
            self.result = type("R", (), {"text": "", "lang": "en", "confidence": 0.94})()

        def accept_waveform(self, sr: int, samples: np.ndarray) -> None:
            pass

    class _PK:
        calls = 0

        def create_stream(self) -> _Stream:
            return _Stream()

        def decode_stream(self, s: _Stream) -> None:
            self.calls += 1
            s.result.text = "We should check the hardware specs."

    class _IC:
        calls = 0

        def create_stream(self) -> _Stream:
            return _Stream()

        def decode_stream(self, s: _Stream) -> None:
            self.calls += 1
            s.result.text = "ഇത് വളരെ നല്ലതാണ്"

    pk = _PK()
    ic = _IC()
    router = AsrRouter(
        settings=NodeSettings(languages=["en", "ml"], indic_language="ml"),
        parakeet_recognizer=pk,
        indic_recognizer=ic,
        language_detector=lambda pcm: ("en", 0.95) if float(np.mean(pcm)) > 0 else ("ml", 0.93),
        text_translator=lambda txt, lang: "This is very good." if lang == "ml" else None,
    )
    seg = router.transcribe_segment(
        np.concatenate([chunk_en, chunk_ml]),
        start_utc=1700000000,
        end_utc=1700000004,
        speaker="User",
        speech_chunks=[chunk_en, chunk_ml],
    )
    assert pk.calls == 1 and ic.calls == 1
    assert seg.engine == "dual-codeswitch"
    assert "hardware specs" in seg.text and "വളരെ നല്ലതാണ്" in seg.text
    assert seg.english_reading is not None
    assert "hardware specs" in seg.english_reading and "very good" in seg.english_reading

    # 3-token repetition loop stop + comma dedupe
    class _Out:
        def __init__(self, name: str) -> None:
            self.name = name

    class _Enc:
        def run(self, _o, _f):
            return [np.zeros((1, 4, 8), dtype=np.float32)]

    class _Dec:
        def get_outputs(self):
            return [_Out("logits")]

        def run(self, _o, _f):
            lg = np.zeros((1, 1, 10), dtype=np.float32)
            lg[0, 0, 4] = 10.0
            return [lg]

    class _DecPast:
        seq = [5, 6, 4, 5, 6, 4, 5, 6, 4, 5, 6, 4, 5, 6, 4]
        idx = 0

        def get_inputs(self):
            return []

        def get_outputs(self):
            return [_Out("logits")]

        def run(self, _o, _f):
            tok = self.seq[self.idx % len(self.seq)]
            self.idx += 1
            lg = np.zeros((1, 1, 10), dtype=np.float32)
            lg[0, 0, tok] = 10.0
            return [lg]

    class _Sp:
        def encode(self, _s, out_type=str):
            return ["▁test", "▁line"]

    tr = IndicTrans2Translator(
        encoder_sess=_Enc(),
        decoder_sess=_Dec(),
        decoder_past_sess=_DecPast(),
        sp_src=_Sp(),
        src_dict={"<unk>": 3, "</s>": 2, "mal_Mlym": 8, "eng_Latn": 9, "▁test": 4, "▁line": 5},
        tgt_id_to_tok={4: "▁red", 5: "▁box", 6: ","},
    )
    out = tr.translate("ഇത് വളരെ നല്ലതാണ്", source_lang="ml", max_new_tokens=50)
    assert out is not None and out.lower().count("red box") <= 3
    assert dedupe_repeated_sentences("red box, red box, red box, red box").lower().count("red box") == 1

