#!/usr/bin/env bash
# Takes the prebuilt inputs the APK packer asks for out of an official SXSG-Native release APK, into the paths devtools/build_update_apk.sh and
# .github/workflows/build-apk.yml read:
#   sxsg_mods.bin (assets/patches), shadow.dmsv + sonic.dmsv (assets/shaders), and, when the APK has it, libvulkan_freedreno.so (lib/arm64-v8a, the bundled
#   Turnip build; not needed for a --system-vulkan build).
#   devtools/extract_inputs_from_apk.sh /path/to/SXSG-Native.apk
# Use the release APK of the SAME version as the source tree. These files are the author's release content, not extracted from a game dump.
set -euo pipefail
APK="${1:?usage: extract_inputs_from_apk.sh /path/to/SXSG-Native.apk}"
cd "$(dirname "$0")/.."
python3 - "$APK" <<'PY'
import sys, zipfile, pathlib
required = {
    'assets/patches/sxsg_mods.bin': '.work/sxsg-opt24/sxsg_mods.bin',
    'assets/shaders/shadow.dmsv': '.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv',
    'assets/shaders/sonic.dmsv': '.work/sxsg-sonic-input/01005EA01C0FC001_build/android/shaders.dmsv',
}
optional = {'lib/arm64-v8a/libvulkan_freedreno.so': '.work/final-artifacts/libvulkan_freedreno.so'}
z = zipfile.ZipFile(sys.argv[1])
names = set(z.namelist())
missing = [n for n in required if n not in names]
if missing:
    sys.exit('not in this APK: ' + ', '.join(missing) + '\nthe APK has: ' + ', '.join(sorted(n for n in names if n.startswith(('assets/patches', 'assets/shaders')) or 'freedreno' in n)))
for n, dst in {**required, **{k: v for k, v in optional.items() if k in names}}.items():
    d = pathlib.Path(dst); d.parent.mkdir(parents=True, exist_ok=True)
    d.write_bytes(z.read(n)); print(f'{n} -> {dst} ({d.stat().st_size} bytes)')
for n in optional:
    if n not in names: print(f'note: {n} is not in this APK (only a --system-vulkan build can go without it)')
PY
