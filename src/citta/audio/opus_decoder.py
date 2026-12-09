"""Omi CV1 OpusFS320 codec (native libopus/opuslib) and WAV/PCM16 decoding helpers."""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import io
import wave
from collections.abc import Iterable
from typing import Any

import numpy as np

from citta.protocol.packet_assembler import AssembledOpusFrame

SAMPLE_RATE_HZ = 16000
CHANNELS = 1
FRAME_SAMPLES_20MS = 320
MAX_FRAME_SAMPLES = 960  # up to 60 ms @ 16 kHz
OPUS_APPLICATION_VOIP = 2048

_LIBOPUS_HANDLE: ctypes.CDLL | None = None
_LIBOPUS_PROBED = False


def is_printable_utf8_text_payload(raw_bytes: bytes) -> str | None:
    """Return decoded string ONLY if raw_bytes is a genuine printable UTF-8 text payload.

    Prevents binary OpusFS320 frames from accidentally matching permissive decoding heuristics.
    """
    if not raw_bytes:
        return None
    try:
        decoded = raw_bytes.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError:
        return None
    if not decoded:
        return None
    if any((ord(ch) < 32 and ch not in ("\n", "\r", "\t")) or ord(ch) == 0x7F for ch in decoded):
        return None
    alpha_count = sum(1 for ch in decoded if ch.isalpha())
    printable_ratio = sum(1 for ch in decoded if ch.isprintable() or ch.isspace()) / len(decoded)
    if alpha_count >= 2 and printable_ratio >= 0.95:
        return decoded
    return None


def _get_libopus() -> ctypes.CDLL | None:
    """Lazily load native libopus shared library if present on the host."""
    global _LIBOPUS_HANDLE, _LIBOPUS_PROBED
    if _LIBOPUS_PROBED:
        return _LIBOPUS_HANDLE
    _LIBOPUS_PROBED = True

    candidates = [
        ctypes.util.find_library("opus"),
        "/opt/homebrew/lib/libopus.dylib",
        "/usr/local/lib/libopus.dylib",
        "libopus.so.0",
        "libopus.so",
    ]
    for path in candidates:
        if not path:
            continue
        with contextlib.suppress(Exception):
            lib = ctypes.CDLL(path)
            lib.opus_decoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            lib.opus_decoder_create.restype = ctypes.c_void_p
            lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_decoder_destroy.restype = None
            lib.opus_decode_float.argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_int32,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_int,
                ctypes.c_int,
            ]
            lib.opus_decode_float.restype = ctypes.c_int

            lib.opus_encoder_create.argtypes = [
                ctypes.c_int32,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
            ]
            lib.opus_encoder_create.restype = ctypes.c_void_p
            lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_encoder_destroy.restype = None
            lib.opus_encode_float.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int32,
            ]
            lib.opus_encode_float.restype = ctypes.c_int32
            _LIBOPUS_HANDLE = lib
            return lib
    return None


class OpusFS320Decoder:
    """Decodes Omi CV1 CODEC_ID=21 (OpusFS320, 16 kHz mono, 20 ms) frames into float32 PCM."""

    def __init__(self) -> None:
        self._lib = _get_libopus()
        self._st: int | None = None
        self._opuslib_decoder: Any | None = None
        if self._lib is not None:
            err = ctypes.c_int(0)
            st = self._lib.opus_decoder_create(SAMPLE_RATE_HZ, CHANNELS, ctypes.byref(err))
            if err.value == 0 and st:
                self._st = st
        if self._st is None:
            with contextlib.suppress(Exception):
                import opuslib  # type: ignore[import-not-found]

                self._opuslib_decoder = opuslib.Decoder(SAMPLE_RATE_HZ, CHANNELS)

    @property
    def has_native_libopus(self) -> bool:
        return self._st is not None or self._opuslib_decoder is not None

    def close(self) -> None:
        if self._lib is not None and self._st is not None:
            self._lib.opus_decoder_destroy(self._st)
            self._st = None
        self._opuslib_decoder = None

    def __enter__(self) -> OpusFS320Decoder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()

    def decode_packet(self, packet: bytes) -> np.ndarray:
        if not packet:
            return np.zeros(0, dtype=np.float32)
        if self._lib is not None and self._st is not None:
            out_buf = (ctypes.c_float * MAX_FRAME_SAMPLES)()
            decoded_samples = self._lib.opus_decode_float(
                self._st,
                packet,
                len(packet),
                out_buf,
                MAX_FRAME_SAMPLES,
                0,
            )
            if decoded_samples > 0:
                return np.ctypeslib.as_array(out_buf)[:decoded_samples].copy()
        elif self._opuslib_decoder is not None:
            with contextlib.suppress(Exception):
                raw_pcm = self._opuslib_decoder.decode(packet, MAX_FRAME_SAMPLES)
                if raw_pcm:
                    return (np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0).copy()
        # Fallback if packet is raw int16 PCM or invalid Opus packet
        if len(packet) % 2 == 0 and len(packet) >= 4:
            pcm_i16 = np.frombuffer(packet, dtype=np.int16)
            return (pcm_i16.astype(np.float32) / 32768.0).copy()
        return np.zeros(FRAME_SAMPLES_20MS, dtype=np.float32)

    def decode_frames(self, frames: Iterable[AssembledOpusFrame | bytes]) -> np.ndarray:
        chunks: list[np.ndarray] = []
        for item in frames:
            payload = item.payload if isinstance(item, AssembledOpusFrame) else bytes(item)
            if not payload:
                continue
            pcm = self.decode_packet(payload)
            if pcm.size > 0:
                chunks.append(pcm)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32)


