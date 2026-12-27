#!/usr/bin/env bash
# No-Python bootstrap: bash, curl, tar, and sha256sum only (Linux bash or Git Bash on Windows).
# Phase 1 (this script): fetch, verify, join, and extract the runtime.
# Phase 2: the extracted portable Python runs runner.py finalize.
set -euo pipefail

BUCKET="" SOURCE_DIR="" ROOT="" SMOKE_IMPORT="" PLATFORM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --bucket) BUCKET="$2"; shift 2;;
    --source-dir) SOURCE_DIR="$2"; shift 2;;
    --root) ROOT="$2"; shift 2;;
    --smoke-import) SMOKE_IMPORT="$2"; shift 2;;
    --platform) PLATFORM="$2"; shift 2;;
    *) echo "unknown argument: $1" >&2; exit 2;;
  esac
done
[ -n "$ROOT" ] || { echo "--root is required" >&2; exit 2; }
[ -n "$BUCKET" ] || [ -n "$SOURCE_DIR" ] || { echo "one of --bucket or --source-dir is required" >&2; exit 2; }
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -z "$PLATFORM" ]; then
  case "$(uname -s)" in
    Linux*) PLATFORM="linux-x86_64";;
    MINGW*|MSYS*|CYGWIN*) PLATFORM="windows-x86_64";;
    *) echo "cannot detect platform; pass --platform" >&2; exit 2;;
  esac
fi

fetch() {
  if [ -n "$SOURCE_DIR" ]; then
    cp "$SOURCE_DIR/$1" "$2"
  else
    curl -fsSL --retry 3 --retry-delay 5 --max-time 300 ${HF_TOKEN:+ -H "Authorization: Bearer $HF_TOKEN"} -o "$2" "$BASE_URL/$1"
  fi
}
json_str() {
  sed -n "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" "$1" | head -1
}

if [ -n "$BUCKET" ]; then
  rest="${BUCKET#hf://buckets/}"
  ns="${rest%%/*}"; rest2="${rest#*/}"
  name="${rest2%%/*}"; prefix="${rest2#*/}"
  [ "$prefix" = "$rest2" ] && prefix=""
  BASE_URL="https://huggingface.co/buckets/$ns/$name/resolve"
  [ -n "$prefix" ] && BASE_URL="$BASE_URL/$prefix"
else
  BASE_URL=""
fi

WORK="$ROOT/_bootstrap"
rm -rf "$WORK"; mkdir -p "$WORK"
fetch "current.json" "$WORK/current.json"
SNAPSHOT_ID="$(json_str "$WORK/current.json" snapshot_id)"
BUNDLE_ID="$(json_str "$WORK/current.json" bundle_id)"
MANIFEST_REL="$(json_str "$WORK/current.json" runtime_manifest)"
[ -n "$SNAPSHOT_ID" ] && [ -n "$MANIFEST_REL" ] || { echo "current.json lacks snapshot_id or runtime_manifest" >&2; exit 1; }

fetch "$MANIFEST_REL" "$WORK/manifest.json"
FULL_SHA="$(json_str "$WORK/manifest.json" full_sha256)"
ARCHIVE_NAME="$(json_str "$WORK/manifest.json" archive_name)"
MANIFEST_DIR="$(dirname "$MANIFEST_REL")"

awk '/"filename":/ {gsub(/["/,]/,""); f=$2} /"sha256":/ {gsub(/["/,]/,""); print f, $2}' "$WORK/manifest.json" > "$WORK/parts.txt"
while read -r part_name part_sha; do
  fetch "$MANIFEST_DIR/$part_name" "$WORK/$part_name"
  actual="$(sha256sum "$WORK/$part_name" | awk '{print $1}')"
  [ "$actual" = "$part_sha" ] || { echo "part verification failed: $part_name" >&2; exit 1; }
done < "$WORK/parts.txt"

: > "$WORK/$ARCHIVE_NAME"
while read -r part_name _; do
  cat "$WORK/$part_name" >> "$WORK/$ARCHIVE_NAME"
done < "$WORK/parts.txt"
actual="$(sha256sum "$WORK/$ARCHIVE_NAME" | awk '{print $1}')"
[ "$actual" = "$FULL_SHA" ] || { echo "full archive hash mismatch" >&2; exit 1; }

STAGING="$ROOT/instances/$BUNDLE_ID/$SNAPSHOT_ID.staging"
rm -rf "$STAGING"; mkdir -p "$STAGING/runtime"
tar --strip-components=1 -xzf "$WORK/$ARCHIVE_NAME" -C "$STAGING/runtime"
PY="$(find "$STAGING/runtime" -name python3 -o -name python.exe | head -1)"
[ -n "$PY" ] || { echo "no python executable in extracted runtime" >&2; exit 1; }
chmod +x "$PY" 2>/dev/null || true

FINALIZE_ARGS=(finalize --root "$ROOT" --staging "$STAGING" --platform "$PLATFORM")
if [ -n "$BUCKET" ]; then FINALIZE_ARGS+=(--bucket "$BUCKET"); else FINALIZE_ARGS+=(--source-dir "$SOURCE_DIR"); fi
[ -n "$SMOKE_IMPORT" ] && FINALIZE_ARGS+=(--smoke-import "$SMOKE_IMPORT")
"$PY" "$SCRIPT_DIR/runner.py" "${FINALIZE_ARGS[@]}"
rm -rf "$WORK"
echo "installed: $ROOT/instances/$BUNDLE_ID/$SNAPSHOT_ID"
