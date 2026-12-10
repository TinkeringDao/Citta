"""Curated Model Catalog, 22-language Indic registry, and server hardware capability probe."""

from __future__ import annotations

import os
import platform
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

INDIC_LANGUAGES: dict[str, str] = {
    "as": "Assamese",
    "bn": "Bengali",
    "brx": "Bodo",
    "doi": "Dogri",
    "gu": "Gujarati",
    "hi": "Hindi",
    "kn": "Kannada",
    "ks": "Kashmiri",
    "kok": "Konkani",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mni": "Manipuri",
    "mr": "Marathi",
    "ne": "Nepali",
    "or": "Odia",
    "pa": "Punjabi",
    "sa": "Sanskrit",
    "sat": "Santali",
    "sd": "Sindhi",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
}


@dataclass(frozen=True)
class ModelArtifact:
    filename: str
    url: str
    sha256: str = ""  # Pinned 64-hex-char SHA-256 digest; enforced fail-closed by ModelManager


@dataclass(frozen=True)
class CatalogModel:
    id: str
    stage: str  # asr | indic_asr | translation | embedding | voiceprint | llm
    name: str
    description: str
    languages: list[str]
    size_mb: int
    min_ram_gb: int
    license: str
    license_url: str
    runtime: str
    repo_id: str
    artifacts: tuple[ModelArtifact, ...] = field(default_factory=tuple)
    recommended: bool = False
    gated: bool = False
    setup_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["artifacts"] = [asdict(a) for a in self.artifacts]
        return d


@dataclass(frozen=True)
class HardwarePreset:
    id: str
    name: str
    tagline: str
    min_ram_gb: int
    models: tuple[str, ...]
    llm_mode: str  # local | byok
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


HARDWARE_PRESETS: tuple[HardwarePreset, ...] = (
    HardwarePreset(
        id="lite-cpu",
        name="Lite CPU (4–8 GB RAM)",
        tagline="Fast European speech + local semantic memory on mini-PCs or Raspberry Pi 5",
        min_ram_gb=4,
        models=("parakeet-tdt-0.6b-v3-int8", "multilingual-e5-small-int8", "campp-voiceprint", "gemma-3-1b-q4"),
        llm_mode="local",
        notes="Runs comfortably on 4–8 GB RAM without a GPU; switch LLM to BYOK anytime for even lower RAM.",
    ),
    HardwarePreset(
        id="multilingual-cpu",
        name="Multilingual CPU (8–16 GB RAM)",
        tagline="25 European + 22 Indian languages + offline IndicTrans2 + Gemma 4 E2B",
        min_ram_gb=8,
        models=(
            "parakeet-tdt-0.6b-v3-int8",
            "indicconformer-600m-rnnt",
            "indictrans2-200m-int8",
            "multilingual-e5-small-int8",
            "campp-voiceprint",
            "gemma-4-e2b-q4",
        ),
        llm_mode="local",
        notes="Production-tested multilingual stack (EN/DE/ML and 21 other Indian languages) on pure CPU.",
    ),
    HardwarePreset(
        id="gpu-byok",
        name="GPU / External BYOK",
        tagline="Pair local speech recognition with your NVIDIA GPU, Ollama, or OpenAI-compatible API",
        min_ram_gb=4,
        models=("parakeet-tdt-0.6b-v3-int8", "multilingual-e5-small-int8", "campp-voiceprint"),
        llm_mode="byok",
        notes="Keeps audio transcription and semantic vectors 100% local while routing summarization to your GPU or BYOK endpoint.",
    ),
)

CATALOG_DOWNLOAD_HOSTS: tuple[str, ...] = (
    "huggingface.co",
    "github.com",
)

INDIC_ADAPTER_SHA256: dict[str, str] = {
    "ml": "c32b6e5454bc04d5660c4479759babfed81517b4df6b7669ad2f4a8488af0610",
}

