# Sonic X Shadow Generations (`01005EA01C0FC000`) — Technical Changelog, Roadmap & Reference

## 1. Project Identity & Verified Targets
- **Upstream Base:** `6fa79f5` (`https://github.com/shirai91/nx2android.git`, remote `upstream`)
- **Repository:** `https://github.com/SFEZSergey/SXSG-Native.git` (remote `origin`)
- **Title ID:** `01005EA01C0FC000` (`Program 0`: Shadow Generations, `.` data root; `Program 1`: Sonic Generations `01005EA01C0FC001`, `program1/` data root)
- **Android Package:** `org.nx2a.t01005ea01c0fc000`
- **Verified Module Build IDs:**
  - **Shadow Generations (`v0` / `1.00`):** `main` `29245e5bfa9bc355b168da16e9346b2a` (`subsdk0` `2f9e7f4ec017bb00e214af7c2fd70f4b`; alternate ID `3aeba262cc1d26d3d54d77d0fd759359` also guarded)
  - **Sonic Generations (`v0` / `1.00`):** `main` `cf18321e388fe490cdf35e548c70716f` (`v1` ID `d91c67509c6aed8d949e33c6b1aee307` detected)
  - **Nintendo SDK:** `sdk` `311deab1f062b504f3d646a49ddcd4e8`

---

## 2. Core Implementation Architecture

### 2.1. Profile, Dual-Program Launch & Touch Themes
- Game profile (`nxnative/dm/games/01005EA01C0FC000/`): `game.tsv`, `android.tsv`, `shader_map.tsv`, `shader_facts.tsv`, `shader_pairs.tsv`.
- Dual-program Android integration: `ProgramActivity.java`, `GameActivity.java`, `porter/*`, `hle_oe.c`, `hle_account.c`.
- Custom SXSG touch layouts & themes (Classic/Standard for both Sonic and Shadow across phones & tablets): `nxnative/dm/android/themes/sxsg/`, `themes.tsv`, `redraw_sxsg_themes.py`, `overlay_layout.h`, `overlay_theme.c`.
- Bundled Mesa Turnip (`libvulkan_freedreno.so`) packed uncompressed (`ZIP_STORED`) with `libadrenotools` + `libc++_shared.so`, while keeping Mali Vulkan 1.1+ compatibility.

### 2.2. Shadow Generations Engine Patches (`nxnative/dm/host/loader.c`)
- FPS & frame-pacing patches (`0x12e3f1c`, `0x12e3f24`), busy-spin removal (`0x12e40d0`) on `30`/`60`/`120` FPS (restores stock when FPS target is `0`), SDK present interval (`sdk+0x18a2f0`).
- 1080p internal render targets (`shadow_render_offsets`, `shadow_size_offsets`) + `Rsdx-Default Allocator nvn` GPU pool expansion (`main+0x6071f4`: `600 MiB -> 1024 MiB`, `0x52a80008u`).
- Live 3-tier Graphics preset (`dm_game_quality_patch(int preset)` — `71` verified AArch64 words for Shadow).

### 2.3. Sonic Generations 120 FPS Parity Patches (`nxnative/dm/host/loader.c`)
- **Frame Pacing & Sleep (`T0` `+0x52a9000` via `0x007e4a70`, `0x007e4a7c`):** calibrated 120 FPS period (`0.00831f`) and short sleep timer (`~65 us` / `~131 us` / `~262 us`) instead of spinning.
- **White Space Hub & Walk Thresholds:** `CPathController::StepAlongPath` entry threshold `0x01890d28/2c` lowered `0.001f -> 1e-5f` while preserving loop-exit `0x01890da4/a8` at stock `0.001f`; scaled `Stand -> Walk` (`0.2f -> 0.04f`), `Walk -> Stand` (`0.15f -> 0.02f`), and `MoveByProxy` thresholds.
- **3D Cameras:** scaled `CPlayer3DNormalCamera::Update` (`0x0817410..0x0818834`, keeping `0x8180c8` stock) and `CPlayer3DForwardCamera::Update` (`0x0809b84..0x0809e14`).
- **Jump / Support & Air Control (`opt18`–`opt23d`):** trampoline `T1` (`+0x52a9040` via `0x00e7c830`) clamping `hkpCharacterProxy::checkSupport` dt via `fmaxnm(s0, 1/60.0f)`, `CheckGround` `0x01b9912c` nop at 120 FPS, synchronous `0.1f -> 0.05f` yaw/brake/air-brake scaling (`UpdateYaw` `0x01c5af98`, `BrakeHelper` `0x01c5f81c`, all 7 `CheckBrake`/`CheckAirBrake` callers including `0x01c485a0` and `0x01c51498`), orientation slerp `0x01c5a694` (`0.2f -> 0.1f`), and `CCorrectOnAir::Update` decay `0.90f` (`0x01c67a68/6c`).

---

## 3. Milestone History

