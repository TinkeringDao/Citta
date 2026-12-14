"""Modular offline multilingual ASR router (Parakeet v3, IndicConformer-600M, IndicTrans2, faster-whisper)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from citta.audio.speech_gate import (
    MAX_ONNX_CHUNK_SECONDS,
    MIN_ONNX_CHUNK_SAMPLES,
    SAMPLE_RATE_HZ,
    SileroVadSegmenter,
    normalize_chunk_gain,
    split_fixed_chunks,
)
from citta.config import NodeSettings
from citta.models.catalog import INDIC_LANGUAGES

logger = logging.getLogger(__name__)

# 25 European languages supported by NVIDIA Parakeet-TDT-0.6B-v3
PARAKEET_EUROPEAN_LANGS = frozenset(
    {
        "bg",
        "hr",
        "cs",
        "da",
        "nl",
        "en",
        "et",
        "fi",
        "fr",
        "de",
        "el",
        "hu",
        "it",
        "lv",
        "lt",
        "mt",
        "pl",
        "pt",
        "ro",
        "ru",
        "sk",
        "sl",
        "es",
        "sv",
        "uk",
    }
)

# FLORES-200 tags for all 22 Indian languages supported by AI4Bharat IndicTrans2-200M
INDIC_FLORES_TAGS: dict[str, str] = {
    "as": "asm_Beng",
    "bn": "ben_Beng",
    "brx": "brx_Deva",
    "doi": "doi_Deva",
    "gu": "guj_Gujr",
    "hi": "hin_Deva",
    "kn": "kan_Knda",
    "ks": "kas_Arab",
    "kok": "gom_Deva",
    "mai": "mai_Deva",
    "ml": "mal_Mlym",
    "mni": "mni_Mtei",
    "mr": "mar_Deva",
    "ne": "npi_Deva",
    "or": "ory_Orya",
    "pa": "pan_Guru",
    "sa": "san_Deva",
    "sat": "sat_Olck",
    "sd": "snd_Arab",
    "ta": "tam_Taml",
    "te": "tel_Telu",
    "ur": "urd_Arab",
}

# Brahmic Unicode block base offsets mapped into Devanagari (0x0900..0x096F) for IndicTrans2's shared vocabulary
_BRAHMIC_BLOCK_BASES: dict[str, int] = {
    "as": 0x0980,
    "bn": 0x0980,
    "pa": 0x0A00,
    "gu": 0x0A80,
    "or": 0x0B00,
    "ta": 0x0B80,
    "te": 0x0C00,
    "kn": 0x0C80,
    "ml": 0x0D00,
}

_INDIC_CLUSTER_LANGS = frozenset(INDIC_LANGUAGES.keys()) | frozenset({"si"})

_WHISPER_HALLUCINATION_PHRASES = frozenset(
    {
        "thank you",
        "thank you.",
        "thank you very much",
        "thank you very much!",
        "thank you for watching",
        "thank you for watching!",
        "thanks for watching",
        "thanks for watching!",
        "i'll be right back",
        "we'll be right back",
        "i will be back soon",
        "i'll be back soon",
        "we'll be back soon",
        "subtitles by",
        "untertitel",
        "amara.org",
        "copyright",
        "you",
        "citta",
        "hey citta",
        "i don't know how to use it",
        ".",
    }
)

_FOREIGN_SCRIPT_RE = re.compile(
    r"[\u0400-\u04ff\u0600-\u06ff\u0900-\u0c7f\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\ufffd]"
)
_NON_ML_OR_ASCII_RE = re.compile(r"[^\u0d00-\u0d7f\u0020-\u007e]+")
_MALAYALAM_SCRIPT_RE = re.compile(r"[\u0d00-\u0d7f]")
_INVALID_MALAYALAM_CODEPOINT_RE = re.compile(
    r"[\u0d00\u0d01\u0d04\u0d0c\u0d0d\u0d11\u0d29\u0d3a-\u0d3d\u0d44\u0d45\u0d49\u0d4e-\u0d56\u0d58-\u0d65\u0d70-\u0d79]"
)
_CHAR_REPEAT_GARBAGE_RE = re.compile(r"(.)\1{3,}")
_SYLLABLE_REPEAT_GARBAGE_RE = re.compile(r"(.{1,3})\1{4,}", re.IGNORECASE)


def is_repetition_garbage(text: str) -> bool:
    """Detect single-character or short-syllable ASR repetition loops."""
    s = re.sub(r"\s+", "", (text or "").strip())
    if not s:
        return True
    if _CHAR_REPEAT_GARBAGE_RE.search(s) or _SYLLABLE_REPEAT_GARBAGE_RE.search(s):
        return True
    if len(s) >= 12:
        most_common = max(s.count(ch) for ch in set(s))
        if most_common / len(s) > 0.42:
            return True
    return False


def dedupe_repeated_sentences(text: str) -> str:
    """Collapse consecutive duplicate words, comma clauses, and sentences emitted by ASR/MT loops."""
    raw = (text or "").strip()
    if not raw:
        return ""
    raw = re.sub(r"(?<!\S)(\S+)(?:\s+\1)+(?!\S)", r"\1", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<!\S)(\S+\s+\S+)(?:\s+\1)+(?!\S)", r"\1", raw, flags=re.IGNORECASE)
    if "," in raw:
        comma_parts = [p.strip() for p in raw.split(",") if p.strip()]
        deduped_comma: list[str] = []
        prev_norm = ""
        for cp in comma_parts:
            cnorm = re.sub(r"[^\w\u0900-\u0d7f]+", " ", cp.lower()).strip()
            if cnorm and cnorm == prev_norm:
                continue
            prev_norm = cnorm
            deduped_comma.append(cp)
        raw = ", ".join(deduped_comma)
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", raw) if p.strip()]
    if not parts:
        return raw
    deduped: list[str] = []
    seen_norms: set[str] = set()
    for p in parts:
        norm = re.sub(r"[^\w\u0900-\u0d7f]+", " ", p.lower()).strip()
        if not norm:
            continue
        if norm in seen_norms:
            continue
        seen_norms.add(norm)
        deduped.append(p)
    return " ".join(deduped).strip()


def classify_language_from_probs(
    raw_lang: str,
    raw_prob: float,
    all_probs: Any = None,
    *,
    configured_languages: list[str] | tuple[str, ...] | None = None,
    indic_language: str = "",
) -> tuple[str, float]:
    """Calibrated multilingual language router minimizing false Indic triggers on European audio."""
    raw = str(raw_lang or "en").strip().lower()
    pmap = {str(k).lower(): float(v) for k, v in (all_probs or [])}
    en_p = pmap.get("en", float(raw_prob) if raw == "en" else 0.0)
    de_p = pmap.get("de", float(raw_prob) if raw == "de" else 0.0)

    target_indic = (indic_language or "").strip().lower()
    if target_indic and target_indic not in INDIC_LANGUAGES:
        target_indic = ""

    allowed = [str(lang).strip().lower() for lang in (configured_languages or []) if str(lang).strip()]
    if not target_indic:
        for lang in allowed:
            if lang in INDIC_LANGUAGES:
                target_indic = lang
                break

    if not allowed:
        allowed = ["en", "de"] + ([target_indic] if target_indic else [])

    # 1. German calibrated route when German is configured or clearly spoken
    if "de" in allowed or raw == "de":
        if raw == "de" or (raw in {"nl", "af", "lb", "yi"} and de_p >= 0.15 and "de" in allowed):
            return "de", float(max(raw_prob, de_p))
        if de_p >= 0.35 and de_p >= en_p and de_p >= pmap.get(target_indic, 0.0):
            return "de", float(de_p)

    # 2. Other configured European languages (fr, es, it, nl, etc.)
    for eu_lang in allowed:
        if eu_lang in ("en", "de") or eu_lang not in PARAKEET_EUROPEAN_LANGS:
            continue
        eu_p = pmap.get(eu_lang, float(raw_prob) if raw == eu_lang else 0.0)
        if raw == eu_lang and max(float(raw_prob), eu_p) >= 0.25:
            return eu_lang, float(max(raw_prob, eu_p))
        if eu_p >= 0.40 and eu_p >= en_p:
            return eu_lang, float(eu_p)

    # 3. Configured Indic language route with noise-floor protection
    if target_indic:
        indic_target_p = pmap.get(target_indic, float(raw_prob) if raw == target_indic else 0.0)
        indic_cluster_p = sum(pmap.get(k, 0.0) for k in _INDIC_CLUSTER_LANGS) or (
            float(raw_prob) if raw in _INDIC_CLUSTER_LANGS else 0.0
        )
        if raw == target_indic and max(float(raw_prob), indic_target_p) >= 0.20:
            return target_indic, float(max(raw_prob, indic_target_p))
        if (
            raw in _INDIC_CLUSTER_LANGS
            and (indic_target_p >= 0.12 or indic_cluster_p >= 0.35)
            and en_p < 0.40
            and de_p < 0.35
        ):
            return target_indic, float(max(raw_prob, indic_cluster_p))
        if indic_target_p >= 0.28 and en_p < 0.40 and de_p < 0.35:
            return target_indic, float(indic_target_p)

    return "en", float(max(en_p, raw_prob if raw == "en" else 0.5))


def malayalam_to_devanagari_for_indictrans2(text: str) -> str:
    """Shift Malayalam Unicode 0x0D00..0x0D6F -> Devanagari 0x0900..0x096F while preserving atomic chillus (0x0D7A..0x0D7F)."""
    out: list[str] = []
    for ch in (text or "").strip():
        cp = ord(ch)
        if 0x0D00 <= cp <= 0x0D6F:
            out.append(chr(0x0900 + (cp - 0x0D00)))
        else:
            out.append(ch)
    return "".join(out).replace(" \u094d ", "\u094d")


def indic_to_devanagari_for_indictrans2(text: str, source_lang: str) -> str:
    """Map Brahmic Indic scripts into Devanagari 0x0900..0x096F for IndicTrans2's shared SentencePiece vocabulary."""
    lang = (source_lang or "").strip().lower()
    if lang == "ml":
        return malayalam_to_devanagari_for_indictrans2(text)
    base = _BRAHMIC_BLOCK_BASES.get(lang)
    if base is None:
        return (text or "").strip()
    end = base + 0x6F
    out: list[str] = []
    for ch in (text or "").strip():
        cp = ord(ch)
        if base <= cp <= end:
            out.append(chr(0x0900 + (cp - base)))
        else:
            out.append(ch)
    return "".join(out).replace(" \u094d ", "\u094d")


