#!/bin/bash
# Build MBROLA and fetch the us2 (American male) voice into a private prefix.
# Fedora does not package mbrola; espeak-ng already ships the mb-* voice
# definitions, it only needs the binary and the voice database.
#
# Usage: setup_mbrola.sh [PREFIX]   (default: ~/.cache/choir-practice)
# Result: PREFIX/bin/mbrola, PREFIX/share/mbrola/us2/us2
set -euo pipefail

PREFIX=${1:-$HOME/.cache/choir-practice}
VOICES=${VOICES:-us2}

mkdir -p "$PREFIX/bin" "$PREFIX/share/mbrola"
if [ ! -x "$PREFIX/bin/mbrola" ]; then
	src=$(mktemp -d)
	trap 'rm -rf "$src"' EXIT
	git clone -q --depth 1 https://github.com/numediart/MBROLA.git "$src/MBROLA"
	make -C "$src/MBROLA" -s >/dev/null
	install -m 755 "$src/MBROLA/Bin/mbrola" "$PREFIX/bin/mbrola"
fi
for v in $VOICES; do
	f=$PREFIX/share/mbrola/$v/$v
	[ -s "$f" ] && continue
	mkdir -p "$(dirname "$f")"
	curl -fsSL -o "$f" "https://github.com/numediart/MBROLA-voices/raw/master/data/$v/$v"
done
echo "mbrola: $PREFIX/bin/mbrola; voices: $VOICES"
