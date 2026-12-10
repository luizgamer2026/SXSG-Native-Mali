# Low-end profile (`opt56`): Mali, Snapdragon 695 and alike

## What changes

`soc_low_tier()` in `nxnative/dm/android/front_android.c` is true when the phone has 4.5 GiB of RAM or less, a fastest CPU core under 2.6 GHz
(Snapdragon 695 / 680 / 662, Helio, Unisoc, Exynos 1xxx), or an ARM Mali with a CPU under 3 GHz. It reads only what Android tells before Vulkan
exists (`/proc/meminfo`, `cpuinfo_max_freq`, `ro.hardware.vulkan` / `ro.hardware.egl`); it does not guess a board name.

When there is no saved choice, a low-tier phone starts with:

| Setting | Default |
|---|---|
| Graphics | `Low` |
| Resolution | `480p` |
| FSR | `Low` (on weak GPUs the 5-tap present, `cas_gpu_allow_easu`) |
| FPS cap | `30` (`apply_target_fps(1)`: present cadence, engine patch, display request) |

A saved choice always wins. `settings.txt` now always writes `target_fps` (`0` = the game's own rate), so a player who set "stock" is not moved back to 30.
Everything is changeable in the pause overlay; a flagship Mali (CPU 3 GHz or more) keeps the flagship defaults.

## Not measured

No Mali, Immortalis or Adreno 619 device was available for this change: the numbers above are defaults chosen from the README's own guidance
for these GPUs, not from a profile. What to look at in `log.txt` (`/sdcard/Android/media/org.nx2a.t01005ea01c0fc000/log.txt`):

- `driver ... quirks:` and `present FSR: fast bilinear+RCAS (5-tap)` or `full EASU+RCAS` (which present path your GPU got)
- `[graphics] internal view 854x480` and `graphics preset: Low`
- the per-second timing line; GPU-bound frames stay long even at 480p, the next knob is `render_scale` / `360p`

## Experiments (not defaults)

Put a line in `/sdcard/Android/data/org.nx2a.t01005ea01c0fc000/files/env.txt` (`KEY=VALUE`, one per line, read at start):

- `DM_VK_UBWC=11` on Mali: lets images carry a format list like on Adreno (views are only the image's format and its sRGB twin), which an Arm driver may use to keep
  AFBC on render targets. The project pins Mali to `0` (`tests/test_opt28_perf_thermal.py`), so this is off until someone confirms it on a device. Compare the
  per-second timing line with and without it; remove the line if anything draws wrong.
- `DM_VK_BC_CPU_HALF=1` (already on for Mali, Adreno 6xx and 6.5 GiB or less): BC textures of 512 px and up are decoded at half size on the CPU.

## Installing over the installed app

Android installs an update only when the new APK has the same package, a higher `versionCode` and **the same signing key**. The APK's key is the file
`~/.config/nx2android/signing-key.json` (`mkapk.py` reuses it, and `pack_sxsg_apk.py` stops when it is missing). If the installed app was built with that file,
`devtools/build_update_apk.sh` produces an APK that installs over it with no conflict message. If the installed app came from someone else's release APK,
its key is theirs and cannot be reproduced: Android then shows the conflict, and the only way is to uninstall once (which removes the app's own data, including
the unpacked game files) and install the new APK.