- **`opt1`–`opt23d` (Bring-up, Sonic 120 FPS Parity, Input Latency & Spin/ADPF):** Dual-program boot, Turnip/Mali Vulkan fixes, 1080p Shadow targets, complete Sonic 120 FPS camera/jump/hub/air-control patches, parked-gated `DM_SVC_SPIN_US`, and ADPF thread scanning.
- **`opt24` / `opt24b` (`versionCode=5`, First-Run Setup Launcher):** Added on-device `LauncherActivity` + native C/JNI NSP/NCA3/IVFC/BKTR-LZ4 + `SXMP` extractor (`nsp_extract.c`, `nsp_extract_jni.c`, `make_sxsg_modpatch.py`), self-contained `pack_sxsg_apk.py`, and bundled `libc++_shared.so`.
- **`opt25`–`opt34` (`versionCode=6..38`, Vulkan Replay, FSR 1.0, Lazy Memory & FP16 Pass):**
  - Auto-lazy multi-chunk pools (`DM_VK_ZEROCOPY_LAZY=1`) + cold read-only texture eviction, single-pass pre-rotation + **AMD FSR 1.0 (`EASU + RCAS`)** + pause menu `FSR: Off / Low / High`, `DM_VK_FAST_LOAD=1`, narrow pass/compute/transfer/LRZ barriers, persistent descriptor set ring + `g_smemo` + `g_pipe_l1`, `DM_VK_FP16_CS` compute relaxation, Android 10+ `AThermal` support, subgroup 64 pinning for Adreno compute shaders, `DM_MOTION=0`/`DM_SHAKE_G=0`, and transcendental/division exclusion in `spv_fp16_safe_glsl()`.
- **`opt35`–`opt46` (`versionCode=39..50`, Live 3-Tier Graphics Presets & Compact Overlay):**
  - Evolved `dm_game_quality_patch()` into clean 3-tier live `Low / Medium / High` presets for Shadow (`71` words) and Sonic (`4` words + Vulkan mipmap bias), covering `CachedShadowMapRenderJob`, `ShadowMapRenderJob`, `BloomJob::Execute`, `SSAO`, `SSR`, reflections, decals, clouds, scatter/height fog, local light shadows, and power-of-two shadow map dimensions without ghosting or color tint bugs; compacted pause overlay geometry (`overlay_layout.h`).
- **`opt47`–`opt49` (`versionCode=51..53`, Deep Thermal, Display & Kernel Wakeup Audit):**
  - Restored full 60 FPS ADPF headroom + off-Prime pinning (`dm_perf_guest_thread()`) with retry across helper threads, locked display to 60 Hz (`front_apply_display_mode_ui` + `GameActivity`), eliminated swapchain/present/binder/query-pool overhead (lazy `cpend->pmeta`, `cq_dirty` query resets, cached `pad_watch`/`temp_watch` IPC), and replaced cascading Android `nanosleep` with a single `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, ...)` in `hle_thread.c`.
- **`opt50`–`opt52` (`versionCode=54..56`, Audio Fix, Static SSBO & `perf_android == opt49`):**
  - Restored stock low-latency 5 ms AAudio (`DM_AAUDIO_LOW_LATENCY=1` / stock RT audio threads), switched `DM_VK_DYN_SSBO` to opt-in (`0`), restored `!im->novl` guard in `tex_desc_for()`, restored `DM_VK_LRZ_TOUCH=0` and `perf_android.c` 1:1 with `opt49` for locked 60 FPS without replay-trimming DVFS spikes.
- **`opt53` / `opt53-prof` (`versionCode=57..58`, Switch Fixes, Softened Prewarm & Telemetry):**
  - Updated `GameActivity.openCompanionProgram(index, launchParam, prevIndex)` on UI thread (`CLEAR_TASK | NO_ANIMATION`, launch parameter & `dm_prev_program` forwarding), expanded `spv_fp16_relax_ex()` (`OpCopyObject`, 16 iterations), softened background prewarm thermal pacing, and added `DM_THERM_PROF` / `[switch-trace]` instrumentation for profiling on-device behavior.
- **`opt54` (`versionCode=59`, ARK Cannon Fix, Sonic->Shadow `PopOpenUsers` & 2-Cascade `High`):**
  - Fixed Sonic -> Shadow switch (`main+0x1d72e48` abort on `exit(0)`) by implementing `dm_oe_prev_program()` in `hle_oe.c` and having `h_acc_PopOpen` (`nn::account::PopOpenUsers`) return 1 local user once when launched from another program.
  - Fixed Space Colony ARK Act 1 cannon explosion `#FFFF00` HDR overflow and removed forced `DM_VK_PASS_TIMES=1` in `graphics_diagnostics_start()`, while keeping `DM_SXS_FAST_SSSS=1` (`~8-13 ms/frame` GPU savings) and capping `High` shadows to 2 cascades (`1024x1024x2(cached)`) with `VolumetricShadow` off across all tiers (`120/120` tests `OK`).
