# SXSG-Native

Native arm64 Android port of **Sonic X Shadow Generations** (`01005EA01C0FC000`, package `org.nx2a.t01005ea01c0fc000`).  
The game's Nintendo Switch arm64 binaries run natively on Android via a custom Horizon OS HLE runtime and NVN-to-Vulkan replay backend built on top of [nx2android](https://github.com/shirai91/nx2android) and [nxnative](https://github.com/seedds/nxnative).

> **Bring your own legally dumped v0 (`1.00`) `.nsp` or `.xci` and `prod.keys`.**  
> This repository contains **zero** copyrighted game assets, ROMs/NSPs/XCIs/NCAs, encryption keys, shaders (`shaders.dmsv`), or APKs.

---

## Estimated System Requirements

> Exact minimum hardware limits have not been exhaustively tested across all Android SoCs yet. **Adreno GPUs** using the bundled Mesa Turnip driver (`libvulkan_freedreno.so`) are the primary tested target; **ARM Mali**, **Samsung Xclipse** (Exynos RDNA), and **Adreno 6xx** GPUs have dedicated conservative/experimental tuning, while feedback and logs from Xclipse / Mali / 4 GB devices are welcome.

- **OS:** Android 10 (API 29)+, 64-bit (`arm64-v8a`)
- **CPU / SoC:** 64-bit `arm64-v8a` SoC (including ARMv8.0-A chips such as Snapdragon 680 / Cortex-A73/A53)
- **GPU & Driver:** Vulkan 1.1+ — Adreno 6xx/7xx with bundled Mesa Turnip (`libvulkan_freedreno.so` via `libadrenotools`); **Samsung Xclipse** (system Vulkan) & **ARM Mali** (system Vulkan / experimental); PowerVR untested
- **RAM:** 4+ GB RAM (4 GB survival profile defaults to `480p` / `Low` without background prewarm; 6–8+ GB recommended)
- **Storage:** **15+ GB** free internal storage after extraction (both Program NCAs — **Shadow Generations** and **Sonic Generations** — are unpacked on-device); **~20 GB** free recommended during first-run unpacking if the `.nsp` / `.xci` is stored locally
- **Game Files:** Legally dumped v0 (`1.00`) *Sonic X Shadow Generations* `.nsp` or `.xci` + `prod.keys`

### Suggested Starting Settings (Approximate)

- **Mid-range / Older Adreno (Adreno 6xx, 4–6 GB RAM):** `Graphics: Low`, `480p`–`540p`, `FSR: Low`, `FPS Cap: 30`
- **Flagship Adreno (e.g. Snapdragon 8 Gen 2 / 8 Gen 3 / 8 Elite):** `Graphics: Medium` or `High`, `720p`–`1080p`, `FSR: Off` or `Low`, `FPS Cap: 60` (`120` in Sonic Generations)
- **Samsung Xclipse (Exynos 2200/2400/1480/1580 — experimental):** `Graphics: Medium`, `540p` + `FSR: Low`, `FPS Cap: 30` or `60`
- **ARM Mali (experimental):** `Graphics: Low`, `480p` + `FSR: Low`, `FPS Cap: 30`
- **Low-end SoCs (Snapdragon 695 / 680 / 662 and alike, Mali, 4 GB RAM):** these are the first-run defaults since `opt56`: `Graphics: Low`, `480p`, `FSR: Low`, `FPS Cap: 30` (see [docs/LOW_END_PROFILE.md](docs/LOW_END_PROFILE.md))

---

## Key Features (`v1.1` / `versionCode=62`)

- **Self-Contained First-Run Setup Launcher (`SXSG-Native.apk`)**
  - On first launch, `LauncherActivity` lets you pick your `.nsp` or `.xci` dump and `prod.keys`, unpacks and decrypts both Program NCAs directly on the device (`AES-128-XTS`, ARMv8 Crypto `AES-128-CTR`, IVFC, BKTR-LZ4, HFS0), reconstructs the patched ExeFS binaries via compact `SXMP` binary diffs, installs shaders (`shaders/shadow.dmsv`, `shaders/sonic.dmsv`), and boots straight into the game.
- **Native Xbox & Nintendo Layouts (Shadow Generations & Sonic Generations)**
  - Live toggle between **Nintendo** and **Xbox** (`Face buttons` in the pause overlay): updates Confirm/Cancel and gameplay actions, all 40 in-engine Sonic prompt getters + `InputConfig` + `.rodata` tables, Shadow's live `ui_cmn_btnimg_pltf_nx64` BC7 atlas and Sonic's `ui_common_btn_pltf_2` stage/HUD fallback, and on-screen touch theme badges without leaking between modes.
