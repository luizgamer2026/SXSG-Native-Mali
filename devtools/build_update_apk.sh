#!/usr/bin/env bash
# Builds libdmhost.so and an SXSG-Native.apk that installs OVER the installed app (same package, same signing key, higher versionCode).
#   devtools/build_update_apk.sh                      (from the repo root; ANDROID_NDK_HOME and ANDROID_HOME set, the .work inputs of the README in place)
# Overridable: OUT, VERSION_CODE, VERSION_NAME, KEY, SXMP, SHADOW_SHADERS, SONIC_SHADERS, ICONS_DIR, DRIVER
# The APK is signed with KEY. Android installs an update only when the new APK carries the same signer as the installed one, so KEY must be the file the
# installed app was built with; the script stops when it is missing instead of making a new one (a new key is exactly what shows "app conflicts with an existing package").
set -euo pipefail
cd "$(dirname "$0")/.."

: "${ANDROID_NDK_HOME:?set ANDROID_NDK_HOME to the NDK folder}"
OUT="${OUT:-.work/shadow1080-opt56}"
VERSION_CODE="${VERSION_CODE:-63}"      # must be higher than the installed one: adb shell dumpsys package org.nx2a.t01005ea01c0fc000 | grep versionCode
VERSION_NAME="${VERSION_NAME:-1.1}"
KEY="${KEY:-$HOME/.config/nx2android/signing-key.json}"
SXMP="${SXMP:-.work/sxsg-opt24/sxsg_mods.bin}"
SHADOW_SHADERS="${SHADOW_SHADERS:-.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv}"
SONIC_SHADERS="${SONIC_SHADERS:-.work/sxsg-sonic-input/01005EA01C0FC001_build/android/shaders.dmsv}"
ICONS_DIR="${ICONS_DIR:-.work/sxsg-input/01005EA01C0FC000_build/android}"
DRIVER="${DRIVER:-.work/final-artifacts/libvulkan_freedreno.so}"

[ -f "$KEY" ] || { echo "no signing key at $KEY: use the key of the app that is installed (KEY=/path/signing-key.json), or uninstall once and install fresh" >&2; exit 1; }
for f in "$SXMP" "$SHADOW_SHADERS" "$SONIC_SHADERS" "$DRIVER"; do [ -f "$f" ] || { echo "missing input: $f" >&2; exit 1; }; done

python3 -m unittest tests.test_low_end_profile
python3 nxnative/dm/android/build.py --game 01005EA01C0FC000 --ndk "$ANDROID_NDK_HOME" --release --adrenotools --out "$OUT"
mkdir -p .work/final-artifacts
python3 nxnative/dm/android/tools/pack_sxsg_apk.py \
  --libdmhost "$OUT/libdmhost.so" --adrenotools-dir "$OUT" \
  --sxmp "$SXMP" --shadow-shaders "$SHADOW_SHADERS" --sonic-shaders "$SONIC_SHADERS" \
  --driver "$DRIVER" --icons-dir "$ICONS_DIR" --key "$KEY" \
  --version-code "$VERSION_CODE" --version-name "$VERSION_NAME" \
  --out .work/final-artifacts/SXSG-Native.apk
echo "done: .work/final-artifacts/SXSG-Native.apk (versionCode $VERSION_CODE, signer printed above)"
