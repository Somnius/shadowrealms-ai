#!/bin/sh
# Downloads the TinyASR models into DIR, at a pinned revision, each checked by SHA-256 (about 80 MB).
# Files that are already there and right are left alone. Used by native/build.sh and speech/Dockerfile.
#   fetch-models.sh DIR
set -eu
[ $# = 1 ] || { echo "usage: fetch-models.sh DIR" >&2; exit 2; }
REV=688bb321efd4609a4ff1378647faba0a6ce4e48e   # huggingface.co/TelegramMessenger/TinyASR, Apache-2.0
mkdir -p "$1"; cd "$1"
ok() { [ -f "$1" ] && echo "$2  $1" | sha256sum -c - >/dev/null 2>&1; }
while read -r f sum; do
  ok "$f" "$sum" && continue
  echo "  TinyASR model $f"
  curl -fsSL --retry 3 "https://huggingface.co/TelegramMessenger/TinyASR/resolve/$REV/models/$f.gz" -o "$f.gz.part"
  gunzip -c "$f.gz.part" > "$f.part"; rm -f "$f.gz.part"
  ok "$f.part" "$sum" || { rm -f "$f.part"; echo "  $f: wrong checksum" >&2; exit 1; }
  mv "$f.part" "$f"
done <<'LIST'
el.tzf 1812d4438bf59356ffc03658f2a6889b59a7dec00269f3735a0c7465e55c5c6a
en-ru-uk.tzf 78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69
silero_vad.onnx f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31
tinylid.bin fd4535843d26625a3267b5ca269e145007c62188da718672930bb409653e64bc
LIST