class IndicTrans2Translator:
    """100% offline AI4Bharat IndicTrans2 Distilled 200M ONNX Indic -> English translator (zero cloud)."""

    def __init__(
        self,
        encoder_sess: Any,
        decoder_sess: Any,
        decoder_past_sess: Any,
        sp_src: Any,
        src_dict: dict[str, int],
        tgt_id_to_tok: dict[int, str],
    ) -> None:
        self._enc = encoder_sess
        self._dec = decoder_sess
        self._dec_past = decoder_past_sess
        self._sp_src = sp_src
        self._src_dict = src_dict
        self._tgt_id_to_tok = tgt_id_to_tok
        self._dec_out_names = [o.name for o in decoder_sess.get_outputs()[1:]]
        self._dec_past_in_names = [i.name for i in decoder_past_sess.get_inputs()]
        self._dec_past_out_names = [o.name for o in decoder_past_sess.get_outputs()[1:]]

    @classmethod
    def from_dir(cls, model_dir: Path, num_threads: int = 4) -> IndicTrans2Translator | None:
        enc_path = _first_existing(model_dir, ("encoder_model.onnx", "encoder_model_quantized.onnx"))
        dec_path = _first_existing(model_dir, ("decoder_model.onnx", "decoder_model_quantized.onnx"))
        dec_past_path = _first_existing(
            model_dir,
            ("decoder_with_past_model.onnx", "decoder_with_past_model_quantized.onnx"),
        )
        sp_path = model_dir / "model.SRC"
        src_dict_path = model_dir / "dict.SRC.json"
        tgt_dict_path = model_dir / "dict.TGT.json"
        if not (enc_path and dec_path and dec_past_path and sp_path.is_file() and src_dict_path.is_file() and tgt_dict_path.is_file()):
            return None

        import onnxruntime as ort  # type: ignore[import-not-found]
        import sentencepiece as spm  # type: ignore[import-not-found]

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, int(num_threads))
        opts.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        sp_src = spm.SentencePieceProcessor()
        sp_src.load(str(sp_path))
        with src_dict_path.open(encoding="utf-8") as sf:
            src_dict = {str(k): int(v) for k, v in json.load(sf).items()}
        with tgt_dict_path.open(encoding="utf-8") as tf:
            tgt_id_to_tok = {int(v): str(k) for k, v in json.load(tf).items()}
        return cls(
            encoder_sess=ort.InferenceSession(str(enc_path), sess_options=opts, providers=providers),
            decoder_sess=ort.InferenceSession(str(dec_path), sess_options=opts, providers=providers),
            decoder_past_sess=ort.InferenceSession(str(dec_past_path), sess_options=opts, providers=providers),
            sp_src=sp_src,
            src_dict=src_dict,
            tgt_id_to_tok=tgt_id_to_tok,
        )

    def translate(self, text: str, *, source_lang: str = "ml", max_new_tokens: int = 128) -> str | None:
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        lang = (source_lang or "ml").strip().lower()
        flores_tag = INDIC_FLORES_TAGS.get(lang)
        if not flores_tag:
            return None

        script_norm = indic_to_devanagari_for_indictrans2(cleaned, lang)
        pieces = list(self._sp_src.encode(script_norm, out_type=str))[:250]
        if not pieces:
            return None

        unk_id = int(self._src_dict.get("<unk>", 3))
        eos_id = int(self._src_dict.get("</s>", 2))
        src_tag = int(self._src_dict.get(flores_tag, unk_id))
        tgt_tag = int(self._src_dict.get("eng_Latn", unk_id))
        ids = [src_tag, tgt_tag] + [int(self._src_dict.get(p, unk_id)) for p in pieces] + [eos_id]
        inp = np.array([ids], dtype=np.int64)
        attn = np.ones_like(inp, dtype=np.int64)
        enc_hidden = self._enc.run(None, {"input_ids": inp, "attention_mask": attn})[0]

        dec_in = np.array([[eos_id]], dtype=np.int64)
        out0 = self._dec.run(
            None,
            {
                "input_ids": dec_in,
                "encoder_attention_mask": attn,
                "encoder_hidden_states": enc_hidden,
            },
        )
        next_tok = int(np.argmax(out0[0][0, -1]))
        kv = {
            name.replace("present.", "past_key_values."): val
            for name, val in zip(self._dec_out_names, out0[1:], strict=False)
        }
        gen: list[int] = []
        cap = min(max_new_tokens, len(pieces) * 2 + 12)
        for _ in range(cap):
            if next_tok == eos_id:
                break
            if len(gen) >= 3 and gen[-1] == gen[-2] == gen[-3] == next_tok:
                break
            if any(
                len(gen) >= n * 3 and gen[-n:] == gen[-2 * n : -n] == gen[-3 * n : -2 * n]
                for n in (2, 3, 4)
            ):
                break
            gen.append(next_tok)
            feed: dict[str, Any] = {
                "input_ids": np.array([[next_tok]], dtype=np.int64),
                "encoder_attention_mask": attn,
            }
            for pname in self._dec_past_in_names:
                if pname in kv:
                    feed[pname] = kv[pname]
            out_p = self._dec_past.run(None, feed)
            next_tok = int(np.argmax(out_p[0][0, -1]))
            for name, val in zip(self._dec_past_out_names, out_p[1:], strict=False):
                kv[name.replace("present.", "past_key_values.")] = val

        specials = {0, 1, 2, 3}
        toks = [self._tgt_id_to_tok.get(i, "") for i in gen if i not in specials]
        raw = "".join(toks).replace("\u2581", " ").strip()
        raw = re.sub(r"\s+([.,!?;:])", r"\1", raw)
        raw = re.sub(r"\s+'(s|t|re|ve|ll|d|m)\b", r"'\1", raw, flags=re.IGNORECASE)
        return raw.strip() or None


