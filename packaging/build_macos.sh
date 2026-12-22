#!/usr/bin/env bash
# Build the native macOS app (Apple silicon only, Python inside, nothing to install).
#
# Run on an Apple silicon Mac with the Xcode command line tools (xcode-select --install):
#   packaging/build_macos.sh [--smoke]
#
# What it does (the same idea as build_appimage.sh):
#   1. stages the COMMITTED repo tree via `git archive` - untracked files (saves, caches) cannot get in;
#   2. strips development-only files and runs the data-hygiene check on the stage;
#   3. adds a pinned arm64 CPython (python-build-standalone, checksum verified) + lz4 + xxhash;
#   4. compiles packaging/macos/main.swift (the window), checks that every binary is arm64, signs ad hoc, zips;
#   5. with --smoke: starts the app with a throwaway home folder and checks the page, downloads and quitting.
#
# Network use at build time only: GitHub (Python build) and PyPI (lz4, xxhash).
set -euo pipefail

PY_VER=3.12.16
PBS_TAG=20261208
PBS_SHA256=141b69743c3d14686cce46e5264152f8f906ae31d41b2d8e2987542606ce24c9
PBS_FILE="cpython-${PY_VER}+${PBS_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"
MACOS_MIN=12.0
BUNDLE_ID=io.github.slewf00t.nhl24-roster-editor

[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || { echo "Run this on an Apple silicon Mac (and not under Rosetta)."; exit 1; }

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DIST="$ROOT/packaging/dist"
WORK=${MACOS_WORK:-$HOME/Library/Caches/nhl24-macos-build}
mkdir -p "$DIST" "$WORK"

VER=$(sed -n "s/^__version__ *= *['\"]\([^'\"]*\)['\"].*/\1/p" "$ROOT/tool/gui/version.py")
SHA=$(git -C "$ROOT" rev-parse --short HEAD)
APP="$WORK/NHL 24 Roster Editor.app"
RES="$APP/Contents/Resources"
OUT="$DIST/NHL24-Roster-Editor-v${VER}-macos-arm64.zip"
echo "Building NHL 24 Roster Editor v$VER ($SHA) with Python $PY_VER ..."

rm -rf "$APP"; mkdir -p "$RES/app" "$APP/Contents/MacOS"

# 1+2. exactly what is committed, minus development-only files
git -C "$ROOT" archive --format=tar HEAD | tar -x -C "$RES/app"
( cd "$RES/app" && rm -rf .github packaging tests issues scripts \
    AGENTS.md CLAUDE.md FINDINGS_AND_FIX.md GUI_PLAN.md requirements-dev.txt ROADMAP.md DATA_POLICY.md .gitignore .gitattributes run_gui.bat run_gui.sh
  find docs -type f ! -name verification.md ! -name offseason.md ! -name leagues.md -delete )
echo "$VER+$SHA" > "$RES/app/BUILD_ID"
cp "$ROOT/packaging/appimage/launch.py" "$RES/launch.py"

# 3. pinned Python, checksum verified
PBS="$WORK/$PBS_FILE"
[ -f "$PBS" ] || curl -fL --retry 3 -o "$PBS" "https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/${PBS_FILE//+/%2B}"
echo "$PBS_SHA256  $PBS" | shasum -a 256 -c - >/dev/null || { echo "Python download checksum mismatch; delete $PBS and retry"; exit 1; }
tar -xzf "$PBS" -C "$RES"                              # unpacks to Resources/python
PY="$RES/python/bin/python3"
"$PY" -m pip install --no-warn-script-location --disable-pip-version-check --only-binary=:all: lz4 xxhash
# not needed at run time; the folder window comes from macOS, so tkinter can go too
LIB="$RES/python/lib/python3.12"
rm -rf "$LIB/test" "$LIB/idlelib" "$LIB/tkinter" "$LIB/turtledemo" "$LIB/ensurepip" "$LIB"/lib-dynload/_tkinter* "$LIB"/site-packages/pip* \
  "$RES"/python/lib/{tcl,tk,itcl,thread,libtcl,libtk}* "$RES/python/include" "$RES/python/share"
find "$RES/python" -name __pycache__ -type d -prune -exec rm -rf {} +
# compiled now, because nothing may be written into a signed app later
"$PY" -m compileall -q --invalidation-mode unchecked-hash "$LIB" >/dev/null

python3 "$ROOT/packaging/check_stage.py" "$RES/app"

# 4. the window, the icon and Info.plist
xcrun swiftc -O -swift-version 5 -target "arm64-apple-macos$MACOS_MIN" -framework Cocoa -framework WebKit \
  "$ROOT/packaging/macos/main.swift" -o "$APP/Contents/MacOS/NHL24RosterEditor"

ICONSET="$WORK/icon.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
xcrun swift "$ROOT/packaging/macos/icon.swift" "$WORK/icon.png"
for s in 16 32 128 256 512; do
  sips -z $s $s "$WORK/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) "$WORK/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/icon.icns"

WHY="The roster editor reads and writes the NHL 24 saves in the folder you pick."
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>NHL 24 Roster Editor</string>
  <key>CFBundleDisplayName</key><string>NHL 24 Roster Editor</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>NHL24RosterEditor</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VER</string>
  <key>CFBundleVersion</key><string>$VER</string>
  <key>LSMinimumSystemVersion</key><string>$MACOS_MIN</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>LSRequiresNativeExecution</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSRemovableVolumesUsageDescription</key><string>$WHY</string>
  <key>NSNetworkVolumesUsageDescription</key><string>$WHY</string>
  <key>NSDesktopFolderUsageDescription</key><string>$WHY</string>
  <key>NSDocumentsFolderUsageDescription</key><string>$WHY</string>
  <key>NSDownloadsFolderUsageDescription</key><string>$WHY</string>
</dict></plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null

# no Intel code anywhere: the app must never need Rosetta
n=0
while IFS= read -r -d '' f; do
  a=$(lipo -archs "$f" 2>/dev/null) || continue
  n=$((n + 1))
  [ "$a" = arm64 ] || { echo "Not arm64-only: $f ($a)"; exit 1; }
done < <(find "$APP" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) -print0)
[ "$n" -ge 3 ] || { echo "Expected the app, Python and its libraries, found only $n binaries"; exit 1; }
echo "All $n binaries are arm64 only"

