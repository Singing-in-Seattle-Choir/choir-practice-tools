#!/bin/bash
# Set up the OpenUtau (DiffSinger) singing engine for make_practice.py.
#
# Everything goes under ~/.cache/choir-practice/openutau; nothing is installed
# system-wide, and a separate OpenUtau data dir is used, so a regular OpenUtau
# installation (~/.local/share/OpenUtau) is not touched:
#
#   render/   openutau-render, the headless renderer from ./openutau-render:
#             built with the system .NET 10 SDK (on Fedora: dnf install
#             dotnet-sdk-10.0) from OpenUtau's source at $OU_TAG (OpenUtau/);
#             with no SDK, the prebuilt one (Linux x86-64, see build_release.sh)
#             is downloaded from this repository's release $RENDER_RELEASE.
#             OU_BUILD=1 builds it anyway, with a private .NET 10 SDK (dotnet/,
#             via Microsoft's dotnet-install.sh) if the system has none.
#   data/OpenUtau/Singers/<Name>     LUNAI Project voicebanks (~410 MB each;
#             they sing Russian and English), the ones named in $LUNAI_SINGERS
#             (default: SAiFA Keiro_Revenant Allen_Crow; LUNAI_SINGERS= to skip).
#             Non-commercial use with credit "<Name> from LUNAI Project":
#             https://lunaiproject.github.io/termsofuse
#
# Re-running is safe: finished steps are skipped, the renderer is rebuilt
# (or downloaded again).
set -euo pipefail

OU_TAG=${OU_TAG:-0.1.573-beta}
RENDER_RELEASE=openutau-render-1
RENDER_SHA256=6211dc565abf93775408dc4f40f624f226c1b6f7e1f6399efd9845ac317ec6fa
C=$HOME/.cache/choir-practice/openutau
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$C/dl"

# prefer the system .NET 10 SDK; otherwise the prebuilt renderer, or with
# OU_BUILD=1 a private SDK
if command -v dotnet >/dev/null && dotnet --list-sdks | grep -q '^10\.'; then
	DOTNET=dotnet
elif [ -z "${OU_BUILD-}" ]; then
	DOTNET=
	[ "$(uname -m)" = x86_64 ] ||
		{ echo "no prebuilt renderer for $(uname -m); install the .NET 10 SDK or set OU_BUILD=1" >&2; exit 1; }
	REPO=https://github.com/Singing-in-Seattle-Choir/choir-practice-tools
	curl -fSL -o "$C/dl/render.tar.gz" "$REPO/releases/download/$RENDER_RELEASE/openutau-render-linux-x64.tar.gz"
	echo "$RENDER_SHA256  $C/dl/render.tar.gz" | sha256sum -c --quiet
	rm -rf "$C/render"
	mkdir -p "$C/render"
	tar -C "$C/render" --strip-components=1 -xzf "$C/dl/render.tar.gz"
	rm -f "$C/dl/render.tar.gz"
else
	if [ ! -x "$C/dotnet/dotnet" ]; then
		curl -fsSL -o "$C/dl/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh
		bash "$C/dl/dotnet-install.sh" --channel 10.0 --install-dir "$C/dotnet" --no-path
	fi
	DOTNET=$C/dotnet/dotnet
	export DOTNET_ROOT=$C/dotnet
fi

if [ -n "$DOTNET" ]; then
	if [ ! -d "$C/OpenUtau" ]; then
		git clone -q --depth 1 --branch "$OU_TAG" https://github.com/openutau/OpenUtau.git "$C/OpenUtau"
	fi

	# build out of tree so no obj/ ends up next to the sources
	# (and into a fresh render/: files of a prebuilt one would make it self-contained)
	rm -rf "$C/render-src" "$C/render"
	mkdir -p "$C/render-src"
	cp "$HERE/openutau-render/Program.cs" "$HERE/openutau-render/openutau-render.csproj" "$C/render-src/"
	DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 \
		"$DOTNET" build -c Release -o "$C/render" "$C/render-src" -p:OpenUtauDir="$C/OpenUtau" \
		| grep -E ' error |Build succeeded' | sort -u
fi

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
