#!/usr/bin/env bash
# Build llama.cpp (llama-server) with the Vulkan backend for local summaries, without sudo.
# Needs: git, a C++ compiler, glslc (shaderc), the Vulkan loader, cmake, curl.
# Reuses the Vulkan/SPIRV headers prefix that build-whisper-vulkan.sh creates.
set -euo pipefail
SRC="${MEET_LLAMA_CPP:-$HOME/.local/src/llama.cpp}"
DEPS="$(dirname "$SRC")"
PREFIX="$DEPS/prefix"
NAME="Qwen3.8-27B-GSQ-RCO-IQ2_S-mtp.gguf"
MODEL_DIR="$HOME/.local/share/meet/models"
URL="https://huggingface.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF/resolve/main/$NAME"

mkdir -p "$DEPS"
for repo in Vulkan-Headers SPIRV-Headers; do
  [ -d "$DEPS/$repo" ] || git clone --depth 1 "https://github.com/KhronosGroup/$repo.git" "$DEPS/$repo"
  cmake -S "$DEPS/$repo" -B "$DEPS/$repo/build" -DCMAKE_INSTALL_PREFIX="$PREFIX" >/dev/null
  cmake --install "$DEPS/$repo/build" >/dev/null
done

[ -d "$SRC" ] || git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$SRC"
cmake -S "$SRC" -B "$SRC/build" -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF \
  -DCMAKE_PREFIX_PATH="$PREFIX" -DVulkan_INCLUDE_DIR="$PREFIX/include"
cmake --build "$SRC/build" -j"$(nproc)" --config Release --target llama-server

mkdir -p "$MODEL_DIR"
if [ ! -f "$MODEL_DIR/$NAME" ]; then
  if [ -f "$HOME/.cache/meet-spike/models/$NAME" ]; then
    mv "$HOME/.cache/meet-spike/models/$NAME" "$MODEL_DIR/$NAME"
    rm -rf "$HOME/.cache/meet-spike"
  else
    curl -L -C - -o "$MODEL_DIR/$NAME" "$URL"
  fi
fi
echo "OK: $SRC/build/bin/llama-server with $MODEL_DIR/$NAME"