- **Custom Vulkan Driver Manager**
  - In-game `Vulkan driver (restart)` picker with `.zip` / `.so` custom driver import via `libadrenotools` and an automatic `.driver_boot_pending` crash-revert guard that falls back to System Vulkan if a custom driver fails to initialize.
- **Bidirectional Sonic <-> Shadow Switching in One App**
  - Full dual-program support across **Shadow Generations** (`Program 0`, data root `.`) and **Sonic Generations** (`Program 1`, `program1/`) via `ProgramActivity` (`:program1`), `nn::oe::ExecuteProgram`, launch parameter forwarding, and `nn::account::PopOpenUsers`.
- **1080p Internal Rendering & 30 / 60 / 120 FPS Support**
  - **Shadow Generations:** 1080p render targets, `1024 MiB` `Rsdx-Default Allocator nvn` GPU pool (`+0x6071f4`), busy-spin elimination (`0x12e40d0`), and stable frame pacing.
  - **Sonic Generations (120 FPS Gameplay & Camera Parity):** White Space hub movement fix (`CPathController::StepAlongPath`), 3D camera spring & damping scaling (`CPlayer3DNormalCamera::Update`, `CPlayer3DForwardCamera::Update`), jump/support parity (`hkpCharacterProxy::checkSupport` trampoline `T1` + `CheckGround`), synchronized ground & air turn/brake thresholds (`UpdateYaw`, `BrakeHelper`, 7× `CheckBrake`/`CheckAirBrake` callers), air drift decay calibration (`CCorrectOnAir::Update`), and energy-efficient timer sleep (`0x007e4a7c`).
- **Live Graphics Presets (`Low` / `Medium` / `High`) in the Pause Overlay**
  - Patches `main` live for **Shadow Generations** (`71` verified AArch64 words across `Bloom`, `CachedShadowMapRenderJob`, `ShadowMapRenderJob`, `SSAO`, `SSR`, `PlanarReflection`, `CloudShadow`, `OcclusionCapsule`, `DeferredDecal`, `Godray`, `Fog`, `LightScattering`, `DOF2`, `RadialBlur`, `LocalLight`) and **Sonic Generations** (`4` words + Vulkan mipmap bias).
  - Default `High` runs at full 1080p with 2-cascade cached shadows (`1024×1024×2`) and `VolumetricShadow` disabled for lower GPU load and heat.
- **MRT-Only Fragment FP16 & HDR Accuracy (`DM_VK_FP16=2`, `PCACHE_ABI=12`)**
  - Applies `RelaxedPrecision` (FP16) selectively to multi-render-target G-buffer shaders (`>= 3` color outputs, restoring ring/laser/emissive object lighting) while keeping single-target HDR shaders (`Bloom`, `Tonemap`, `Combine`, HDR explosion VFX — including the Space Colony ARK Act 1 cannon event) in pure FP32.
  - Preserves static SSBO descriptors (`DM_VK_DYN_SSBO=0`) and `!im->novl` RenderGraph aliasing safety alongside `DM_SXS_FAST_SSSS=1` direct diffuse-combine compute optimization.
- **4 GB RAM, ARM Mali, Samsung Xclipse & Older Adreno Optimizations**
  - ARMv8.0-A compatibility (zero LSE `stadd`), 4 GB survival defaults (`480p` / `Low`, disabled background prewarm, half-resolution CPU BC decode on BC-less GPUs), Mali / Xclipse / Adreno 6xx conservative defaults, bundled Mesa Turnip (`libvulkan_freedreno.so`), low-latency 5 ms AAudio, off-Prime guest & helper thread affinity (`DM_PIN_GUEST=perf`), AMD FidelityFX **FSR 1.0** (`Off` / `Low` / `High`), and custom Sonic & Shadow (Classic / Standard) touch layouts.

---

## Quick Start (`SXSG-Native.apk`)

1. Download **`SXSG-Native.apk`** from [GitHub Releases](../../releases) and install it on an arm64 Android 10+ device (Adreno with bundled Turnip; Samsung Xclipse & ARM Mali supported experimentally).
2. Prepare a legally dumped **v0 (`1.00`) Sonic X Shadow Generations** `.nsp` or `.xci` and your `prod.keys` (**15+ GB** free internal storage required after extraction because **both Program NCAs** — Shadow Generations + Sonic Generations — are unpacked on-device; ~20 GB free recommended during first-run unpacking if the `.nsp`/`.xci` is also kept on the device).
3. Launch **Sonic X Shadow Generations** — on first run, select your `.nsp`/`.xci` and `prod.keys`, then tap **Unpack**.
4. Once unpacking completes, the game launches automatically (subsequent launches skip setup and boot directly into the game).

