#!/usr/bin/env bash
# Build whisper.cpp with the Vulkan backend (GPU transcription), without sudo.
# Needs: git, a C++ compiler, glslc (shaderc) and the Vulkan loader (vulkan-icd-loader),
# plus cmake (`uv tool install cmake` works). Headers are fetched into a local prefix.
set -euo pipefail
SRC="${MEET_WHISPER_CPP:-$HOME/.local/src/whisper.cpp}"
DEPS="$(dirname "$SRC")"
PREFIX="$DEPS/prefix"
MODEL="${1:-large-v3-turbo}"

mkdir -p "$DEPS"
for repo in Vulkan-Headers SPIRV-Headers; do
  [ -d "$DEPS/$repo" ] || git clone --depth 1 "https://github.com/KhronosGroup/$repo.git" "$DEPS/$repo"
  cmake -S "$DEPS/$repo" -B "$DEPS/$repo/build" -DCMAKE_INSTALL_PREFIX="$PREFIX" >/dev/null
  cmake --install "$DEPS/$repo/build" >/dev/null
done

[ -d "$SRC" ] || git clone --depth 1 https://github.com/ggml-org/whisper.cpp.git "$SRC"
cmake -S "$SRC" -B "$SRC/build" -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$PREFIX" -DVulkan_INCLUDE_DIR="$PREFIX/include" \
  -DWHISPER_BUILD_TESTS=OFF -DWHISPER_SDL2=OFF
cmake --build "$SRC/build" -j"$(nproc)" --config Release --target whisper-server whisper-cli

[ -f "$SRC/models/ggml-$MODEL.bin" ] || sh "$SRC/models/download-ggml-model.sh" "$MODEL"
echo "OK: $SRC/build/bin/whisper-server with models/ggml-$MODEL.bin"
