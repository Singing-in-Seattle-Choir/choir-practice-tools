#!/bin/bash
# Set up the OpenUtau (DiffSinger) singing engine for make_practice.py.
#
# Everything goes under ~/.cache/choir-practice/openutau; nothing is installed
# system-wide, and a separate OpenUtau data dir is used, so a regular OpenUtau
# installation (~/.local/share/OpenUtau) is not touched:
#
#   dotnet/   .NET 10 SDK (via Microsoft's dotnet-install.sh), only if the
#             system has none (on Fedora: dnf install dotnet-sdk-10.0)
#   OpenUtau/ OpenUtau source at $OU_TAG (the engine is built from it)
#   render/   openutau-render, the headless renderer from ./openutau-render
#   data/OpenUtau/Singers/<Name>     LUNAI Project voicebanks (~410 MB each;
#             they sing Russian and English), the ones named in $LUNAI_SINGERS
#             (default: SAiFA Keiro_Revenant Allen_Crow; LUNAI_SINGERS= to skip).
#             Non-commercial use with credit "<Name> from LUNAI Project":
#             https://lunaiproject.github.io/termsofuse
#
# Re-running is safe: finished steps are skipped, the renderer is rebuilt.
set -euo pipefail

OU_TAG=${OU_TAG:-0.1.573-beta}
C=$HOME/.cache/choir-practice/openutau
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$C/dl"

# prefer the system .NET 10 SDK; otherwise download a private one
if command -v dotnet >/dev/null && dotnet --list-sdks | grep -q '^10\.'; then
	DOTNET=dotnet
else
	if [ ! -x "$C/dotnet/dotnet" ]; then
		curl -fsSL -o "$C/dl/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh
		bash "$C/dl/dotnet-install.sh" --channel 10.0 --install-dir "$C/dotnet" --no-path
	fi
	DOTNET=$C/dotnet/dotnet
	export DOTNET_ROOT=$C/dotnet
fi

if [ ! -d "$C/OpenUtau" ]; then
	git clone -q --depth 1 --branch "$OU_TAG" https://github.com/openutau/OpenUtau.git "$C/OpenUtau"
fi

# build out of tree so no obj/ ends up next to the sources
rm -rf "$C/render-src"
mkdir -p "$C/render-src"
cp "$HERE/openutau-render/Program.cs" "$HERE/openutau-render/openutau-render.csproj" "$C/render-src/"
DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 \
	"$DOTNET" build -c Release -o "$C/render" "$C/render-src" -p:OpenUtauDir="$C/OpenUtau" \
	| grep -E ' error |Build succeeded' | sort -u

# The English TIGER voicebank (~550 MB) is no longer installed: it falls silent
# on a long held vowel and sounds breathy; the LUNAI voices sing English better.
# TIGER is CC BY-NC-ND 4.0 + Commons Clause (non-commercial, with credit), see
# https://github.com/spicytigermeat/tiger_diffsinger. To install it anyway:
#TIGER_URL=https://github.com/spicytigermeat/tiger_diffsinger/releases/download/v106/TIGER_DS_v106_PACK.zip
#S=$C/data/OpenUtau/Singers/TIGER_DS
#if [ ! -f "$S/character.yaml" ]; then
#	curl -fSL -o "$C/dl/tiger.zip" "$TIGER_URL"
#	tmp=$(mktemp -d)
#	trap 'rm -rf "$tmp"' EXIT
#	unzip -q "$C/dl/tiger.zip" -d "$tmp"
#	mkdir -p "$S"
#	unzip -q "$tmp"/*/"Voice Library"/*.zip -d "$S"
#	rm -f "$C/dl/tiger.zip"
#fi

LUNAI_URL=https://github.com/lunaiproject/lunai_singers/releases/download/170
for n in ${LUNAI_SINGERS-SAiFA Keiro_Revenant Allen_Crow}; do
	D=$C/data/OpenUtau/Singers/$n
	[ -f "$D/configs/character.yaml" ] && continue
	curl -fSL -o "$C/dl/$n.zip" "$LUNAI_URL/${n}_v170.zip"
	mkdir -p "$D"
	# exit 1 = warnings only (a non-ASCII file name in the zip)
	unzip -q -o "$C/dl/$n.zip" -d "$D" || [ $? -eq 1 ]
	rm -f "$C/dl/$n.zip"
done

XDG_DATA_HOME=$C/data XDG_CACHE_HOME=$C/cache "$C/render/openutau-render" singers
