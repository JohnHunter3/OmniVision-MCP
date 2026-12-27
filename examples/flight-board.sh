#!/usr/bin/env bash
# Three synthetic title cards. No source footage, sound or credentials required.
set -euo pipefail
for dep in ffmpeg omnivision; do
  command -v "$dep" >/dev/null || { echo "Missing $dep on PATH" >&2; exit 1; }
done
dir=$(mktemp -d /tmp/omnivision-demo.XXXXXXXX)
clip="$dir/flight.mp4"
card() {
  printf "color=c=%s:s=640x360:r=24:d=2,drawtext=font='DejaVu Sans':text='%s':fontsize=78:fontcolor=%s:x=(w-tw)/2:y=(h-th)/2" "$1" "$2" "$3"
}
ffmpeg -nostdin -loglevel error -n \
  -f lavfi -i "$(card 0x111932 'FLIGHT 42' white)" \
  -f lavfi -i "$(card 0x6BFFD6 'GATE 07' 0x111932)" \
  -f lavfi -i "$(card 0x33266F 'BOARDING' white)" \
  -filter_complex '[0:v][1:v][2:v]concat=n=3:v=1:a=0[out]' \
  -map '[out]' -c:v mpeg4 -q:v 2 -pix_fmt yuv420p "$clip"
printf 'Demo clip: %s\n' "$clip" >&2
omnivision analyze "$clip" --mode standard
