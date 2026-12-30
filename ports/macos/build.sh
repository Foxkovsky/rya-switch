#!/bin/bash
# Build a local, ad-hoc signed macOS app for this Mac's architecture.
set -euo pipefail

if [[ $# != 1 || -z ${1:-} ]]; then
    echo "Usage: bash ports/macos/build.sh OUT" >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/../.." && pwd -P)
mkdir -p "$1"
out=$(cd "$1" && pwd -P)
name='RЯ Switch'
if [[ -e "$out/$name.app" || -L "$out/$name.app" ]]; then
    echo "Уже существует $out/$name.app" >&2
    exit 1
fi
stage=$(mktemp -d "$out/.rya-macos.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
app="$stage/$name.app"
contents="$app/Contents"
icons="$stage/RyaSwitch.iconset"
mkdir -p "$contents/MacOS" "$contents/Resources" "$icons"

cd "$root"
export MACOSX_DEPLOYMENT_TARGET=13.0
rustc --edition 2024 --crate-name rya --crate-type staticlib -O -C panic=abort \
    ports/lib.rs -o "$stage/librya.a"
xcrun swiftc -parse-as-library -O -target "$(uname -m)-apple-macosx13.0" \
    -import-objc-header ports/rya.h ports/macos/RyaSwitch.swift "$stage/librya.a" \
    -liconv -o "$contents/MacOS/$name"

# Use the original PNGs at their native sizes, including Retina variants.
for size in 16 32 128 256 512; do
    cp "assets/icons/hicolor/${size}x${size}/apps/layout-switcher.png" "$icons/icon_${size}x${size}.png"
    double=$((size * 2))
    if (( double <= 512 )); then
        cp "assets/icons/hicolor/${double}x${double}/apps/layout-switcher.png" "$icons/icon_${size}x${size}@2x.png"
    fi
done
iconutil -c icns "$icons" -o "$contents/Resources/RyaSwitch.icns"

version=$(sed -n 's/^version = "\([0-9.]*\)"/\1/p' Cargo.toml)
test -n "$version"
cat > "$contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>$name</string>
    <key>CFBundleDisplayName</key><string>$name</string>
    <key>CFBundleExecutable</key><string>$name</string>
    <key>CFBundleIdentifier</key><string>io.github.foxkovsky.rya-switch</string>
    <key>CFBundleShortVersionString</key><string>$version</string>
    <key>CFBundleVersion</key><string>$version</string>
    <key>CFBundleIconFile</key><string>RyaSwitch.icns</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleDevelopmentRegion</key><string>ru</string>
    <key>LSMinimumSystemVersion</key><string>$MACOSX_DEPLOYMENT_TARGET</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
plutil -lint "$contents/Info.plist"
codesign --force --sign - --timestamp=none "$app"
codesign --verify --strict "$app"
mv "$app" "$out/"
echo "$out/$name.app"