class OpusFS320Encoder:
    """Encodes 16 kHz mono float32 PCM frames (320 samples / 20 ms) into OpusFS320 packets."""

    def __init__(self) -> None:
        self._lib = _get_libopus()
        self._st: int | None = None
        if self._lib is not None:
            err = ctypes.c_int(0)
            st = self._lib.opus_encoder_create(
                SAMPLE_RATE_HZ,
                CHANNELS,
                OPUS_APPLICATION_VOIP,
                ctypes.byref(err),
            )
            if err.value == 0 and st:
                self._st = st

    @property
    def has_native_libopus(self) -> bool:
        return self._st is not None

    def close(self) -> None:
        if self._lib is not None and self._st is not None:
            self._lib.opus_encoder_destroy(self._st)
            self._st = None

    def __enter__(self) -> OpusFS320Encoder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()

    def encode_frame_20ms(self, pcm_320: np.ndarray) -> bytes:
        arr = np.ascontiguousarray(pcm_320, dtype=np.float32).ravel()
        if arr.size < FRAME_SAMPLES_20MS:
            padded = np.zeros(FRAME_SAMPLES_20MS, dtype=np.float32)
            padded[: arr.size] = arr
            arr = padded
        elif arr.size > FRAME_SAMPLES_20MS:
            arr = np.ascontiguousarray(arr[:FRAME_SAMPLES_20MS], dtype=np.float32)

        if self._lib is not None and self._st is not None:
            in_buf = arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            out_buf = ctypes.create_string_buffer(400)
            nbytes = self._lib.opus_encode_float(
                self._st,
                in_buf,
                FRAME_SAMPLES_20MS,
                out_buf,
                400,
            )
            if nbytes > 0:
                return out_buf.raw[:nbytes]
        return (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def resample_pcm(pcm: np.ndarray, orig_sr: int, target_sr: int = SAMPLE_RATE_HZ) -> np.ndarray:
    """Resample 1D float32 PCM audio to `target_sr` in pure NumPy."""
    arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
    if arr.size == 0 or orig_sr <= 0 or orig_sr == target_sr:
        return arr
    target_len = max(1, int(round(arr.size * float(target_sr) / float(orig_sr))))
    if target_len == arr.size:
        return arr
    old_idx = np.linspace(0.0, float(arr.size - 1), num=arr.size, dtype=np.float64)
    new_idx = np.linspace(0.0, float(arr.size - 1), num=target_len, dtype=np.float64)
    return np.interp(new_idx, old_idx, arr).astype(np.float32)


def decode_pcm16_bytes(
    raw: bytes,
    *,
    sample_rate: int = SAMPLE_RATE_HZ,
    channels: int = 1,
    target_sr: int = SAMPLE_RATE_HZ,
) -> np.ndarray:
    """Decode signed 16-bit little-endian PCM bytes into 16 kHz mono float32 PCM."""
    if not raw or len(raw) < 2:
        return np.zeros(0, dtype=np.float32)
    ch = max(1, int(channels))
    frame_bytes = 2 * ch
    usable = len(raw) - (len(raw) % frame_bytes)
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        samples = samples.reshape(-1, ch).mean(axis=1)
    return resample_pcm(samples, orig_sr=sample_rate, target_sr=target_sr)


def decode_wav_bytes(raw: bytes, *, target_sr: int = SAMPLE_RATE_HZ) -> tuple[np.ndarray, int]:
    """Decode RIFF/WAVE bytes (8/16/24/32-bit PCM, mono or multi-channel) into 16 kHz mono float32."""
    with wave.open(io.BytesIO(raw), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        frames = wf.readframes(nframes)

    if not frames or channels <= 0 or framerate <= 0:
        return np.zeros(0, dtype=np.float32), target_sr

    if sampwidth == 1:
        arr = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        arr = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        raw_u8 = np.frombuffer(frames, dtype=np.uint8)
        usable = len(raw_u8) - (len(raw_u8) % 3)
        triples = raw_u8[:usable].reshape(-1, 3).astype(np.int32)
        signed = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        arr = signed.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        arr = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if channels > 1:
        usable = arr.size - (arr.size % channels)
        arr = arr[:usable].reshape(-1, channels).mean(axis=1)

    return resample_pcm(arr, orig_sr=framerate, target_sr=target_sr), target_sr


def encode_wav_bytes(pcm: np.ndarray, *, sample_rate: int = SAMPLE_RATE_HZ) -> bytes:
    """Encode mono float32 PCM array into standard 16-bit signed PCM RIFF/WAVE bytes."""
    arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
    pcm_i16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm_i16.tobytes())
    return buf.getvalue()


def is_wav_bytes(raw: bytes) -> bool:
    return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"


def decode_audio_bytes(
    raw: bytes,
    *,
    format_hint: str = "",
    sample_rate: int = SAMPLE_RATE_HZ,
) -> tuple[np.ndarray, str]:
    """Decode uploaded WAV, raw PCM16, or Opus frame bytes into 16 kHz mono float32 PCM."""
    if not raw:
        return np.zeros(0, dtype=np.float32), "empty"

    hint = format_hint.strip().lower()
    if hint == "wav" or is_wav_bytes(raw):
        pcm, _ = decode_wav_bytes(raw, target_sr=SAMPLE_RATE_HZ)
        return pcm, "wav"

    if hint == "opus":
        with OpusFS320Decoder() as dec:
            return dec.decode_packet(raw), "opus"

    # Default: raw 16-bit signed little-endian PCM
    return decode_pcm16_bytes(raw, sample_rate=sample_rate, target_sr=SAMPLE_RATE_HZ), "pcm16"
