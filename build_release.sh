#!/bin/bash
# Build a prebuilt openutau-render for Linux x86-64, for machines that cannot
# build it (no .NET SDK, or no access to NuGet): setup_openutau.sh downloads it
# from the GitHub release named in its RENDER_RELEASE.
#
#   ./build_release.sh [out-dir]     -> out-dir/openutau-render-linux-x64.tar.gz
#
# The build is self-contained (the .NET runtime is included, nothing needs to
# be installed) and kept as separate files, not a single-file bundle, so the
# LGPL and MPL libraries in it stay replaceable. Next to the binaries go the
# licenses of everything in it (licenses/, THIRD-PARTY-NOTICES.txt).
#
# Needs the .NET 10 SDK, NuGet access, and OpenUtau's source at $OU_TAG (the
# same as setup_openutau.sh: it is cloned to ~/.cache/choir-practice if absent).
# Build from a clean, pushed commit: the notices name it as the source.
#
# After a change to openutau-render/, publish a new release from the tarball
# (gh release create openutau-render-<N> ...) and set RENDER_RELEASE and
# RENDER_SHA256 in setup_openutau.sh to it.
set -euo pipefail

OU_TAG=${OU_TAG:-$(sed -n 's/^OU_TAG=\${OU_TAG:-\(.*\)}$/\1/p' "$(dirname "$0")/setup_openutau.sh")}
C=$HOME/.cache/choir-practice/openutau
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$(realpath -m "${1:-.}")
NAME=openutau-render-linux-x64

if [ -n "$(git -C "$HERE" status --porcelain -- openutau-render)" ]; then
	echo "openutau-render/ has uncommitted changes; commit them first" >&2
	exit 1
fi
COMMIT=$(git -C "$HERE" rev-parse HEAD)
REPO=$(git -C "$HERE" remote get-url origin | sed 's/\.git$//')

if [ ! -d "$C/OpenUtau" ]; then
	git clone -q --depth 1 --branch "$OU_TAG" https://github.com/openutau/OpenUtau.git "$C/OpenUtau"
fi
git -C "$C/OpenUtau" tag --points-at HEAD | grep -qxF "$OU_TAG" ||
	{ echo "$C/OpenUtau is not at $OU_TAG" >&2; exit 1; }
[ -z "$(git -C "$C/OpenUtau" status --porcelain --untracked-files=no)" ] ||
	{ echo "$C/OpenUtau has local changes" >&2; exit 1; }

# on disk, not in /tmp: that is often tmpfs (RAM), and a build is ~1 GB
mkdir -p "$HOME/.cache/choir-practice/tmp"
tmp=$(mktemp -d -p "$HOME/.cache/choir-practice/tmp" build-XXXXXX)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/src"
cp "$HERE/openutau-render/Program.cs" "$HERE/openutau-render/openutau-render.csproj" "$tmp/src/"
DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 \
	dotnet publish "$tmp/src" -c Release -r linux-x64 --self-contained \
	-p:OpenUtauDir="$C/OpenUtau" -p:DebugType=none -o "$tmp/$NAME" \
	| grep -E ' error |->' | sort -u

DOTNET_DIR=$(dirname "$(readlink -f "$(command -v dotnet)")")
python3 -I "$HERE/openutau-render/notices.py" "$tmp/$NAME" "$tmp/src/obj/project.assets.json" \
	"$C/OpenUtau" "$DOTNET_DIR" \
	"Built from $REPO, commit $COMMIT (openutau-render/),
and OpenUtau $OU_TAG, https://github.com/openutau/OpenUtau/tree/$OU_TAG."

mkdir -p "$OUT"
tar -C "$tmp" --owner=0 --group=0 --sort=name -czf "$OUT/$NAME.tar.gz" "$NAME"
sha256sum "$OUT/$NAME.tar.gz"
