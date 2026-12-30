#!/usr/bin/env bash
# The eight demos of docs/DEMOS.md on synthetic media. Needs ffmpeg, espeak-ng and omnivision; speech needs whisper-cli and a model.
set -euo pipefail
dir=$(mktemp -d /tmp/omnivision-demos.XXXXXXXX)
omnivision demo >/dev/null
CLIP="${XDG_DATA_HOME:-$HOME/.local/share}/omnivision/exports/demo/flight.mp4"
espeak-ng -v en-us -s 140 -w "$dir/a.wav" "Flight forty two is now boarding."
espeak-ng -v en-us -s 140 -w "$dir/b.wav" "Please go to gate seven."
ffmpeg -nostdin -v error -i "$dir/a.wav" -f lavfi -t 2 -i anullsrc=r=22050:cl=mono -i "$dir/b.wav" \
  -filter_complex '[0:a][1:a][2:a]concat=n=3:v=0:a=1' "$dir/say.wav"
ffmpeg -nostdin -v error -i "$CLIP" -vf scale=320:180 -c:v mpeg4 -q:v 5 "$dir/small.mp4"
ffmpeg -nostdin -v error -i "$CLIP" -i "$dir/say.wav" -map 0:v -map 1:a -c:v copy -c:a aac "$dir/talk.mp4"
step() { printf '\n### %s\n' "$1"; }
step "1 find text";      omnivision search "$CLIP" "GATE 07"
step "2 find speech";    omnivision transcribe "$dir/say.wav" --language en
step "3 frames";         omnivision frames "$CLIP" --time 1 --time 3
step "4 subtitles";      omnivision transcribe "$dir/say.wav" --language en --export srt
step "5 cuts";           omnivision run detect_scenes "{\"path\": \"$CLIP\"}" | grep -A14 '"cuts"'
step "6 audio";          omnivision audio "$dir/say.wav" | grep -E 'lufs|peak|duration|silence' | head
step "7 compare";        omnivision compare "$CLIP" "$dir/small.mp4" | head -40
step "8 edit";           omnivision run remove_silence "{\"path\": \"$dir/talk.mp4\"}" | head -40