xattr -cr "$APP"
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP"
rm -f "$OUT"
ditto -c -k --norsrc --keepParent "$APP" "$OUT"
echo "Done: $OUT ($(du -h "$OUT" | cut -f1))"

# 5. optional smoke test, from the zip a user would get
if [ "${1:-}" = "--smoke" ]; then
  SM=$(mktemp -d); mkdir -p "$SM/home" "$SM/out"
  ditto -x -k "$OUT" "$SM"
  BIN="$SM/NHL 24 Roster Editor.app/Contents/MacOS/NHL24RosterEditor"
  CFFIXED_USER_HOME="$SM/home" HOME="$SM/home" NHL24_SELFTEST="$SM/out" "$BIN" &
  PID=$!
  for _ in $(seq 1 120); do kill -0 $PID 2>/dev/null || break; sleep 1; done
  bad=0
  if kill -0 $PID 2>/dev/null; then echo "the app did not quit"; kill $PID; bad=1; else wait $PID || bad=1; fi
  mkdir -p "$DIST/smoke"; cp -R "$SM/out/." "$DIST/smoke/"
  cat "$SM/home/Library/Logs/NHL 24 Roster Editor.log" || true
  cat "$SM/out/report.json" || bad=1; echo
  grep -q "\"version\":\"$VER\"" "$SM/out/report.json" || { echo "the page did not load"; bad=1; }
  [ "$(cat "$SM/out/blob.txt" 2>/dev/null)" = "blob ok" ] || { echo "page downloads do not work"; bad=1; }
  ls "$SM"/out/*.zip >/dev/null 2>&1 || { echo "server downloads do not work"; bad=1; }
  sleep 2
  if curl -fs -m 3 http://127.0.0.1:8765/api/meta >/dev/null; then echo "the server outlived the app"; bad=1; fi
  codesign --verify --deep --strict "$SM/NHL 24 Roster Editor.app" || { echo "running the app broke its signature"; bad=1; }
  [ $bad = 0 ] && echo "Smoke test passed" || { echo "Smoke test FAILED"; exit 1; }
fi