- **`opt55` (`versionCode=60`, MRT-Only `DM_VK_FP16=2` & English Release `SXSG-Native`):**
  - **Root Cause Solved (`gfx_vk_shader.c`, `front_android.c`, `gfx_vk_pipeline_cache.inc`, `settings.tsv`):** Frame-by-frame inspection of `opt53-prof` (`vk_pipelines.bin` + explosion frames) showed that ring/laser/decoration object lighting depends on `RelaxedPrecision` in multi-RT G-buffer shaders (`>= 3` output locations, such as `RingFalloff_ddpn.ps` `0x7aed011bf66dfaf1`), whereas the solid `#FFFF00` ARK cannon explosion blocks occurred inside 1-RT HDR shaders (`Bloom` downsample `405961f1f2f0a533`, `Bloom` upsample `456397e3155ae10d`, `Bloom` prefilter `b97fa078c631993e`, `Tonemap`/`Combine` `be2ca7d493e84340`, and 1-RT HDR VFX).
  - **Fix:** Added mode `DM_VK_FP16=2` in `spv_fp16_relax_ex()` — applies FP16 only to fragment shaders with `__builtin_popcount(out_mask) >= 3`, keeping all 1-RT/2-RT HDR post-process and VFX shaders in pure FP32. Enabled `DM_VK_FP16="2"` for SXSG, bumped `PCACHE_ABI=12`, updated `settings.tsv` (`DM_VK_FP16` as `int`), and localized the setup launcher/extractor and documentation to English.
  - **Tests & APK:** `perf_android == opt49 OK`, `settings.tsv sort OK: 394`, `121/121` tests across 21 suites (`OK`, including `test_opt55_mrt_fp16_lights_and_fp32_bloom_ark` verified on synthetic SPIR-V + 6 real shaders from `shaders.dmsv`), release `libdmhost.so` (`198` sources, `0` failed, `2163 KB`), packaged as **`SXSG-Native.apk`** (`versionCode=60`, `187694961` bytes, v2 verified, `ZIP_STORED checked=9 bad=[]`, SHA-256 `a794561d6ac3da896298e1be8566281b28ba1efaa913643ed8503900d84f1f44`) and installed via `pm install -r` (`Success`).
- **`opt56` (low-end profile: Mali, Snapdragon 695 and alike):** one `soc_low_tier()` (4.5 GiB RAM or less, fastest CPU core under 2.6 GHz, or Mali under 3 GHz) now decides the first-run defaults together: `Low` preset, `480p`, `FSR: Low` (the 5-tap present on weak GPUs) and a locked `30 FPS` cap (`apply_target_fps()`). `settings.txt` always writes `target_fps` (`0` = the game's own rate), so the cap a player chose, stock included, is never replaced by the default. Not measured on a Mali or an Adreno 619 device; see [docs/LOW_END_PROFILE.md](docs/LOW_END_PROFILE.md) for what to check and the `env.txt` experiments.

---

## 4. Critical Invariants (Do Not Violate)

1. **NEVER lower `0x01890da4/a8` below stock `0.001f`:** It is the loop-exit tolerance inside `CPathController::StepAlongPath`'s `while` loop; at large world coordinates `1e-5f < ULP(float32)`, causing an infinite 100% CPU hang. Lower only the entry check `0x01890d28/2c`.
2. **NEVER modify `0x00e7d1b8`** (`input.m_minDeltaTime` in `checkSupport` must stay `1/60.0f`): it controls `hkSimplexSolverSolve`'s `elapsed_time` upper bound.
3. **NEVER modify `0x01b99130`** (`CheckGround` `60.0f`): halves the ground snap range.
4. **NEVER desynchronize brake entry thresholds (`CheckBrake`/`CheckAirBrake` callers) from exit thresholds (`BrakeHelper` `0x01c5f818/1c`)**, and **NEVER touch `0x01c5f858`** in `BrakeHelper` (stick deadzone `0.1f`, not speed).
5. Native `.so` libraries and `classes.dex` inside APKs **must** stay uncompressed (`ZIP_STORED`, `compress=0`).
6. Do **not** commit `.work/` build outputs or signing keys to Git.

---

## 5. Reference Commands

### Build `libdmhost.so` & `libadrenotools` (Release)
```bash
cd /data/data/com.termux/files/home/nx2android && \
python3 nxnative/dm/android/build.py --game 01005EA01C0FC000 \
  --ndk "$ANDROID_NDK_HOME" --release --adrenotools --out .work/shadow1080-opt55
```

### Package `SXSG-Native.apk`
```bash
cd /data/data/com.termux/files/home/nx2android && \
python3 nxnative/dm/android/tools/pack_sxsg_apk.py \
  --libdmhost .work/shadow1080-opt55/libdmhost.so \
  --adrenotools-dir .work/shadow1080-opt55 \
  --sxmp .work/sxsg-opt24/sxsg_mods.bin \
  --shadow-shaders .work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv \
  --sonic-shaders .work/sxsg-sonic-input/01005EA01C0FC001_build/android/shaders.dmsv \
  --version-code 60 \
  --out .work/final-artifacts/SXSG-Native.apk
```

### Verify Signature & Uncompressed Native Entries
```bash
apksigner verify --verbose .work/final-artifacts/SXSG-Native.apk
```