# Backwards-compatible alias
IndicTrans2MalayalamTranslator = IndicTrans2Translator


def _first_existing(directory: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        cand = directory / name
        if cand.is_file():
            return cand
    return None


def _build_slaney_mel_fb_t(sr: int = SAMPLE_RATE_HZ, n_fft: int = 512, n_mels: int = 80) -> np.ndarray:
    """Pure-NumPy Slaney 80-mel filterbank matrix (257, 80) matching NeMo AudioToMelSpectrogramPreprocessor."""
    f_sp = 200.0 / 3.0
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = float(np.log(6.4) / 27.0)

    def _hz_to_mel(hz: float) -> float:
        return min_log_mel + float(np.log(hz / min_log_hz)) / logstep if hz >= min_log_hz else hz / f_sp

    def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
        return np.where(mel >= min_log_mel, min_log_hz * np.exp(logstep * (mel - min_log_mel)), f_sp * mel)

    fftfreqs = np.linspace(0.0, sr / 2.0, n_fft // 2 + 1)
    mels = np.linspace(_hz_to_mel(0.0), _hz_to_mel(sr / 2.0), n_mels + 2)
    hz = _mel_to_hz(mels)
    fdiff = np.diff(hz)
    ramps = hz[:, None] - fftfreqs[None, :]
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for i in range(n_mels):
        fb[i] = np.maximum(0.0, np.minimum(-ramps[i] / fdiff[i], ramps[i + 2] / fdiff[i + 1]))
    enorm = 2.0 / (hz[2 : n_mels + 2] - hz[:n_mels])
    fb *= enorm[:, None]
    return fb.T.astype(np.float32)


_DEFAULT_NEMO_WIN512: np.ndarray | None = None
_DEFAULT_NEMO_MEL_FB_T: np.ndarray | None = None


def _load_nemo_preprocessor_constants(preprocessor_ts: Path | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Extract bit-exact Hann window (512,) and Slaney mel filterbank (257, 80) from NeMo preprocessor.ts when present."""
    global _DEFAULT_NEMO_WIN512, _DEFAULT_NEMO_MEL_FB_T
    if preprocessor_ts is not None and preprocessor_ts.is_file():
        with contextlib.suppress(Exception):
            with zipfile.ZipFile(preprocessor_ts) as zf:
                win_raw = zf.read("preprocessor/constants/3")
                fb_raw = zf.read("preprocessor/constants/4")
                if len(win_raw) == 400 * 4 and len(fb_raw) == 257 * 80 * 4:
                    win512 = np.zeros(512, dtype=np.float32)
                    win512[56:456] = np.frombuffer(win_raw, dtype=np.float32).copy()
                    fb_t = np.frombuffer(fb_raw, dtype=np.float32).reshape(257, 80).copy()
                    return win512, fb_t
    if _DEFAULT_NEMO_WIN512 is None or _DEFAULT_NEMO_MEL_FB_T is None:
        win512 = np.zeros(512, dtype=np.float32)
        win512[56:456] = np.hanning(401)[:-1].astype(np.float32)
        _DEFAULT_NEMO_WIN512 = win512
        _DEFAULT_NEMO_MEL_FB_T = _build_slaney_mel_fb_t()
    return _DEFAULT_NEMO_WIN512, _DEFAULT_NEMO_MEL_FB_T


def compute_nemo_log_mel_80(
    pcm_16k: np.ndarray,
    win512: np.ndarray | None = None,
    fb_t: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute NeMo-exact normalized [1, 80, T] log-mel spectrogram in pure NumPy (zero PyTorch dependency)."""
    if win512 is None or fb_t is None:
        win512, fb_t = _load_nemo_preprocessor_constants(None)
    x = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
    seq_len = int(x.shape[0])
    feat_len = seq_len // 160 + 1
    prev = np.concatenate(([0.0], x[:-1])) if seq_len > 1 else np.zeros_like(x)
    x = x - 0.97 * prev
    x_pad = np.pad(x, (256, 256), mode="reflect")
    n_frames = (x_pad.shape[0] - 512) // 160 + 1
    strides = (x_pad.strides[0] * 160, x_pad.strides[0])
    frames = np.lib.stride_tricks.as_strided(x_pad, shape=(n_frames, 512), strides=strides)
    spec = np.fft.rfft(frames * win512[None, :], n=512, axis=1)
    power = (spec.real**2 + spec.imag**2).astype(np.float32)
    mel = (power @ fb_t).T
    log_mel = np.log(mel + (2.0**-24)).astype(np.float32)
    valid = log_mel[:, :feat_len]
    mean = valid.mean(axis=1, keepdims=True)
    var = np.sum((valid - mean) ** 2, axis=1, keepdims=True) / max(feat_len - 1, 1)
    std = np.sqrt(np.maximum(var, 5.9604644775390625e-08))
    norm = (log_mel - mean) / (std + 1e-5)
    norm[:, feat_len:] = 0.0
    return norm[None, :, :].astype(np.float32), np.array([feat_len], dtype=np.int64)


class _Indic600mResult:
    def __init__(self, text: str = "") -> None:
        self.text = text


class _Indic600mStream:
    def __init__(self) -> None:
        self.pcm: np.ndarray = np.zeros(0, dtype=np.float32)
        self.result = _Indic600mResult("")

    def accept_waveform(self, sample_rate: int, samples: Any) -> None:
        del sample_rate
        self.pcm = np.asarray(samples, dtype=np.float32).reshape(-1)


class IndicConformer600mRecognizer:
    """Pure ONNX Runtime wrapper for AI4Bharat IndicConformer-600M RNNT across all 22 Indian languages."""

    BLANK_ID = 256
    SOS = 256
    PRED_RNN_LAYERS = 2
    PRED_RNN_HIDDEN_DIM = 640
    RNNT_MAX_SYMBOLS = 10

    def __init__(
        self,
        *,
        lang: str,
        encoder_sess: Any,
        rnnt_dec_sess: Any,
        joint_enc_sess: Any,
        joint_pred_sess: Any,
        joint_pre_sess: Any,
        joint_post_lang_sess: Any,
        vocab: list[str],
        win512: np.ndarray | None = None,
        fb_t: np.ndarray | None = None,
    ) -> None:
        self.lang = lang
        self._enc = encoder_sess
        self._rnnt_dec = rnnt_dec_sess
        self._j_enc = joint_enc_sess
        self._j_pred = joint_pred_sess
        self._j_pre = joint_pre_sess
        self._j_post = joint_post_lang_sess
        self._vocab = vocab
        self._win512, self._fb_t = (
            (win512, fb_t)
            if (win512 is not None and fb_t is not None)
            else _load_nemo_preprocessor_constants(None)
        )

    @classmethod
    def from_dir(
        cls,
        model_dir: Path,
        *,
        lang: str,
        num_threads: int = 4,
    ) -> IndicConformer600mRecognizer | None:
        code = (lang or "").strip().lower()
        if code not in INDIC_LANGUAGES:
            return None
        assets = model_dir / "assets" if (model_dir / "assets").is_dir() else model_dir
        decoder_path = _first_existing(assets, ("rnnt_decoder.onnx", "rnn_decoder.onnx"))
        post_net_path = assets / f"joint_post_net_{code}.onnx"
        required = (
            assets / "encoder.onnx",
            assets / "joint_enc.onnx",
            assets / "joint_pred.onnx",
            assets / "joint_pre_net.onnx",
            post_net_path,
            assets / "vocab.json",
        )
        if decoder_path is None or not all(f.is_file() for f in required):
            return None

        import onnxruntime as ort  # type: ignore[import-not-found]

        with (assets / "vocab.json").open(encoding="utf-8") as vf:
            vocab_map = json.load(vf)
        if code not in vocab_map:
            return None
        vocab = list(vocab_map[code])

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, int(num_threads))
        opts.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        win512, fb_t = _load_nemo_preprocessor_constants(assets / "preprocessor.ts")
        return cls(
            lang=code,
            encoder_sess=ort.InferenceSession(str(assets / "encoder.onnx"), sess_options=opts, providers=providers),
            rnnt_dec_sess=ort.InferenceSession(str(decoder_path), sess_options=opts, providers=providers),
            joint_enc_sess=ort.InferenceSession(str(assets / "joint_enc.onnx"), sess_options=opts, providers=providers),
            joint_pred_sess=ort.InferenceSession(str(assets / "joint_pred.onnx"), sess_options=opts, providers=providers),
            joint_pre_sess=ort.InferenceSession(str(assets / "joint_pre_net.onnx"), sess_options=opts, providers=providers),
            joint_post_lang_sess=ort.InferenceSession(str(post_net_path), sess_options=opts, providers=providers),
            vocab=vocab,
            win512=win512,
            fb_t=fb_t,
        )

    def create_stream(self) -> _Indic600mStream:
        return _Indic600mStream()

    def decode_stream(self, stream: _Indic600mStream) -> None:
        pcm = stream.pcm
        if pcm.size < MIN_ONNX_CHUNK_SAMPLES:
            stream.result = _Indic600mResult("")
            return
        feats, flen = compute_nemo_log_mel_80(pcm, win512=self._win512, fb_t=self._fb_t)
        enc_out, enc_len = self._enc.run(
            ["outputs", "encoded_lengths"],
            {"audio_signal": feats, "length": flen},
        )
        total_frames = int(enc_len[0])
        if total_frames <= 0:
            stream.result = _Indic600mResult("")
            return
        je = self._j_enc.run(["output"], {"input": enc_out.transpose(0, 2, 1)})[0]
        hyp = [self.SOS]
        st0 = np.zeros((self.PRED_RNN_LAYERS, 1, self.PRED_RNN_HIDDEN_DIM), dtype=np.float32)
        st1 = np.zeros((self.PRED_RNN_LAYERS, 1, self.PRED_RNN_HIDDEN_DIM), dtype=np.float32)
        cached_g: np.ndarray | None = None
        cached_st: tuple[np.ndarray, np.ndarray] | None = None

        for t in range(total_frames):
            f_t = je[:, t : t + 1, :]
            symbols_added = 0
            while symbols_added < self.RNNT_MAX_SYMBOLS:
                if cached_g is None:
                    g_raw, _, ns0, ns1 = self._rnnt_dec.run(
                        ["outputs", "prednet_lengths", "states", "162"],
                        {
                            "targets": np.array([[hyp[-1]]], dtype=np.int32),
                            "target_length": np.array([1], dtype=np.int32),
                            "states.1": st0,
                            "onnx::Slice_3": st1,
                        },
                    )
                    cached_g = self._j_pred.run(["output"], {"input": g_raw.transpose(0, 2, 1)})[0]
                    cached_st = (ns0, ns1)
                j_pre_out = self._j_pre.run(["output"], {"input": (f_t + cached_g).astype(np.float32)})[0]
                logits = self._j_post.run(["output"], {"input": j_pre_out})[0]
                pred_tok = int(np.argmax(logits))
                if pred_tok == self.BLANK_ID:
                    break
                hyp.append(pred_tok)
                if cached_st is not None:
                    st0, st1 = cached_st
                cached_g = None
                symbols_added += 1

        text = "".join(
            self._vocab[idx]
            for idx in hyp
            if idx != self.SOS and 0 <= idx < len(self._vocab) and self._vocab[idx] != "<unk>"
        ).replace("\u2581", " ").strip()
        stream.result = _Indic600mResult(text)


def try_load_parakeet_recognizer(model_dir: Path | str | None, *, num_threads: int = 4) -> Any | None:
    """Load sherpa-onnx Parakeet-TDT-0.6B-v3 INT8 transducer recognizer from `model_dir`."""
    if not model_dir:
        return None
    p = Path(model_dir)
    if not p.is_dir():
        return None
    encoder = next(p.glob("*encoder*.onnx"), None)
    decoder = next(p.glob("*decoder*.onnx"), None)
    joiner = next(p.glob("*joiner*.onnx"), None)
    tokens = p / "tokens.txt"
    if not (encoder and decoder and joiner and tokens.is_file()):
        return None
    try:
        import sherpa_onnx  # type: ignore[import-not-found]

        return sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            tokens=str(tokens),
            num_threads=max(1, int(num_threads)),
            model_type="nemo_transducer",
        )
    except Exception as exc:
        logger.debug("Could not initialize Parakeet recognizer from %s: %s", p, exc)
        return None


def try_load_indic_recognizer(
    model_dir: Path | str | None,
    *,
    indic_language: str,
    num_threads: int = 4,
) -> Any | None:
    """Load AI4Bharat IndicConformer-600M-RNNT (any of 22 Indian languages) or NeMo-CTC fallback."""
    code = (indic_language or "").strip().lower()
    if not model_dir or code not in INDIC_LANGUAGES:
        return None
    p = Path(model_dir)
    if not p.is_dir():
        return None

    with contextlib.suppress(Exception):
        rec_600m = IndicConformer600mRecognizer.from_dir(p, lang=code, num_threads=num_threads)
        if rec_600m is not None:
            return rec_600m

    # Fallback: 120M NeMo-CTC via sherpa-onnx if installed in the directory
    try:
        import sherpa_onnx  # type: ignore[import-not-found]

        model = _first_existing(p, ("model.int8.onnx", "model.onnx"))
        tokens = p / "tokens.txt"
        if model and tokens.is_file():
            return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                model=str(model),
                tokens=str(tokens),
                num_threads=max(1, int(num_threads)),
                provider="cpu",
            )
    except Exception as exc:
        logger.debug("Could not initialize Indic recognizer from %s: %s", p, exc)
    return None


