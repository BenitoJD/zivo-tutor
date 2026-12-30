#!/bin/sh
# Build Telegram's TinyASR native library and fetch the language packs used by
# Zivo (English/Spanish + Hindi/Marathi, plus VAD, tinylid and tinypar).
#
# Usage: sh scripts/setup_tinyasr.sh
# Output: vendor/tinyasr/lib/libtinyasr.{so,dylib} and vendor/tinyasr/models/*
# Both directories are git-ignored and ignored by Docker builds; the production
# Dockerfile reproduces the same steps inside the image.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
DEST="$ROOT/vendor/tinyasr"
SRC="$DEST/src"
LIBDIR="$DEST/lib"
MODELS="$DEST/models"
REV="c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
REPO="https://github.com/dkaraush/tinyasr.git"
HF="https://huggingface.co/TelegramMessenger/TinyASR/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models"

mkdir -p "$LIBDIR" "$MODELS"

# Locate cargo (rustup installs under ~/.cargo/bin).
CARGO="${CARGO:-}"
if [ -z "$CARGO" ]; then
  if command -v cargo >/dev/null 2>&1; then
    CARGO="cargo"
  elif [ -x "$HOME/.cargo/bin/cargo" ]; then
    CARGO="$HOME/.cargo/bin/cargo"
  else
    echo "cargo not found. Install Rust (https://rustup.rs) and re-run." >&2
    exit 1
  fi
fi

case "$(uname -s)" in
  Darwin) LIBNAME="libtinyasr.dylib" ;;
  MINGW*|MSYS*|CYGWIN*) LIBNAME="tinyasr.dll" ;;
  *) LIBNAME="libtinyasr.so" ;;
esac

if [ ! -x "$LIBDIR/$LIBNAME" ]; then
  echo "Building TinyASR ($REV)..."
  rm -rf "$SRC"
  # Sparse blobless clone: the repository also stores ~1.5 GB of model packs
  # that Zivo downloads separately below.
  git clone -q --filter=blob:none --no-checkout "$REPO" "$SRC"
  (
    cd "$SRC"
    git sparse-checkout init --cone
    git sparse-checkout set src include web
    git checkout -q "$REV"
    # The upstream crate only builds rlib/staticlib by default; add cdylib so
    # Python can load the C ABI directly with ctypes.
    if [ "$(uname -s)" = "Darwin" ]; then
      sed -i '' 's/crate-type = \["rlib", "staticlib"\]/crate-type = ["rlib", "staticlib", "cdylib"]/' Cargo.toml
    else
      sed -i 's/crate-type = \["rlib", "staticlib"\]/crate-type = ["rlib", "staticlib", "cdylib"]/' Cargo.toml
    fi
    "$CARGO" build --release --features c-api
  )
  cp "$SRC/target/release/$LIBNAME" "$LIBDIR/$LIBNAME"
  cp "$SRC/LICENSE" "$DEST/LICENSE" 2>/dev/null || true
  echo "Installed $LIBDIR/$LIBNAME"
else
  echo "TinyASR library already present: $LIBDIR/$LIBNAME"
fi

for GZ in en-es-it-pt.tzf.gz hi-mr-ur.tzf.gz silero_vad.onnx.gz tinylid.bin.gz tinypar.tpar.gz; do
  OUT="$MODELS/${GZ%.gz}"
  if [ -s "$OUT" ]; then
    continue
  fi
  echo "Downloading ${GZ}..."
  TMP="$OUT.tmp.$$"
  curl -fsSL "$HF/$GZ" -o "$TMP.gz"
  gzip -dc "$TMP.gz" > "$TMP"
  rm -f "$TMP.gz"
  mv "$TMP" "$OUT"
done

echo "TinyASR ready in $DEST"
