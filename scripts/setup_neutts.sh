#!/bin/sh
# Download NeuTTS Mini 1's model files into vendor/neutts/models (or the folder
# given as the first argument), using your own Hugging Face account.
#
# The repository neuphonic/neutts-mini-1 is gated: accept its terms once at
# https://huggingface.co/neuphonic/neutts-mini-1, then log in with
# `hf auth login` or export HF_TOKEN=<read token>. The token only authorises
# the download and is never written into the model folder or the app.
#
# Usage: sh scripts/setup_neutts.sh [folder]
# Output: <folder>/{neutts-backbone-q8_0.gguf,neutts-decoder-q8_0.gguf,config.json,SHA256SUMS}
# Every download is verified against the repository's SHA256SUMS; files that
# are already present with the right checksum are kept.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
DIR="${1:-$ROOT/vendor/neutts/models}"
REPO=neuphonic/neutts-mini-1
# Commit of neuphonic/neutts-mini-1 released with neutts 2.1.0.
REVISION="${NEUTTS_REVISION:-0d00c58515ae2063ef41a9781a64005a0bab6ed0}"
HUB="${HF_ENDPOINT:-https://huggingface.co}"
PAGE="https://huggingface.co/$REPO"

TOKEN="${HF_TOKEN:-}"
SAVED="${HF_TOKEN_PATH:-${HF_HOME:-$HOME/.cache/huggingface}/token}"
if [ -z "$TOKEN" ] && [ -s "$SAVED" ]; then TOKEN="$(tr -d '[:space:]' < "$SAVED")"; fi

sha256() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1"
  else sha256sum "$1"
  fi | cut -c1-64
}

fetch() { # fetch <path in repo> <destination>; prints the HTTP status
  if [ -n "$TOKEN" ]; then
    AUTH="$(mktemp)"
    printf 'Authorization: Bearer %s\n' "$TOKEN" > "$AUTH"
    STATUS="$(curl -sS -L -o "$2" -w '%{http_code}' -H @"$AUTH" "$HUB/$REPO/resolve/$REVISION/$1" || true)"
    rm -f "$AUTH"
  else
    STATUS="$(curl -sS -L -o "$2" -w '%{http_code}' "$HUB/$REPO/resolve/$REVISION/$1" || true)"
  fi
  printf '%s' "$STATUS"
}

mkdir -p "$DIR"
PART="$DIR/.download.part"
trap 'rm -f "$PART"' EXIT

STATUS="$(fetch SHA256SUMS "$PART")"
case "$STATUS" in
  200) ;;
  401)
    printf 'setup_neutts.sh: %s needs a Hugging Face account with its terms accepted:\n  1. Accept the terms: %s\n  2. Run `hf auth login` or export HF_TOKEN=<read token>\n' "$REPO" "$PAGE" >&2
    exit 1
    ;;
  403)
    printf 'setup_neutts.sh: this token cannot open %s; accept the terms at %s with the same account.\n' "$REPO" "$PAGE" >&2
    exit 1
    ;;
  *)
    printf 'setup_neutts.sh: could not read SHA256SUMS (HTTP %s)\n' "$STATUS" >&2
    exit 1
    ;;
esac
SUMS="$(cat "$PART")"
printf '%s\n' "$SUMS" > "$DIR/SHA256SUMS"

# Python on a CPU server needs the backbone and decoder GGUF files and
# config.json (which Hugging Face counts downloads by). The Core ML folders,
# Japanese dictionary and voice encoder are optional and not downloaded here.
for NAME in neutts-backbone-q8_0.gguf neutts-decoder-q8_0.gguf config.json; do
  WANT_SUM="$(printf '%s\n' "$SUMS" | awk -v n="$NAME" '{p=$2; sub(/^\*/,"",p); sub(/^\.\//,"",p); if (p==n) {print $1; exit}}')"
  if [ -z "$WANT_SUM" ]; then
    printf 'setup_neutts.sh: SHA256SUMS has no entry for %s\n' "$NAME" >&2
    exit 1
  fi
  OUT="$DIR/$NAME"
  if [ -s "$OUT" ] && [ "$(sha256 "$OUT")" = "$WANT_SUM" ]; then
    echo "kept $NAME"
    continue
  fi
  echo "downloading $NAME ..."
  STATUS="$(fetch "$NAME" "$PART")"
  if [ "$STATUS" != "200" ]; then
    printf 'setup_neutts.sh: %s: HTTP %s\n' "$NAME" "$STATUS" >&2
    exit 1
  fi
  if [ "$(sha256 "$PART")" != "$WANT_SUM" ]; then
    printf 'setup_neutts.sh: %s failed checksum verification; run again to retry\n' "$NAME" >&2
    exit 1
  fi
  mv "$PART" "$OUT"
done

echo "NeuTTS ready in $DIR"