def try_load_indictrans2_translator(
    model_dir: Path | str | None,
    *,
    num_threads: int = 4,
) -> IndicTrans2Translator | None:
    """Load offline IndicTrans2-200M ONNX translator from `model_dir`."""
    if not model_dir:
        return None
    p = Path(model_dir)
    if not p.is_dir():
        return None
    with contextlib.suppress(Exception):
        return IndicTrans2Translator.from_dir(p, num_threads=num_threads)
    return None


def _wrap_whisper_language_detector(
    model: Any,
    *,
    configured_languages: list[str] | tuple[str, ...] | None = None,
    indic_language: str = "",
) -> Any:
    """Restrict Whisper auto-LID to configured languages and reuse encoder outputs across detect+transcribe."""
    orig_detect = getattr(model, "detect_language", None)
    orig_encode = getattr(model, "encode", None)
    if orig_detect is None or getattr(model, "_citta_lang_wrapped", False):
        return model

    encode_cache: list[tuple[bytes, Any]] = []
    if orig_encode is not None:

        def _cached_encode(features: np.ndarray) -> Any:
            arr = np.ascontiguousarray(features)
            key = hashlib.blake2b(arr.view(np.uint8), digest_size=16).digest()
            if encode_cache and encode_cache[0][0] == key:
                return encode_cache[0][1]
            out = orig_encode(features)
            encode_cache.clear()
            encode_cache.append((key, out))
            return out

        with contextlib.suppress(Exception):
            model.encode = _cached_encode

    def _custom_detect(*args: Any, **kwargs: Any) -> tuple[str, float, Any]:
        lang, prob, all_probs = orig_detect(*args, **kwargs)
        resolved_lang, resolved_prob = classify_language_from_probs(
            str(lang or "en"),
            float(prob or 0.0),
            all_probs,
            configured_languages=configured_languages,
            indic_language=indic_language,
        )
        return resolved_lang, resolved_prob, all_probs

    with contextlib.suppress(Exception):
        model.detect_language = _custom_detect
        model._citta_lang_wrapped = True
    return model