### Logs & Bug Reports

- Runtime logs are written directly to **`/sdcard/Android/media/org.nx2a.t01005ea01c0fc000/log.txt`** (the previous launch is rotated to `log.prev.txt`).
- Because `Android/media/` is user-accessible on Android 10–16 without root or ADB, you can grab `log.txt` / `log.prev.txt` straight from any Android file manager (even if the game crashes on startup).

---

## Update 1.10 status

The game profile recognizes the reported 1.10 module build IDs so the runtime can identify those binaries. This is **build identification only**, not a verified 1.10 port: the checked-in profile still maps the packaged program and shader bundle to v0 (1.00), and the 1.10 gameplay patches and shader assets have not been validated. Do not treat 1.10 as playable or build a 1.10 APK from the v0 assets. The verified target below remains v0 (1.00).

## Verified Target Builds

| Component | Version | Main / SDK Build ID |
|---|---|---|
| **Shadow Generations** (Program 0) | v0 (`1.00`) | `main`: `29245e5bfa9bc355b168da16e9346b2a`<br>`subsdk0`: `2f9e7f4ec017bb00e214af7c2fd70f4b` |
| **Sonic Generations** (Program 1) | v0 (`1.00`) | `main`: `cf18321e388fe490cdf35e548c70716f` |
| **Nintendo SDK** | — | `sdk`: `311deab1f062b504f3d646a49ddcd4e8` |

---

## Repository Layout

```text
.
├── porter/                          # Headless port & extraction CLI pipeline (python -m porter)
├── nxnative/
│   └── dm/
│       ├── android/                 # Android Vulkan backend, frontend, NDK build, APK tools, SXSG themes
│       ├── games/01005EA01C0FC000/  # SXSG game profile (game.tsv, android.tsv, shader tables)
│       ├── host/                    # Horizon OS HLE & binary rewriter/loader
│       ├── gfx/                     # NVN layer, texture helpers & shader splitter/translator
│       └── settings.tsv             # Host runtime environment switch registry (394 switches)
├── tests/                           # Unit & C-harness tests
├── docs/                            # Engine architecture & development documentation
└── SXSG_PROGRESS.md                 # Detailed SXSG technical changelog, offsets & build notes
```

---

## Building from Source

### Prerequisites
- **Python 3.11+** (`pip install -r requirements.txt`)
- **Android NDK** (`ANDROID_NDK_HOME` or `--ndk`) and Android SDK `build-tools`
- **.NET SDK 10** (for `nx_extract` / `dmsh_xlate` when building shader bundles / `sxsg_mods.bin` from an `.nsp`)
- Your own legally dumped **Sonic X Shadow Generations** v0 (`1.00`) `.nsp` and `prod.keys`

### Build the Native Host (`libdmhost.so` + `libadrenotools`)
```bash
python3 nxnative/dm/android/build.py \
  --game 01005EA01C0FC000 \
  --ndk "$ANDROID_NDK_HOME" \
  --release --adrenotools \
  --out .work/shadow1080-opt55
```

### Package the Self-Contained `SXSG-Native.apk`
```bash
python3 nxnative/dm/android/tools/pack_sxsg_apk.py \
  --libdmhost .work/shadow1080-opt55/libdmhost.so \
  --adrenotools-dir .work/shadow1080-opt55 \
  --sxmp .work/sxsg-opt24/sxsg_mods.bin \
  --shadow-shaders .work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv \
  --sonic-shaders .work/sxsg-sonic-input/01005EA01C0FC001_build/android/shaders.dmsv \
  --version-code 60 \
  --out .work/final-artifacts/SXSG-Native.apk
```

### Run Unit Tests
```bash
python3 -m unittest discover tests
```

---

## Legal Notice

You must dump your own copy of *Sonic X Shadow Generations* and your own `prod.keys` from a Nintendo Switch console you own. Do not distribute copyrighted assets, extracted game binaries, shaders, or encryption keys.

## Credits & License

- Built on [nx2android](https://github.com/shirai91/nx2android) and [nxnative](https://github.com/seedds/nxnative).
- Licensed under the **MIT License** — see [LICENSE](LICENSE). Third-party components under `nxnative/dm/third_party/` retain their respective licenses.