CATALOG_MODELS: tuple[CatalogModel, ...] = (
    CatalogModel(
        id="parakeet-tdt-0.6b-v3-int8",
        stage="asr",
        name="NVIDIA Parakeet-TDT 0.6B v3 (INT8)",
        description="Fast CPU speech recognition across 25 European languages including English, German, French, Spanish, and Dutch.",
        languages=["en", "de", "fr", "es", "it", "nl", "pl", "pt", "sv", "eu-25"],
        size_mb=640,
        min_ram_gb=2,
        license="CC-BY-4.0",
        license_url="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
        runtime="sherpa-onnx",
        repo_id="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        artifacts=(
            ModelArtifact(
                filename="encoder.int8.onnx",
                url="https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/encoder.int8.onnx",
                sha256="1afbe69c1ffdabee94755f42e4daf1d93549131a3da11356bda84fcef0f2c479",
            ),
            ModelArtifact(
                filename="decoder.int8.onnx",
                url="https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/decoder.int8.onnx",
                sha256="0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5",
            ),
            ModelArtifact(
                filename="joiner.int8.onnx",
                url="https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/joiner.int8.onnx",
                sha256="cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98",
            ),
            ModelArtifact(
                filename="tokens.txt",
                url="https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/tokens.txt",
                sha256="d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
            ),
        ),
        recommended=True,
    ),
    CatalogModel(
        id="faster-whisper-base",
        stage="asr",
        name="Whisper Base (CTranslate2 INT8)",
        description="Ultra-lightweight 99-language speech recognition and fast spoken language identification.",
        languages=["multilingual-99"],
        size_mb=145,
        min_ram_gb=1,
        license="MIT",
        license_url="https://github.com/SYSTRAN/faster-whisper",
        runtime="faster-whisper",
        repo_id="Systran/faster-whisper-base",
        artifacts=(
            ModelArtifact(
                filename="model.bin",
                url="https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/model.bin",
                sha256="d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
            ),
            ModelArtifact(
                filename="config.json",
                url="https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/config.json",
                sha256="56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
            ),
            ModelArtifact(
                filename="tokenizer.json",
                url="https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/tokenizer.json",
                sha256="fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
            ),
            ModelArtifact(
                filename="vocabulary.txt",
                url="https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/vocabulary.txt",
                sha256="34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
            ),
        ),
    ),
    CatalogModel(
        id="faster-whisper-small",
        stage="asr",
        name="Whisper Small (CTranslate2 INT8)",
        description="Balanced 99-language speech recognition for languages outside Parakeet's 25 European set.",
        languages=["multilingual-99"],
        size_mb=480,
        min_ram_gb=2,
        license="MIT",
        license_url="https://github.com/SYSTRAN/faster-whisper",
        runtime="faster-whisper",
        repo_id="Systran/faster-whisper-small",
        artifacts=(
            ModelArtifact(
                filename="model.bin",
                url="https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/model.bin",
                sha256="3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
            ),
            ModelArtifact(
                filename="config.json",
                url="https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/config.json",
                sha256="b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
            ),
            ModelArtifact(
                filename="tokenizer.json",
                url="https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/tokenizer.json",
                sha256="fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
            ),
            ModelArtifact(
                filename="vocabulary.txt",
                url="https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/vocabulary.txt",
                sha256="34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
            ),
        ),
    ),
    CatalogModel(
        id="indicconformer-600m-rnnt",
        stage="indic_asr",
        name="AI4Bharat IndicConformer 600M RNNT (FP32)",
        description="High-accuracy CPU speech recognition across 22 Indian languages (Malayalam, Hindi, Tamil, Telugu, Kannada, Bengali, Marathi, and more).",
        languages=sorted(INDIC_LANGUAGES.keys()),
        size_mb=2400,
        min_ram_gb=4,
        license="MIT",
        license_url="https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual",
        runtime="onnxruntime",
        repo_id="ai4bharat/indic-conformer-600m-multilingual",
        artifacts=(),
        recommended=True,
        gated=True,
        setup_hint=(
            "ai4bharat/indic-conformer-600m-multilingual is a gated HuggingFace repository with split ONNX weights. "
            "Accept the license on HuggingFace and copy its assets directory into models/indic_asr/indicconformer-600m-rnnt/."
        ),
    ),
    CatalogModel(
        id="indictrans2-200m-int8",
        stage="translation",
        name="AI4Bharat IndicTrans2 200M (Indic→EN INT8)",
        description="100% offline neural translation from 22 Indian languages to English for cross-lingual recall and task extraction.",
        languages=sorted(INDIC_LANGUAGES.keys()),
        size_mb=260,
        min_ram_gb=1,
        license="MIT",
        license_url="https://huggingface.co/ai4bharat/indictrans2-indic-en-dist-200M",
        runtime="onnxruntime",
        repo_id="ai4bharat/indictrans2-indic-en-dist-200M",
        artifacts=(),
        gated=True,
        setup_hint=(
            "Export or copy quantized IndicTrans2-200M ONNX weights into models/translation/indictrans2-200m-int8/."
        ),
    ),
    CatalogModel(
        id="multilingual-e5-small-int8",
        stage="embedding",
        name="Multilingual E5 Small (INT8 ONNX)",
        description="384-dim semantic embeddings across 100+ languages powering Citta's embedded sqlite-vec memory search.",
        languages=["multilingual-100"],
        size_mb=118,
        min_ram_gb=1,
        license="MIT",
        license_url="https://huggingface.co/intfloat/multilingual-e5-small",
        runtime="onnxruntime",
        repo_id="Xenova/multilingual-e5-small",
        artifacts=(
            ModelArtifact(
                filename="model_quantized.onnx",
                url="https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78/onnx/model_quantized.onnx",
                sha256="f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
            ),
            ModelArtifact(
                filename="tokenizer.json",
                url="https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78/tokenizer.json",
                sha256="0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
            ),
        ),
        recommended=True,
    ),
    CatalogModel(
        id="campp-voiceprint",
        stage="voiceprint",
        name="3D-Speaker CAM++ Voiceprint (ONNX)",
        description="Speaker embedding model distinguishing the Owner's voice from others during ambient capture.",
        languages=["language-agnostic"],
        size_mb=28,
        min_ram_gb=1,
        license="Apache-2.0",
        license_url="https://github.com/modelscope/3D-Speaker",
        runtime="sherpa-onnx",
        repo_id="csukuangfj/speaker-embedding-models",
        artifacts=(
            ModelArtifact(
                filename="3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
                url="https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
                sha256="98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5",
            ),
        ),
        recommended=True,
    ),
    CatalogModel(
        id="gemma-3-1b-q4",
        stage="llm",
        name="Google Gemma 3 1B Instruct (Q4_K_M)",
        description="Ultra-compact local LLM for 4 GB RAM single-board computers and modest CPUs.",
        languages=["multilingual"],
        size_mb=810,
        min_ram_gb=2,
        license="Gemma Terms of Use",
        license_url="https://ai.google.dev/gemma/terms",
        runtime="llama.cpp",
        repo_id="bartowski/google_gemma-3-1b-it-GGUF",
        artifacts=(
            ModelArtifact(
                filename="google_gemma-3-1b-it-Q4_K_M.gguf",
                url="https://huggingface.co/bartowski/google_gemma-3-1b-it-GGUF/resolve/116f76234503685a98f572982177b11d44ec8ff1/google_gemma-3-1b-it-Q4_K_M.gguf",
                sha256="12bf0fff8815d5f73a3c9b586bd8fee8e7b248c935de70dec367679873d0f29d",
            ),
        ),
    ),
    CatalogModel(
        id="gemma-4-e2b-q4",
        stage="llm",
        name="Google Gemma 4 E2B Instruct (Q4_0)",
        description="Recommended local CPU reasoning & extraction model (1.2–2.7 GB RAM active) with strong EN/DE/Indic grounding.",
        languages=["multilingual"],
        size_mb=3200,
        min_ram_gb=6,
        license="Gemma Terms of Use",
        license_url="https://ai.google.dev/gemma/terms",
        runtime="llama.cpp",
        repo_id="ggml-org/gemma-4-E2B-it-GGUF",
        artifacts=(
            ModelArtifact(
                filename="gemma-4-E2B-it-Q4_0.gguf",
                url="https://huggingface.co/ggml-org/gemma-4-E2B-it-GGUF/resolve/2a8538c2e2d4687953a86c422c7c623cfd022880/gemma-4-E2B-it-Q4_0.gguf",
                sha256="8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52",
            ),
        ),
        recommended=True,
    ),
    CatalogModel(
        id="qwen3-4b-q4",
        stage="llm",
        name="Alibaba Qwen 3 4B Instruct (Q4_K_M)",
        description="Apache-2.0 local LLM ideal for machines with 8+ GB RAM or an NVIDIA GPU.",
        languages=["multilingual"],
        size_mb=2500,
        min_ram_gb=6,
        license="Apache-2.0",
        license_url="https://huggingface.co/Qwen",
        runtime="llama.cpp",
        repo_id="Qwen/Qwen3-4B-GGUF",
        artifacts=(
            ModelArtifact(
                filename="Qwen3-4B-Q4_K_M.gguf",
                url="https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
                sha256="7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
            ),
        ),
    ),
)