def try_load_faster_whisper(
    model_dir: Path | str | None,
    *,
    cpu_threads: int = 4,
    configured_languages: list[str] | tuple[str, ...] | None = None,
    indic_language: str = "",
) -> Any | None:
    """Lazily load a local CTranslate2 faster-whisper model directory (never downloads unexpectedly)."""
    if not model_dir:
        return None
    p = Path(model_dir)
    if not (p.is_dir() and (p / "model.bin").is_file()):
        return None
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        loaded = WhisperModel(
            str(p),
            device="cpu",
            compute_type="int8",
            cpu_threads=max(1, int(cpu_threads)),
            local_files_only=True,
        )
        return _wrap_whisper_language_detector(
            loaded,
            configured_languages=configured_languages,
            indic_language=indic_language,
        )
    except Exception as exc:
        logger.debug("Could not initialize faster-whisper from %s: %s", p, exc)
        return None


def translate_text_offline(
    text: str,
    source_lang: str,
    *,
    indictrans2: IndicTrans2Translator | None = None,
    local_llm_url: str = "",
    local_llm_model: str = "gemma-4-e2b-q4",
) -> str | None:
    """Translate Indic speech via 100% offline IndicTrans2-200M ONNX or European speech via local LLM.

    Zero cloud API calls (never contacts Google Translate or any external service).
    """
    cleaned = dedupe_repeated_sentences(text)
    if not cleaned or is_repetition_garbage(cleaned):
        return None

    lang = (source_lang or "").strip().lower()
    if lang in INDIC_LANGUAGES and indictrans2 is not None:
        with contextlib.suppress(Exception):
            translated = dedupe_repeated_sentences(
                str(indictrans2.translate(cleaned, source_lang=lang) or "")
            )
            if (
                translated
                and not is_repetition_garbage(translated)
                and translated.lower().rstrip(".!?") not in _WHISPER_HALLUCINATION_PHRASES
                and not _FOREIGN_SCRIPT_RE.search(translated)
            ):
                return translated

    base_url = (local_llm_url or "").strip().rstrip("/")
    if base_url and not os.getenv("PYTEST_CURRENT_TEST"):
        lang_name = INDIC_LANGUAGES.get(lang, lang.upper())
        if lang in INDIC_LANGUAGES:
            sys_content = (
                f"You are a literal speech-transcript translator specializing in colloquial {lang_name} "
                "and code-switched English loanwords written phonetically in Indic script. "
                "Translate ONLY the text inside <transcript>...</transcript> into concise, natural English. "
                "Recover English words and brand/product names written phonetically in Indic script and "
                "translate colloquial idioms by meaning. NEVER answer questions or add commentary. "
                "Output ONLY the English translation with no tags or quotes."
            )
        else:
            sys_content = (
                f"Translate ONLY the {lang_name} speech transcript inside <transcript>...</transcript> "
                "into concise, natural English. NEVER answer questions or add commentary. "
                "Output ONLY the English translation with no quotes, tags, or explanations."
            )
        payload = {
            "model": local_llm_model,
            "temperature": 0.0,
            "max_tokens": 220,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [
                {"role": "system", "content": sys_content},
                {"role": "user", "content": f"<transcript>\n{cleaned}\n</transcript>"},
            ],
        }
        with contextlib.suppress(Exception):
            with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as client:
                resp = client.post(f"{base_url}/v1/chat/completions", json=payload)
                resp.raise_for_status()
                raw_out = str(resp.json()["choices"][0]["message"]["content"]).strip()
                raw_out = re.sub(r"</?transcript>", "", raw_out, flags=re.IGNORECASE).strip().strip("\"'")
            translated = dedupe_repeated_sentences(raw_out)
            if (
                translated
                and not is_repetition_garbage(translated)
                and translated.lower().rstrip(".!?") not in _WHISPER_HALLUCINATION_PHRASES
                and not _FOREIGN_SCRIPT_RE.search(translated)
            ):
                return translated

    return None


@dataclass(frozen=True)
class TranscriptSegment:
    segment_id: str
    text: str
    lang: str
    english_reading: str | None
    speaker: str
    start_utc: int
    end_utc: int
    confidence: float = 1.0
    engine: str = ""


