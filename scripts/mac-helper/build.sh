#!/bin/bash
# Builds muxtower helper.app twice, in two folders, and fails unless both are the same to the byte. Starts neither.
set -euo pipefail
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=315532800
export DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer
xcodebuild -version
[[ $(xcodebuild -version) == $'Xcode 16.4\nBuild version 16F6' ]]
src=daemon/src/muxtower/mac_helper
out=$(mktemp -d "${RUNNER_TEMP:?}/helper.XXXXXXXX")
for run in first second; do
    folder="$out/$run"
    app="$folder/muxtower helper.app"
    bin="$app/Contents/MacOS/muxtower helper"
    mkdir -p "$app/Contents/MacOS"
    cp "$src/Info.plist" "$app/Contents/Info.plist"
    plutil -lint "$app/Contents/Info.plist"
    xcrun --sdk macosx clang -std=c11 -Wall -Wextra -Werror -Os -mmacosx-version-min=11.0 \
        -arch arm64 -arch x86_64 "$src/helper.c" -o "$bin"
    codesign --force --sign - --timestamp=none --identifier dev.muxtower.helper "$app"
    python3 -I scripts/mac-helper/package.py "$folder"
    # what comes out of the zip is what went in
    mkdir "$folder/extracted"
    /usr/bin/unzip -q "$folder/helper.zip" -d "$folder/extracted"
    extracted="$folder/extracted/muxtower helper.app"
    codesign --verify --strict --all-architectures "$extracted"
    xcrun lipo "$extracted/Contents/MacOS/muxtower helper" -verify_arch arm64 x86_64
    (cd "$folder/extracted" && grep '  muxtower helper.app/' ../SHA256SUMS | shasum -a 256 -c)
done
cmp "$out/first/helper.zip" "$out/second/helper.zip"
cmp "$out/first/SHA256SUMS" "$out/second/SHA256SUMS"
# no place of the machine it was built on is in it (the zip is not compressed)
if grep -a -q -F -e "$HOME" -e "$RUNNER_TEMP" -e "$PWD" "$out/first/helper.zip"; then
    echo "the app names a folder of this machine" >&2
    exit 1
fi
cat "$out/first/SHA256SUMS"
echo "folder=$out/first" >> "${GITHUB_OUTPUT:?}"