CATALOG_BY_ID: dict[str, CatalogModel] = {m.id: m for m in CATALOG_MODELS}
PRESETS_BY_ID: dict[str, HardwarePreset] = {p.id: p for p in HARDWARE_PRESETS}


def indic_adapter_artifact(lang_code: str) -> ModelArtifact:
    """Return the 0.7 MB language-specific joint post-net ONNX artifact descriptor for any of 22 Indian languages."""
    code = lang_code.strip().lower()
    if code not in INDIC_LANGUAGES:
        raise ValueError(f"Unsupported Indic language code '{lang_code}'.")
    return ModelArtifact(
        filename=f"joint_post_net_{code}.onnx",
        url=f"https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual/resolve/main/assets/joint_post_net_{code}.onnx",
        sha256=INDIC_ADAPTER_SHA256.get(code, ""),
    )


def _detect_total_ram_gb() -> float:
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return round((pages * page_size) / (1024**3), 2)
    except (OSError, ValueError):
        return _read_proc_meminfo_gb()
    return _read_proc_meminfo_gb()


def _read_proc_meminfo_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024**2), 2)
    except OSError:
        return 8.0
    return 8.0


def probe_hardware(models_dir: Path) -> dict[str, Any]:
    """Detect server CPU, RAM, disk headroom, and GPU availability for preset guidance."""
    models_dir.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(models_dir)
    ram_gb = _detect_total_ram_gb()
    has_nvidia = shutil.which("nvidia-smi") is not None
    recommended_preset = "gpu-byok" if has_nvidia else ("multilingual-cpu" if ram_gb >= 8.0 else "lite-cpu")
    return {
        "arch": platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_total_gb": ram_gb,
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "nvidia_gpu_detected": has_nvidia,
        "recommended_preset": recommended_preset,
    }