class AsrRouter:
    """Modular offline multilingual ASR router driven by `models_dir` and `NodeSettings`."""

    def __init__(
        self,
        *,
        models_dir: Path | str | None = None,
        settings: NodeSettings | None = None,
        local_llm_url: str = "",
        num_threads: int = 4,
        vad_segmenter: SileroVadSegmenter | None = None,
        local_recognizer: Callable[[np.ndarray], tuple[Any, ...] | str] | None = None,
        parakeet_recognizer: Any | None = None,
        indic_recognizer: Any | None = None,
        indictrans2_translator: IndicTrans2Translator | None = None,
        whisper_lid_model: Any | None = None,
        whisper_asr_model: Any | None = None,
        language_detector: Callable[[np.ndarray], tuple[str, float] | None] | None = None,
        text_translator: Callable[[str, str], str | None] | None = None,
    ) -> None:
        self.models_dir = Path(models_dir) if models_dir is not None else None
        self.settings = settings or NodeSettings()
        self.local_llm_url = local_llm_url.strip()
        self.num_threads = max(1, int(os.getenv("CITTA_ASR_THREADS", str(num_threads))))
        self.vad_segmenter = vad_segmenter or SileroVadSegmenter(models_dir=self.models_dir)

        self.local_recognizer = local_recognizer
        self._injected_parakeet = parakeet_recognizer
        self._injected_indic = indic_recognizer
        self._injected_indictrans2 = indictrans2_translator
        self._injected_whisper_lid = whisper_lid_model
        self._injected_whisper_asr = whisper_asr_model
        self.language_detector = language_detector
        self.text_translator = text_translator

        self.parakeet_recognizer: Any | None = parakeet_recognizer
        self.indic_recognizer: Any | None = indic_recognizer
        self.indictrans2_translator: IndicTrans2Translator | None = indictrans2_translator
        self.whisper_lid_model: Any | None = whisper_lid_model
        self.whisper_asr_model: Any | None = whisper_asr_model
        self._loaded_indic_lang: str = (self.settings.indic_language or "").strip().lower()
        self._probed = False

    def _resolve_parakeet_dir(self, cfg: NodeSettings) -> Path | None:
        if self.models_dir is None:
            return None
        model_id = (cfg.asr_model_id or "parakeet-tdt-0.6b-v3-int8").strip()
        for cand in (
            self.models_dir / "asr" / model_id,
            self.models_dir / "asr" / "parakeet-tdt-0.6b-v3-int8",
        ):
            if cand.is_dir():
                return cand
        return None

    def _resolve_indic_dir(self, cfg: NodeSettings) -> Path | None:
        if self.models_dir is None:
            return None
        model_id = (cfg.indic_asr_model_id or "indicconformer-600m-rnnt").strip()
        for cand in (
            self.models_dir / "indic_asr" / model_id,
            self.models_dir / "indic_asr" / "indicconformer-600m-rnnt",
        ):
            if cand.is_dir():
                return cand
        return None

    def _resolve_translation_dir(self, cfg: NodeSettings) -> Path | None:
        if self.models_dir is None:
            return None
        model_id = (cfg.translation_model_id or "indictrans2-200m-int8").strip()
        for cand in (
            self.models_dir / "translation" / model_id,
            self.models_dir / "translation" / "indictrans2-200m-int8",
        ):
            if cand.is_dir():
                return cand
        return None

    def _resolve_whisper_dir(self, preferred_id: str) -> Path | None:
        if self.models_dir is None:
            return None
        for mid in (preferred_id, "faster-whisper-small", "faster-whisper-base"):
            if not mid:
                continue
            cand = self.models_dir / "asr" / mid
            if (cand / "model.bin").is_file():
                return cand
        return None

    def _ensure_loaded(self, settings: NodeSettings | None = None) -> None:
        cfg = settings or self.settings
        target_indic_lang = (cfg.indic_language or "").strip().lower()
        if self._probed and target_indic_lang == self._loaded_indic_lang:
            return
        self.settings = cfg
        self._probed = True
        self._loaded_indic_lang = target_indic_lang

        if self._injected_parakeet is None:
            self.parakeet_recognizer = try_load_parakeet_recognizer(
                self._resolve_parakeet_dir(cfg),
                num_threads=self.num_threads,
            )
        if self._injected_indic is None:
            self.indic_recognizer = try_load_indic_recognizer(
                self._resolve_indic_dir(cfg),
                indic_language=target_indic_lang,
                num_threads=self.num_threads,
            )
        if self._injected_indictrans2 is None:
            self.indictrans2_translator = try_load_indictrans2_translator(
                self._resolve_translation_dir(cfg),
                num_threads=self.num_threads,
            )
        if self._injected_whisper_lid is None:
            lid_dir = self._resolve_whisper_dir("faster-whisper-base")
            self.whisper_lid_model = try_load_faster_whisper(
                lid_dir,
                cpu_threads=min(4, self.num_threads),
                configured_languages=cfg.languages,
                indic_language=target_indic_lang,
            )
        if self._injected_whisper_asr is None:
            asr_pref = cfg.asr_model_id if "whisper" in (cfg.asr_model_id or "") else "faster-whisper-small"
            asr_dir = self._resolve_whisper_dir(asr_pref)
            self.whisper_asr_model = try_load_faster_whisper(
                asr_dir,
                cpu_threads=self.num_threads,
                configured_languages=cfg.languages,
                indic_language=target_indic_lang,
            )

    def reload(self, settings: NodeSettings | None = None) -> dict[str, Any]:
        """Re-probe `models_dir` for newly downloaded or activated ASR/translation weights."""
        if settings is not None:
            self.settings = settings
        self._probed = False
        self._ensure_loaded(self.settings)
        return self.status()

    @property
    def has_engine(self) -> bool:
        self._ensure_loaded()
        return any(
            x is not None
            for x in (
                self.local_recognizer,
                self.parakeet_recognizer,
                self.indic_recognizer,
                self.whisper_asr_model,
            )
        )

    def status(self) -> dict[str, Any]:
        self._ensure_loaded()
        return {
            "has_engine": self.has_engine,
            "parakeet_loaded": self.parakeet_recognizer is not None,
            "indic_loaded": self.indic_recognizer is not None,
            "indic_language": self._loaded_indic_lang,
            "indictrans2_loaded": self.indictrans2_translator is not None,
            "whisper_lid_loaded": self.whisper_lid_model is not None,
            "whisper_asr_loaded": self.whisper_asr_model is not None,
        }

    def _detect_language(
        self,
        chunks: list[np.ndarray],
        *,
        cfg: NodeSettings,
        lang_hint: str | None = None,
    ) -> tuple[str, float]:
        hint = (lang_hint or "").strip().lower()
        if hint and hint != "auto":
            return hint, 0.95

        if self.language_detector is not None:
            probe = np.concatenate(chunks)[: SAMPLE_RATE_HZ * 15]
            det = self.language_detector(probe)
            if det is not None:
                return str(det[0]).strip().lower(), float(det[1])

        if self.whisper_lid_model is not None:
            with contextlib.suppress(Exception):
                probe = np.concatenate(chunks)[: SAMPLE_RATE_HZ * 15]
                raw_lang, prob, all_probs = self.whisper_lid_model.detect_language(audio=probe)
                return classify_language_from_probs(
                    str(raw_lang or "en"),
                    float(prob or 0.0),
                    all_probs,
                    configured_languages=cfg.languages,
                    indic_language=cfg.indic_language,
                )

        default_lang = (cfg.languages[0] if cfg.languages else "en").strip().lower() or "en"
        return default_lang, 0.75

    def _translate(self, text: str, source_lang: str, cfg: NodeSettings) -> str | None:
        if source_lang == "en" or not text:
            return None
        if self.text_translator is not None:
            return self.text_translator(text, source_lang)
        return translate_text_offline(
            text,
            source_lang,
            indictrans2=self.indictrans2_translator,
            local_llm_url=self.local_llm_url,
            local_llm_model=cfg.llm_model_id,
        )

    def _recognize_with_whisper(
        self,
        pcm_16k: np.ndarray,
        *,
        cfg: NodeSettings,
        lang_hint: str | None = None,
    ) -> tuple[str, str, float, str | None, str]:
        model = self.whisper_asr_model
        if model is None:
            return "", "en", 0.0, None, "none"
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        if arr.size < SAMPLE_RATE_HZ // 2:
            return "", "en", 0.0, None, "faster-whisper"

        explicit = lang_hint if (lang_hint and lang_hint != "auto") else None
        try:
            segments_iter, info = model.transcribe(
                arr,
                language=explicit,
                task="transcribe",
                beam_size=2,
                temperature=0.0,
                repetition_penalty=1.2,
                no_repeat_ngram_size=3,
                no_speech_threshold=0.72,
                log_prob_threshold=-1.3,
                vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt=None,
            )
            duration_after_vad = float(getattr(info, "duration_after_vad", 0.0) or 0.0)
            if duration_after_vad < 0.55:
                return "", explicit or "en", 0.0, None, "faster-whisper"

            raw_lang = str(getattr(info, "language", "en") or "en").lower()
            detected_lang = explicit or raw_lang
            if explicit is None:
                detected_lang, _ = classify_language_from_probs(
                    raw_lang,
                    float(getattr(info, "language_probability", 0.5) or 0.5),
                    getattr(info, "all_language_probs", None),
                    configured_languages=cfg.languages,
                    indic_language=cfg.indic_language,
                )
            seg_list = list(segments_iter)
            if seg_list:
                avg_no_speech = sum(float(getattr(s, "no_speech_prob", 0.0) or 0.0) for s in seg_list) / len(seg_list)
                if avg_no_speech > 0.78:
                    seg_list = []

            raw_text = " ".join(str(getattr(s, "text", "")).strip() for s in seg_list).strip()
            text = dedupe_repeated_sentences(raw_text)
            if is_repetition_garbage(text):
                return "", detected_lang, 0.0, None, "faster-whisper"
            if _MALAYALAM_SCRIPT_RE.search(text):
                detected_lang = "ml"

            conf = float(getattr(info, "language_probability", 0.85) or 0.85)
            english_reading = self._translate(text, detected_lang, cfg) if detected_lang != "en" else None

            if detected_lang == "ml":
                cleaned_ml = re.sub(r"\s+", " ", _NON_ML_OR_ASCII_RE.sub(" ", text)).strip()
                cleaned_ml = dedupe_repeated_sentences(cleaned_ml)
                ml_words = [w for w in cleaned_ml.split() if _MALAYALAM_SCRIPT_RE.search(w)]
                if (
                    not is_repetition_garbage(cleaned_ml)
                    and not _INVALID_MALAYALAM_CODEPOINT_RE.search(cleaned_ml)
                    and len(_MALAYALAM_SCRIPT_RE.findall(cleaned_ml)) >= 5
                    and len(set(ml_words)) >= 2
                ):
                    text = cleaned_ml
                elif english_reading and not is_repetition_garbage(english_reading):
                    text = english_reading
                else:
                    return "", detected_lang, 0.0, None, "faster-whisper"
            elif detected_lang not in INDIC_LANGUAGES and _FOREIGN_SCRIPT_RE.search(text):
                return "", detected_lang, 0.0, None, "faster-whisper"

            if not text or text.lower().rstrip(".!?") in _WHISPER_HALLUCINATION_PHRASES:
                return "", detected_lang, 0.0, None, "faster-whisper"
            return text, detected_lang, conf, english_reading, "faster-whisper"
        except Exception as exc:
            logger.debug("faster-whisper recognition error: %s", exc)
            return "", explicit or "en", 0.0, None, "faster-whisper"

    def transcribe_segment(
        self,
        pcm_16k: np.ndarray,
        *,
        start_utc: int,
        end_utc: int,
        speaker: str,
        lang_hint: str | None = None,
        settings: NodeSettings | None = None,
        speech_chunks: list[np.ndarray] | None = None,
    ) -> TranscriptSegment:
        """Transcribe 16 kHz mono float32 PCM using the configured offline multilingual ASR stack."""
        cfg = settings or self.settings
        self._ensure_loaded(cfg)
        arr = np.asarray(pcm_16k, dtype=np.float32).reshape(-1)
        resolved_hint = None if lang_hint in (None, "", "auto") else str(lang_hint).strip().lower()
        seg_id = f"seg_{start_utc}_{end_utc}_{uuid.uuid4().hex[:8]}"

        # 1. Injectable local recognizer seam (tests / custom adapters)
        if self.local_recognizer is not None:
            out = self.local_recognizer(arr)
            if isinstance(out, tuple):
                text = str(out[0]).strip()
                det_lang = str(resolved_hint or out[1] or "en").strip().lower()
                conf = float(out[2]) if len(out) >= 3 else 1.0
                eng = str(out[3]).strip() if (len(out) >= 4 and out[3]) else None
            else:
                text = str(out).strip()
                det_lang = str(resolved_hint or (cfg.languages[0] if cfg.languages else "en")).strip().lower()
                conf = 1.0
                eng = None
            if text and eng is None and det_lang != "en":
                eng = self._translate(text, det_lang, cfg)
            return TranscriptSegment(
                segment_id=seg_id,
                text=text,
                lang=det_lang,
                english_reading=eng,
                speaker=speaker,
                start_utc=start_utc,
                end_utc=end_utc,
                confidence=conf,
                engine="local_recognizer",
            )

        # 2. ONNX recognizers (Parakeet v3 + IndicConformer-600M)
        if self.parakeet_recognizer is not None or self.indic_recognizer is not None:
            chunks = speech_chunks
            if chunks is None:
                vad_res = self.vad_segmenter.segment(arr)
                chunks = vad_res.chunks or split_fixed_chunks(arr, max_seconds=MAX_ONNX_CHUNK_SECONDS)
            if not chunks:
                return TranscriptSegment(
                    segment_id=seg_id,
                    text="",
                    lang=resolved_hint or "en",
                    english_reading=None,
                    speaker=speaker,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    confidence=0.0,
                    engine="vad_empty",
                )

            indic_lang = (cfg.indic_language or "").strip().lower()

            # 2.0 Per-utterance code-switching path when multiple VAD bursts exist and both engines are loaded
            if (
                resolved_hint is None
                and len(chunks) > 1
                and self.parakeet_recognizer is not None
                and self.indic_recognizer is not None
            ):
                per_chunk_langs = [
                    self._detect_language([ch], cfg=cfg, lang_hint=None) for ch in chunks
                ]
                has_indic = any(
                    cl in INDIC_LANGUAGES and (not indic_lang or cl == indic_lang)
                    for cl, _ in per_chunk_langs
                )
                has_non_indic = any(
                    not (cl in INDIC_LANGUAGES and (not indic_lang or cl == indic_lang))
                    for cl, _ in per_chunk_langs
                )
                if has_indic and has_non_indic:
                    native_parts: list[str] = []
                    en_parts: list[str] = []
                    confs: list[float] = []
                    saw_indic_lang: str | None = None
                    saw_non_en = False
                    for ch, (cl, cc) in zip(chunks, per_chunk_langs, strict=False):
                        if cl in INDIC_LANGUAGES and (not indic_lang or cl == indic_lang):
                            try:
                                stream = self.indic_recognizer.create_stream()
                                stream.accept_waveform(SAMPLE_RATE_HZ, normalize_chunk_gain(ch))
                                self.indic_recognizer.decode_stream(stream)
                                part = dedupe_repeated_sentences(str(getattr(stream.result, "text", "")).strip())
                                if part and not is_repetition_garbage(part):
                                    saw_indic_lang = cl
                                    saw_non_en = True
                                    native_parts.append(part)
                                    tr = self._translate(part, cl, cfg)
                                    en_parts.append((tr or part).strip())
                                    confs.append(float(cc))
                            except Exception as exc:
                                logger.debug("IndicConformer code-switch decode failed: %s", exc)
                        else:
                            try:
                                stream = self.parakeet_recognizer.create_stream()
                                stream.accept_waveform(SAMPLE_RATE_HZ, normalize_chunk_gain(ch))
                                self.parakeet_recognizer.decode_stream(stream)
                                res = stream.result
                                part = dedupe_repeated_sentences(str(getattr(res, "text", "")).strip())
                                if (
                                    part
                                    and not is_repetition_garbage(part)
                                    and part.lower().rstrip(".!?") not in _WHISPER_HALLUCINATION_PHRASES
                                ):
                                    native_parts.append(part)
                                    if cl != "en":
                                        saw_non_en = True
                                        tr = self._translate(part, cl, cfg)
                                        en_parts.append((tr or part).strip())
                                    else:
                                        en_parts.append(part)
                                    confs.append(float(getattr(res, "confidence", cc)))
                            except Exception as exc:
                                logger.debug("Parakeet code-switch decode failed: %s", exc)
                    combined_native = dedupe_repeated_sentences(" ".join(native_parts))
                    if combined_native and not is_repetition_garbage(combined_native):
                        return TranscriptSegment(
                            segment_id=seg_id,
                            text=combined_native,
                            lang=saw_indic_lang or "en",
                            english_reading=dedupe_repeated_sentences(" ".join(en_parts)) if saw_non_en else None,
                            speaker=speaker,
                            start_utc=start_utc,
                            end_utc=end_utc,
                            confidence=float(sum(confs) / len(confs)) if confs else 0.85,
                            engine="dual-codeswitch",
                        )

            target_lang, lang_conf = self._detect_language(chunks, cfg=cfg, lang_hint=resolved_hint)

            # 2a. IndicConformer-600M RNNT for configured Indic language
            if target_lang in INDIC_LANGUAGES and self.indic_recognizer is not None and (
                not indic_lang or target_lang == indic_lang
            ):
                indic_parts: list[str] = []
                for chunk in chunks:
                    try:
                        stream = self.indic_recognizer.create_stream()
                        stream.accept_waveform(SAMPLE_RATE_HZ, normalize_chunk_gain(chunk))
                        self.indic_recognizer.decode_stream(stream)
                        part = str(getattr(stream.result, "text", "")).strip()
                        if part:
                            indic_parts.append(part)
                    except Exception as exc:
                        logger.debug("IndicConformer chunk decode failed: %s", exc)
                text = dedupe_repeated_sentences(" ".join(indic_parts))
                if not text or is_repetition_garbage(text):
                    return TranscriptSegment(
                        segment_id=seg_id,
                        text="",
                        lang=target_lang,
                        english_reading=None,
                        speaker=speaker,
                        start_utc=start_utc,
                        end_utc=end_utc,
                        confidence=0.0,
                        engine="indicconformer-600m",
                    )
                eng = self._translate(text, target_lang, cfg)
                return TranscriptSegment(
                    segment_id=seg_id,
                    text=text,
                    lang=target_lang,
                    english_reading=eng,
                    speaker=speaker,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    confidence=lang_conf,
                    engine="indicconformer-600m",
                )

            # 2b. Parakeet-TDT-0.6B-v3 INT8 for 25 European languages
            if self.parakeet_recognizer is not None:
                pk_parts: list[str] = []
                detected_lang = target_lang or "en"
                confs: list[float] = []
                for chunk in chunks:
                    try:
                        stream = self.parakeet_recognizer.create_stream()
                        stream.accept_waveform(SAMPLE_RATE_HZ, normalize_chunk_gain(chunk))
                        self.parakeet_recognizer.decode_stream(stream)
                        result = stream.result
                        part = str(getattr(result, "text", "")).strip()
                        if part:
                            pk_parts.append(part)
                        rlang = str(getattr(result, "lang", "") or "").strip().lower()
                        if rlang:
                            detected_lang = rlang
                        confs.append(float(getattr(result, "confidence", lang_conf)))
                    except Exception as exc:
                        logger.debug("Parakeet chunk decode failed: %s", exc)
                text = dedupe_repeated_sentences(" ".join(pk_parts))
                if detected_lang.startswith("<|") and detected_lang.endswith("|>"):
                    detected_lang = detected_lang[2:-2]
                if not detected_lang or detected_lang == "auto":
                    detected_lang = "en"
                if (
                    not text
                    or is_repetition_garbage(text)
                    or text.lower().rstrip(".!?") in _WHISPER_HALLUCINATION_PHRASES
                ):
                    return TranscriptSegment(
                        segment_id=seg_id,
                        text="",
                        lang=detected_lang,
                        english_reading=None,
                        speaker=speaker,
                        start_utc=start_utc,
                        end_utc=end_utc,
                        confidence=0.0,
                        engine="parakeet-tdt-v3",
                    )
                eng = self._translate(text, detected_lang, cfg) if detected_lang != "en" else None
                conf = float(sum(confs) / len(confs)) if confs else float(lang_conf)
                return TranscriptSegment(
                    segment_id=seg_id,
                    text=text,
                    lang=detected_lang,
                    english_reading=eng,
                    speaker=speaker,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    confidence=conf,
                    engine="parakeet-tdt-v3",
                )

        # 3. faster-whisper fallback if locally installed in models_dir
        if self.whisper_asr_model is not None:
            text, lang, conf, eng, engine = self._recognize_with_whisper(arr, cfg=cfg, lang_hint=resolved_hint)
            return TranscriptSegment(
                segment_id=seg_id,
                text=text,
                lang=lang,
                english_reading=eng,
                speaker=speaker,
                start_utc=start_utc,
                end_utc=end_utc,
                confidence=conf,
                engine=engine,
            )

        # 4. Graceful empty result when no ASR models have been downloaded yet
        return TranscriptSegment(
            segment_id=seg_id,
            text="",
            lang=resolved_hint or "en",
            english_reading=None,
            speaker=speaker,
            start_utc=start_utc,
            end_utc=end_utc,
            confidence=0.0,
            engine="none",
        )
