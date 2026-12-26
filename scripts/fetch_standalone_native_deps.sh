#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ANDROID_DIR="$ROOT_DIR/android_app"

SHERPA_VERSION="1.13.8"
SHERPA_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/v${SHERPA_VERSION}/sherpa-onnx-v${SHERPA_VERSION}-android.tar.bz2"
SHERPA_SHA256="2ff63469a71cb6009aa2e3ed5f4a670f8abdcbe4bb9ffd23776afc792a6b4f44"
SHERPA_JNILIBS_DIR="$ANDROID_DIR/lib-sherpa-onnx/src/main/jniLibs/arm64-v8a"

SILERO_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
SILERO_SHA256="9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"
SILERO_DEST="$ANDROID_DIR/app/src/standalone/assets/silero_vad.onnx"

LLAMA_REPO="https://github.com/ggml-org/llama.cpp.git"
LLAMA_COMMIT="961e9a3e46ca4cf7e6e86cfceb5b5e32084bf5f0"
LLAMA_DIR="$ANDROID_DIR/third_party/llama.cpp"

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

verify_sha256() {
  local file="$1"
  local expected="$2"
  local actual
  actual="$(sha256_file "$file")"
  if [[ "$actual" != "$expected" ]]; then
    echo "ERROR: SHA-256 mismatch for $file (expected $expected, got $actual)" >&2
    return 1
  fi
}

download_verified() {
  local url="$1"
  local dest="$2"
  local expected_sha="$3"
  local tmp="${dest}.part"
  mkdir -p "$(dirname "$dest")"
  echo "==> Downloading $(basename "$dest")..."
  curl -fsSL --retry 3 --retry-delay 2 "$url" -o "$tmp"
  verify_sha256 "$tmp" "$expected_sha"
  mv -f "$tmp" "$dest"
}

# 1. sherpa-onnx arm64-v8a JNI + ONNX Runtime
mkdir -p "$SHERPA_JNILIBS_DIR"
if [[ -s "$SHERPA_JNILIBS_DIR/libsherpa-onnx-jni.so" && -s "$SHERPA_JNILIBS_DIR/libonnxruntime.so" ]]; then
  echo "==> sherpa-onnx arm64-v8a .so libraries already present."
else
  TMP_WORK="$(mktemp -d)"
  trap 'rm -rf "$TMP_WORK"' EXIT
  TARBALL="$TMP_WORK/sherpa-onnx-v${SHERPA_VERSION}-android.tar.bz2"
  download_verified "$SHERPA_URL" "$TARBALL" "$SHERPA_SHA256"
  tar -xjf "$TARBALL" -C "$TMP_WORK"
  ORT_SO="$(find "$TMP_WORK" -path "*/arm64-v8a/libonnxruntime.so" -type f | head -n 1)"
  JNI_SO="$(find "$TMP_WORK" -path "*/arm64-v8a/libsherpa-onnx-jni.so" -type f | head -n 1)"
  if [[ -z "$ORT_SO" || -z "$JNI_SO" ]]; then
    echo "ERROR: Could not locate arm64-v8a sherpa-onnx .so files in archive" >&2
    exit 1
  fi
  cp "$ORT_SO" "$SHERPA_JNILIBS_DIR/libonnxruntime.so"
  cp "$JNI_SO" "$SHERPA_JNILIBS_DIR/libsherpa-onnx-jni.so"
  rm -rf "$TMP_WORK"
  trap - EXIT
  echo "==> Installed sherpa-onnx v${SHERPA_VERSION} arm64-v8a libraries."
fi

# 2. Silero VAD ONNX asset (standalone flavor only)
if [[ -f "$SILERO_DEST" ]] && verify_sha256 "$SILERO_DEST" "$SILERO_SHA256" >/dev/null 2>&1; then
  echo "==> silero_vad.onnx already present and verified."
else
  download_verified "$SILERO_URL" "$SILERO_DEST" "$SILERO_SHA256"
  echo "==> Installed silero_vad.onnx (SHA-256 verified)."
fi

# 3. llama.cpp pinned commit (b9574)
if [[ -d "$LLAMA_DIR/.git" ]] && [[ "$(git -C "$LLAMA_DIR" rev-parse HEAD 2>/dev/null || true)" == "$LLAMA_COMMIT" ]]; then
  echo "==> llama.cpp already checked out at pinned commit ${LLAMA_COMMIT}."
else
  rm -rf "$LLAMA_DIR"
  mkdir -p "$LLAMA_DIR"
  echo "==> Fetching llama.cpp at immutable commit ${LLAMA_COMMIT}..."
  git -C "$LLAMA_DIR" init -q
  git -C "$LLAMA_DIR" remote add origin "$LLAMA_REPO"
  git -C "$LLAMA_DIR" fetch --depth 1 origin "$LLAMA_COMMIT"
  git -C "$LLAMA_DIR" checkout -q --force FETCH_HEAD
  ACTUAL_COMMIT="$(git -C "$LLAMA_DIR" rev-parse HEAD)"
  if [[ "$ACTUAL_COMMIT" != "$LLAMA_COMMIT" ]]; then
    echo "ERROR: llama.cpp HEAD mismatch (expected $LLAMA_COMMIT, got $ACTUAL_COMMIT)" >&2
    exit 1
  fi
  echo "==> Checked out llama.cpp at ${LLAMA_COMMIT}."
fi
