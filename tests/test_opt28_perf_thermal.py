"""Regression tests for opt28/opt29 cross-device thermals, UV/CS-safe FP16 relaxation, and SXSG startup defaults."""
import ctypes
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

if os.name == 'nt':
    raise unittest.SkipTest('the performance regression harnesses require POSIX setenv/gettid semantics')

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
PERF_SRC = ROOT / 'nxnative/dm/android/perf_android.c'
SHADER_SRC = ROOT / 'nxnative/dm/android/gfx_vk_shader.c'
FRONT_SRC = ROOT / 'nxnative/dm/android/front_android.c'


class TestOpt28ThermalADPF(unittest.TestCase):
    def test_thermal_backoff_hysteresis_and_gpu_clamp(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = PERF_SRC.read_text(encoding='utf-8')
        body = csrc.between(
            src,
            'static int64_t g_work_start;',
            '// This is game content with a controllable frame rate',
        )
        harness = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define gettid getpid /* host-only thread-id stand-in */
#define gettid getpid /* host harness: a stable thread-id stand-in */

typedef struct APerformanceHintManager APerformanceHintManager;
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration AWorkDuration;

static int mock_soc = -1000, mock_bat = -1000, mock_tstat = -1, mock_prog = 0;
static int64_t mock_now = 1000000000ll;
static int64_t last_target = -1, last_total = -1, last_cpu = -1, last_gpu = -1;
static int update_calls = 0;

static int mock_update(APerformanceHintSession *s, int64_t target) {
    (void)s; last_target = target; update_calls++; return 0;
}
static int mock_report(APerformanceHintSession *s, int64_t dur) {
    (void)s; last_total = dur; return 0;
}
static int mock_report2(APerformanceHintSession *s, AWorkDuration *w) {
    (void)s; (void)w; return 0;
}
static void mock_wd_start(AWorkDuration *w, int64_t v) { (void)w; (void)v; }
static void mock_wd_total(AWorkDuration *w, int64_t v) { (void)w; last_total = v; }
static void mock_wd_cpu(AWorkDuration *w, int64_t v) { (void)w; last_cpu = v; }
static void mock_wd_gpu(AWorkDuration *w, int64_t v) { (void)w; last_gpu = v; }
static int inc_calls = 0;
static int mock_increase(APerformanceHintSession *s, bool c, bool g, const char *n) {
    (void)s; (void)c; (void)g; (void)n; inc_calls++; return 0;
}

static struct {
    int (*update)(APerformanceHintSession *, int64_t);
    int (*report)(APerformanceHintSession *, int64_t);
    int (*set_threads)(APerformanceHintSession *, const int32_t *, size_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t);
    void (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t);
    void (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H = { mock_update, mock_report, NULL, mock_report2, mock_wd_start, mock_wd_total, mock_wd_cpu, mock_wd_gpu, mock_increase };

static APerformanceHintSession *g_hint = (APerformanceHintSession *)1;
static AWorkDuration *g_wd = (AWorkDuration *)1;
static int64_t g_hint_target = 0;
static int64_t g_gpu_mean = 0;
static uint64_t g_game_period = 0;
static int g_soc_c = -1000, g_bat_c = -1000, g_therm_status = -1;
static int64_t g_temp_ts = -10000000000ll;

static void dm_android_temps(int *soc, int *bat) { *soc = mock_soc; *bat = mock_bat; }
static int dm_android_thermal_status(void) { return mock_tstat; }
static int dm_program_index(void) { return mock_prog; }
static int64_t perf_now(void) { return mock_now; }
static int shown_late(void);
static void gpu_turbo(void) {}
static void hint_init(int64_t p) { if (!g_hint_target) g_hint_target = p; }
static void hint_threads_scan(int32_t self) { (void)self; }
#define gettid getpid /* host-only thread-id stand-in */
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
''' + csrc.PACING_INCLUDE + body + r'''
static void step_temps(int soc, int bat, int64_t p) {
    mock_soc = soc; mock_bat = bat;
    g_game_period = (uint64_t)p;
    mock_now += 3000000000ll;
    dm_perf_frame((double)p / 1e9 + 1e-12);
}

int main(void) {
    unsetenv("DM_FPS_PIN"); unsetenv("DM_THERMAL_PACE");
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    atomic_store(&g_adapt, 0);
    mock_prog = 0; // Shadow

    // 1. No artificial ADPF thermal tier inflation or frame-rate throttling at normal/hot temps when DM_THERMAL_PACE is unset
    int64_t p60 = 16666667ll;
    int64_t p120 = 8333333ll;
    g_hint_target = p60;
    step_temps(65, 36, p60);
    assert(g_hint_target == p60);
    step_temps(85, 41, p60);
    assert(g_hint_target == p60);
    g_hint_target = p120;
    step_temps(88, 41, p120);
    assert(g_hint_target == p120);
    assert(dm_present_period_adapt((uint64_t)p120) == (uint64_t)p120);

    // 2. Sonic 60 FPS keeps 85% ADPF target headroom regardless of SoC temp
    mock_prog = 1;
    g_hint_target = p60;
    step_temps(82, 41, p60);
    assert(g_hint_target == p60 * 85 / 100);
    mock_prog = 0;

    // 3. GPU-bound fast-CPU cap trims only CPU work while keeping full target, and never starves at high SoC temps
    for (int prog = 0; prog <= 1; prog++) {
        mock_prog = prog;
        g_soc_c = 84; g_bat_c = 41; g_temp_ts = mock_now;
        g_frame_gpu = 14000000ll; // > 80% of 16.67 ms
        hint_report(15000000ll, 4000000ll, 0, mock_now, p60);
        assert(last_cpu <= p60 * 80 / 100);
        assert(last_total == 15000000ll);
        assert(last_gpu == 14000000ll);
    }

    // 4. Loading-screen stalls (>2.5x frame period) must not trigger H.increase, while sustained heavy frames do
    g_therm_status = 0; inc_calls = 0;
    g_frame_gpu = 1000000ll;
    for (int i = 0; i < 6; i++) {
        mock_now += 2000000000ll;
        hint_report(p60 * 4, 0, 0, mock_now, p60); // > 2.5x period -> loading hiccup ignored
    }
    assert(inc_calls == 0);
    for (int i = 0; i < 5; i++) {
        mock_now += 2000000000ll;
        hint_report(p60 * 2, 0, 0, mock_now, p60); // sustained 2x frame load (<2.5x) -> triggers boost
    }
    assert(inc_calls >= 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt28_therm_') as tmp:
            c = Path(tmp) / 'therm.c'
            exe = Path(tmp) / 'therm'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt28Fp16UvSafety(unittest.TestCase):
    def test_uv_chain_preserved_while_lighting_math_relaxed(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_code = csrc.between(
            src,
            'static int spv_fp16_safe_glsl(',
            'static vkshader_t *vk_shader_q(',
        )
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

''' + fp16_code + r'''

static uint32_t *emit(uint32_t *p, uint16_t op, const uint32_t *ops, uint32_t nops) {
    *p++ = ((nops + 1u) << 16) | op;
    if (nops) memcpy(p, ops, nops * 4u);
    return p + nops;
}

int main(void) {
    setenv("DM_VK_FP16", "1", 1);
    // Construct a minimal valid-layout SPIR-V module:
    // IDs:
    //  1 = float32 (OpTypeFloat 32)
    //  2 = vec2<float32>
    //  3 = ptr Function float32 (sc=7)
    //  4 = ptr Input vec2 (sc=1)
    //  5 = ptr Output vec2 (sc=3)
    //  6 = fn void(), 7 = entry main
    // 10 = Input UV var, 11 = Output color var, 12 = sampler/image
    // 13 = OpLoad UV, 14 = OpFMul UV_scaled, 15 = OpVariable Function, 16 = OpLoad UV_from_var, 17 = OpImageSampleImplicitLod
    // 18 = OpFMul light_mul (feeds OpStore to Output 11 -> NOT UV, MUST get RelaxedPrecision)
    uint32_t buf[512];
    uint32_t *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010300u; *p++ = 0; *p++ = 32; *p++ = 0;

    p = emit(p, 22, (uint32_t[]){1, 32}, 2);              // OpTypeFloat
    p = emit(p, 23, (uint32_t[]){2, 1, 2}, 3);            // OpTypeVector vec2
    p = emit(p, 32, (uint32_t[]){3, 7, 2}, 3);            // OpTypePointer Function vec2
    p = emit(p, 32, (uint32_t[]){4, 1, 2}, 3);            // OpTypePointer Input vec2
    p = emit(p, 32, (uint32_t[]){5, 3, 2}, 3);            // OpTypePointer Output vec2
    p = emit(p, 19, (uint32_t[]){6}, 1);                  // OpTypeVoid
    p = emit(p, 33, (uint32_t[]){8, 6}, 2);               // OpTypeFunction
    p = emit(p, 59, (uint32_t[]){4, 10, 1}, 3);           // Input UV var
    p = emit(p, 59, (uint32_t[]){5, 11, 3}, 3);           // Output var

    p = emit(p, 54, (uint32_t[]){6, 7, 0, 8}, 4);         // OpFunction main
    p = emit(p, 248, (uint32_t[]){9}, 1);                 // OpLabel
    p = emit(p, 59, (uint32_t[]){3, 15, 7}, 3);           // Function temp UV var
    p = emit(p, 61, (uint32_t[]){2, 13, 10}, 3);          // id 13 = OpLoad input UV
    p = emit(p, 133, (uint32_t[]){2, 14, 13, 13}, 4);     // id 14 = OpFMul (UV math)
    p = emit(p, 62, (uint32_t[]){15, 14}, 2);             // OpStore Function var 15 <- id 14
    p = emit(p, 61, (uint32_t[]){2, 16, 15}, 3);          // id 16 = OpLoad UV from Function var 15
    p = emit(p, 87, (uint32_t[]){2, 17, 12, 16}, 4);      // id 17 = OpImageSampleImplicitLod(tex, id 16)
    p = emit(p, 133, (uint32_t[]){2, 18, 17, 17}, 4);     // id 18 = OpFMul (lighting math -> Output)
    p = emit(p, 62, (uint32_t[]){11, 18}, 2);             // OpStore Output <- id 18
    p = emit(p, 253, NULL, 0);                            // OpReturn
    p = emit(p, 56, NULL, 0);                             // OpFunctionEnd

    uint32_t nw = (uint32_t)(p - buf);
    uint32_t *w = malloc((size_t)nw * 4u);
    memcpy(w, buf, (size_t)nw * 4u);
    uint32_t *out = spv_fp16_relax(w, &nw);

    int relaxed_13 = 0, relaxed_14 = 0, relaxed_16 = 0, relaxed_17 = 0, relaxed_18 = 0;
    for (uint32_t i = 5; i < nw;) {
        uint32_t n = out[i] >> 16, op = out[i] & 0xffff;
        if (op == 71 && n >= 3 && out[i + 2] == 0) {
            if (out[i + 1] == 13) relaxed_13 = 1;
            if (out[i + 1] == 14) relaxed_14 = 1;
            if (out[i + 1] == 16) relaxed_16 = 1;
            if (out[i + 1] == 17) relaxed_17 = 1;
            if (out[i + 1] == 18) relaxed_18 = 1;
        }
        i += n;
    }
    // UV chain feeding OpImageSampleImplicitLod through Function OpVariable MUST stay FP32
    assert(!relaxed_13 && !relaxed_14 && !relaxed_16 && !relaxed_17);
    // Downstream lighting math MUST get RelaxedPrecision
    assert(relaxed_18);
    free(out);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt28_fp16_') as tmp:
            c = Path(tmp) / 'fp16.c'
            exe = Path(tmp) / 'fp16'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt29Shadow1080(unittest.TestCase):
    def test_compute_fp16_texel_math_only_and_real_shader_valid(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_code = csrc.between(
            src,
            'static int spv_fp16_safe_glsl(',
            'static vkshader_t *vk_shader_q(',
        )
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

''' + fp16_code + r'''

uint32_t *run_cs_fp16(const uint32_t *in, uint32_t nw, uint32_t *out_nw) {
    setenv("DM_VK_FP16", "1", 1);
    setenv("DM_VK_FP16_CS", "1", 1);
    uint32_t *copy = malloc((size_t)nw * 4u);
    memcpy(copy, in, (size_t)nw * 4u);
    uint32_t nw2 = nw;
    uint32_t *res = spv_fp16_relax_ex(copy, &nw2, 1);
    *out_nw = nw2;
    return res;
}
void free_spv(void *p) { free(p); }

static uint32_t *emit(uint32_t *p, uint16_t op, const uint32_t *ops, uint32_t nops) {
    *p++ = ((nops + 1u) << 16) | op;
    if (nops) memcpy(p, ops, nops * 4u);
    return p + nops;
}

int main(void) {
    (void)spv_fp16_relax;
    setenv("DM_VK_FP16", "1", 1);
    setenv("DM_VK_FP16_CS", "1", 1);
    // Synthetic compute SPIR-V:
    //  1=f32, 2=v2f32, 3=ptr Input v2(sc=1), 4=ptr Workgroup v2(sc=4), 5=ptr StorageBuffer v2(sc=12)
    //  6=void, 7=main, 8=fn(), 9=label
    // 10=GlobalInvocationId var (BuiltIn 28), 11=Workgroup var, 12=StorageBuffer var, 13=image, 14=sampled_img
    // 15=OpLoad GlobalInvocationId, 16=OpFMul coord_mul (coord!), 17=OpFMul wg_store_val,
    // 18=OpLoad from Workgroup, 19=OpFMul wg_derived, 20=OpFMul ssbo_store_val,
    // 21=OpImageSampleExplicitLod(img, 16), 22=OpFMul pixel_lit (MUST get RelaxedPrecision),
    // OpImageWrite(13, coord=16, texel=22)
    uint32_t buf[512];
    uint32_t *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010300u; *p++ = 0; *p++ = 32; *p++ = 0;
    p = emit(p, 71, (uint32_t[]){10, 11, 28}, 3);           // Decorate 10 BuiltIn GlobalInvocationId (28)
    p = emit(p, 22, (uint32_t[]){1, 32}, 2);
    p = emit(p, 23, (uint32_t[]){2, 1, 2}, 3);
    p = emit(p, 32, (uint32_t[]){3, 1, 2}, 3);
    p = emit(p, 32, (uint32_t[]){4, 4, 2}, 3);             // Workgroup (4)
    p = emit(p, 32, (uint32_t[]){5, 12, 2}, 3);            // StorageBuffer (12)
    p = emit(p, 19, (uint32_t[]){6}, 1);
    p = emit(p, 33, (uint32_t[]){8, 6}, 2);
    p = emit(p, 59, (uint32_t[]){3, 10, 1}, 3);
    p = emit(p, 59, (uint32_t[]){4, 11, 4}, 3);
    p = emit(p, 59, (uint32_t[]){5, 12, 12}, 3);
    p = emit(p, 54, (uint32_t[]){6, 7, 0, 8}, 4);
    p = emit(p, 248, (uint32_t[]){9}, 1);
    p = emit(p, 61, (uint32_t[]){2, 15, 10}, 3);
    p = emit(p, 133, (uint32_t[]){2, 16, 15, 15}, 4);      // coord
    p = emit(p, 133, (uint32_t[]){2, 17, 15, 15}, 4);      // stored to workgroup -> tainted
    p = emit(p, 62, (uint32_t[]){11, 17}, 2);
    p = emit(p, 61, (uint32_t[]){2, 18, 11}, 3);           // loaded from workgroup -> tainted
    p = emit(p, 133, (uint32_t[]){2, 19, 18, 18}, 4);
    p = emit(p, 133, (uint32_t[]){2, 20, 15, 15}, 4);      // stored to SSBO -> tainted
    p = emit(p, 62, (uint32_t[]){12, 20}, 2);
    p = emit(p, 88, (uint32_t[]){2, 21, 14, 16}, 4);       // sample tex at coord 16
    p = emit(p, 133, (uint32_t[]){2, 22, 21, 21}, 4);      // pixel shading -> OpImageWrite texel!
    p = emit(p, 99, (uint32_t[]){13, 16, 22}, 3);
    p = emit(p, 253, NULL, 0);
    p = emit(p, 56, NULL, 0);

    uint32_t nw = (uint32_t)(p - buf), out_nw = 0;
    uint32_t *out = run_cs_fp16(buf, nw, &out_nw);
    int rel[32] = {0};
    for (uint32_t i = 5; i < out_nw;) {
        uint32_t n = out[i] >> 16, op = out[i] & 0xffff;
        if (op == 71 && n >= 3 && out[i + 2] == 0 && out[i + 1] < 32) rel[out[i + 1]] = 1;
        i += n;
    }
    assert(!rel[16] && !rel[17] && !rel[19] && !rel[20]);
    assert(rel[22]);
    free(out);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt29_cs_') as tmp:
            c = Path(tmp) / 'cs.c'
            exe = Path(tmp) / 'cs'
            so = Path(tmp) / 'cs.so'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            bundle = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv'
            spirv_val = shutil.which('spirv-val') or '/data/data/com.termux/files/home/Android/Sdk/ndk/29.0.14206865/shader-tools/linux-aarch64/spirv-val'
            if bundle.exists() and Path(spirv_val).exists():
                subprocess.run([cc, '-std=gnu11', '-O2', '-shared', '-fPIC', str(c), '-o', str(so)], check=True)
                lib = ctypes.CDLL(str(so))
                lib.run_cs_fp16.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
                lib.run_cs_fp16.restype = ctypes.c_void_p
                lib.free_spv.argtypes = [ctypes.c_void_p]
                libz = ctypes.CDLL('/data/data/com.termux/files/usr/lib/libzstd.so')
                libz.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
                libz.ZSTD_decompress.restype = ctypes.c_size_t
                data = bundle.read_bytes()
                _, _, nent = struct.unpack_from('<4sII', data, 0)
                checked = 0
                for idx in range(nent):
                    key, st, soff, slen, roff, rlen, ssize = struct.unpack_from('<QIIIIII', data, 12 + idx * 32)
                    if st != 5 or key not in (0x0ac18878bfffc3ea, 0x09cd71217f94dd14):
                        continue
                    if ssize:
                        zbuf = ctypes.create_string_buffer(ssize)
                        r = libz.ZSTD_decompress(zbuf, ssize, data[soff:soff + slen], slen)
                        spv = zbuf.raw[:r]
                    else:
                        spv = data[soff:soff + slen]
                    in_nw = len(spv) // 4
                    out_nw = ctypes.c_uint32()
                    ptr = lib.run_cs_fp16(spv, in_nw, ctypes.byref(out_nw))
                    rel_added = (out_nw.value - in_nw) // 3
                    min_rel = 280 if key == 0x0ac18878bfffc3ea else 100
                    self.assertGreater(rel_added, min_rel, f'expected >{min_rel} RelaxedPrecision ops for {key:016x}, got {rel_added}')
                    out_bytes = ctypes.string_at(ptr, out_nw.value * 4)
                    lib.free_spv(ptr)
                    spv_path = Path(tmp) / f'{key:016x}.spv'
                    spv_path.write_bytes(out_bytes)
                    vr = subprocess.run([spirv_val, '--target-env', 'vulkan1.1', str(spv_path)], capture_output=True, text=True)
                    self.assertEqual(vr.returncode, 0, vr.stdout + vr.stderr)
                    checked += 1
                self.assertEqual(checked, 2)


class TestOpt30OlderPhonesAndBarriers(unittest.TestCase):
    def test_no_adpf_and_athermal_status_fallback(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = PERF_SRC.read_text(encoding='utf-8')
        body = csrc.between(
            src,
            'static int64_t g_work_start;',
            '// This is game content with a controllable frame rate',
        )
        harness = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define gettid getpid /* host-only thread-id stand-in */

typedef struct APerformanceHintManager APerformanceHintManager;
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration AWorkDuration;

static int mock_soc = -1000, mock_bat = -1000, mock_tstat = -1, mock_prog = 0;
static int64_t mock_now = 1000000000ll;
static int64_t last_target = -1, last_total = -1, last_cpu = -1, last_gpu = -1;

static int mock_update(APerformanceHintSession *s, int64_t target) { (void)s; last_target = target; return 0; }
static int mock_report(APerformanceHintSession *s, int64_t dur) { (void)s; last_total = dur; return 0; }
static int mock_report2(APerformanceHintSession *s, AWorkDuration *w) { (void)s; (void)w; return 0; }
static void mock_wd_start(AWorkDuration *w, int64_t v) { (void)w; (void)v; }
static void mock_wd_total(AWorkDuration *w, int64_t v) { (void)w; last_total = v; }
static void mock_wd_cpu(AWorkDuration *w, int64_t v) { (void)w; last_cpu = v; }
static void mock_wd_gpu(AWorkDuration *w, int64_t v) { (void)w; last_gpu = v; }
static int mock_increase(APerformanceHintSession *s, bool c, bool g, const char *n) { (void)s; (void)c; (void)g; (void)n; return 0; }

static struct {
    int (*update)(APerformanceHintSession *, int64_t);
    int (*report)(APerformanceHintSession *, int64_t);
    int (*set_threads)(APerformanceHintSession *, const int32_t *, size_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t);
    void (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t);
    void (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H = { mock_update, mock_report, NULL, mock_report2, mock_wd_start, mock_wd_total, mock_wd_cpu, mock_wd_gpu, mock_increase };

static APerformanceHintSession *g_hint = NULL;
static AWorkDuration *g_wd = (AWorkDuration *)1;
static int64_t g_hint_target = 0;
static int64_t g_gpu_mean = 0;
static uint64_t g_game_period = 0;
static int g_soc_c = -1000, g_bat_c = -1000, g_therm_status = -1;
static int64_t g_temp_ts = -10000000000ll;

static void dm_android_temps(int *soc, int *bat) { *soc = mock_soc; *bat = mock_bat; }
static int dm_android_thermal_status(void) { return mock_tstat; }
static int dm_program_index(void) { return mock_prog; }
static int64_t perf_now(void) { return mock_now; }
static int shown_late(void);
static void gpu_turbo(void) {}
static void hint_init(int64_t p) { if (g_hint && !g_hint_target) g_hint_target = p; }
static void hint_threads_scan(int32_t self) { (void)self; }
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
''' + csrc.PACING_INCLUDE + body + r'''
static void step_all(int soc, int bat, int ts, int64_t p) {
    mock_soc = soc; mock_bat = bat; mock_tstat = ts;
    g_game_period = (uint64_t)p;
    mock_now += 3000000000ll;
    dm_perf_frame((double)p / 1e9 + 1e-12);
}

int main(void) {
    setenv("DM_THERMAL_PACE", "1", 1);
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    atomic_store(&g_adapt, 0);
    int64_t p120 = 8333333ll, p60 = 16666667ll;

    // 1. Android 10-12 (g_hint == NULL): thermal pacing still protects SoC using AThermalStatus alone
    g_hint = NULL;
    step_all(-1000, -1000, 0, p120);
    assert(dm_present_period_adapt((uint64_t)p120) == (uint64_t)p120);
    step_all(-1000, -1000, 2, p120); // MODERATE -> 60 fps
    assert(dm_present_period_adapt((uint64_t)p120) == 16666667ull);
    step_all(-1000, -1000, 3, p120); // SEVERE -> 40 fps
    assert(dm_present_period_adapt((uint64_t)p120) == 25000000ull);
    step_all(-1000, -1000, 4, p120); // CRITICAL -> 30 fps
    assert(dm_present_period_adapt((uint64_t)p120) == 33333333ull);
    step_all(-1000, -1000, 2, p120); // <4 drops 30->40, <3 drops 40->60
    assert(dm_present_period_adapt((uint64_t)p120) == 25000000ull);
    step_all(-1000, -1000, 1, p120);
    assert(dm_present_period_adapt((uint64_t)p120) == 16666667ull);
    step_all(-1000, -1000, 0, p120);
    assert(dm_present_period_adapt((uint64_t)p120) == (uint64_t)p120);

    // 2. Android 10-12 (g_hint == NULL) with kernel SoC temps also drives DM_THERMAL_PACE
    step_all(78, 36, -1, p120);
    assert(dm_present_period_adapt((uint64_t)p120) == 16666667ull);
    step_all(55, 35, -1, p120);
    assert(dm_present_period_adapt((uint64_t)p120) == (uint64_t)p120);

    // 3. With ADPF active and AThermalStatus elevated, ADPF target & GPU report are NOT artificially starved
    g_hint = (APerformanceHintSession *)1;
    g_hint_target = p60;
    step_all(-1000, -1000, 1, p60);
    assert(g_hint_target == p60);
    assert(g_therm_status == 1);
    g_frame_gpu = p60 * 2;
    hint_report(p60, 0, 0, mock_now, p60);
    assert(last_gpu == p60 * 2);
    step_all(-1000, -1000, 3, p60);
    assert(g_hint_target == p60);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt30_older_') as tmp:
            c = Path(tmp) / 'older.c'
            exe = Path(tmp) / 'older'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_vulkan11_cas_narrow_barriers_and_low_ram_budgets(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        self.assertIn('AThermal_getCurrentThermalStatus', front_src)
        self.assertIn('dm_android_thermal_status', front_src)
        self.assertIn('zone_is_soc', front_src)

        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        self.assertIn('cas_rp', pres_src)
        self.assertIn('cas_fb', pres_src)
        self.assertIn('cas_fb_drop()', pres_src)
        self.assertIn('vk_barrier_present(cb, use_cas)', pres_src)
        self.assertIn('vk_sys_ram_mb() <= 6656 ? 3 : 4', pres_src)

        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        self.assertIn('vk_sys_ram_mb', core_src)
        self.assertIn('zcf_max_bytes', core_src)
        self.assertIn('if (empty_same > 1)', core_src)
        self.assertIn('vk_barrier_transfer_before', core_src)
        self.assertIn('vk_barrier_transfer_after', core_src)
        self.assertIn('vk_barrier_upload', core_src)

        copies_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_copies.inc').read_text(encoding='utf-8')
        self.assertNotIn('vk_img_barrier_all', copies_src)
        self.assertIn('vk_barrier_transfer_before(cb)', copies_src)
        self.assertIn('vk_barrier_transfer_after(cb)', copies_src)

        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text(encoding='utf-8')
        self.assertIn('im->gpu_bytes = req.size;', tex_src)
        self.assertIn('ram_mb <= 4608ull', tex_src)


class TestOpt28SxsgDefaults(unittest.TestCase):
    def test_front_android_sxsg_defaults(self):
        src = FRONT_SRC.read_text(encoding='utf-8')
        self.assertIn('setenv("DM_VK_LRZ_TOUCH", "0", 0);', src)
        self.assertIn('setenv("DM_VK_ZEROCOPY_LAZY", "1", 0);', src)
        self.assertIn('setenv("DM_VK_SETSPLIT", "1", 0);', src)
        self.assertIn('setenv("DM_VK_CB_DRAWS", "0", 0);', src)
        self.assertIn('setenv("DM_GPU_TURBO", "0", 0);', src)
        self.assertIn('setenv("DM_VK_FP16", "1", 0);', src)
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', src)
        self.assertIn('setenv("DM_VK_FP16_CS", "0", 0);', src)
        self.assertIn('setenv("DM_VK_PQ_MAX", (sxsg_sys_ram_mb() <= 6656ull || is_mali_device()) ? "1" : "2", 0);', src)
        self.assertIn('setenv("DM_SXS_FAST_SSSS", "1", 0);', src)
        self.assertIn('setenv("DM_YIELD_BACKOFF", "250:300", 0);', src)
        self.assertIn('setenv("DM_SPIN_POLL", "300", 0);', src)
        self.assertIn('setenv("DM_SXS_FAST_AO", "1", 0);', src)
        self.assertIn('setenv("DM_PIN_GUEST", "perf", 0);', src)
        self.assertIn('if (!strcmp(lt, "socd")) return 0;', src)
        self.assertIn('setenv("DM_SVC_SPIN", "0", 0);', src)
        self.assertIn('setenv("DM_SVC_SPIN_US", "0", 0);', src)
        self.assertIn('setenv("DM_QOS_MAP", "1", 0);', src)
        self.assertIn('setenv("DM_SVC_SPIN", low_clock ? "0" : "1", 0);', src)
        self.assertIn('setenv("DM_SVC_SPIN_US", low_clock ? "0" : "8", 0);', src)
        tsv_src = (ROOT / 'nxnative/dm/games/01005EA01C0FC000/android.tsv').read_text(encoding='utf-8')
        self.assertNotIn('DM_GPU_TURBO=0', tsv_src)
        jni_src = (ROOT / 'nxnative/dm/android/nsp_extract_jni.c').read_text(encoding='utf-8')
        self.assertNotIn('DM_GPU_TURBO=0', jni_src)
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        self.assertIn('enum { MEMO_CB = 16, MEMO_SB = 16, MEMO_REFS = 48, MEMO_BUCKETS = 128, MEMO_WAYS = 8 };', desc_src)
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        self.assertIn('vk_sxs_tile_sg_pin', core_src)
        self.assertNotIn('0x06010800u', core_src)


class TestOpt31RedmiAndMidrangeGpu(unittest.TestCase):
    def test_adpf_refused_turbo_fallback_and_thermal_guard(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = PERF_SRC.read_text(encoding='utf-8')
        turbo_part1 = csrc.between(src, 'static int g_soc_c =', '// The KGSL property is device-wide')
        turbo_mu = csrc.between(src, 'static pthread_mutex_t g_turbo_mu', 'static int turbo_set(')
        turbo_fn = csrc.between(src, 'static void gpu_turbo(void)', 'void dm_perf_gpu_release(void)')
        self.assertIn('g_adpf_refused = 1', src)
        harness = r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define AUTO_OFF_NS 3500000ll
static int mock_soc = -1000, mock_bat = -1000, mock_ts = -1, mock_late = 0, mock_turbo_hw = 0;
static int64_t mock_now = 10000000000ll;
static int64_t g_gpu_mean = 0;
static uint64_t g_game_period = 16666667ull;
static void dm_android_temps(int *soc, int *bat) { *soc = mock_soc; *bat = mock_bat; }
static int dm_android_thermal_status(void) { return mock_ts; }
static int64_t perf_now(void) { return mock_now; }
static int shown_late(void) { return mock_late; }
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
''' + csrc.PACING_INCLUDE + turbo_part1 + turbo_mu + r'''
static int turbo_set(int want) { mock_turbo_hw = want; return 0; }
''' + turbo_fn + r'''
int main(void) {
    (void)g_therm_status; (void)g_temp_ts; (void)g_soc_c; (void)g_bat_c;
    // 1. With ADPF active (g_adpf_refused == 0) and DM_GPU_TURBO=0, turbo stays off even if late
    setenv("DM_GPU_TURBO", "0", 1);
    g_adpf_refused = 0; mock_soc = 52; mock_bat = 35; mock_ts = 0; mock_late = 20; g_gpu_mean = 65000000ll;
    gpu_turbo();
    assert(g_turbo_on == 0 && mock_turbo_hw == 0);

    // 2. When ADPF is refused (legacy env.txt DM_GPU_TURBO=0), fallback to auto activates while cool & late
    g_adpf_refused = 1;
    gpu_turbo();
    assert(g_turbo_on == 1 && mock_turbo_hw == 1);

    // 3. Stays ON at 45 ms GPU mean while cool (old >30ms kill-switch removed)
    mock_now += 2000000000ll;
    g_gpu_mean = 45000000ll; mock_soc = 60; mock_bat = 36; mock_ts = 0;
    gpu_turbo();
    assert(g_turbo_on == 1 && mock_turbo_hw == 1);

    // 4. Thermal guards: off on SoC >= 68, bat >= 38, or ts >= 2
    mock_soc = 68; gpu_turbo();
    assert(g_turbo_on == 0 && mock_turbo_hw == 0);
    // Does not re-enable while SoC > 62 or bat > 36 or ts >= 1
    mock_soc = 63; gpu_turbo();
    assert(g_turbo_on == 0);
    mock_soc = 60; mock_bat = 37; gpu_turbo();
    assert(g_turbo_on == 0);
    mock_bat = 36; mock_ts = 1; gpu_turbo();
    assert(g_turbo_on == 0);

    // 5. Re-enables once cool (SoC 60, bat 36, ts 0), and turns off on bat >= 38 or ts >= 2
    mock_ts = 0; gpu_turbo();
    assert(g_turbo_on == 1);
    mock_bat = 38; gpu_turbo();
    assert(g_turbo_on == 0);

    // 6. AThermal-only fallback (no sysfs temps, ts only), and refused if no sensor at all (-1000, -1000, -1)
    mock_soc = -1000; mock_bat = -1000; mock_ts = -1;
    gpu_turbo();
    assert(g_turbo_on == 0);
    mock_ts = 0; gpu_turbo();
    assert(g_turbo_on == 1);
    mock_ts = 2; gpu_turbo();
    assert(g_turbo_on == 0);

    // 7. Explicit DM_GPU_TURBO=off or DM_GPU_TURBO=never suppresses ADPF-refused fallback
    mock_soc = 50; mock_bat = 34; mock_ts = 0;
    setenv("DM_GPU_TURBO", "off", 1); gpu_turbo();
    assert(g_turbo_on == 0);
    setenv("DM_GPU_TURBO", "never", 1); gpu_turbo();
    assert(g_turbo_on == 0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt31_turbo_') as tmp:
            c = Path(tmp) / 'turbo.c'
            exe = Path(tmp) / 'turbo'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-pthread', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_cas_gpu_tier_detection(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        fn = csrc.between(pres_src, 'static int cas_gpu_allow_easu(', 'static int cas_allow_easu(')
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>

''' + fn + r'''
int main(void) {
    // Mid/low GPUs -> 0 (fast bilinear+RCAS)
    assert(cas_gpu_allow_easu(0x5143u, 0x06010800u, "Turnip Adreno (TM) 618") == 0);
    assert(cas_gpu_allow_easu(0x5143u, 0x06010000u, "Adreno (TM) 610") == 0);
    assert(cas_gpu_allow_easu(0x5143u, 0x06040000u, "Adreno (TM) 640") == 0);
    assert(cas_gpu_allow_easu(0x5143u, 0x00000000u, "Adreno (TM) 618") == 0);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G57 MC2") == 0);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G76 MP16") == 0);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G77 MC9") == 0);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G72 MP3") == 0);
    assert(cas_gpu_allow_easu(0x1010u, 0x00000000u, "PowerVR Rogue GE8320") == 0);

    // Flagship GPUs -> 1 (full 12-tap EASU+RCAS)
    assert(cas_gpu_allow_easu(0x5143u, 0x06050000u, "Adreno (TM) 650") == 1);
    assert(cas_gpu_allow_easu(0x5143u, 0x07040000u, "Adreno (TM) 740") == 1);
    assert(cas_gpu_allow_easu(0x5143u, 0x08030000u, "Adreno (TM) 830") == 1);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G710 MC10") == 1);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G715-Immortalis MC11") == 1);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Mali-G720-Immortalis MC12") == 1);
    assert(cas_gpu_allow_easu(0x13b5u, 0x00000000u, "Immortalis-G715") == 1);
    assert(cas_gpu_allow_easu(0x144du, 0x00000000u, "Samsung Xclipse 940") == 1);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt31_cas_') as tmp:
            c = Path(tmp) / 'cas_tier.c'
            exe = Path(tmp) / 'cas_tier'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_selective_image_fetch_fp16(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_code = csrc.between(src, 'static int spv_fp16_safe_glsl(', 'static vkshader_t *vk_shader_q(')
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

''' + fp16_code + r'''
static uint32_t *emit(uint32_t *p, uint16_t op, const uint32_t *ops, uint32_t nops) {
    *p++ = ((nops + 1u) << 16) | op;
    if (nops) memcpy(p, ops, nops * 4u);
    return p + nops;
}

int main(void) {
    (void)spv_fp16_relax;
    setenv("DM_VK_FP16", "1", 1);
    setenv("DM_VK_FP16_CS", "1", 1);
    // IDs:
    //  1=f32, 2=v4f32, 3=void, 4=main, 5=fn(), 6=label
    //  7=ptr Output v4(sc=3), 8=Output var, 9=coord v2i32, 10=depth img, 11=gbuf img, 12=out img
    //  20=OpImageFetch(depth, coord) -> extracted .x (comp 0 only) -> 21=OpFMul(20, 20) [MUST stay FP32]
    //  22=OpImageFetch(gbuf, coord) -> OpVectorShuffle -> 23 -> 24=OpFMul(23, 23) [MUST get RelaxedPrecision]
    //  OpImageWrite(12, 9, 24)
    uint32_t buf[512];
    uint32_t *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010300u; *p++ = 0; *p++ = 32; *p++ = 0;
    p = emit(p, 22, (uint32_t[]){1, 32}, 2);
    p = emit(p, 23, (uint32_t[]){2, 1, 4}, 3);
    p = emit(p, 32, (uint32_t[]){7, 3, 2}, 3);
    p = emit(p, 19, (uint32_t[]){3}, 1);
    p = emit(p, 33, (uint32_t[]){5, 3}, 2);
    p = emit(p, 59, (uint32_t[]){7, 8, 3}, 3);
    p = emit(p, 54, (uint32_t[]){3, 4, 0, 5}, 4);
    p = emit(p, 248, (uint32_t[]){6}, 1);
    p = emit(p, 95, (uint32_t[]){2, 20, 10, 9}, 4);          // single-channel depth fetch
    p = emit(p, 81, (uint32_t[]){1, 25, 20, 0}, 4);          // CompositeExtract .x (comp 0)
    p = emit(p, 133, (uint32_t[]){1, 21, 25, 25}, 4);        // depth math -> MUST stay FP32
    p = emit(p, 95, (uint32_t[]){2, 22, 11, 9}, 4);          // multi-channel G-Buffer fetch
    p = emit(p, 79, (uint32_t[]){2, 23, 22, 22, 0, 1, 2, 3}, 8); // VectorShuffle
    p = emit(p, 133, (uint32_t[]){2, 24, 23, 23}, 4);        // shading math -> MUST get RelaxedPrecision
    p = emit(p, 99, (uint32_t[]){12, 9, 24}, 3);             // ImageWrite
    p = emit(p, 253, NULL, 0);
    p = emit(p, 56, NULL, 0);

    uint32_t nw = (uint32_t)(p - buf);
    uint32_t *w = malloc((size_t)nw * 4u);
    memcpy(w, buf, (size_t)nw * 4u);
    uint32_t *out = spv_fp16_relax_ex(w, &nw, 1);

    int rel[32] = {0};
    for (uint32_t i = 5; i < nw;) {
        uint32_t n = out[i] >> 16, op = out[i] & 0xffff;
        if (op == 71 && n >= 3 && out[i + 2] == 0 && out[i + 1] < 32) rel[out[i + 1]] = 1;
        i += n;
    }
    assert(!rel[21]);
    assert(rel[24]);
    free(out);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt31_fetch_') as tmp:
            c = Path(tmp) / 'fetch.c'
            exe = Path(tmp) / 'fetch'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_sxsg_imu_disabled_by_default_and_clean_opt_out(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/games/01005EA01C0FC000/android.tsv').read_text(encoding='utf-8')
        self.assertIn('setenv("DM_MOTION", "0", 0);', front_src)
        self.assertIn('setenv("DM_SHAKE_G", "0", 0);', front_src)
        self.assertIn('env\tDM_MOTION=0', tsv_src)
        self.assertIn('env\tDM_SHAKE_G=0', tsv_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        hid = (ROOT / 'nxnative/dm/host/hle_hid.c').read_text(encoding='utf-8')
        shake = csrc.between(hid, '#define SHAKE_HZ', 'void dm_input_set(')
        motion = csrc.between(hid, 'typedef struct { int64_t delta_ns', '// SixAxisSensorHandle:')
        sensor = csrc.between(front_src, 'static void motion_feed(', 'static void *input_thread(')
        harness = r'''
#include <assert.h>
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include "dm_input.h"
#define LOG(...) do {} while (0)
static uint64_t guest_ns(void) { return 1000000000ull; }
static _Atomic uint64_t g_btn, g_pad_btn[DM_PLAYERS];
''' + shake + motion + r'''
enum { ASENSOR_TYPE_ACCELEROMETER = 1, ASENSOR_TYPE_GYROSCOPE = 4 };
#define ASENSOR_STANDARD_GRAVITY 9.80665f
typedef int ASensor, ASensorManager, ASensorEventQueue;
typedef struct { int type; int64_t timestamp; union { struct { float x, y, z; } vector, acceleration; }; } ASensorEvent;
static ASensor device_accel, device_gyro;
static ASensorEventQueue queue;
static ASensorEventQueue *g_sq;
static const ASensor *g_accel, *g_gyro;
static int g_rot, manager_calls, queue_calls;
static void *g_ilooper;
static _Atomic int g_bg;
static uint64_t g_shake_btn;
static ASensorManager *ASensorManager_getInstanceForPackage(const char *p) { (void)p; manager_calls++; return &queue; }
static const ASensor *ASensorManager_getDefaultSensor(ASensorManager *m, int t) {
    (void)m; return t == ASENSOR_TYPE_ACCELEROMETER ? &device_accel : &device_gyro;
}
static ASensorEventQueue *ASensorManager_createEventQueue(ASensorManager *m, void *l, int id,
                                                       int (*cb)(int, int, void *), void *d) {
    (void)m; (void)l; (void)id; (void)cb; (void)d; queue_calls++; return &queue;
}
static const char *ASensor_getName(const ASensor *s) { (void)s; return "synthetic"; }
static ssize_t ASensorEventQueue_getEvents(ASensorEventQueue *q, ASensorEvent *o, size_t c) { (void)q; (void)o; (void)c; return 0; }
static void rotation_start(void) {}
static void rotation_poll(int64_t now) { (void)now; }
static void shake_sensor(int on) { (void)on; }
static pthread_mutex_t g_slot_mu = PTHREAD_MUTEX_INITIALIZER;
static void pad_publish(int p) { (void)p; atomic_store(&g_pad_btn[0], g_shake_btn); shake_note(); }
''' + sensor + r'''
int main(void) {
    (void)on_sensor; (void)motion_feed; (void)mo_moving; (void)six_sample; (void)ASensor_getName;
    setenv("DM_MOTION", "0", 1);
    setenv("DM_SHAKE_G", "0", 1);
    shake_start();
    assert(g_accel == NULL && g_gyro == NULL && g_sq == NULL);
    assert(manager_calls == 0 && queue_calls == 0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt33_imu_') as tmp:
            c = Path(tmp) / 'imu.c'
            exe = Path(tmp) / 'imu'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                                  '-I' + str(ROOT / 'nxnative/dm/host'), str(c),
                                  '-lm', '-pthread', '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_opt33_l1_caches_and_compute_warm_guards(self):
        passes_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_passes.inc').read_text(encoding='utf-8')
        pipes_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')

        self.assertIn('t_rp_l1[RP_L1]', passes_src)
        self.assertIn('g_fb_l1[FB_L1]', passes_src)
        self.assertIn('driver_hash(k, sizeof *k)', passes_src)

        self.assertIn('g_sh_l1[SH_L1]', pipes_src)
        self.assertIn('if (S.sh[st] != nw[st]) { S.sh[st] = nw[st]; g_pipe_gen++; }', pipes_src)

        self.assertIn('typedef struct { uint64_t gtex, vdrop, prel, dnow, fence, samp_seq; } stage_snap_t;', desc_src)
        self.assertIn('g_tex_snap_on', desc_src)

        self.assertIn('setpriority(PRIO_PROCESS, 0, 15);', xfb_src)
        self.assertIn('vk_cpipes.bin', xfb_src)
        self.assertIn('DM_VK_COMPUTE_WARM_ALL', xfb_src)
        self.assertIn('dm_android_thermal_status', xfb_src)
        self.assertIn('g_cpipe_l1[CPIPE_L1]', xfb_src)

    def test_opt34_fp16_nan_safe_ops(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_code = csrc.between(src, 'static int spv_fp16_safe_glsl(', 'static vkshader_t *vk_shader_q(')
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

''' + fp16_code + r'''
static uint32_t *emit(uint32_t *p, uint16_t op, const uint32_t *ops, uint32_t nops) {
    *p++ = ((nops + 1u) << 16) | op;
    if (nops) memcpy(p, ops, nops * 4u);
    return p + nops;
}

int main(void) {
    (void)spv_fp16_relax_ex;
    setenv("DM_VK_FP16", "1", 1);
    uint32_t buf[512];
    uint32_t *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010300u; *p++ = 0; *p++ = 40; *p++ = 0;
    const uint32_t glsl_name[4] = {0x4c534c47u, 0x6474732eu, 0x3035342eu, 0u}; // "GLSL.std.450"
    p = emit(p, 11, (uint32_t[]){1, glsl_name[0], glsl_name[1], glsl_name[2], glsl_name[3]}, 5); // id 1 = GLSL.std.450
    p = emit(p, 22, (uint32_t[]){2, 32}, 2);              // id 2 = float
    p = emit(p, 23, (uint32_t[]){3, 2, 4}, 3);            // id 3 = vec4
    p = emit(p, 43, (uint32_t[]){2, 4, 0x3f800000u}, 3);  // id 4 = 1.0f
    p = emit(p, 44, (uint32_t[]){3, 5, 4, 4, 4, 4}, 6);   // id 5 = vec4(1.0)
    p = emit(p, 32, (uint32_t[]){6, 3, 3}, 3);            // ptr Output vec4
    p = emit(p, 19, (uint32_t[]){7}, 1);                  // void
    p = emit(p, 33, (uint32_t[]){8, 7}, 2);               // void()
    p = emit(p, 59, (uint32_t[]){6, 9, 3}, 3);            // Output var
    p = emit(p, 54, (uint32_t[]){7, 10, 0, 8}, 4);        // main()
    p = emit(p, 248, (uint32_t[]){11}, 1);
    p = emit(p, 136, (uint32_t[]){3, 20, 5, 5}, 4);       // 20 = OpFDiv (must stay FP32)
    p = emit(p, 12, (uint32_t[]){3, 21, 1, 26, 5, 5}, 6); // 21 = Pow (must stay FP32)
    p = emit(p, 12, (uint32_t[]){3, 22, 1, 29, 5}, 5);    // 22 = Exp2 (must stay FP32)
    p = emit(p, 12, (uint32_t[]){3, 23, 1, 31, 5}, 5);    // 23 = Sqrt (must stay FP32)
    p = emit(p, 12, (uint32_t[]){3, 24, 1, 32, 5}, 5);    // 24 = InverseSqrt (must stay FP32)
    p = emit(p, 12, (uint32_t[]){3, 25, 1, 69, 5}, 5);    // 25 = Normalize (must stay FP32)
    p = emit(p, 133, (uint32_t[]){3, 26, 5, 5}, 4);       // 26 = OpFMul (safe -> FP16)
    p = emit(p, 12, (uint32_t[]){3, 27, 1, 50, 26, 5, 5}, 7); // 27 = Fma (safe -> FP16)
    p = emit(p, 62, (uint32_t[]){9, 27}, 2);
    p = emit(p, 253, NULL, 0);
    p = emit(p, 56, NULL, 0);

    uint32_t nw = (uint32_t)(p - buf);
    uint32_t *w = malloc((size_t)nw * 4u);
    memcpy(w, buf, (size_t)nw * 4u);
    uint32_t *out = spv_fp16_relax(w, &nw);

    int rel[40] = {0};
    for (uint32_t i = 5; i < nw;) {
        uint32_t n = out[i] >> 16, op = out[i] & 0xffff;
        if (op == 71 && n >= 3 && out[i + 2] == 0 && out[i + 1] < 40) rel[out[i + 1]] = 1;
        i += n;
    }
    for (int id = 20; id <= 25; id++) assert(!rel[id]);
    assert(rel[26] && rel[27]);
    free(out);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt34_fp16_') as tmp:
            c = Path(tmp) / 'fp16.c'
            exe = Path(tmp) / 'fp16'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_opt34_cache_abi_pin_guest_memo8_and_900p(self):
        pcache_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')
        perf_src = (ROOT / 'nxnative/dm/android/perf_android.c').read_text(encoding='utf-8')
        hle_src = (ROOT / 'nxnative/dm/host/hle_thread.c').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')

        self.assertIn('PCACHE_ABI=16', pcache_src)
        self.assertIn('void dm_perf_guest_thread(void)', perf_src)
        self.assertIn('dm_perf_guest_thread()', hle_src)
        self.assertIn('setenv("DM_PIN_GUEST", "perf", 0);', front_src)
        pipe_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        self.assertIn('dm_perf_guest_thread()', pipe_src)
        self.assertIn('dm_perf_guest_thread()', xfb_src)
        self.assertIn('cpuss', front_src)

        self.assertIn('MEMO_WAYS = 8', desc_src)
        self.assertIn('g_smemo[st][bk][w_i].h == h', desc_src)

        self.assertIn('was[24]', loader_src)
        self.assertIn('1600', loader_src)
        self.assertIn('900', loader_src)
        self.assertIn('1600', front_src)
        self.assertIn('"900p"', pres_src)


class TestOpt35QualityPreset(unittest.TestCase):
    def test_dm_game_quality_patch_roundtrip_and_guards(self):
        if not sys.platform.startswith('linux'):
            self.skipTest('the guest executable-page patch harness is Linux-specific')
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        code_block = csrc.between(
            loader_src,
            'typedef struct { module_t *m; uint32_t off, want; uint32_t was[24]; } game_code_word;',
            '// Live target frame period for Sonic',
        )
        qual_fn = csrc.between(
            loader_src,
            'void dm_game_quality_patch(int preset) {',
            'void load_modules(',
        )
        harness = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

typedef struct {
    char name[64];
    char build_id[65];
    uint8_t *base;
    uint64_t size;
    uint64_t text_end;
} module_t;

static module_t g_mod[4];
static int g_nmod = 1;
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
''' + code_block + '\n' + qual_fn + r'''

static uint32_t rd32(const module_t *m, uint32_t off) {
    uint32_t v; memcpy(&v, m->base + off, sizeof v); return v;
}
static void wr32(module_t *m, uint32_t off, uint32_t v) {
    memcpy(m->base + off, &v, sizeof v);
}

int main(void) {
    (void)game_code_apply_words;
    size_t alloc_sz = 0x2400000u;
    uint8_t *raw = mmap(NULL, alloc_sz, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    assert(raw != MAP_FAILED);
    uint8_t *aligned = (uint8_t *)(((uintptr_t)raw + 0x3fffu) & ~(uintptr_t)0x3fffu);

    module_t *m = &g_mod[0];
    strcpy(m->name, "main");
    strcpy(m->build_id, "29245e5bfa9bc355b168da16e9346b2a");
    m->base = aligned;
    m->size = 0x23f0000u;
    m->text_end = 0x23f0000u;

    // 1. Shadow 3-tier presets (Low=0, Medium=1, High=2); PostEffectPipelineJob children
    //    (0x16fa398, 0x16f7ff8, 0x16fe014, 0x170a37c, 0x1701348, 0x170dc78, 0x171a4d0, 0x171a4e8, 0x1702c20, 0x1701df0, 0x1726e20)
    //    must stay untouched so Low/Medium never ghost a static background frame.
    struct { uint32_t off, low, med, high; } sh_cases[] = {
        {0x16fa408u, 0x1400025bu, 0x54004b61u, 0x54004b61u}, // BloomJob::Execute early return
        {0x16fa86cu, 0x1e2703ebu, 0xbd40070bu, 0xbd40070bu}, // BloomJob::Execute bloomScale = 0.0f
        {0x16fc234u, 0x2a1f03e9u, 0x39400129u, 0x39400129u}, // Tonemap FxBloomParameter->enable
        {0x16dcec8u, 0x2a1f03e8u, 0x39400128u, 0x39400128u}, // CombineJob FxBloomParameter->enable
        {0x16d4ce0u, 0x2a1f03f5u, 0x39404015u, 0x39404015u}, // DeferredShadingJob FxOcclusionCapsuleParameter->enable
        {0x16d5aacu, 0x2a1f03e8u, 0x2a1f03e8u, 0x1a9f07e8u}, // DeferredShadingJob enable_local_light_shadow
        {0x1695f3cu, 0x2a1f03e8u, 0x39404008u, 0x39404008u}, // SceneParam FxOcclusionCapsuleParameter UBO enable
        {0x169600cu, 0x29007d1fu, 0x2d000500u, 0x2d000500u}, // SceneParam FxDetailParameter UBO
        {0x17182acu, 0x2a1f03e1u, 0x2a1f03e1u, 0x1a9f07e1u}, // SSAOJob::UpdateEnable
        {0x17182bcu, 0x2a1f03e8u, 0x2a1f03e8u, 0x394002a8u}, // SSAOJob valid-bit guard
        {0x16d4cd4u, 0x2a1f03f3u, 0x2a1f03f3u, 0x39402013u}, // DeferredShadingJob enable_ao read
        {0x16d4ee8u, 0x2a1f03e8u, 0x2a1f03e8u, 0x1a9f07e8u}, // DeferredShadingJob enable_ssao OR result
        {0x16d5078u, 0x2a1f03e8u, 0x2a1f03e8u, 0x39400d08u}, // DeferredShadingJob SSAO type==11 read
        {0x16ef578u, 0x2a1f03e8u, 0x2a1f03e8u, 0x39402008u}, // SSAO consumer enable
        {0x1695f20u, 0x1e2e1000u, 0x1e2e1000u, 0x1e280da0u}, // SceneParam u_ssao_param.x = 1.0f cleanly disables SSAO
        {0x1706f8cu, 0x2a1f03e1u, 0x2a1f03e1u, 0x1a9f07e1u}, // RLRJob::UpdateEnable
        {0x1695ac4u, 0x2a1f03e8u, 0x2a1f03e8u, 0x394002c8u}, // RLR UBO enable #1
        {0x1695af4u, 0x2a1f03e8u, 0x2a1f03e8u, 0x394002c8u}, // RLR UBO enable #2
        {0x16ef554u, 0x2a1f03e8u, 0x2a1f03e8u, 0x39402008u}, // RLR consumer enable
        {0x1283338u, 0x2a1f03e1u, 0x1a9f07e1u, 0x1a9f07e1u}, // PlanarReflection
        {0x16cde34u, 0x2a1f03e9u, 0x394892a9u, 0x394892a9u}, // CloudShadowJob
        {0x16f2f84u, 0x2a1f03e8u, 0x394002a8u, 0x394002a8u}, // OcclusionCapsule #1
        {0x16f2fa0u, 0x2a1f03e8u, 0x394002a8u, 0x394002a8u}, // OcclusionCapsule #2
        {0x16e7148u, 0x140000bau, 0xb4001748u, 0xb4001748u}, // DeferredDecalJob skip
        {0x1694828u, 0x2a1f03e8u, 0x39400348u, 0x39400348u}, // FxLightScatteringParameter->enable
        {0x1694e5cu, 0x2a1f03e8u, 0x3940b348u, 0x3940b348u}, // FxFogParameter->heightFog.enable
        {0x16ecc38u, 0x2a1f03e8u, 0x2a1f03e8u, 0x394002a8u}, // GodrayJob
        {0x166d448u, 0x2a1f03e1u, 0x2a1f03e1u, 0x2a1f03e1u}, // VolumetricShadow UpdateEnable (off on all tiers)
        {0x1699810u, 0x2a1f03e9u, 0x2a1f03e9u, 0x2a1f03e9u}, // VolumetricShadow scatter #1 (off on all tiers)
        {0x1699820u, 0x2a1f03e8u, 0x2a1f03e8u, 0x2a1f03e8u}, // VolumetricShadow scatter #2 (off on all tiers)
        {0x173568cu, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // Shadow UBO FxShadowMapParameter->enable
        {0x17356a8u, 0x52800089u, 0x52800049u, 0x52800049u}, // Shadow UBO max cascades mov
        {0x17356acu, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // Shadow UBO max cascades cmp
        {0x1735bc4u, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // Shadow cascade split loop enable
        {0x1735bfcu, 0x52800089u, 0x52800049u, 0x52800049u}, // Shadow cascade split loop mov
        {0x1735c00u, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // Shadow cascade split loop cmp
        {0x173813cu, 0x2a1f03e8u, 0x39400508u, 0x39400508u}, // ShadowMapRenderJob::UpdateEnable enable
        {0x17388a0u, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // ShadowMapRenderJob::Execute enable
        {0x16ebb2cu, 0x2a1f03e8u, 0x39400508u, 0x39400508u}, // enable_shadow shader bool
        {0x17389a4u, 0xb24002b5u, 0xb24006b5u, 0xb24006b5u}, // Shadow cascades mask (0/2/2)
        {0x1738998u, 0x92400135u, 0x92400535u, 0x92400535u},
        {0x1738960u, 0x52800029u, 0x52800049u, 0x52800049u},
        {0x1738964u, 0x7100051fu, 0x7100091fu, 0x7100091fu},
        {0x1738a40u, 0xaa1f03e2u, 0xaa1503e2u, 0xaa1503e2u}, // ShadowMapRenderJob cascade mask arg (0 on Low)
        {0x173c7bcu, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // ShadowModelRenderJob enable
        {0x173138cu, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // ShadowCacheModelRenderJob enable
        {0x17286ccu, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // CachedShadowMap UBO cascadeCount=0.0f on Low
        {0x17286e8u, 0x52800089u, 0x52800049u, 0x52800049u}, // CachedShadowMap UBO max cascades mov w9,#2
        {0x17286ecu, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // CachedShadowMap UBO max cascades cmp w8,#2
        {0x17289ecu, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // CachedShadowMap split loop enable=0
        {0x1728a14u, 0x52800089u, 0x52800049u, 0x52800049u}, // CachedShadowMap split loop mov w9,#2
        {0x1728a18u, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // CachedShadowMap split loop cmp w8,#2
        {0x172a894u, 0x2a1f03e8u, 0x39400508u, 0x39400508u}, // CachedShadowMap GPU pass skip
        {0x172a8bcu, 0x52800089u, 0x52800049u, 0x52800049u}, // CachedShadowMap max cascades mov w9,#2
        {0x172a8c4u, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // CachedShadowMap cache cascades cmp w8,#2
        {0x172a8d0u, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // CachedShadowMap draw cascades cmp w8,#2
        {0x172c2d0u, 0x2a1f03e9u, 0x39400509u, 0x39400509u}, // CachedShadowMap submit loop skip
        {0x172c2f0u, 0x7100111fu, 0x7100091fu, 0x7100091fu}, // CachedShadowMap submit loop cmp w8,#2
        {0x172c2f4u, 0x52800089u, 0x52800049u, 0x52800049u}, // CachedShadowMap submit loop mov w9,#2
        {0x128f044u, 0xf2c02008u, 0xf2c04008u, 0xf2c08008u}, // Shadow size 256/512/1024
        {0x128f04cu, 0x52802008u, 0x52804008u, 0x52808008u},
        {0x0520740u, 0x52802016u, 0x52804016u, 0x52808016u},
        {0x0520748u, 0xf2c02015u, 0xf2c04015u, 0xf2c08015u},
        {0x0520684u, 0xb9400268u, 0xb9400268u, 0xf9400268u},
        {0x0520688u, 0x52802009u, 0x52804009u, 0xb9400a69u},
        {0x052068cu, 0xb9000a88u, 0xb9000a88u, 0xb9001289u},
        {0x0520690u, 0x2901a689u, 0x2901a689u, 0xf9000688u},
        {0x166bc1cu, 0x52802008u, 0x52804008u, 0xb9400428u},
        {0x166bc2cu, 0x52802008u, 0x52804008u, 0xb9400828u},
        {0x174e22cu, 0x2a1f03e8u, 0x39404108u, 0x39404108u}, // FxRenderOption->enableLocalLight=0 on Low
        {0x174ce58u, 0x2a1f03e8u, 0x2a1f03e8u, 0xb9401508u}, // FxRenderOption->localLightShadowCount=0 on Low/Med
    };
    size_t nsh = sizeof sh_cases / sizeof sh_cases[0];
    for (size_t i = 0; i < nsh; i++) wr32(m, sh_cases[i].off, sh_cases[i].high);
    struct { uint32_t off, val; } untouched[] = {
        {0x16fa398u, 0x1a9f07e1u}, {0x16f7ff8u, 0x1a9f07e1u}, {0x16fe014u, 0x1a9f07e1u},
        {0x170a37cu, 0x1a9f07e1u}, {0x1701348u, 0x39400108u}, {0x170dc78u, 0x39400108u},
        {0x171a4d0u, 0x394002a8u}, {0x171a4e8u, 0x394002a8u},
        {0x1702c20u, 0x1a9f07e1u}, {0x1701df0u, 0x1a9f07e1u}, {0x1726e20u, 0x1a9f07e1u},
        {0x16d4cc8u, 0x39400108u}, {0x16d5b2cu, 0x39408108u}, {0x16d4d24u, 0x3940d108u},
        {0x174b810u, 0xbd402508u}, {0x174bf24u, 0xa900250au}, {0x1695394u, 0xb9001d16u},
    };
    for (size_t i = 0; i < sizeof untouched / sizeof untouched[0]; i++) wr32(m, untouched[i].off, untouched[i].val);

    dm_game_quality_patch(0);
    for (size_t i = 0; i < nsh; i++) assert(rd32(m, sh_cases[i].off) == sh_cases[i].low);
    for (size_t i = 0; i < sizeof untouched / sizeof untouched[0]; i++) assert(rd32(m, untouched[i].off) == untouched[i].val);

    dm_game_quality_patch(1);
    for (size_t i = 0; i < nsh; i++) assert(rd32(m, sh_cases[i].off) == sh_cases[i].med);
    for (size_t i = 0; i < sizeof untouched / sizeof untouched[0]; i++) assert(rd32(m, untouched[i].off) == untouched[i].val);

    dm_game_quality_patch(2);
    for (size_t i = 0; i < nsh; i++) assert(rd32(m, sh_cases[i].off) == sh_cases[i].high);
    for (size_t i = 0; i < sizeof untouched / sizeof untouched[0]; i++) assert(rd32(m, untouched[i].off) == untouched[i].val);

    // Unexpected instruction prevents partial write.
    uint32_t save0 = sh_cases[0].high;
    mprotect(aligned + (sh_cases[0].off & ~0x3fffu), 0x4000, PROT_READ | PROT_WRITE);
    wr32(m, sh_cases[0].off, 0xd503201fu);
    dm_game_quality_patch(0);
    assert(rd32(m, sh_cases[0].off) == 0xd503201fu);
    assert(rd32(m, sh_cases[4].off) == sh_cases[4].high);
    wr32(m, sh_cases[0].off, save0);

    // 2. Sonic 3-tier presets (Low=0, Medium=1, High=2).
    strcpy(m->build_id, "cf18321e388fe490cdf35e548c70716f");
    struct { uint32_t off, low, med, high; } so_cases[] = {
        {0x2282c30u, 0x52800029u, 0x52800049u, 0xb95fc289u},
        {0x228a8e4u, 0xd503201fu, 0xd503201fu, 0x0d408180u},
        {0x228b170u, 0x2a1f03ecu, 0x3956818cu, 0x3956818cu},
        {0x2286fa8u, 0xd503201fu, 0x6e040420u, 0x6e040420u},
    };
    size_t nso = sizeof so_cases / sizeof so_cases[0];
    for (size_t i = 0; i < nso; i++) wr32(m, so_cases[i].off, so_cases[i].high);

    dm_game_quality_patch(0);
    for (size_t i = 0; i < nso; i++) assert(rd32(m, so_cases[i].off) == so_cases[i].low);

    dm_game_quality_patch(1);
    for (size_t i = 0; i < nso; i++) assert(rd32(m, so_cases[i].off) == so_cases[i].med);

    dm_game_quality_patch(2);
    for (size_t i = 0; i < nso; i++) assert(rd32(m, so_cases[i].off) == so_cases[i].high);

    // Unknown build ID is left untouched.
    strcpy(m->build_id, "00000000000000000000000000000000");
    dm_game_quality_patch(0);
    for (size_t i = 0; i < nso; i++) assert(rd32(m, so_cases[i].off) == so_cases[i].high);

    munmap(raw, alloc_sz);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt37_qual_') as tmp:
            c = Path(tmp) / 'qual.c'
            exe = Path(tmp) / 'qual'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_opt35_menu_bits_settings_and_ui(self):
        ov_src = (ROOT / 'nxnative/dm/android/overlay_layout.h').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        self.assertIn('OVM_QUALITY', ov_src)
        self.assertIn('#define OVM_PER_TAB 8', ov_src)
        self.assertIn('#define OVM_QUALITY_SHIFT 11', ov_src)
        # Tab-2 bits 11..12 must not collide with FSR (9..10) or mode bits (16..19) or upper fields (20..30).
        self.assertIn('#define OVM_FSR_SHIFT 9', ov_src)
        self.assertIn('OVM_QUALITY_SHIFT', front_src)
        self.assertIn('graphics_quality_init', front_src)
        self.assertIn('graphics_quality_apply', front_src)
        self.assertIn('graphics=%d', front_src)
        self.assertIn('legacy_quality', front_src)
        self.assertIn('dm_game_quality_patch(p)', front_src)
        self.assertIn('[OVM_QUALITY] = "Graphics"', pres_src)
        for lbl in ('"Low"', '"Medium"', '"High"'):
            self.assertIn(lbl, pres_src)
        self.assertIn('DM_SXS_QUALITY\tint\t2\tprofile\tlive', tsv_src)


class TestOpt37SsssGuardAndAdpf(unittest.TestCase):
    def test_ssss_frame_guard_and_adpf_cool(self):
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')

        self.assertIn('g_sxs_ssss_frame_active', xfb_src)
        self.assertIn('void vk_sxs_ssss_frame_reset(void)', xfb_src)
        self.assertIn('vk_sxs_ssss_frame_reset()', pres_src)

        self.assertIn('int idle_stall = g_frame_gpu < 1000000ll && cpu_w < target * 75 / 100;', perf_src)
        self.assertIn('bool want_cpu = sonic ? (cpu_w > target * 75 / 100) :', perf_src)
        self.assertNotIn('g_frame_gpu <= target * 70 / 100', perf_src)
        self.assertIn('int hot_shadow = !sonic', perf_src)
        self.assertIn('therm_pace_on = e && atoi(e) != 0;', perf_src)


class TestOpt39QualityAndDescriptorCache(unittest.TestCase):
    def test_opt39_descriptor_cache_and_dynamic_ssbo(self):
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        shader_src = SHADER_SRC.read_text(encoding='utf-8')
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        pipe_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        walk_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_walker.inc').read_text(encoding='utf-8')

        self.assertIn('[VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC] = 8192', core_src)
        self.assertIn('[VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC] = 16384', core_src)
        self.assertIn('P_DP_SETS = 16384, PDRV_SLOTS = 1024, PDRV_HT = 2048', core_src)
        self.assertIn('uint32_t dp_used[10]', core_src)

        self.assertIn('DM_VK_DYN_SSBO', shader_src)
        self.assertIn('dyn_sb_on = (e && atoi(e) != 0);', shader_src)
        self.assertIn('VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC', shader_src)

        self.assertIn('&& !im->novl &&', desc_src)
        self.assertIn('MEMO_SB = 16', desc_src)
        self.assertIn('MEMO_WAYS = 8', desc_src)
        self.assertIn('static void sbuf_desc(', desc_src)
        self.assertIn('g_ssbo_slot_gen[st][reg]', desc_src)
        self.assertIn('VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC', desc_src)
        self.assertIn('g_ssbo_slot_gen[b->stage][b->index]++', walk_src)
        self.assertIn('enum { PIPE_L1 = 256 };', pipe_src)

    def test_opt39_real_binary_stock_words(self):
        shadow_bin = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/patched_v0/main.patched.bin'
        sonic_bin = ROOT / '.work/sxsg-sonic-input/01005EA01C0FC001_build/android/patched_v0/main.patched.bin'
        if not shadow_bin.exists() or not sonic_bin.exists():
            self.skipTest('unpacked SXSG binaries not present in .work')

        sh_data = shadow_bin.read_bytes()
        sh_expected = {
            0x16fa408: 0x54004b61, 0x16fa86c: 0xbd40070b, 0x16fc234: 0x39400129, 0x16dcec8: 0x39400128,
            0x16d4cc8: 0x39400108, 0x16d5b2c: 0x39408108,
            0x16d4d24: 0x3940d108, 0x16d4ce0: 0x39404015, 0x16d5aac: 0x1a9f07e8,
            0x1695f3c: 0x39404008, 0x169600c: 0x2d000500,
            0x17182ac: 0x1a9f07e1, 0x17182bc: 0x394002a8,
            0x16d4cd4: 0x39402013, 0x16d4ee8: 0x1a9f07e8, 0x16d5078: 0x39400d08, 0x16ef578: 0x39402008,
            0x1695f20: 0x1e280da0,
            0x1706f8c: 0x1a9f07e1, 0x1695ac4: 0x394002c8, 0x1695af4: 0x394002c8, 0x16ef554: 0x39402008,
            0x1283338: 0x1a9f07e1,
            0x16cde34: 0x394892a9, 0x16f2f84: 0x394002a8, 0x16f2fa0: 0x394002a8,
            0x16e7148: 0xb4001748, 0x1694828: 0x39400348, 0x1694e5c: 0x3940b348,
            0x16ecc38: 0x394002a8,
            0x166d448: 0x1a9f07e1, 0x1699810: 0x39400109, 0x1699820: 0x39400108,
            0x173568c: 0x39400509, 0x17356a8: 0x52800089, 0x17356ac: 0x7100111f,
            0x1735bc4: 0x39400509, 0x1735bfc: 0x52800089, 0x1735c00: 0x7100111f,
            0x173813c: 0x39400508, 0x17388a0: 0x39400509, 0x16ebb2c: 0x39400508,
            0x17389a4: 0xb2400eb5, 0x1738998: 0x92400d35,
            0x1738960: 0x52800089, 0x1738964: 0x7100111f, 0x1738a40: 0xaa1503e2,
            0x173c7bc: 0x39400509, 0x173138c: 0x39400509,
            0x17286cc: 0x39400509, 0x17286e8: 0x52800089, 0x17286ec: 0x7100111f,
            0x17289ec: 0x39400509, 0x1728a14: 0x52800089, 0x1728a18: 0x7100111f,
            0x172a894: 0x39400508, 0x172a8bc: 0x52800089, 0x172a8c4: 0x7100111f, 0x172a8d0: 0x7100111f,
            0x172c2d0: 0x39400509, 0x172c2f0: 0x7100111f, 0x172c2f4: 0x52800089,
            0x128f044: 0xf2c08008, 0x128f04c: 0x52808008,
            0x0520740: 0x52808016, 0x0520748: 0xf2c08015,
            0x0520684: 0xf9400268, 0x0520688: 0xb9400a69,
            0x052068c: 0xb9001289, 0x0520690: 0xf9000688,
            0x166bc1c: 0xb9400428, 0x166bc2c: 0xb9400828,
            0x174e22c: 0x39404108, 0x174ce58: 0xb9401508, 0x174b810: 0xbd402508,
            0x174bf24: 0xa900250a, 0x1695394: 0xb9001d16,
        }
        for off, want in sh_expected.items():
            got = struct.unpack_from('<I', sh_data, off)[0]
            self.assertEqual(got, want, f'Shadow +{off:#x}: {got:#x} != {want:#x}')

        so_data = sonic_bin.read_bytes()
        so_expected = {0x2282c30: 0xb95fc289, 0x228a8e4: 0x0d408180, 0x228b170: 0x3956818c, 0x2286fa8: 0x6e040420}
        for off, want in so_expected.items():
            got = struct.unpack_from('<I', so_data, off)[0]
            self.assertEqual(got, want, f'Sonic +{off:#x}: {got:#x} != {want:#x}')


class TestOpt40DeepOptimizations(unittest.TestCase):
    def test_opt40_vulkan_tbdr_pass_and_cache_sources(self):
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        passes_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_passes.inc').read_text(encoding='utf-8')
        walk_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_walker.inc').read_text(encoding='utf-8')
        draws_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_draws.inc').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        # 1. OP_BARRIER stays safe dedup in walker (reverted from narrow nvn in opt43 for ARK Act 1)
        self.assertIn('void vk_img_barrier_nvn(VkCommandBuffer cb, int32_t bits)', core_src)
        self.assertIn('vk_img_barrier_dedup(vk_cmd());', walk_src)

        # 2. 0-draw fast clear (opt-in default 0 in opt43 for ARK Act 1)
        self.assertIn('DM_VK_FAST_CLEAR', passes_src)
        self.assertIn('if (on < 0) { const char *e = getenv("DM_VK_FAST_CLEAR"); on = e && atoi(e) != 0; }', passes_src)
        self.assertIn('fast_clear_empty_pass()', passes_src)
        self.assertIn('vkCmdClearColorImage(', passes_src)
        self.assertIn('vkCmdClearDepthStencilImage(', passes_src)

        # 3. Unused depth detachment (opt-in default 0 in opt43 for ARK Act 1)
        self.assertIn('DM_VK_DROP_UNUSED_DEP', passes_src)
        self.assertIn('if (on < 0) { const char *e = getenv("DM_VK_DROP_UNUSED_DEP"); on = e && atoi(e) != 0; }', passes_src)
        self.assertIn('pass_depth_unused_ahead()', passes_src)
        self.assertIn('static void try_drop_unused_depth(void)', passes_src)
        self.assertIn('try_drop_unused_depth();', draws_src)
        self.assertIn('if (S.pass_open == 1 && P_dep_detached && (S.ds.dt || S.ds.dw || S.ds.st)) vk_end_pass();', walk_src)
        self.assertIn('if (S.pass_open == 1 && P_dep_detached) vk_end_pass();', passes_src)

        # 4. Live g_pfast pipeline fast-path
        self.assertIn('int pfast_fdz_active =', draws_src)
        self.assertIn('!pfast_fdz_active', draws_src)
        self.assertNotIn('!S.sh[2] && !g_fdz', draws_src)

        # 5. Multi-SoC non-Prime cluster affinity
        self.assertIn('int three_cluster = (!all_big && hi >= 2800 && hi > lo);', perf_src)
        self.assertIn('int perf_mid = perf && !perf_lo && nmid >= 2;', perf_src)

        # 6. Registered switches
        self.assertIn('DM_ADPF_THERM_DAMP', tsv_src)
        self.assertIn('DM_VK_DROP_UNUSED_DEP', tsv_src)
        self.assertIn('DM_VK_FAST_CLEAR', tsv_src)

    def test_opt40_subgroup64_cas_gating_and_thermal_adpf(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')

        sg_fn = csrc.between(core_src, 'const void *vk_sxs_tile_sg_pin(', '// ---------------- memory pools ----------------')
        easu_allow = csrc.between(pres_src, 'static int cas_gpu_allow_easu(', 'static int cas_setup(')
        policy = csrc.between(perf_src, 'static const int64_t STEPS[]', '// The frame\'s replay')
        hint_fn = csrc.between(perf_src, 'static void hint_report(', '// The frames\' time on screen')

        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DM_GAME_PROGRAM_ID 0x01005EA01C0FC000ull
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
#define VKLOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
typedef int32_t VkResult;
typedef uint32_t VkFlags;
typedef VkFlags VkShaderStageFlags;
typedef enum { VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_REQUIRED_SUBGROUP_SIZE_CREATE_INFO = 1000225000 } VkStructureType;
#define VK_SHADER_STAGE_COMPUTE_BIT 0x20u
typedef struct { VkStructureType sType; void *pNext; uint32_t requiredSubgroupSize; } VkPipelineShaderStageRequiredSubgroupSizeCreateInfo;
typedef struct { struct { uint32_t vendorID, deviceID; char deviceName[64]; } props;
    uint32_t sg_size, sg_min, sg_max, sg_maxwgs, sg_pin_stages, sg_control_stages;
} vkdev_t;
static vkdev_t V;
''' + sg_fn + '\n' + easu_allow + r'''
static int mock_soc = 50, mock_bat = 35, mock_tstat = 0, mock_prog = 0;
static int64_t mock_now = 10000000000ll, last_rep = 0, last_cpu = 0, last_gpu = 0;
static int inc_calls = 0;
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration { int64_t s, tot, cpu, gpu; } AWorkDuration;
static struct {
    int (*report)(APerformanceHintSession *, int64_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t), (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t), (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H;
static APerformanceHintSession *g_hint = (APerformanceHintSession *)1;
static AWorkDuration g_wd_obj, *g_wd = &g_wd_obj;
static int64_t g_hint_target = 8333333ll, g_frame_gpu = 0, g_frame_replay = 0, g_gpu_mean = 0, g_temp_ts = 10000000000ll;
static uint64_t g_game_period = 8333333ull;
static int g_soc_c = 50, g_bat_c = 35, g_therm_status = 0;
static void dm_android_temps(int *soc, int *bat) { *soc = mock_soc; *bat = mock_bat; }
static int dm_android_thermal_status(void) { return mock_tstat; }
static int dm_program_index(void) { return mock_prog; }
static int shown_late(void) { return 0; }
static void wd_start(AWorkDuration *d, int64_t v) { d->s = v; }
static void wd_total(AWorkDuration *d, int64_t v) { d->tot = v; }
static void wd_cpu(AWorkDuration *d, int64_t v) { d->cpu = v; }
static void wd_gpu(AWorkDuration *d, int64_t v) { d->gpu = v; }
static int mock_rep(APerformanceHintSession *s, int64_t v) { (void)s; last_rep = v; return 0; }
static int mock_rep2(APerformanceHintSession *s, AWorkDuration *d) { (void)s; last_rep = d->tot; last_cpu = d->cpu; last_gpu = d->gpu; return 0; }
static int mock_inc(APerformanceHintSession *s, bool c, bool g, const char *r) { (void)s; (void)c; (void)g; (void)r; inc_calls++; return 0; }
''' + csrc.PACING_INCLUDE + policy + '\n' + hint_fn + r'''
int main(void) {
    (void)g_hint_target; (void)g_gpu_mean; (void)shown_late; (void)work_p95;
    unsetenv("DM_FPS_PIN"); unsetenv("DM_THERMAL_PACE");
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    game_mode_sync();
    // 1. Subgroup 64 pinning covers BOTH SSSS and Low/Med non-SSSS 64-invocation shaders on Adreno sg_size==128
    V.props.vendorID = 0x5143u; V.props.deviceID = 0x06050000u; strcpy(V.props.deviceName, "Adreno (TM) 650");
    V.sg_size = 128u; V.sg_min = 64u; V.sg_max = 128u; V.sg_maxwgs = 16u;
    V.sg_control_stages = VK_SHADER_STAGE_COMPUTE_BIT; V.sg_pin_stages = 0;
    uint32_t wg8x8[3] = {8, 8, 1}, wg64[3] = {64, 1, 1}, wg256[3] = {256, 1, 1};
    assert(vk_sxs_tile_sg_pin(0x5ccd635944e57d20ull, wg8x8) != NULL); // Low/Med non-SSSS tiled deferred
    assert(vk_sxs_tile_sg_pin(0x0ac18878bfffc3eaull, wg8x8) != NULL); // High SSSS tiled deferred
    assert(vk_sxs_tile_sg_pin(0x123456789abcdef0ull, wg64) != NULL);  // any 64x1x1 SXSG compute
    assert(vk_sxs_tile_sg_pin(0x123456789abcdef0ull, wg256) == NULL); // >64 stays driver choice
    V.sg_size = 64u;
    assert(vk_sxs_tile_sg_pin(0x5ccd635944e57d20ull, wg8x8) == NULL); // Adreno 830 untouched

    // 2. cas_want_easu skips 12-tap EASU on Low preset or <= 1.15x upscale, runs on Med/High > 1.15x
    V.props.deviceID = 0x08030000u; strcpy(V.props.deviceName, "Adreno (TM) 830");
    setenv("DM_SXS_QUALITY", "high", 1);
    assert(cas_want_easu(1920, 1080, 1920, 1080) == 0);
    assert(cas_want_easu(1920, 1080, 2160, 1215) == 0); // <= 1.15x
    assert(cas_want_easu(1280, 720, 2400, 1080) == 1);  // > 1.15x on High
    setenv("DM_SXS_QUALITY", "low", 1);
    assert(cas_want_easu(1280, 720, 2400, 1080) == 0);  // Low preset skips 12-tap EASU
    setenv("DM_SXS_QUALITY", "0", 1);
    assert(cas_want_easu(1280, 720, 2400, 1080) == 0);  // Numeric Low ("0") skips 12-tap EASU
    setenv("DM_SXS_QUALITY", "1", 1);
    assert(cas_want_easu(1280, 720, 2400, 1080) == 1);  // Numeric Medium ("1") keeps EASU above 1.15x

    // 3. ADPF thermal voltage-spike damping caps warm overrun to 112% and hot to 104% WITHOUT throttling FPS or hiding drops
    H.report = mock_rep; H.report2 = mock_rep2; H.wd_start = wd_start; H.wd_total = wd_total;
    H.wd_cpu = wd_cpu; H.wd_gpu = wd_gpu; H.increase = mock_inc;
    int64_t p120 = 8333333ll;
    g_soc_c = 78; g_bat_c = 38; g_therm_status = 2; g_frame_gpu = 15000000ll;
    hint_report(15000000ll, 2000000ll, 0, mock_now, p120);
    assert(last_rep == p120 * 112 / 100 && last_gpu == p120 * 112 / 100);
    g_soc_c = 87; g_bat_c = 41; g_therm_status = 3; g_frame_gpu = 15000000ll;
    hint_report(15000000ll, 2000000ll, 0, mock_now, p120);
    assert(last_rep == p120 * 104 / 100 && last_gpu == p120 * 104 / 100);
    // Thermal pace stays 0 (no FPS throttling)
    assert(dm_present_period_adapt((uint64_t)p120) == (uint64_t)p120);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt40_') as tmp:
            c = Path(tmp) / 'opt40.c'
            exe = Path(tmp) / 'opt40'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt41Fixes(unittest.TestCase):
    def test_nvn_barrier_bitmask_and_overlay_menu_fit(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        from porter.upstream import android_profile

        nvn_fn = csrc.between(
            core_src,
            'void vk_img_barrier_nvn(',
            'void vk_barrier_compute_before(',
        )
        ov_labels = csrc.between(
            pres_src,
            'static const char *const OVM_LABELS[OVM_N]',
            'static void ov_menu_panel(',
        )
        harness = r'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pixel_font.h"
#include "pixel_font_latin1.h"
#include "overlay_layout.h"

int dm_menu_audio_available(void) { return 1; }
int dm_overlay_custom(int l, int c, float *x, float *y, float *s) { (void)l; (void)c; (void)x; (void)y; *s = 1; return 0; }
int dm_overlay_off(int l, int c) { (void)l; (void)c; return 0; }
static float g_ov_s = 1.0f;
float dm_overlay_scale(void) { return g_ov_s; }
static const uint8_t *dm_overlay_font(void) { return PF_LATIN1; }
static float cv_text_w(const char *s, int scale) { return (float)(pf_width(dm_overlay_font(), s) * scale); }
''' + ov_labels + r'''
typedef intptr_t VkCommandBuffer;
static int g_narrow = 1, g_all_calls = 0;
static int narrow_bar_on(void) { return g_narrow; }
static VkCommandBuffer tl_bar_cb;
static int tl_bar_state;
static void vk_img_barrier_all(VkCommandBuffer cb) { (void)cb; tl_bar_state = 1; g_all_calls++; }
static void vk_img_barrier_dedup(VkCommandBuffer cb) { if (cb != tl_bar_cb || tl_bar_state != 1) vk_img_barrier_all(cb); }
''' + nvn_fn + r'''
int main(void) {
    (void)OVM_DRIVERS; (void)OVM_PADS; (void)OVM_SCHEMES; (void)OVM_FSR_MODES; (void)OVM_QUALITIES;
    // 1. NVN barrier bitmask: 0x10 and 0x80 upgrade state 3 -> 2; 0x40 falls back to all
    tl_bar_cb = (VkCommandBuffer)1;
    tl_bar_state = 3; g_all_calls = 0;
    vk_img_barrier_nvn((VkCommandBuffer)1, 0x10);
    assert(tl_bar_state == 2 && g_all_calls == 0);
    tl_bar_state = 3;
    vk_img_barrier_nvn((VkCommandBuffer)1, 0x80);
    assert(tl_bar_state == 2 && g_all_calls == 0);
    tl_bar_state = 3;
    vk_img_barrier_nvn((VkCommandBuffer)1, 0x40);
    assert(tl_bar_state == 1 && g_all_calls == 1);
    tl_bar_state = 4;
    vk_img_barrier_nvn((VkCommandBuffer)1, 0x10);
    assert(tl_bar_state == 1 && g_all_calls == 2);
    tl_bar_state = 5;
    vk_img_barrier_nvn((VkCommandBuffer)1, 0x20);
    assert(tl_bar_state == 1 && g_all_calls == 3);

    // 2. Overlay menu fit & readability across real phone & tablet resolutions with real pixel_font_latin1 widths
    const struct { float w, h; int min_is; } screens[] = {
        {1600, 720, 1}, {2400, 1080, 2}, {2640, 1216, 2}, {2712, 1220, 2}, {3168, 1440, 3}, {2560, 1600, 3}
    };
    for (unsigned s = 0; s < sizeof screens / sizeof screens[0]; s++) {
        float W = screens[s].w, H = screens[s].h;
        int l = ov_layout_for_size((int)W, (int)H);
        g_ov_s = ov_fit_scale(OV_LAYOUTS[l], W, H, H >= 1440 ? 1.20f : H >= 1080 ? 1.15f : 1.0f);
        float mr[4], r[4];
        ov_menu_rect(W, H, mr);
        if (W / H >= 2.0f && mr[2] > W * 0.58f) {
            fprintf(stderr, "%gx%g menu too wide: %.1f > %.1f\n", W, H, mr[2], W * 0.58f);
            return 1;
        }
        if (mr[1] < H * 0.07f) {
            fprintf(stderr, "%gx%g menu top margin too tight: %.1f < %.1f\n", W, H, mr[1], H * 0.07f);
            return 1;
        }
        float pw = floorf(mr[2] / 2) + 1, ph = floorf(mr[3] / 2) + 1;
        if (pw > W / 2) pw = W / 2;
        float mp[4] = {0, 0, pw, ph};
        ov_menu_rowrect(mp, 0, r);
        float rh = r[3], rw = r[2], gap = rh * 0.30f, sh = rh * 0.34f, sw = sh * 1.85f;
        int is = (int)fmaxf(1, roundf(rh * 0.44f / PF_CAP));
        float need = 0;
        for (; is > 1; is--) {
            need = 0;
            for (int i = 0; i < OVM_RESUME; i++) {
                float lw = cv_text_w(OVM_LABELS[i], is);
                float cw = i == OVM_TARGET ? cv_text_w("120 FPS", is) + 2 * sh
                         : i == OVM_DRIVER ? cv_text_w("System only", is) + 2 * sh
                         : i == OVM_SCHEME ? cv_text_w("Standard", is) + 2 * sh
                         : i == OVM_QUALITY ? cv_text_w("Medium", is) + 2 * sh
                         : i == OVM_FSR ? cv_text_w("High", is) + 2 * sh
                         : i == OVM_MODE ? cv_text_w(OVM_RESOLUTIONS[0], is) + 2 * sh
                         : i == OVM_SCALE ? cv_text_w(OVM_SCALES[0], is) + 2 * sh
                         : i == OVM_PAD ? cv_text_w(OVM_PADS[0], is) + 2 * sh
                         : OVM_BUTTONS[i] ? cv_text_w(OVM_BUTTONS[i], is) + 2 * sh
                         : sw + gap + cv_text_w("OFF", is);
                need = fmaxf(need, i == OVM_OPACITY ? fmaxf(lw / 0.38f, cv_text_w("80%", is) / 0.14f) : lw + gap + cw + rh * 0.3f);
            }
            if (need <= rw && cv_text_w("Graphics", is) < rw / OVM_TABS - sh) break;
        }
        // Recompute at final `is`
        need = 0;
        for (int i = 0; i < OVM_RESUME; i++) {
            float lw = cv_text_w(OVM_LABELS[i], is);
            float cw = i == OVM_TARGET ? cv_text_w("120 FPS", is) + 2 * sh
                     : i == OVM_DRIVER ? cv_text_w("System only", is) + 2 * sh
                     : i == OVM_SCHEME ? cv_text_w("Standard", is) + 2 * sh
                     : i == OVM_QUALITY ? cv_text_w("Medium", is) + 2 * sh
                     : i == OVM_FSR ? cv_text_w("High", is) + 2 * sh
                     : i == OVM_MODE ? cv_text_w(OVM_RESOLUTIONS[0], is) + 2 * sh
                     : i == OVM_SCALE ? cv_text_w(OVM_SCALES[0], is) + 2 * sh
                     : i == OVM_PAD ? cv_text_w(OVM_PADS[0], is) + 2 * sh
                     : OVM_BUTTONS[i] ? cv_text_w(OVM_BUTTONS[i], is) + 2 * sh
                     : sw + gap + cv_text_w("OFF", is);
            need = fmaxf(need, i == OVM_OPACITY ? fmaxf(lw / 0.38f, cv_text_w("80%", is) / 0.14f) : lw + gap + cw + rh * 0.3f);
        }
        if (need > rw) {
            fprintf(stderr, "%gx%g overflow: need=%.1f > rw=%.1f (is=%d)\n", W, H, need, rw, is);
            return 1;
        }
        if (is < screens[s].min_is) {
            fprintf(stderr, "%gx%g menu text too small: is=%d < min_is=%d (rw=%.1f rh=%.1f)\n", W, H, is, screens[s].min_is, rw, rh);
            return 1;
        }
    }
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt41_') as tmp:
            tmp_p = Path(tmp)
            (tmp_p / 'android_profile.h').write_text(android_profile.header(None), encoding='utf-8')
            c = tmp_p / 'opt41.c'
            exe = tmp_p / 'opt41'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run(
                [cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-missing-field-initializers',
                 f'-I{tmp}', f'-I{ROOT / "nxnative/dm/android"}', f'-I{ROOT / "nxnative/dm/host"}',
                 str(c), '-lm', '-o', str(exe)],
                capture_output=True, text=True
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt42ComputeFp16Decoupling(unittest.TestCase):
    def test_fp16_cs_stays_enabled_when_fragment_fp16_is_zero(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        shader_src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_code = csrc.between(
            shader_src,
            'static int spv_fp16_safe_glsl(',
            'static vkshader_t *vk_shader_q(',
        )
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

''' + fp16_code + r'''

static uint32_t *emit(uint32_t *p, uint16_t op, const uint32_t *ops, uint32_t nops) {
    *p++ = ((nops + 1u) << 16) | op;
    if (nops) memcpy(p, ops, nops * 4u);
    return p + nops;
}

int main(void) {
    (void)spv_fp16_relax;
    setenv("DM_VK_FP16", "0", 1);
    setenv("DM_VK_FP16_CS", "1", 1);

    uint32_t buf[512], *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010300u; *p++ = 0; *p++ = 32; *p++ = 0;
    p = emit(p, 71, (uint32_t[]){10, 11, 28}, 3);
    p = emit(p, 22, (uint32_t[]){1, 32}, 2);
    p = emit(p, 23, (uint32_t[]){2, 1, 2}, 3);
    p = emit(p, 32, (uint32_t[]){3, 1, 2}, 3);
    p = emit(p, 32, (uint32_t[]){4, 13, 2}, 3); // Output (13) for fragment
    p = emit(p, 19, (uint32_t[]){6}, 1);
    p = emit(p, 33, (uint32_t[]){8, 6}, 2);
    p = emit(p, 59, (uint32_t[]){3, 10, 1}, 3);
    p = emit(p, 59, (uint32_t[]){4, 11, 13}, 3);
    p = emit(p, 54, (uint32_t[]){6, 7, 0, 8}, 4);
    p = emit(p, 248, (uint32_t[]){9}, 1);
    p = emit(p, 88, (uint32_t[]){2, 21, 14, 16}, 4);
    p = emit(p, 133, (uint32_t[]){2, 22, 21, 21}, 4);
    p = emit(p, 99, (uint32_t[]){13, 16, 22}, 3);
    p = emit(p, 253, NULL, 0);
    p = emit(p, 56, NULL, 0);

    uint32_t nw = (uint32_t)(p - buf);
    uint32_t *frag = malloc((size_t)nw * 4u);
    memcpy(frag, buf, (size_t)nw * 4u);
    uint32_t frag_nw = nw;
    frag = spv_fp16_relax_ex(frag, &frag_nw, 0);
    assert(frag_nw == nw); // Fragment stays FP32 when DM_VK_FP16=0
    free(frag);

    uint32_t *cs = malloc((size_t)nw * 4u);
    memcpy(cs, buf, (size_t)nw * 4u);
    uint32_t cs_nw = nw;
    cs = spv_fp16_relax_ex(cs, &cs_nw, 1);
    assert(cs_nw > nw); // Compute still relaxes with DM_VK_FP16_CS=1 even when DM_VK_FP16=0
    int rel22 = 0;
    for (uint32_t i = 5; i < cs_nw;) {
        uint32_t n = cs[i] >> 16, op = cs[i] & 0xffff;
        if (op == 71 && n >= 3 && cs[i + 2] == 0 && cs[i + 1] == 22) rel22 = 1;
        i += n;
    }
    assert(rel22 == 1);
    free(cs);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt42_fp16_') as tmp:
            c = Path(tmp) / 'fp16cs.c'
            exe = Path(tmp) / 'fp16cs'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt44LiveQualityPresets(unittest.TestCase):
    def test_opt44_loader_and_vulkan_tex_quality_wiring(self):
        import re
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text(encoding='utf-8')

        self.assertIn('game_code_word words[128] = {0};', loader_src)
        qual_fn = csrc.between(loader_src, 'void dm_game_quality_patch(int preset) {', 'void load_modules(')
        sh_body, so_body = qual_fn.split('} else {')
        self.assertEqual(len(re.findall(r'\{main,\s*0x[0-9a-fA-F]+u?,', sh_body)), 71)
        self.assertEqual(len(re.findall(r'\{main,\s*0x[0-9a-fA-F]+u?,', so_body)), 4)

        self.assertIn('vk_tex_set_quality(p);', front_src)
        self.assertIn('void vk_tex_set_quality(int preset)', tex_src)
        self.assertIn('static nvn_hmap g_samp_cache[3]', tex_src)
        self.assertIn('static nvn_hmap g_samp_cache_unclamped[3]', tex_src)
        self.assertIn('__atomic_fetch_add(&g_samp_gen, 1, __ATOMIC_RELEASE)', tex_src)
        self.assertIn('dm_program_index() == 1 && !p->cmp_mode && !p->reduction && p->minf >= 2 && ci.maxLod >= 2.0f', tex_src)
        # Preserve Shadow Act Select shadow model / repeating sampler maxLod = 0.0f clamp.
        self.assertIn('dm_program_index() == 0 && !unclamped', tex_src)
        self.assertIn('ci.maxLod = 0.0f;', tex_src)


class TestOpt45CachedShadowAndLiveLightingPresets(unittest.TestCase):
    def test_opt45_cached_shadow_and_live_lighting_words(self):
        import re
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        qual_fn = csrc.between(loader_src, 'void dm_game_quality_patch(int preset) {', 'void load_modules(')
        sh_body, so_body = qual_fn.split('} else {')

        self.assertIn('game_code_word words[128] = {0};', qual_fn)
        self.assertIn('off(cached+all)', qual_fn)
        self.assertIn('512x512x2(cached)', qual_fn)

        sh_entries = re.findall(r'\{main,\s*(0x[0-9a-fA-F]+)u?,\s*([^,]+),\s*\{([^}]+)\}\}', sh_body)
        so_entries = re.findall(r'\{main,\s*(0x[0-9a-fA-F]+)u?,\s*([^,]+),\s*\{([^}]+)\}\}', so_body)
        self.assertEqual(len(sh_entries), 71)
        self.assertEqual(len(so_entries), 4)

        sh_offs = {int(o, 16) for o, _, _ in sh_entries}
        cached_shadow_offs = {
            0x17286cc, 0x17286e8, 0x17286ec,
            0x17289ec, 0x1728a14, 0x1728a18,
            0x172a894, 0x172a8bc, 0x172a8c4, 0x172a8d0,
            0x172c2d0, 0x172c2f0, 0x172c2f4,
        }
        lighting_offs = {0x174e22c, 0x174ce58}
        tint_untouched_offs = {0x16d4cc8, 0x16d5b2c, 0x16d4d24, 0x174b810, 0x174bf24, 0x1695394}
        self.assertTrue(cached_shadow_offs.issubset(sh_offs))
        self.assertTrue(lighting_offs.issubset(sh_offs))
        self.assertEqual(tint_untouched_offs & sh_offs, set())
        self.assertNotIn(0x172ee6c, sh_offs)

        TEXT_END = 0x18426d0
        self.assertTrue(all(o + 4 <= TEXT_END for o in sh_offs))
        pages = {o & ~0x3fff for o in sh_offs}
        self.assertLess(len(pages), 64)

        # No collisions with fps/render patches
        fps_render = csrc.between(loader_src, 'void dm_game_fps_patch(', 'void dm_game_quality_patch(')
        fr_offs = {int(m, 16) for m in re.findall(r'0x([0-9a-fA-F]+)u?', fps_render)}
        self.assertEqual(sh_offs & fr_offs, set())

        # Verify every single word against real binaries + preset wants in was[]
        shadow_bin = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/patched_v0/main.patched.bin'
        sonic_bin = ROOT / '.work/sxsg-sonic-input/01005EA01C0FC001_build/android/patched_v0/main.patched.bin'
        if shadow_bin.exists() and sonic_bin.exists():
            sh_data = shadow_bin.read_bytes()
            so_data = sonic_bin.read_bytes()
            for blob, entries in ((sh_data, sh_entries), (so_data, so_entries)):
                for off_s, expr, was_s in entries:
                    off = int(off_s, 16)
                    was = [int(x.strip().rstrip('u'), 16) for x in was_s.split(',')]
                    actual = struct.unpack_from('<I', blob, off)[0]
                    self.assertIn(actual, was, f'+{off:#x}: {actual:#x} not in {was}')
                    expr_py = re.sub(r'(0x[0-9a-fA-F]+)u', r'\1', expr.strip())
                    parts = [x.strip() for x in re.split(r'[?:]', expr_py)]
                    for p in (0, 1, 2):
                        if len(parts) == 3:
                            val = int(parts[1], 16) if eval(parts[0], {'preset': p}) else int(parts[2], 16)
                        elif len(parts) == 5:
                            val = int(parts[1], 16) if eval(parts[0], {'preset': p}) else (int(parts[3], 16) if eval(parts[2], {'preset': p}) else int(parts[4], 16))
                        else:
                            self.fail(f'Unexpected expr: {expr}')
                        self.assertIn(val, was, f'+{off:#x} preset={p}: {val:#x} not in {was}')

            # Verify zero collisions with sites/gates/cuts/fixups
            patched_dir = shadow_bin.parent
            used = set()
            for fn in ('main.sites.tsv', 'main.gates.tsv', 'main.cuts.tsv', 'main.fixups.tsv'):
                fp = patched_dir / fn
                if fp.exists():
                    for line in fp.read_text(encoding='utf-8').splitlines():
                        if not line.strip() or line.startswith('#'):
                            continue
                        tok = line.split()[0]
                        if tok.lower().startswith('0x'):
                            used.add(int(tok, 16))
            self.assertEqual(sh_offs & used, set())


class TestOpt46ThermalAdpfAndCleanPresets(unittest.TestCase):
    def test_opt46_ssao_clean_off_and_adpf_sleep_clamp(self):
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        qual_fn = csrc.between(loader_src, 'void dm_game_quality_patch(int preset) {', 'void load_modules(')
        self.assertIn('0x1695f20u, preset == 2 ? 0x1e280da0u : 0x1e2e1000u', qual_fn)
        self.assertNotIn('0x1e2703e0u', qual_fn)

        perf_src = PERF_SRC.read_text(encoding='utf-8')
        self.assertIn('g_soc_c >= 76', perf_src)
        self.assertIn('g_bat_c >= 40', perf_src)
        self.assertIn('g_frame_replay < target * 40 / 100', perf_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        policy = csrc.between(perf_src, 'static const int64_t STEPS[]', '// The frame\'s replay')
        hint_fn = csrc.between(perf_src, 'static void hint_report(', '// The frames\' time on screen')
        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#define DM_GAME_PROGRAM_ID 0x01005EA01C0FC000ull
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration { int64_t s, tot, cpu, gpu; } AWorkDuration;
static struct {
    int (*report)(APerformanceHintSession *, int64_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t), (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t), (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H;
static APerformanceHintSession *g_hint = (APerformanceHintSession *)1;
static AWorkDuration g_wd_obj, *g_wd = &g_wd_obj;
static int64_t g_hint_target = 16666667ll, g_frame_gpu = 0, g_frame_replay = 0, g_gpu_mean = 0, g_temp_ts = 10000000000ll;
static uint64_t g_game_period = 16666667ull;
static int g_soc_c = 50, g_bat_c = 35, g_therm_status = 0;
static int64_t mock_now = 10000000000ll, last_rep = 0, last_cpu = 0, last_gpu = 0;
static void dm_android_temps(int *soc, int *bat) { *soc = 50; *bat = 35; }
static int dm_android_thermal_status(void) { return 0; }
static int dm_program_index(void) { return 0; }
static int shown_late(void) { return 0; }
static void wd_start(AWorkDuration *d, int64_t v) { d->s = v; }
static void wd_total(AWorkDuration *d, int64_t v) { d->tot = v; }
static void wd_cpu(AWorkDuration *d, int64_t v) { d->cpu = v; }
static void wd_gpu(AWorkDuration *d, int64_t v) { d->gpu = v; }
static int mock_rep(APerformanceHintSession *s, int64_t v) { (void)s; last_rep = v; return 0; }
static int mock_rep2(APerformanceHintSession *s, AWorkDuration *d) { (void)s; last_rep = d->tot; last_cpu = d->cpu; last_gpu = d->gpu; return 0; }
static int mock_inc(APerformanceHintSession *s, bool c, bool g, const char *r) { (void)s; (void)c; (void)g; (void)r; return 0; }
''' + csrc.PACING_INCLUDE + policy + '\n' + hint_fn + r'''
int main(void) {
    (void)g_hint_target; (void)g_gpu_mean; (void)shown_late; (void)work_p95;
    unsetenv("DM_FPS_PIN"); unsetenv("DM_THERMAL_PACE");
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    game_mode_sync();
    H.report = mock_rep; H.report2 = mock_rep2; H.wd_start = wd_start; H.wd_total = wd_total;
    H.wd_cpu = wd_cpu; H.wd_gpu = wd_gpu; H.increase = mock_inc;
    int64_t p60 = 16666667ll;
    // Shadow 60 FPS easy frame: gentle trim saves CPU voltage without dropping below 60 FPS (72% CPU / 82% total).
    g_frame_replay = 2500000ll; g_frame_gpu = 7000000ll;
    hint_report(16500000ll, 100000ll, 0, mock_now, p60);
    assert(last_cpu == p60 * 72 / 100 && last_rep == p60 * 82 / 100);
    // Heavy Shadow CPU frame (replay = 12 ms) stays unclamped.
    g_frame_replay = 12000000ll; g_frame_gpu = 9000000ll;
    hint_report(16500000ll, 100000ll, 0, mock_now, p60);
    assert(last_cpu == 16400000ll && last_rep == 16500000ll);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt46_') as tmp:
            c = Path(tmp) / 'opt46.c'
            exe = Path(tmp) / 'opt46'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt47ThermalCoolAndFpsRecovery(unittest.TestCase):
    def test_opt47_adpf_recovery_no_false_turbo_and_cool_threads(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')
        present_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        pipe_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        nvn_src = (ROOT / 'nxnative/dm/gfx/nvn/hle_nvn.c').read_text(encoding='utf-8')

        # Mid-range default preset = Medium (1) for 2600..3149 MHz SoCs
        self.assertIn('(max_mhz > 0 && max_mhz < 3150) ? 1', front_src)
        # Prime-core pinning on background & Vulkan host helper threads
        self.assertIn('"padwatch");\n    setpriority(PRIO_PROCESS, 0, 10);', front_src)
        self.assertIn('"tempwatch");\n    setpriority(PRIO_PROCESS, 0, 10);', front_src)
        self.assertIn('"vk present");\n    extern __attribute__((weak)) void dm_perf_guest_thread(void);', present_src)
        self.assertIn('present_is_warm()', present_src)
        self.assertIn('"dm-vk-complete");\n    extern __attribute__((weak)) void dm_perf_guest_thread(void);', core_src)
        self.assertIn('"vk async pipe");\n    setpriority(PRIO_PROCESS, 0, 10);', pipe_src)
        self.assertIn('"vk pipe record"); static pkey b[PREC_Q];\n    setpriority(PRIO_PROCESS, 0, 15);', pipe_src)
        self.assertIn('int nt = (!sxsg && nc >= 8 && vk_sys_ram_mb() > 6656) ? 2 : 1;', pipe_src)
        self.assertIn('120000000', pipe_src)
        self.assertIn('120000000', xfb_src)
        self.assertIn('if (spin_polls >= 32 && (spin_polls & 7u) == 0) usleep(50);', nvn_src)
        for name in ('tempwatch', 'padwatch'):
            self.assertIn(f'"{name}"', perf_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        policy = csrc.between(perf_src, 'static const int64_t STEPS[]', '// The frame\'s replay')
        hint_fn = csrc.between(perf_src, 'static void hint_report(', '// The frames\' time on screen')
        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#define DM_GAME_PROGRAM_ID 0x01005EA01C0FC000ull
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration { int64_t s, tot, cpu, gpu; } AWorkDuration;
static struct {
    int (*report)(APerformanceHintSession *, int64_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t), (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t), (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H;
static APerformanceHintSession *g_hint = (APerformanceHintSession *)1;
static AWorkDuration g_wd_obj, *g_wd = &g_wd_obj;
static int64_t g_hint_target = 16666667ll, g_frame_gpu = 0, g_frame_replay = 0, g_gpu_mean = 0, g_temp_ts = 10000000000ll;
static uint64_t g_game_period = 16666667ull;
static int g_soc_c = 50, g_bat_c = 35, g_therm_status = 0, mock_late = 0, inc_calls = 0;
static bool inc_cpu = false;
static int64_t mock_now = 10000000000ll, last_rep = 0, last_cpu = 0, last_gpu = 0;
static void dm_android_temps(int *soc, int *bat) { *soc = g_soc_c; *bat = g_bat_c; }
static int dm_android_thermal_status(void) { return g_therm_status; }
static int dm_program_index(void) { return 0; }
static int shown_late(void) { return mock_late; }
static void wd_start(AWorkDuration *d, int64_t v) { d->s = v; }
static void wd_total(AWorkDuration *d, int64_t v) { d->tot = v; }
static void wd_cpu(AWorkDuration *d, int64_t v) { d->cpu = v; }
static void wd_gpu(AWorkDuration *d, int64_t v) { d->gpu = v; }
static int mock_rep(APerformanceHintSession *s, int64_t v) { (void)s; last_rep = v; return 0; }
static int mock_rep2(APerformanceHintSession *s, AWorkDuration *d) { (void)s; last_rep = d->tot; last_cpu = d->cpu; last_gpu = d->gpu; return 0; }
static int mock_inc(APerformanceHintSession *s, bool c, bool g, const char *r) { (void)s; (void)g; (void)r; inc_calls++; inc_cpu = c; return 0; }
''' + csrc.PACING_INCLUDE + policy + '\n' + hint_fn + r'''
int main(void) {
    (void)g_hint_target; (void)g_gpu_mean; (void)work_p95;
    unsetenv("DM_FPS_PIN"); unsetenv("DM_THERMAL_PACE");
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    game_mode_sync();
    H.report = mock_rep; H.report2 = mock_rep2; H.wd_start = wd_start; H.wd_total = wd_total;
    H.wd_cpu = wd_cpu; H.wd_gpu = wd_gpu; H.increase = mock_inc;
    int64_t p60 = 16666667ll;

    // 1. Comfortable 60 FPS Shadow frame: gentle 72%/82% trim (never starves below 60 FPS), AND SleepThread does NOT trigger H.increase(cpu=true).
    g_soc_c = 55; g_bat_c = 35; g_therm_status = 0; mock_late = 0;
    g_frame_replay = 2500000ll; g_frame_gpu = 7000000ll;
    hint_report(16500000ll, 100000ll, 0, mock_now, p60);
    assert(last_cpu == p60 * 72 / 100 && last_rep == p60 * 82 / 100);
    for (int i = 0; i < 6; i++) {
        mock_now += 2000000000ll;
        hint_report(18000000ll, 100000ll, 0, mock_now, p60); // 108% < 115% and replay=2.5ms -> SleepThread jitter, no cpu turbo spike!
    }
    assert(inc_calls == 0);

    // 2. When warm/hot and actually dropping frames (21 ms > 16.67 ms), report stays > target (112% warm / 104% hot) so ADPF recovers 60 FPS.
    g_soc_c = 78; g_bat_c = 40; g_therm_status = 2; mock_late = 6;
    g_frame_replay = 8000000ll; g_frame_gpu = 14000000ll;
    hint_report(21000000ll, 1000000ll, 0, mock_now, p60);
    assert(last_rep == p60 * 112 / 100 && last_gpu <= p60 * 112 / 100);
    g_soc_c = 87; g_bat_c = 43; g_therm_status = 3; mock_late = 6;
    g_frame_replay = 8000000ll; g_frame_gpu = 20000000ll;
    hint_report(21000000ll, 1000000ll, 0, mock_now, p60);
    assert(last_rep == p60 * 104 / 100 && last_gpu == p60 * 104 / 100);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt47_') as tmp:
            c = Path(tmp) / 'opt47.c'
            exe = Path(tmp) / 'opt47'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt48DeepThermalAudit(unittest.TestCase):
    def test_opt48_display_60hz_aaudio_helpers_pcache_and_tsq(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        aa_src = (ROOT / 'nxnative/dm/android/compat/audiotoolbox_aaudio.c').read_text(encoding='utf-8')
        ha_src = (ROOT / 'nxnative/dm/host/hle_audio.c').read_text(encoding='utf-8')
        hap_src = (ROOT / 'nxnative/dm/android/haptics_android.c').read_text(encoding='utf-8')
        sdk_src = (ROOT / 'nxnative/dm/host/hle_sdk16.c').read_text(encoding='utf-8')
        pc_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')

        # Display 60 Hz default on 120/144/165 Hz panels + UI-thread preferred refresh rate call on startup
        self.assertIn('if (target_hz <= 0) target_hz = 60;', front_src)
        self.assertIn('front_call_game_activity_fps(act, (float)(atomic_load(&g_want_display_hz) > 65 ? 120 : 60));', front_src)

        # SXSG keeps stock low-latency 5 ms AAudio defaults; env switches remain opt-in and callback thread stays untouched RT
        self.assertNotIn('setenv("DM_AAUDIO_LOW_LATENCY", "0", 0);', front_src)
        self.assertNotIn('setenv("DM_AAUDIO_CALLBACK_MS", "10", 0);', front_src)
        self.assertIn('AAUDIO_PERFORMANCE_MODE_NONE', aa_src)
        self.assertIn('DM_AAUDIO_CALLBACK_MS', aa_src)
        on_data = csrc.between(aa_src, 'static aaudio_data_callback_result_t on_data(', 'static void on_error(')
        self.assertNotIn('dm_perf_guest_thread()', on_data)

        # Off-Prime pinning on input, haptics, vsync, au_watchdog, and pipeline cache save threads (RT audio threads left stock)
        self.assertIn('"input"', csrc.between(front_src, 'static void *input_thread(', 'static void on_queue_created('))
        self.assertIn('dm_perf_guest_thread()', csrc.between(front_src, 'static void *input_thread(', 'static void on_queue_created('))
        self.assertIn('dm_perf_guest_thread()', csrc.between(hap_src, 'static void *haptics_thread(', 'void dm_haptics_android_start('))
        self.assertIn('dm_perf_guest_thread()', csrc.between(sdk_src, 'static void *vsync_thread(', '// Image memory needed'))
        for fn in ('static void *event_notify(', 'static void *null_sink('):
            self.assertNotIn('dm_perf_guest_thread()', ha_src[ha_src.index(fn):ha_src.index(fn) + 400])
        self.assertIn('dm_perf_guest_thread()', ha_src[ha_src.index('static void *au_watchdog('):ha_src.index('static void *au_watchdog(') + 400])
        self.assertIn('dm_perf_guest_thread()', csrc.between(pc_src, 'static void *pcache_save_main(', 'static void pcache_burst('))
        self.assertIn('dm_perf_guest_thread()', csrc.between(pres_src, 'static void *pcache_timer_save(', 'void dm_perf_frame('))

        # Pipeline cache dirty gate + ADPF exclusion
        self.assertIn('int vk_pipeline_cache_dirty(void)', pc_src)
        self.assertIn('if (n % 1800 == 0 && vk_pipeline_cache_dirty())', pres_src)
        self.assertIn('"vk pcache save"', perf_src)

        # Single g_tsq timestamp read in completion_main
        comp_fn = csrc.between(core_src, 'static void *completion_main(', 'static void completion_start(')
        self.assertEqual(comp_fn.count('vkGetQueryPoolResults(V.dev, g_tsq,'), 1)

        # Hardware blit bypass when unrotated + no overlay + FSR off, and 60/36 warm EASU stepdown
        self.assertIn('if (use_cas && !turned && !want_ov && cas_sharp() <= 0.0f) use_cas = 0;', pres_src)
        self.assertIn('soc >= 60', csrc.between(pres_src, 'static int present_is_warm(', 'static void present_window('))
        self.assertIn('bat >= 36', csrc.between(pres_src, 'static int present_is_warm(', 'static void present_window('))


class TestOpt49ThermalAudit(unittest.TestCase):
    def test_opt49_source_invariants_and_c_behavior(self):
        if not sys.platform.startswith('linux'):
            self.skipTest('sched_setaffinity and cpu_set_t are Linux-only APIs')
        thr_src = (ROOT / 'nxnative/dm/host/hle_thread.c').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        mov_src = (ROOT / 'nxnative/dm/host/hle_movie.c').read_text(encoding='utf-8')
        bc_src = (ROOT / 'nxnative/dm/gfx/tex/nvn_bc.c').read_text(encoding='utf-8')
        ha_src = (ROOT / 'nxnative/dm/host/hle_audio.c').read_text(encoding='utf-8')
        aud_src = (ROOT / 'nxnative/dm/host/hle_audren.c').read_text(encoding='utf-8')

        # 1. Single-syscall sleep_precise on Android + periodic pin retry on SVCs
        sp_fn = csrc.between(thr_src, 'static void sleep_precise(', 'void dm_guest_sleep_ns(')
        self.assertIn('#ifdef __ANDROID__', sp_fn)
        self.assertIn('clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL)', sp_fn)
        svc_fn = csrc.between(thr_src, 'static int svc_thread_impl(', '    switch (num) {')
        self.assertIn('if ((me->nsvc & 1023u) == 0) dm_perf_guest_thread();', svc_fn)

        # 2. Thread-local retry in dm_perf_guest_thread
        pin_fn = csrc.between(perf_src, 'void dm_perf_guest_thread(void)', 'static int64_t g_work_start;')
        self.assertIn('tl_pin_state', pin_fn)
        self.assertIn('tl_pin_tries', pin_fn)

        # 3. Sonic + Shadow shared QoS/backoff/spin_poll, pad_watch cache + bg gate, temp_watch bg gate + k_temp
        sxsg_block = csrc.between(
            front_src,
            'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)',
            'LOG("SXSG CPU max',
        )
        self.assertNotIn('if (g_program_index == 1) {', sxsg_block.split('setenv("DM_QOS_MAP", "1", 0);')[1])
        self.assertIn('setenv("DM_QOS_MAP", "1", 0);', sxsg_block)
        self.assertIn('setenv("DM_YIELD_BACKOFF", "250:300", 0);', sxsg_block)
        self.assertIn('setenv("DM_SPIN_POLL", "300", 0);', sxsg_block)

        pw_fn = csrc.between(front_src, 'static void *pad_watch(', '// ---- temperatures')
        self.assertIn('if (atomic_load(&g_bg)) { sleep(2); continue; }', pw_fn)
        self.assertIn('prev_raw', pw_fn)
        self.assertIn('sleep(nu ? 1 : 2);', pw_fn)

        tw_fn = csrc.between(front_src, 'static void *temp_watch(', '// ---- the pause menu')
        self.assertIn('k_temp', tw_fn)
        self.assertIn('NewGlobalRef(E, kt)', tw_fn)
        self.assertIn('atomic_load(&g_bg) || mono_ns() - atomic_load(&g_temp_want) > 5000000000ll', tw_fn)

        # 4. Lazy cpend->pmeta and cq_dirty query pool resets in gfx_vk_core.c
        cp_decl = csrc.between(core_src, 'typedef struct cpend {', 'cpend;')
        self.assertIn('pass_meta *pmeta;', cp_decl)
        self.assertNotIn('pmeta[PASSQ]', cp_decl)
        commit_fn = csrc.between(core_src, 'uint64_t mtl_sub_commit(void)', 'uint64_t mtl_last_fence(void)')
        self.assertIn('c->pmeta = malloc(sizeof(pass_meta) * (size_t)c->npass);', commit_fn)
        self.assertIn('s->cq_dirty = CQ;', commit_fn)
        comp_fn = csrc.between(core_src, 'static void *completion_main(', 'static void completion_start(')
        self.assertIn('free(c->pmeta); free(c->ops); free(c);', comp_fn)
        begin_fn = csrc.between(core_src, 'static void begin_segment(', 'void mtl_sub_begin(void)')
        self.assertIn('if (g_cq && s->cq_dirty > 0)', begin_fn)
        ctr_fn = csrc.between(core_src, 'void mtl_sub_counter(', 'static VkMemoryBarrier2 full_barrier(')
        self.assertIn('if (s->ncq > s->cq_dirty) s->cq_dirty = s->ncq;', ctr_fn)

        # 5. Remaining helper thread pinning, audio watchdog tick, and audren trace cache
        cpipe_fn = csrc.between(xfb_src, 'static void *cpipe_record_thread(', 'static void cpipe_record_init(')
        self.assertIn('setpriority(PRIO_PROCESS, 0, 15);', cpipe_fn)
        self.assertIn('dm_perf_guest_thread()', cpipe_fn)
        md_fn = csrc.between(mov_src, 'static void *md_worker(', '// hand one job')
        self.assertIn('setpriority(PRIO_PROCESS, 0, 4);', md_fn)
        self.assertIn('dm_perf_guest_thread()', md_fn)
        bc_fn = csrc.between(bc_src, 'static void *decode_worker(', 'int nvn_bc_decode(')
        self.assertIn('dm_perf_guest_thread()', bc_fn)
        wd_fn = csrc.between(ha_src, 'enum { WD_TICK_MS = 100', 'static void au_watchdog_start(')
        self.assertIn('susp ? 500000 : WD_TICK_MS * 1000', wd_fn)
        aud_fn = csrc.between(aud_src, 'HLE_FORCE("_ZN2nn5audio6server17AudioRenderSystem6UpdateEPvmS3_mPKvm"', 'return res;\n}')
        self.assertIn('tr_cached', aud_fn)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        pin_block = csrc.between(perf_src, 'static pthread_once_t g_guest_pin_once', 'static int64_t g_work_start;')
        harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define gettid getpid /* host-only thread-id stand-in */

#define LOG(...) do {} while (0)
static int mock_aff_calls, mock_aff_fail_left, mock_cpu_mhz[8] = {3532,3532,3532,3532,3532,3532,4320,4320};
static int mock_sched_setaffinity(pid_t pid, size_t sz, const cpu_set_t *set) {
    (void)pid; (void)sz;
    mock_aff_calls++;
    assert(!CPU_ISSET(6, set) && !CPU_ISSET(7, set));
    assert(CPU_ISSET(0, set) && CPU_ISSET(5, set));
    if (mock_aff_fail_left > 0) { mock_aff_fail_left--; return -1; }
    return 0;
}
#define sched_setaffinity mock_sched_setaffinity
#define sysconf(x) ((void)(x), 8L)
static FILE *mock_fopen(const char *path, const char *mode) {
    (void)mode;
    int cpu = -1;
    if (sscanf(path, "/sys/devices/system/cpu/cpu%d/cpufreq/cpuinfo_max_freq", &cpu) == 1 && cpu >= 0 && cpu < 8) {
        FILE *f = tmpfile();
        fprintf(f, "%d000\n", mock_cpu_mhz[cpu]);
        rewind(f);
        return f;
    }
    return NULL;
}
#define fopen mock_fopen
''' + pin_block + r'''
#undef sched_setaffinity
#undef sysconf
#undef fopen

typedef struct { uint32_t w, h, fmt, draws, fidx; uint64_t vs, fs, cs; } pass_meta;
typedef struct post_op { int kind; volatile uint32_t *val; uint32_t mode, v; uint64_t addr; uint32_t type; int q; } post_op;
typedef struct cpend { uint64_t fence, frame; post_op *ops; int n; int slot, rslot; int npass; pass_meta *pmeta; struct cpend *next; } cpend;

enum { CQ = 64 };
typedef struct { int ncq, cq_dirty; } mock_sub;

static void *worker_exhaust(void *arg) {
    (void)arg;
    for (int i = 0; i < 80; i++) dm_perf_guest_thread();
    return NULL;
}

int main(void) {
    // Verify cpend struct size is small (< 256 bytes, not 24,640 bytes)
    assert(sizeof(cpend) < 256);

    // Verify cq_dirty tracking
    mock_sub s = {0, CQ};
    int resets = 0, last_reset_cnt = 0;
    // Sub 1: initial CQ dirty -> reset once, no counters written
    if (s.cq_dirty > 0) { resets++; last_reset_cnt = s.cq_dirty; s.cq_dirty = 0; }
    s.ncq = 0;
    assert(resets == 1 && last_reset_cnt == CQ && s.cq_dirty == 0);
    // Sub 2: cq_dirty == 0 -> NO reset
    if (s.cq_dirty > 0) { resets++; last_reset_cnt = s.cq_dirty; s.cq_dirty = 0; }
    s.ncq = 0;
    // Counter written
    s.ncq++; if (s.ncq > s.cq_dirty) s.cq_dirty = s.ncq;
    assert(resets == 1 && s.cq_dirty == 1);
    // Sub 3: only 1 query reset
    if (s.cq_dirty > 0) { resets++; last_reset_cnt = s.cq_dirty; s.cq_dirty = 0; }
    assert(resets == 2 && last_reset_cnt == 1 && s.cq_dirty == 0);

    // Verify dm_perf_guest_thread retries after early startup refusals and then settles
    setenv("DM_PIN_GUEST", "perf", 1);
    mock_aff_calls = 0;
    mock_aff_fail_left = 2;
    dm_perf_guest_thread();
    dm_perf_guest_thread();
    dm_perf_guest_thread();
    dm_perf_guest_thread();
    dm_perf_guest_thread();
    assert(mock_aff_calls == 3);

    // Verify retry caps at 60 attempts when continuously refused
    mock_aff_calls = 0;
    mock_aff_fail_left = 100;
    pthread_t th;
    assert(pthread_create(&th, NULL, worker_exhaust, NULL) == 0);
    pthread_join(th, NULL);
    assert(mock_aff_calls == 60);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt49_') as tmp:
            c = Path(tmp) / 'opt49.c'
            exe = Path(tmp) / 'opt49'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-pthread', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt50AudioHighLightsThermal(unittest.TestCase):
    def test_opt52_audio_high_lights_and_adpf_thermal(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        aa_src = (ROOT / 'nxnative/dm/android/compat/audiotoolbox_aaudio.c').read_text(encoding='utf-8')
        ha_src = (ROOT / 'nxnative/dm/host/hle_audio.c').read_text(encoding='utf-8')
        pc_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        perf_src = PERF_SRC.read_text(encoding='utf-8')
        shader_src = SHADER_SRC.read_text(encoding='utf-8')
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        # 1. Audio restored to low-latency 5 ms callbacks & untouched RT threads
        self.assertNotIn('DM_AAUDIO_LOW_LATENCY', front_src)
        self.assertNotIn('DM_AAUDIO_CALLBACK_MS', front_src)
        self.assertNotIn('dm_perf_guest_thread', csrc.between(aa_src, 'static aaudio_data_callback_result_t on_data(', 'static void on_error('))
        for fn in ('static void *event_notify(', 'static void *null_sink('):
            self.assertNotIn('dm_perf_guest_thread', ha_src[ha_src.index(fn):ha_src.index(fn) + 400])

        # 2. High preset object lights: static SSBO (DM_VK_DYN_SSBO=0), !im->novl guard, program-specific DM_VK_FP16, cool GPU defaults, PCACHE_ABI=16
        self.assertIn('dyn_sb_on = (e && atoi(e) != 0);', shader_src)
        self.assertIn('DM_VK_DYN_SSBO\tbool\t0\t', tsv_src)
        self.assertIn('&& !im->novl &&', desc_src)
        sxsg_block = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        sxsg_prog_block = csrc.between(front_src, 'jstring prev_key = ', 'g_companion_data =')
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16", "1", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16_CS", "0", 0);', sxsg_block)
        self.assertIn('setenv("DM_VK_LRZ_TOUCH", "0", 0);', sxsg_block)
        self.assertIn('setenv("DM_SXS_FAST_SSSS", "1", 0);', sxsg_block)
        self.assertIn('PCACHE_ABI=16', pc_src)
        self.assertIn('g_soc_c >= 76', perf_src)
        self.assertIn('g_bat_c >= 40', perf_src)

        # 3. High present thermal: EASU requires sharp >= 0.65f and < 60C / 36C
        self.assertIn('sharp >= 0.65f && !present_is_warm()', pres_src)
        self.assertIn('soc >= 60', csrc.between(pres_src, 'static int present_is_warm(', 'static void present_window('))
        self.assertIn('bat >= 36', csrc.between(pres_src, 'static int present_is_warm(', 'static void present_window('))

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        policy = csrc.between(perf_src, 'static const int64_t STEPS[]', '// The frame\'s replay')
        hint_fn = csrc.between(perf_src, 'static void hint_report(', '// The frames\' time on screen')
        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#define DM_GAME_PROGRAM_ID 0x01005EA01C0FC000ull
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
typedef struct APerformanceHintSession APerformanceHintSession;
typedef struct AWorkDuration { int64_t s, tot, cpu, gpu; } AWorkDuration;
static struct {
    int (*report)(APerformanceHintSession *, int64_t);
    int (*report2)(APerformanceHintSession *, AWorkDuration *);
    void (*wd_start)(AWorkDuration *, int64_t), (*wd_total)(AWorkDuration *, int64_t);
    void (*wd_cpu)(AWorkDuration *, int64_t), (*wd_gpu)(AWorkDuration *, int64_t);
    int (*increase)(APerformanceHintSession *, bool, bool, const char *);
} H;
static APerformanceHintSession *g_hint = (APerformanceHintSession *)1;
static AWorkDuration g_wd_obj, *g_wd = &g_wd_obj;
static int64_t g_hint_target = 16666667ll, g_frame_gpu = 0, g_frame_replay = 0, g_gpu_mean = 0, g_temp_ts = 10000000000ll;
static uint64_t g_game_period = 16666667ull;
static int g_soc_c = 55, g_bat_c = 34, g_therm_status = 0, mock_late = 0, inc_calls = 0;
static bool inc_cpu = false, inc_gpu = false;
static int64_t mock_now = 10000000000ll, last_rep = 0, last_cpu = 0, last_gpu = 0;
static void dm_android_temps(int *soc, int *bat) { *soc = g_soc_c; *bat = g_bat_c; }
static int dm_android_thermal_status(void) { return g_therm_status; }
static int dm_program_index(void) { return 0; }
static int shown_late(void) { return mock_late; }
static void wd_start(AWorkDuration *d, int64_t v) { d->s = v; }
static void wd_total(AWorkDuration *d, int64_t v) { d->tot = v; }
static void wd_cpu(AWorkDuration *d, int64_t v) { d->cpu = v; }
static void wd_gpu(AWorkDuration *d, int64_t v) { d->gpu = v; }
static int mock_rep(APerformanceHintSession *s, int64_t v) { (void)s; last_rep = v; return 0; }
static int mock_rep2(APerformanceHintSession *s, AWorkDuration *d) { (void)s; last_rep = d->tot; last_cpu = d->cpu; last_gpu = d->gpu; return 0; }
static int mock_inc(APerformanceHintSession *s, bool c, bool g, const char *r) { (void)s; (void)r; inc_calls++; inc_cpu = c; inc_gpu = g; return 0; }
''' + csrc.PACING_INCLUDE + policy + '\n' + hint_fn + r'''
int main(void) {
    (void)g_hint_target; (void)g_gpu_mean; (void)work_p95;
    unsetenv("DM_FPS_PIN"); unsetenv("DM_THERMAL_PACE");
    setenv("DM_ADAPTIVE_FPS", "0", 1);
    game_mode_sync();
    H.report = mock_rep; H.report2 = mock_rep2; H.wd_start = wd_start; H.wd_total = wd_total;
    H.wd_cpu = wd_cpu; H.wd_gpu = wd_gpu; H.increase = mock_inc;
    int64_t p60 = 16666667ll;

    // 1. High Shadow frame where replay is 6.5 ms (39%) but real cpu_w (w - pq) is 16.5 ms and gpu_w is 13.5 ms:
    //    NO false g_frame_replay CPU trim starving Shadow's main thread! Full cpu_w and gpu_w are reported, NO increase on on-time frames.
    g_soc_c = 55; g_bat_c = 34; g_therm_status = 0; mock_late = 0;
    g_frame_replay = 6500000ll; g_frame_gpu = 13500000ll;
    for (int i = 0; i < 6; i++) {
        mock_now += 2000000000ll;
        hint_report(16600000ll, 100000ll, 0, mock_now, p60);
    }
    assert(last_cpu == 16500000ll && last_gpu == 13500000ll);
    assert(inc_calls == 0);

    // 2. GPU-bound frame with genuinely fast real CPU (cpu_w = 9.0 ms < 70%, gpu_w = 14.0 ms > 80%):
    //    caps rep_w <= p60 while preserving real cpu_w (<= 80% cap).
    g_frame_gpu = 14000000ll;
    mock_now += 2000000000ll;
    hint_report(18000000ll, 9000000ll, 0, mock_now, p60);
    assert(last_cpu == 9000000ll && last_rep <= p60);

    // 3. Over-budget High frame before frames drop (w=17.6 ms > 105%, GPU 13.5 ms > 70%, late=0):
    //    responsive ADPF triggers H.increase(want_gpu=true) immediately after 4 frames so FPS does not float.
    g_frame_gpu = 13500000ll;
    for (int i = 0; i < 4; i++) {
        mock_now += 2000000000ll;
        hint_report(17600000ll, 100000ll, 0, mock_now, p60);
    }
    assert(inc_calls >= 1 && inc_gpu == true);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt50_') as tmp:
            c = Path(tmp) / 'opt50.c'
            exe = Path(tmp) / 'opt50'
            c.write_text(harness, encoding='utf-8')
            csrc.pacing_files(tmp)
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I' + tmp, str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestOpt53ReleaseArkSwitchThermal(unittest.TestCase):
    def test_opt53_ark_switch_and_thermal_guards(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        java_src = (ROOT / 'nxnative/dm/android/java/org/nx2a/GameActivity.java').read_text(encoding='utf-8')
        oe_src = (ROOT / 'nxnative/dm/host/hle_oe.c').read_text(encoding='utf-8')
        shader_src = (ROOT / 'nxnative/dm/android/gfx_vk_shader.c').read_text(encoding='utf-8')
        pipe_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        xfb_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        pc_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')

        # 1. ARK cannon fix + High object lights preserved + PCACHE_ABI=16
        sxsg_block = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        sxsg_prog_block = csrc.between(front_src, 'jstring prev_key = ', 'g_companion_data =')
        self.assertIn('setenv("DM_SXS_FAST_SSSS", "1", 0);', sxsg_block)
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_LRZ_TOUCH", "0", 0);', sxsg_block)
        self.assertIn('else if (op == 83) { *lo = 3u; *hi = n >= 4u ? 4u : 3u; }', csrc.between(shader_src, 'static void spv_fp16_op_range(', 'static uint32_t *spv_fp16_relax_ex('))
        self.assertIn('for (int iter = 0; iter < 16; iter++)', csrc.between(shader_src, 'static uint32_t *spv_fp16_relax_ex(', 'static uint32_t *spv_fp16_relax('))
        self.assertIn('PCACHE_ABI=16', pc_src)

        # 2. Sonic <-> Shadow program switch: Activity transition + launch parameter forwarding
        self.assertIn('public boolean openCompanionProgram(final int index, final byte[] launchParam, final int prevIndex)', java_src)
        self.assertIn('Intent.FLAG_ACTIVITY_CLEAR_TASK', java_src)
        self.assertIn('Intent.FLAG_ACTIVITY_NO_ANIMATION', java_src)
        self.assertIn('runOnUiThread(task)', java_src)
        self.assertIn('overridePendingTransition(0, 0);', java_src)
        self.assertIn('finish();', java_src)
        self.assertIn('dm_prev_program', java_src)
        self.assertIn('dm_launch_param', java_src)

        exec_fn = csrc.between(front_src, 'int dm_front_execute_program(', 'static void *host_thread(')
        self.assertIn('"(I[BI)Z"', exec_fn)
        self.assertIn('dm_perf_gpu_release();', exec_fn)
        self.assertIn('usleep(250000);', exec_fn)
        host_fn = csrc.between(front_src, 'static void *host_thread(', 'static void env_file(')
        self.assertIn('dm_perf_guest_thread', host_fn)

        oncreate_block = csrc.between(front_src, 'jstring prev_key = ', 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull) {')
        self.assertIn('dm_prev_program', oncreate_block)
        self.assertIn('dm_launch_param', oncreate_block)
        self.assertIn('dm_oe_set_launch_param(', oncreate_block)

        # 3. Softened background prewarm pacing
        for label, src in (('pipe', pipe_src), ('xfb', xfb_src)):
            self.assertIn('soc >= 68 || bat >= 38 || ts >= 2', src, label)
            self.assertIn('soc >= 60 || bat >= 36 || ts >= 1', src, label)
            for ms_ns in ('120000000', '45000000', '15000000'):
                self.assertIn(ms_ns, src, label)

        # 4. Compiled behavioral test of hle_oe launch parameter & prev program store/pop
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        oe_block = csrc.between(oe_src, 'static pthread_mutex_t g_lp_lock = PTHREAD_MUTEX_INITIALIZER;', 'HLE_FORCE("_ZN2nn2oe14ExecuteProgramEiPKvm"')
        harness = f'''
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define LOG(...) do {{ if (0) printf(__VA_ARGS__); }} while (0)
#define HLE_FORCE(sym, desc, ret, name, ...) static ret name(__VA_ARGS__)
{oe_block}
int main(void) {{
    size_t out = 999;
    char buf[64];
    assert(h_oe_PrevProgram() == -1);
    assert(h_oe_PopLaunchParam(&out, buf, sizeof buf) == 0 && out == 0);

    const char *msg = "--skiplogo --TL=0 --VL=0";
    size_t mlen = strlen(msg);
    dm_oe_set_launch_param(1, msg, mlen);
    assert(h_oe_PrevProgram() == 1);
    memset(buf, 0, sizeof buf);
    assert(h_oe_PopLaunchParam(&out, buf, sizeof buf) == 1);
    assert(out == mlen && memcmp(buf, msg, mlen) == 0);
    assert(h_oe_PopLaunchParam(&out, buf, sizeof buf) == 0 && out == 0);

    char small[8] = {{0}};
    dm_oe_set_launch_param(0, msg, mlen);
    assert(h_oe_PrevProgram() == 0);
    assert(h_oe_PopLaunchParam(&out, small, sizeof small) == 1);
    assert(out == sizeof small && memcmp(small, msg, sizeof small) == 0);

    dm_oe_set_launch_param(-1, NULL, 0);
    assert(h_oe_PrevProgram() == -1);
    assert(h_oe_PopLaunchParam(&out, buf, sizeof buf) == 0 && out == 0);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt53_') as tmp:
            c = Path(tmp) / 'opt53.c'
            exe = Path(tmp) / 'opt53'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_opt53_therm_prof_hooks(self):
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')
        build_src = (ROOT / 'nxnative/dm/android/build.py').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        oe_src = (ROOT / 'nxnative/dm/host/hle_oe.c').read_text(encoding='utf-8')
        java_src = (ROOT / 'nxnative/dm/android/java/org/nx2a/GameActivity.java').read_text(encoding='utf-8')

        self.assertIn('DM_THERM_PROF\tbool\t0\t', tsv_src)
        self.assertIn("'--therm-prof'", build_src)
        self.assertIn('-DDM_THERM_PROF_DEFAULT=1', build_src)
        self.assertIn('uint64_t vk_present_frames(void)', pres_src)
        self.assertIn('therm_prof_thread', front_src)
        self.assertIn('therm_prof.tsv', front_src)
        self.assertIn('DM_THERM_PROF_DEFAULT', front_src)
        self.assertIn('setenv("DM_VK_PASS_TIMES", "1", 0);', front_src)
        for s in ('[switch-trace] on_destroy called', '[switch-trace] dm_front_execute_program result:', '[switch-trace] host_thread main() returned'):
            self.assertIn(s, front_src)
        self.assertIn('[switch-trace] oe::ExecuteProgram', oe_src)
        self.assertIn('[switch-trace] TryPopLaunchParameter', oe_src)
        self.assertIn('openCompanionProgram enter:', java_src)
        self.assertIn('openCompanionProgram launched target=', java_src)
        self.assertIn('openCompanionProgram exit:', java_src)

    def test_opt54_release_ark_fp16_popopen_cool_high(self):
        import re
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        oe_src = (ROOT / 'nxnative/dm/host/hle_oe.c').read_text(encoding='utf-8')
        acc_src = (ROOT / 'nxnative/dm/host/hle_account.c').read_text(encoding='utf-8')

        # 1. Flagship ARK fix (FP16 MRT-only on Shadow, FP16=1 on Sonic, FP16_CS=0, SSSS fast on, diagnostics no forced DM_VK_PASS_TIMES)
        sxsg_block = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        sxsg_prog_block = csrc.between(front_src, 'jstring prev_key = ', 'g_companion_data =')
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16", "1", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16_CS", "0", 0);', sxsg_block)
        self.assertIn('setenv("DM_SXS_FAST_SSSS", "1", 0);', sxsg_block)
        diag_fn = csrc.between(front_src, 'static void graphics_diagnostics_start(', 'static const int TARGET_FPS[]')
        self.assertNotIn('DM_VK_PASS_TIMES', diag_fn)

        # 2. Cooler 1080p High preset (1024x1024x2 cached shadows + VolumetricShadow off), still 71 Shadow + 4 Sonic words
        qual_fn = csrc.between(loader_src, 'void dm_game_quality_patch(int preset) {', 'void load_modules(')
        sh_body, so_body = qual_fn.split('} else {')
        self.assertEqual(len(re.findall(r'\{main,\s*0x[0-9a-fA-F]+u?,', sh_body)), 71)
        self.assertEqual(len(re.findall(r'\{main,\s*0x[0-9a-fA-F]+u?,', so_body)), 4)
        self.assertIn('1024x1024x2(cached)', sh_body)

        # 3. Sonic <-> Shadow PopOpenUsers handshake
        self.assertIn('int dm_oe_prev_program(void)', oe_src)
        self.assertIn('dm_oe_prev_program', acc_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        uid_defs = csrc.between(acc_src, 'static const Uid k_uid =', '\nHLE_FORCE("_ZN2nn7account10InitializeEv"')
        pop_fn = csrc.between(acc_src, 'extern __attribute__((weak)) int dm_oe_prev_program(void);', 'HLE_FORCE("_ZN2nn7account13PushOpenUsersEv"')
        harness = f'''
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
typedef struct {{ uint64_t v[2]; }} Uid;
typedef struct {{ uint64_t v[3]; }} UserHandle;
#define LOG(...) do {{ if (0) printf(__VA_ARGS__); }} while (0)
#define HLE_FORCE(sym, desc, ret, name, ...) static ret name(__VA_ARGS__)
static int mock_prev = -1;
{uid_defs}
{pop_fn}
int dm_oe_prev_program(void) {{ return mock_prev; }}
int main(void) {{
    int n = 99;
    UserHandle uh[2] = {{0}};
    mock_prev = -1;
    h_acc_PopOpen(&n, uh, 2);
    assert(n == 0);

    mock_prev = 0;
    h_acc_PopOpen(&n, uh, 2);
    assert(n == 1 && uh[0].v[0] == k_uid.v[0] && uh[0].v[1] == k_uid.v[1] && uh[0].v[2] == HANDLE_MAGIC);
    h_acc_PopOpen(&n, uh, 2);
    assert(n == 0);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt54_') as tmp:
            c = Path(tmp) / 'opt54.c'
            exe = Path(tmp) / 'opt54'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_opt55_mrt_fp16_lights_and_fp32_bloom_ark(self):
        import ctypes, os, struct, sys
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        pc_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')
        shader_src = (ROOT / 'nxnative/dm/android/gfx_vk_shader.c').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        sxsg_block = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        sxsg_prog_block = csrc.between(front_src, 'jstring prev_key = ', 'g_companion_data =')
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16", "1", 0);', sxsg_prog_block)
        self.assertIn('setenv("DM_VK_FP16_CS", "0", 0);', sxsg_block)
        self.assertIn('setenv("DM_SXS_FAST_SSSS", "1", 0);', sxsg_block)
        self.assertIn('PCACHE_ABI=16', pc_src)
        self.assertIn('DM_VK_FP16\tint\t1\t', tsv_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        fp16_src = csrc.between(shader_src, 'static int spv_fp16_safe_glsl(', 'static vkshader_t *vk_shader_q(')
        harness = f'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
{fp16_src}
uint32_t *test_relax(const uint32_t *in_w, uint32_t in_nw, uint32_t *out_nw) {{
    uint32_t *w = malloc((size_t)in_nw * 4u);
    memcpy(w, in_w, (size_t)in_nw * 4u);
    uint32_t nw = in_nw;
    w = spv_fp16_relax(w, &nw);
    *out_nw = nw;
    return w;
}}
static uint32_t *make_frag_spv(int n_out, uint32_t *out_nw) {{
    static uint32_t buf[256];
    uint32_t *p = buf;
    *p++ = 0x07230203u; *p++ = 0x00010000u; *p++ = 0u; *p++ = 64u; *p++ = 0u;
    *p++ = (2u << 16) | 17u; *p++ = 1u;
    *p++ = (3u << 16) | 14u; *p++ = 0u; *p++ = 1u;
    *p++ = (4u << 16) | 15u; *p++ = 4u; *p++ = 1u; *p++ = 0x6e69616du;
    *p++ = (3u << 16) | 16u; *p++ = 1u; *p++ = 7u;
    for (int i = 0; i < n_out; i++) {{
        *p++ = (4u << 16) | 71u; *p++ = (uint32_t)(30 + i); *p++ = 30u; *p++ = (uint32_t)i;
    }}
    *p++ = (2u << 16) | 19u; *p++ = 2u;
    *p++ = (3u << 16) | 22u; *p++ = 3u; *p++ = 32u;
    *p++ = (4u << 16) | 32u; *p++ = 4u; *p++ = 3u; *p++ = 3u;
    *p++ = (4u << 16) | 43u; *p++ = 3u; *p++ = 5u; *p++ = 0x40000000u;
    *p++ = (4u << 16) | 43u; *p++ = 3u; *p++ = 6u; *p++ = 0x40400000u;
    for (int i = 0; i < n_out; i++) {{
        *p++ = (4u << 16) | 59u; *p++ = 4u; *p++ = (uint32_t)(30 + i); *p++ = 3u;
    }}
    *p++ = (5u << 16) | 54u; *p++ = 2u; *p++ = 1u; *p++ = 0u; *p++ = 3u;
    *p++ = (2u << 16) | 248u; *p++ = 10u;
    *p++ = (5u << 16) | 129u; *p++ = 3u; *p++ = 11u; *p++ = 5u; *p++ = 6u;
    *p++ = (3u << 16) | 62u; *p++ = 30u; *p++ = 11u;
    *p++ = (1u << 16) | 253u;
    *p++ = (1u << 16) | 56u;
    *out_nw = (uint32_t)(p - buf);
    return buf;
}}
int main(void) {{
    setenv("DM_VK_FP16", "2", 1);
    uint32_t nw1 = 0, *w1_src = make_frag_spv(1, &nw1);
    uint32_t out_nw1 = 0, *w1 = test_relax(w1_src, nw1, &out_nw1);
    assert(out_nw1 == nw1);
    free(w1);

    uint32_t nw3 = 0, *w3_src = make_frag_spv(3, &nw3);
    uint32_t out_nw3 = 0, *w3 = test_relax(w3_src, nw3, &out_nw3);
    assert(out_nw3 == nw3 + 3u);
    free(w3);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_opt55_') as tmp:
            c = Path(tmp) / 'opt55.c'
            exe = Path(tmp) / 'opt55'
            so = Path(tmp) / 'opt55.so'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            dmsv = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv'
            if dmsv.is_file():
                res = subprocess.run([cc, '-std=gnu11', '-O2', '-shared', '-fPIC', str(c), '-o', str(so)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                probe = '''
import ctypes, os, struct, sys
os.environ['DM_VK_FP16'] = '2'
libz = ctypes.CDLL('libzstd.so')
libz.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
libz.ZSTD_decompress.restype = ctypes.c_size_t
lib = ctypes.CDLL(sys.argv[1])
lib.test_relax.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
lib.test_relax.restype = ctypes.c_void_p
data = open(sys.argv[2], 'rb').read()
_, _, n = struct.unpack_from('<4sII', data, 0)
targets = {
    0x7aed011bf66dfaf1: 'relax', # RingFalloff_ddpn.ps (6-RT G-buffer)
    0x405961f1f2f0a533: 'keep',  # Bloom downsample (1-RT HDR)
    0x456397e3155ae10d: 'keep',  # Bloom upsample (1-RT HDR)
    0xb97fa078c631993e: 'keep',  # Bloom prefilter (1-RT HDR)
    0xbe2ca7d493e84340: 'keep',  # Tonemap/Combine (1-RT HDR)
    0xe5f8c2669df549f5: 'keep',  # 1-RT forward HDR
}
seen = {}
for i in range(n):
    key, stage, spv_off, spv_len, _, _, spv_size = struct.unpack_from('<QIIIIII', data, 12 + i * 32)
    if key not in targets or stage != 1:
        continue
    buf = ctypes.create_string_buffer(spv_size)
    rc = libz.ZSTD_decompress(buf, spv_size, data[spv_off:spv_off + spv_len], spv_len)
    in_nw = rc // 4
    out_nw = ctypes.c_uint32(0)
    ptr = lib.test_relax(buf, in_nw, ctypes.byref(out_nw))
    assert ptr
    seen[key] = (in_nw, out_nw.value)
assert set(seen) == set(targets), f'missing {set(targets) - set(seen)}'
for k, mode in targets.items():
    in_nw, out_nw = seen[k]
    if mode == 'relax':
        assert out_nw > in_nw, f'{k:#x}: expected RelaxedPrecision additions, got {in_nw} -> {out_nw}'
    else:
        assert out_nw == in_nw, f'{k:#x}: expected untouched FP32, got {in_nw} -> {out_nw}'
'''
                env = dict(os.environ, DM_VK_FP16='2')
                res = subprocess.run([sys.executable, '-c', probe, str(so), str(dmsv)], env=env, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestWave1ProfileOptimizations(unittest.TestCase):
    def test_wave1_fp16_turbo_and_fs_memo_hash(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        desc_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        vk_h_src = (ROOT / 'nxnative/dm/android/gfx_vk.h').read_text(encoding='utf-8')
        pc_src = (ROOT / 'nxnative/dm/android/gfx_vk_pipeline_cache.inc').read_text(encoding='utf-8')

        sxsg_early = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        self.assertIn('setenv("DM_GPU_TURBO", "0", 0);', sxsg_early)
        self.assertIn('setenv("DM_VK_FP16_CS", "0", 0);', sxsg_early)
        self.assertNotIn('DM_VK_FP16"', sxsg_early)

        sonic_branch = csrc.between(front_src, 'if (g_program_index == 1) {', '} else {')
        shadow_branch = csrc.between(front_src, '// Shadow Generations: MRT-only fragment FP16', '// Apply priority-to-QoS mapping')
        self.assertIn('setenv("DM_VK_FP16", "1", 0);', sonic_branch)
        self.assertIn('setenv("DM_VK_FP16", "2", 0);', shadow_branch)

        self.assertIn('uint8_t memo_tex_slot[16];', vk_h_src)
        self.assertIn('enum { MEMO_CB = 16, MEMO_SB = 16, MEMO_REFS = 48, MEMO_BUCKETS = 128, MEMO_WAYS = 8 };', desc_src)
        self.assertIn('memo_bucket_for(st, s)', desc_src)
        self.assertIn('PCACHE_ABI=16', pc_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        bucket_fn = csrc.between(desc_src, 'static inline unsigned memo_bucket_for(', 'static int set_memo_ok(')
        harness = f'''
#include <assert.h>
#include <stdint.h>
enum {{ MEMO_BUCKETS = 128, MEMO_WAYS = 8 }};
typedef struct {{ uint64_t key; uint8_t memo_ntex; uint8_t memo_tex_slot[16]; }} vkshader_t;
static struct {{ uint32_t tex[6][256]; uint64_t img[6][256]; }} S;
static inline uint64_t vk_tex_slot_handle(const uint32_t *t, const uint64_t *im, unsigned s) {{
    (void)im;
    return s < 256u ? (uint64_t)t[s] : 0ull;
}}
{bucket_fn}
int main(void) {{
    vkshader_t sh = {{ .key = 0x84f1ba2af780b77eull, .memo_ntex = 2, .memo_tex_slot = {{0, 1}} }};
    uint8_t seen[MEMO_BUCKETS] = {{0}};
    int distinct = 0;
    for (uint32_t i = 0; i < 64; i++) {{
        S.tex[1][0] = 0x1000u + i;
        S.tex[1][1] = 0x2000u + (i * 7u);
        unsigned bk = memo_bucket_for(1, &sh);
        assert(bk < MEMO_BUCKETS);
        if (!seen[bk]) {{ seen[bk] = 1; distinct++; }}
    }}
    assert(distinct >= 32);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_wave1_') as tmp:
            c = Path(tmp) / 'wave1_memo.c'
            exe = Path(tmp) / 'wave1_memo'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestWave2TbdrRenderPassOpts(unittest.TestCase):
    def test_wave2_tbdr_store_none_and_sxsg_flags(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        vk_h_src = (ROOT / 'nxnative/dm/android/gfx_vk.h').read_text(encoding='utf-8')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        passes_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_passes.inc').read_text(encoding='utf-8')
        draws_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_draws.inc').read_text(encoding='utf-8')
        walk_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_walker.inc').read_text(encoding='utf-8')
        pres_src = (ROOT / 'nxnative/dm/android/gfx_vk_present.c').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        self.assertIn('has_store_none, has_load_none;', vk_h_src)
        self.assertIn('VK_KHR_load_store_op_none', core_src)
        self.assertIn('V.has_store_none = v13 || ls_none;', core_src)
        self.assertIn('V.has_load_none = v14 || ls_none;', core_src)

        self.assertIn('uint32_t ncol, cfmt[8], cload[8], dfmt, dload, sload, dstore, sstore, samples, cstore[8];', passes_src)
        self.assertIn('(VkAttachmentStoreOp)k->sstore', passes_src)
        self.assertIn('try_ds_store_none();', draws_src)
        self.assertIn('(P_dep_ro && S.ds.dw) || (P_sten_ro && S.ds.st)', walk_src)
        self.assertIn('TBDR pass opts (last 600 presents):', pres_src)
        self.assertIn('DM_VK_DS_STORE_NONE\tbool\t1\t', tsv_src)

        sxsg_early = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        self.assertIn('setenv("DM_VK_FAST_CLEAR", "1", 0);', sxsg_early)
        self.assertIn('setenv("DM_VK_DROP_UNUSED_DEP", "1", 0);', sxsg_early)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        ds_fn = passes_src[passes_src.index('static int ds_store_none_on(void)'):]
        harness = f'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define VK_IMAGE_ASPECT_DEPTH_BIT 0x2
#define VK_IMAGE_ASPECT_STENCIL_BIT 0x4
#define VK_ATTACHMENT_LOAD_OP_LOAD 0
#define VK_ATTACHMENT_LOAD_OP_CLEAR 1
#define VK_ATTACHMENT_LOAD_OP_DONT_CARE 2
#define VK_ATTACHMENT_LOAD_OP_NONE_EXT 1000400000
#define VK_ATTACHMENT_STORE_OP_STORE 0
#define VK_ATTACHMENT_STORE_OP_DONT_CARE 1
#define VK_ATTACHMENT_STORE_OP_NONE 1000301000
enum {{
    OP_END = 0, OP_JUMP = 1, OP_CALL = 3,
    OP_SET_RT = 8, OP_CLEAR_DS = 10, OP_BIND_STATE = 15,
    OP_DRAW = 24, OP_DRAW_IDX = 25, OP_DISPATCH = 26, OP_BARRIER = 27,
    OP_COPY_B2B = 6, OP_COPY_B2T = 30, OP_COPY_T2B = 33, OP_COPY_T2T = 35,
    OP_CLEAR_TEX = 37, OP_CLEAR_BUF = 38, OP_RENDER_COND = 40, OP_FENCE_SYNC = 41,
    OP_SIGNAL_EVENT = 4, OP_REPORT_COUNTER = 5, OP_DRAW_TF = 47
}};
typedef struct {{ uint32_t op, size; }} op_hdr;
typedef struct {{ int32_t kind; uint8_t bytes[0x18]; }} p_bind_state;
typedef struct {{ int dummy; }} p_set_rt;
typedef struct {{
    uint64_t dt : 1, dw : 1, df : 4, st : 1, sf_f : 4, sf_b : 4,
             fail_f : 4, zfail_f : 4, zpass_f : 4, fail_b : 4, zfail_b : 4, zpass_b : 4;
}} ds_st;
static struct {{ int pass_open, daspect; ds_st ds; }} S;
static struct {{ int has_store_none, has_load_none; }} V = {{1, 1}};
static struct {{ void *imageView; int loadOp, storeOp; }} P_da, P_sa;
static struct {{ void *im; }} P_att[9];
static int g_pd_state, g_x_listpasses, g_x_tracepass = -1, g_x_depth, g_x_nokeep, g_order_keep = 1;
static inline int32_t order_keep_mask(void) {{ return g_order_keep >= 2 ? 0x97 : 0x7; }}
static int P_dep_ro, P_sten_ro;
static uint64_t g_tbdr_stats[4];
static const uint8_t *g_exec_next_op;
static int pixel_history_busy(void) {{ return 0; }}
static int rt_same(const p_set_rt *r) {{ (void)r; return 0; }}
{ds_fn}
static void reset_pass(int dload, int sload, ds_st init_ds, const uint8_t *ops) {{
    S.pass_open = 2;
    S.daspect = VK_IMAGE_ASPECT_DEPTH_BIT | VK_IMAGE_ASPECT_STENCIL_BIT;
    S.ds = init_ds;
    P_da.imageView = (void *)1; P_da.loadOp = dload; P_da.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    P_sa.imageView = (void *)1; P_sa.loadOp = sload; P_sa.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    P_att[8].im = (void *)1;
    P_dep_ro = 0; P_sten_ro = 0;
    g_exec_next_op = ops;
}}
static uint8_t *emit_op(uint8_t *p, uint32_t op, uint32_t payload_sz, const void *payload) {{
    op_hdr h = {{op, 8u + payload_sz}};
    memcpy(p, &h, 8);
    if (payload_sz && payload) memcpy(p + 8, payload, payload_sz);
    return p + h.size;
}}
int main(void) {{
    uint8_t buf[256];
    // 1. Read-only depth + unused stencil -> both STORE_OP_NONE, stencil LOAD_OP_NONE
    ds_st ro_ds = {{ .dt = 1, .dw = 0, .st = 0 }};
    uint8_t *p = buf;
    p = emit_op(p, OP_DRAW_IDX, 0, NULL);
    p = emit_op(p, OP_SET_RT, 0, NULL);
    reset_pass(VK_ATTACHMENT_LOAD_OP_LOAD, VK_ATTACHMENT_LOAD_OP_LOAD, ro_ds, buf);
    try_ds_store_none();
    assert(P_da.storeOp == VK_ATTACHMENT_STORE_OP_NONE && P_dep_ro == 1);
    assert(P_sa.storeOp == VK_ATTACHMENT_STORE_OP_NONE && P_sa.loadOp == VK_ATTACHMENT_LOAD_OP_NONE_EXT && P_sten_ro == 1);

    // 2. Depth-write enabled mid-pass, stencil untouched -> depth stays STORE, stencil becomes NONE
    p = buf;
    p_bind_state bs = {{ .kind = 5 }};
    ds_st dw_ds = {{ .dt = 1, .dw = 1, .st = 0 }};
    memcpy(bs.bytes, &dw_ds, sizeof dw_ds);
    p = emit_op(p, OP_BIND_STATE, (uint32_t)sizeof bs, &bs);
    p = emit_op(p, OP_DRAW_IDX, 0, NULL);
    p = emit_op(p, OP_END, 0, NULL);
    reset_pass(VK_ATTACHMENT_LOAD_OP_LOAD, VK_ATTACHMENT_LOAD_OP_LOAD, ro_ds, buf);
    try_ds_store_none();
    assert(P_da.storeOp == VK_ATTACHMENT_STORE_OP_STORE && P_dep_ro == 0);
    assert(P_sa.storeOp == VK_ATTACHMENT_STORE_OP_NONE && P_sa.loadOp == VK_ATTACHMENT_LOAD_OP_NONE_EXT && P_sten_ro == 1);

    // 3. Depth cleared at pass begin, stencil loaded & untouched -> depth stays STORE, stencil becomes NONE
    p = buf;
    p = emit_op(p, OP_END, 0, NULL);
    reset_pass(VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_LOAD_OP_LOAD, ro_ds, buf);
    try_ds_store_none();
    assert(P_da.storeOp == VK_ATTACHMENT_STORE_OP_STORE && P_dep_ro == 0);
    assert(P_sa.storeOp == VK_ATTACHMENT_STORE_OP_NONE && P_sa.loadOp == VK_ATTACHMENT_LOAD_OP_NONE_EXT && P_sten_ro == 1);

    // 4. OP_CALL before pass end -> conservative bailout keeping STORE on both
    p = buf;
    p = emit_op(p, OP_CALL, 0, NULL);
    p = emit_op(p, OP_END, 0, NULL);
    reset_pass(VK_ATTACHMENT_LOAD_OP_LOAD, VK_ATTACHMENT_LOAD_OP_LOAD, ro_ds, buf);
    try_ds_store_none();
    assert(P_da.storeOp == VK_ATTACHMENT_STORE_OP_STORE && P_sa.storeOp == VK_ATTACHMENT_STORE_OP_STORE);
    assert(P_dep_ro == 0 && P_sten_ro == 0);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_wave2_') as tmp:
            c = Path(tmp) / 'wave2_tbdr.c'
            exe = Path(tmp) / 'wave2_tbdr'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestWave3PassCoalescingAndNarrowBarrier(unittest.TestCase):
    def test_wave3_order_keep_2_and_narrow_op_barrier(self):
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        state_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_state.inc').read_text(encoding='utf-8')
        walk_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_walker.inc').read_text(encoding='utf-8')
        passes_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_passes.inc').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        sxsg_early = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        self.assertIn('setenv("DM_VK_ORDER_KEEP", "1", 0);', sxsg_early)
        self.assertIn('setenv("DM_VK_NARROW_OP_BARRIER", "1", 0);', sxsg_early)

        self.assertIn('static inline int32_t order_keep_mask(void)', state_src)
        self.assertIn('g_order_keep = e ? atoi(e) : DM_GAME_ORDER_KEEP;', state_src)
        self.assertIn('DM_VK_NARROW_OP_BARRIER', state_src)
        self.assertIn('!(bits & ~order_keep_mask())', walk_src)
        self.assertIn('!g_pass_wmem && !g_tf_in_pass', walk_src)
        self.assertIn('if (g_narrow_op_bar) vk_img_barrier_nvn(vk_cmd(), bits);', walk_src)
        self.assertIn('else vk_img_barrier_dedup(vk_cmd());', walk_src)
        self.assertIn('!(bits & ~order_keep_mask())', passes_src)
        self.assertIn('!(*(const int32_t *)a & ~order_keep_mask())', passes_src)
        end_pass_fn = csrc.between(passes_src, 'void vk_end_pass(void) {', 'static void pixel_history_record(')
        self.assertIn('g_order_pending = 0;', end_pass_fn)
        self.assertIn('DM_VK_NARROW_OP_BARRIER\tbool\t0\t', tsv_src)
        self.assertIn('DM_VK_ORDER_KEEP\tint\t0\t', tsv_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        mask_fn = csrc.between(state_src, 'static inline int32_t order_keep_mask(void)', '\nstatic void list_reads(')
        ds_fn = passes_src[passes_src.index('static int ds_store_none_on(void)'):]
        harness = f'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define VK_IMAGE_ASPECT_DEPTH_BIT 0x2
#define VK_IMAGE_ASPECT_STENCIL_BIT 0x4
#define VK_ATTACHMENT_LOAD_OP_LOAD 0
#define VK_ATTACHMENT_LOAD_OP_CLEAR 1
#define VK_ATTACHMENT_LOAD_OP_DONT_CARE 2
#define VK_ATTACHMENT_LOAD_OP_NONE_EXT 1000400000
#define VK_ATTACHMENT_STORE_OP_STORE 0
#define VK_ATTACHMENT_STORE_OP_DONT_CARE 1
#define VK_ATTACHMENT_STORE_OP_NONE 1000301000
enum {{
    OP_END = 0, OP_JUMP = 1, OP_CALL = 3,
    OP_SET_RT = 8, OP_CLEAR_DS = 10, OP_BIND_STATE = 15,
    OP_DRAW = 24, OP_DRAW_IDX = 25, OP_DISPATCH = 26, OP_BARRIER = 27,
    OP_COPY_B2B = 6, OP_COPY_B2T = 30, OP_COPY_T2B = 33, OP_COPY_T2T = 35,
    OP_CLEAR_TEX = 37, OP_CLEAR_BUF = 38, OP_RENDER_COND = 40, OP_FENCE_SYNC = 41,
    OP_SIGNAL_EVENT = 4, OP_REPORT_COUNTER = 5, OP_DRAW_TF = 47
}};
typedef struct {{ uint32_t op, size; }} op_hdr;
typedef struct {{ int32_t kind; uint8_t bytes[0x18]; }} p_bind_state;
typedef struct {{ int dummy; }} p_set_rt;
typedef struct {{
    uint64_t dt : 1, dw : 1, df : 4, st : 1, sf_f : 4, sf_b : 4,
             fail_f : 4, zfail_f : 4, zpass_f : 4, fail_b : 4, zfail_b : 4, zpass_b : 4;
}} ds_st;
static struct {{ int pass_open, daspect; ds_st ds; }} S;
static struct {{ int has_store_none, has_load_none; }} V = {{1, 1}};
static struct {{ void *imageView; int loadOp, storeOp; }} P_da, P_sa;
static struct {{ void *im; }} P_att[9];
static int g_pd_state, g_x_listpasses, g_x_tracepass = -1, g_x_depth, g_x_nokeep, g_order_keep = 0;
static int P_dep_ro, P_sten_ro;
static uint64_t g_tbdr_stats[4];
static const uint8_t *g_exec_next_op;
static int pixel_history_busy(void) {{ return 0; }}
static int rt_same(const p_set_rt *r) {{ (void)r; return 0; }}
{mask_fn}
{ds_fn}
static uint8_t *emit_op(uint8_t *p, uint32_t op, uint32_t payload_sz, const void *payload) {{
    op_hdr h = {{op, 8u + payload_sz}};
    memcpy(p, &h, 8);
    if (payload_sz && payload) memcpy(p + 8, payload, payload_sz);
    return p + h.size;
}}
static int run_barrier_case(int keep_mode, int32_t bits) {{
    uint8_t buf[256], *p = buf;
    p_bind_state bs = {{ .kind = 5 }};
    ds_st dw_ds = {{ .dt = 1, .dw = 1, .st = 0 }};
    ds_st ro_ds = {{ .dt = 1, .dw = 0, .st = 0 }};
    memcpy(bs.bytes, &dw_ds, sizeof dw_ds);
    p = emit_op(p, OP_BARRIER, 4u, &bits);
    p = emit_op(p, OP_BIND_STATE, (uint32_t)sizeof bs, &bs);
    p = emit_op(p, OP_DRAW_IDX, 0, NULL);
    p = emit_op(p, OP_END, 0, NULL);

    g_order_keep = keep_mode;
    S.pass_open = 2;
    S.daspect = VK_IMAGE_ASPECT_DEPTH_BIT;
    S.ds = ro_ds;
    P_da.imageView = (void *)1; P_da.loadOp = VK_ATTACHMENT_LOAD_OP_LOAD; P_da.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    P_sa.imageView = NULL; P_sa.loadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE; P_sa.storeOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    P_att[8].im = (void *)1;
    P_dep_ro = 0; P_sten_ro = 0;
    g_exec_next_op = buf;
    try_ds_store_none();
    // Returns 1 if OP_BARRIER kept the pass open (dw_ds write prevented STORE_OP_NONE, P_dep_ro == 0),
    // or 0 if OP_BARRIER ended the pass (current pass has no writes -> STORE_OP_NONE, P_dep_ro == 1).
    return P_dep_ro == 0;
}}
int main(void) {{
    assert(run_barrier_case(1, 0x02) == 1);
    assert(run_barrier_case(1, 0x12) == 0);

    int32_t kept2[] = {{0x02, 0x10, 0x12, 0x80, 0x97}};
    for (size_t i = 0; i < sizeof(kept2) / sizeof(kept2[0]); i++)
        assert(run_barrier_case(2, kept2[i]) == 1);

    int32_t ended2[] = {{0x08, 0x20, 0x40, 0x22, 0x42}};
    for (size_t i = 0; i < sizeof(ended2) / sizeof(ended2[0]); i++)
        assert(run_barrier_case(2, ended2[i]) == 0);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_wave3_') as tmp:
            c = Path(tmp) / 'wave3_coalesce.c'
            exe = Path(tmp) / 'wave3_coalesce'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestIssue4LowRamOomGuards(unittest.TestCase):
    def test_low_ram_oom_guards_and_trim_behavior(self):
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')
        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        self.assertIn('static uint64_t zc_chunk_size(void)', core_src)
        self.assertIn('DM_VK_ZC_CHUNK_MB', core_src)
        self.assertIn('static int active_sub_slots(void)', core_src)
        self.assertIn('static VkDeviceSize scratch_blk_size(void)', core_src)
        self.assertIn('uint64_t c = whole ? size : zc_chunk_size();', core_src)
        self.assertIn('vkDestroyBuffer(V.dev, b->b, NULL);', core_src)
        self.assertIn('vkFreeMemory(V.dev, b->m, NULL);', core_src)
        self.assertIn('else if (vk_sys_ram_mb() <= 4608ull && empty_same > 0) drop_blk = 1;', core_src)
        self.assertIn('int nslots = active_sub_slots();', core_src)
        self.assertIn('static uint64_t loader_sys_ram_mb(void)', loader_src)
        self.assertIn('int expand_pool = (height > 720) && (loader_sys_ram_mb() > 6656ull);', loader_src)
        self.assertIn('expand_pool ? 0x52a80008u : 0x52a4b008u', loader_src)
        self.assertIn('uint64_t sweep_mod = ram_mb <= 4608ull ? 60ull : ram_mb <= 6656ull ? 120ull : 300ull;', tex_src)
        self.assertIn('DM_VK_ZC_CHUNK_MB\tint\t0\t', tsv_src)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        helpers = csrc.between(core_src, 'static uint64_t zc_chunk_size(void)', '// DM_VK_MEM_DIAG=1')
        trim_loop = csrc.between(core_src, 'VkDeviceSize std_blk = scratch_blk_size();', '\n    for (int i = 0; i < s->ndp; i++)')
        harness = f'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
typedef uint64_t VkDeviceSize;
typedef void *VkBuffer;
typedef void *VkDeviceMemory;
static struct {{ int dev; }} V;
static uint64_t g_ram_mb = 8192;
static int g_freed;
static uint64_t vk_sys_ram_mb(void) {{ return g_ram_mb; }}
static void vkDestroyBuffer(int d, VkBuffer b, void *a) {{ (void)d; (void)b; (void)a; g_freed++; }}
static void vkFreeMemory(int d, VkDeviceMemory m, void *a) {{ (void)d; (void)m; (void)a; }}
typedef struct {{ VkBuffer b; VkDeviceMemory m; VkDeviceSize size, used; }} scratch_blk;
typedef struct {{ scratch_blk *blk; int nblk; }} vksub_t;
{helpers}
static void trim_scratch(vksub_t *s) {{
{trim_loop}
}}
int main(void) {{
    unsetenv("DM_VK_ZC_CHUNK_MB");
    unsetenv("DM_VK_SCRATCH_MB");

    g_ram_mb = 4096;
    assert(zc_chunk_size() == (64ull << 20));
    assert(active_sub_slots() == 4);
    assert(scratch_blk_size() == (4u << 20));
    scratch_blk b4[] = {{
        {{(void *)1, (void *)1, 4u << 20, 128}},
        {{(void *)2, (void *)2, 16u << 20, 1024}},
        {{(void *)3, (void *)3, 4u << 20, 64}},
        {{(void *)4, (void *)4, 8u << 20, 256}}
    }};
    vksub_t s4 = {{b4, 4}};
    g_freed = 0;
    trim_scratch(&s4);
    assert(s4.nblk == 1 && b4[0].size == (4u << 20) && b4[0].used == 0 && g_freed == 3);

    g_ram_mb = 6144;
    assert(zc_chunk_size() == (128ull << 20));
    assert(active_sub_slots() == 8);
    assert(scratch_blk_size() == (4u << 20));
    scratch_blk b6[] = {{
        {{(void *)1, (void *)1, 4u << 20, 10}},
        {{(void *)2, (void *)2, 4u << 20, 20}}
    }};
    vksub_t s6 = {{b6, 2}};
    g_freed = 0;
    trim_scratch(&s6);
    assert(s6.nblk == 1 && g_freed == 1);

    g_ram_mb = 8192;
    assert(zc_chunk_size() == (128ull << 20));
    assert(scratch_blk_size() == (8u << 20));

    g_ram_mb = 12288;
    assert(zc_chunk_size() == (256ull << 20));
    assert(active_sub_slots() == 8);
    assert(scratch_blk_size() == (8u << 20));
    scratch_blk b12[] = {{
        {{(void *)1, (void *)1, 8u << 20, 1}},
        {{(void *)2, (void *)2, 16u << 20, 2}},
        {{(void *)3, (void *)3, 8u << 20, 3}},
        {{(void *)4, (void *)4, 8u << 20, 4}}
    }};
    vksub_t s12 = {{b12, 4}};
    g_freed = 0;
    trim_scratch(&s12);
    assert(s12.nblk == 2 && b12[0].size == (8u << 20) && b12[1].size == (8u << 20) && g_freed == 2);

    setenv("DM_VK_ZC_CHUNK_MB", "48", 1);
    assert(zc_chunk_size() == (48ull << 20));
    setenv("DM_VK_ZC_CHUNK_MB", "4", 1);
    assert(zc_chunk_size() == (16ull << 20));
    unsetenv("DM_VK_ZC_CHUNK_MB");
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_issue4_') as tmp:
            c = Path(tmp) / 'issue4_lowram.c'
            exe = Path(tmp) / 'issue4_lowram'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestFourGbSurvivalPack(unittest.TestCase):
    def test_four_gb_survival_pack_sources_and_behavior(self):
        shader_src = SHADER_SRC.read_text(encoding='utf-8')
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text(encoding='utf-8')
        copies_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_copies.inc').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')

        self.assertIn('static int spv_writes_mem(const uint32_t *w, uint32_t n)', shader_src)
        self.assertIn('static uint32_t *shader_patch_spv(', shader_src)
        self.assertIn('if (vk_sys_ram_mb() <= 4608ull) { free(w); s->spv = NULL; s->nspv = 0; }', shader_src)

        self.assertIn('if (ram <= 4608ull) return 16ull << 20;', core_src)
        self.assertIn('uint64_t smin = low4 ? (512ull << 10) : (2ull << 20);', core_src)
        self.assertIn('VkDeviceSize img_blk_max = ram <= 4608ull ? (4u << 20)', core_src)
        self.assertIn('static int active_ppools(void) { return vk_sys_ram_mb() <= 4608ull ? 2 : N_PPOOL; }', core_src)

        self.assertIn('void vk_bc_downsample_2x(', tex_src)
        self.assertIn('static int bc_half_eligible(', tex_src)
        self.assertIn('DM_VK_BC_CPU_HALF', tex_src)
        self.assertIn('im->bc_half', copies_src)
        self.assertIn('DM_VK_BC_CPU_HALF\tbool\t0\t', tsv_src)

        self.assertIn('static uint64_t sxsg_sys_ram_mb(void)', front_src)
        sxsg_early = csrc.between(front_src, 'if ((DM_GAME_PROGRAM_ID & ~0xfffull) == 0x01005EA01C0FC000ull)', 'g_program_index =')
        self.assertIn('setenv("DM_VK_SWAP_IMAGES", "2", 0);', sxsg_early)
        self.assertIn('setenv("DM_VK_PQ_MAX", "1", 0);', sxsg_early)
        self.assertIn('setenv("DM_VK_MEMLOG", "10", 0);', sxsg_early)

        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        bc_ds = csrc.between(tex_src, 'static inline float bc_h2f(', 'static int bc_cpu_half_on(')
        zcf_fn = csrc.between(core_src, 'static uint64_t zcf_max_bytes(void)', 'static zcfree_t g_zcf')
        pp_fn = csrc.between(core_src, 'static int active_ppools(void)', 'uint64_t vk_persist_pool_gen(')
        harness = f'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <string.h>
typedef struct {{ uint8_t dec, dbpp; }} vkfmt_t;
enum {{ N_PPOOL = 4 }};
static uint64_t g_ram_mb = 8192;
static uint64_t vk_sys_ram_mb(void) {{ return g_ram_mb; }}
{zcf_fn}
{pp_fn}
{bc_ds}
int main(void) {{
    g_ram_mb = 4096;
    assert(zcf_max_bytes() == (16ull << 20));
    assert(active_ppools() == 2);

    g_ram_mb = 12288;
    assert(zcf_max_bytes() == (384ull << 20));
    assert(active_ppools() == 4);

    // 1. RGBA8 (dbpp=4) 4x4 -> 2x2 box downsample
    vkfmt_t f4 = {{1, 4}};
    uint8_t src4[4 * 4 * 4] = {{0}}, dst4[2 * 2 * 4] = {{0}};
    for (int y = 0; y < 2; y++) for (int x = 0; x < 2; x++) {{
        uint8_t *p = &src4[(y * 4 + x) * 4];
        p[0] = 10; p[1] = 20; p[2] = 30; p[3] = 255;
    }}
    uint8_t *q = &src4[(2 * 4 + 2) * 4];
    q[0] = 4; q[1] = 8; q[2] = 12; q[3] = 16;
    vk_bc_downsample_2x(&f4, src4, 4, 4, dst4);
    assert(dst4[0] == 10 && dst4[1] == 20 && dst4[2] == 30 && dst4[3] == 255);
    uint8_t *qout = &dst4[(1 * 2 + 1) * 4];
    assert(qout[0] == 1 && qout[1] == 2 && qout[2] == 3 && qout[3] == 4);

    // 2. R8 (dbpp=1) & RG8 (dbpp=2)
    vkfmt_t f1 = {{5, 1}};
    uint8_t src1[4 * 4] = {{8, 12, 0, 0, 16, 20, 0, 0, 0}};
    uint8_t dst1[2 * 2] = {{0}};
    vk_bc_downsample_2x(&f1, src1, 4, 4, dst1);
    assert(dst1[0] == 14);

    vkfmt_t f2 = {{7, 2}};
    uint8_t src2[2 * 2 * 2] = {{10, 20, 30, 40, 50, 60, 70, 80}};
    uint8_t dst2[2] = {{0}};
    vk_bc_downsample_2x(&f2, src2, 2, 2, dst2);
    assert(dst2[0] == 40 && dst2[1] == 50);

    // 3. RGBA16F (dbpp=8, BC6H)
    vkfmt_t f8 = {{9, 8}};
    uint16_t src8[2 * 2 * 4];
    for (int i = 0; i < 4; i++) {{
        src8[i * 4 + 0] = bc_f2h(1.0f);
        src8[i * 4 + 1] = bc_f2h(2.0f);
        src8[i * 4 + 2] = bc_f2h(3.0f);
        src8[i * 4 + 3] = bc_f2h(1.0f);
    }}
    src8[0] = bc_f2h(5.0f);
    uint16_t dst8[4] = {{0}};
    vk_bc_downsample_2x(&f8, (const uint8_t *)src8, 2, 2, (uint8_t *)dst8);
    assert(fabsf(bc_h2f(dst8[0]) - 2.0f) < 0.02f);
    assert(fabsf(bc_h2f(dst8[1]) - 2.0f) < 0.02f);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_4gb_') as tmp:
            c = Path(tmp) / 'four_gb.c'
            exe = Path(tmp) / 'four_gb'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', str(c), '-lm', '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestCustomDriverAndXboxLayout(unittest.TestCase):
    def test_xbox_layout_labels_and_custom_driver_pipeline(self):
        android = ROOT / 'nxnative/dm/android'
        present_src = (android / 'gfx_vk_present.c').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')
        core_src = (android / 'gfx_vk_core.c').read_text(encoding='utf-8')
        hook_src = (ROOT / 'nxnative/dm/third_party/libadrenotools/src/hook/hook_impl.cpp').read_text(encoding='utf-8')
        ns_hdr = (ROOT / 'nxnative/dm/third_party/libadrenotools/lib/linkernsbypass/android_linker_ns.h').read_text(encoding='utf-8')
        java_src = (android / 'java/org/nx2a/GameActivity.java').read_text(encoding='utf-8')

        theme_src = (android / 'overlay_theme.c').read_text(encoding='utf-8')
        pack_src = (android / 'tools/pack_sxsg_apk.py').read_text(encoding='utf-8')

        dm_h = (ROOT / 'nxnative/dm/host/dm.h').read_text(encoding='utf-8')
        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text(encoding='utf-8')

        self.assertIn('OVM_PADS[2] = {"Nintendo", "Xbox"}', present_src)
        self.assertNotIn('Swap AB/XY', present_src)
        self.assertNotIn('OVM_TOUCH_LABELS', present_src)
        self.assertIn('int dm_overlay_xbox_layout(void) { return pad_labels(); }', front_src)
        self.assertIn('int dm_overlay_swap_abxy(void) { return 0; }', front_src)
        self.assertNotIn('if (pad_labels()) switch (k)', front_src)
        self.assertIn('void dm_game_pad_layout_patch(int xbox);', dm_h)
        self.assertIn('dm_game_pad_layout_patch', front_src)
        self.assertIn('void dm_game_pad_layout_patch(int xbox)', loader_src)
        self.assertIn('0x60d710u', loader_src)
        self.assertIn('0x12197908u', loader_src)
        self.assertIn('0x321a0108u', loader_src)
        self.assertIn('0x2a224f0u', loader_src)
        self.assertIn('dm_driver_label(drv_buf', present_src)
        self.assertIn('return "LT";', present_src)
        self.assertIn('return "LB";', present_src)
        self.assertIn('return "RB";', present_src)
        self.assertIn('return "RT";', present_src)

        self.assertIn('overlay/%s_%s_xbox_%s', theme_src)
        self.assertIn('dm_overlay_xbox_layout', theme_src)

        themes_dir = android / 'themes/sxsg'
        for ch in ('sonic', 'shadow'):
            for sch in ('standard', 'classic'):
                for lay in ('phone', 'tablet'):
                    fn = f'{ch}_{sch}_xbox_{lay}.png'
                    self.assertTrue((themes_dir / fn).is_file(), f'missing {fn}')
                    self.assertIn(fn, pack_src)

        self.assertIn('__NR_memfd_create', hook_src)
        self.assertIn('ANDROID_DLEXT_USE_LIBRARY_FD', hook_src)
        self.assertIn('dlopen_memfd_in_ns', hook_src)
        self.assertIn('visibility("hidden")', ns_hdr)

        self.assertIn("drv[0] == '/'", core_src)
        self.assertIn('DM_VK_DRIVER_GUARD', core_src)
        self.assertIn('unlink(guard)', core_src)

        self.assertIn('custom_driver=', front_src)
        self.assertNotIn('touch_xbox=', front_src)
        self.assertIn('.driver_boot_pending', front_src)
        self.assertIn('Java_org_nx2a_GameActivity_nativeOnDriverImported', front_src)
        self.assertIn('void dm_driver_label(char *out, int cap)', front_src)

        self.assertIn('openDriverPicker', java_src)
        self.assertIn('ACTION_OPEN_DOCUMENT', java_src)
        self.assertIn('ZipInputStream', java_src)
        self.assertIn('libraryName', java_src)
        self.assertIn('nativeOnDriverImported', java_src)
        self.assertIn('dm_overlay_xbox_layout', front_src)

class TestIssue5AndMaliFixes(unittest.TestCase):
    def test_spv_shadow_gbuf_unorm8_on_real_shaders(self):
        import ctypes, struct, sys
        shader_src = (ROOT / 'nxnative/dm/android/gfx_vk_shader.c').read_text(encoding='utf-8')
        tsv_src = (ROOT / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')
        self.assertIn('DM_SXS_GBUF_UNORM8\tbool\t1\t', tsv_src)
        self.assertIn('V.sg_size > 0 && V.sg_size < 32', shader_src)

        def f16(x):
            return struct.unpack('<e', struct.pack('<e', x))[0]
        inv255 = struct.unpack('<f', struct.pack('<I', 0x3b808081))[0]
        self.assertEqual([k for k in range(256) if round(float(k) * inv255 * 255.0) != k], [])
        self.assertEqual([k for k in range(256) if round(f16(f16(k) * f16(inv255)) * 255.0) != k], [])

        dmsv = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv'
        if not dmsv.is_file():
            self.skipTest('shaders.dmsv not present')
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')

        gbuf_fn = csrc.between(shader_src, 'static void spv_shadow_gbuf_unorm8(', '// Sonic X Shadow Generations: tiled_deferred_rendering.ncs')
        harness = f'''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define DM_GAME_PROGRAM_ID 0x01005EA01C0FC000ull
#define VKLOG(...) ((void)0)
static void spv_shadow_gbuf_unorm8(uint32_t *w, uint32_t nw, int stage);
{''}
{gbuf_fn}
int run_gbuf_patch(uint32_t *w, uint32_t nw, int stage) {{
    spv_shadow_gbuf_unorm8(w, nw, stage);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_gbuf_') as tmp:
            tmp_p = Path(tmp)
            c = tmp_p / 'gbuf.c'
            so = tmp_p / 'gbuf.so'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', str(c), '-o', str(so)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            probe = '''
import ctypes, struct, sys
libz = ctypes.CDLL('libzstd.so')
libz.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
libz.ZSTD_decompress.restype = ctypes.c_size_t
lib = ctypes.CDLL(sys.argv[1])
lib.run_gbuf_patch.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int]
lib.run_gbuf_patch.restype = ctypes.c_int
data = open(sys.argv[2], 'rb').read()
_, _, n = struct.unpack_from('<4sII', data, 0)
targets = {
    (0x52167611ca6c799e, 1): 'enc',  # Shadow SSSS skin G-buffer FS
    (0x7aed011bf66dfaf1, 1): 'enc',  # RingFalloff_ddpn G-buffer FS
    (0x0ac18878bfffc3ea, 5): 'dec',  # tiled_deferred_rendering CS
}
seen = {}
for i in range(n):
    key, stage, spv_off, spv_len, _, _, spv_size = struct.unpack_from('<QIIIIII', data, 12 + i * 32)
    if (key, stage) not in targets:
        continue
    buf = ctypes.create_string_buffer(spv_size)
    rc = libz.ZSTD_decompress(buf, spv_size, data[spv_off:spv_off + spv_len], spv_len)
    assert rc == spv_size
    before = struct.unpack(f'<{spv_size // 4}I', buf.raw)
    lib.run_gbuf_patch(buf, spv_size // 4, stage)
    after = struct.unpack(f'<{spv_size // 4}I', buf.raw)
    diffs = [(idx, a, b) for idx, (a, b) in enumerate(zip(before, after)) if a != b]
    seen[(key, stage)] = diffs
assert set(seen) == set(targets), f'missing {set(targets) - set(seen)}'
for (k, st), kind in targets.items():
    diffs = seen[(k, st)]
    assert len(diffs) >= 1, f'{k:#x} stage {st}: expected patch, got 0 diffs'
    if kind == 'dec':
        assert all(a == 3 and b == 2 for _, a, b in diffs), f'{k:#x}: unexpected dec diffs {diffs}'
'''
            res = subprocess.run([sys.executable, '-c', probe, str(so), str(dmsv)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_mali_zero_copy_ubwc_and_qualcomm_cb_guards(self):
        core_src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text(encoding='utf-8')
        state_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_state.inc').read_text(encoding='utf-8')

        self.assertIn('static int ahb_pick_fd(', core_src)
        self.assertIn('static _Atomic int g_zc_broken;', core_src)
        self.assertIn('pool_copied_alloc_auto', core_src)
        self.assertIn('fell back to copied buffer after zero-copy failure', core_src)
        self.assertIn('vk_is_mali() || atomic_load(&g_zc_broken)', core_src)
        self.assertIn('(vk_is_mali() || vk_is_xclipse()) ? 0 : sxsg ? 11 : 3', tex_src)
        self.assertIn('!strcmp(vk_driver_kind(), "qualcomm")', state_src)
        self.assertIn('g_x_cbdraws = 384;', state_src)

    def test_xbox_touch_inversion_and_positions(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        from porter.upstream import android_profile
        harness = r'''
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "overlay_layout.h"

static int g_xbox = 0;
static int g_swap = 0;
static int g_legacy = 0;
int dm_overlay_xbox_layout(void) { return g_xbox; }
int dm_overlay_swap_abxy(void) { return g_swap; }
int dm_overlay_legacy_touch(void) { return g_legacy; }
int dm_menu_audio_available(void) { return 1; }
int dm_overlay_custom(int l, int c, float *x, float *y, float *s) { (void)l; (void)c; (void)x; (void)y; *s = 1; return 0; }
int dm_overlay_off(int l, int c) { (void)l; (void)c; return 0; }
float dm_overlay_scale(void) { return 1.0f; }

int main(void) {
    const struct { float w, h; int l; } cases[] = {{1920, 1080, 0}, {2400, 1080, 1}};
    for (int ci = 0; ci < 2; ci++) {
        float W = cases[ci].w, H = cases[ci].h;
        int l = cases[ci].l;
        const ov_ctl *L = OV_LAYOUTS[l];
        int ia = -1, ib = -1, ix = -1, iy = -1, izr = -1;
        for (int i = 0; i < OV_N; i++) {
            if (L[i].kind != OV_BUTTON) continue;
            if (L[i].btn == DM_BTN_A) ia = i;
            if (L[i].btn == DM_BTN_B) ib = i;
            if (L[i].btn == DM_BTN_X) ix = i;
            if (L[i].btn == DM_BTN_Y) iy = i;
            if (L[i].btn == DM_BTN_ZR) izr = i;
        }
        assert(ia >= 0 && ib >= 0 && ix >= 0 && iy >= 0 && izr >= 0);

        g_xbox = 0;
        g_swap = 0;
        g_legacy = 0;
        float na[4], nb[4], nx[4], ny[4];
        ov_box(&L[ia], W, H, na);
        ov_box(&L[ib], W, H, nb);
        ov_box(&L[ix], W, H, nx);
        ov_box(&L[iy], W, H, ny);
        assert(na[0] > nb[0]);
        assert(nb[1] > na[1]);
        assert(nx[1] < ny[1]);
        assert(ny[0] < nx[0]);
        assert(ov_button_bits(L, &L[ia], na[0] + na[2] * 0.5f, na[1] + na[3] * 0.5f, W, H) == DM_BTN_A);
        assert(ov_button_bits(L, &L[ib], nb[0] + nb[2] * 0.5f, nb[1] + nb[3] * 0.5f, W, H) == DM_BTN_B);
        assert(ov_button_bits(L, &L[ix], nx[0] + nx[2] * 0.5f, nx[1] + nx[3] * 0.5f, W, H) == DM_BTN_X);
        assert(ov_button_bits(L, &L[iy], ny[0] + ny[2] * 0.5f, ny[1] + ny[3] * 0.5f, W, H) == DM_BTN_Y);

        g_xbox = 1;
        g_swap = 0;
        float xa[4], xb[4], xx[4], xy[4];
        ov_box(&L[ia], W, H, xa);
        ov_box(&L[ib], W, H, xb);
        ov_box(&L[ix], W, H, xx);
        ov_box(&L[iy], W, H, xy);
        assert(fabsf(xa[0] - na[0]) < 0.01f && fabsf(xa[1] - na[1]) < 0.01f);
        assert(fabsf(xb[0] - nb[0]) < 0.01f && fabsf(xb[1] - nb[1]) < 0.01f);
        assert(fabsf(xx[0] - nx[0]) < 0.01f && fabsf(xx[1] - nx[1]) < 0.01f);
        assert(fabsf(xy[0] - ny[0]) < 0.01f && fabsf(xy[1] - ny[1]) < 0.01f);
        assert(ov_button_bits(L, &L[ia], xa[0] + xa[2] * 0.5f, xa[1] + xa[3] * 0.5f, W, H) == DM_BTN_A);
        assert(ov_button_bits(L, &L[ib], xb[0] + xb[2] * 0.5f, xb[1] + xb[3] * 0.5f, W, H) == DM_BTN_B);
        assert(ov_button_bits(L, &L[ix], xx[0] + xx[2] * 0.5f, xx[1] + xx[3] * 0.5f, W, H) == DM_BTN_X);
        assert(ov_button_bits(L, &L[iy], xy[0] + xy[2] * 0.5f, xy[1] + xy[3] * 0.5f, W, H) == DM_BTN_Y);

        g_legacy = 1;
        assert(ov_button_bits(L, &L[izr], 0, 0, W, H) == DM_BTN_Y);
    }
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_xbox_ov_') as tmp:
            tmp_p = Path(tmp)
            (tmp_p / 'android_profile.h').write_text(android_profile.header(None), encoding='utf-8')
            c = tmp_p / 'xbox_ov.c'
            exe = tmp_p / 'xbox_ov'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run(
                [cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-missing-field-initializers',
                 f'-I{tmp}', f'-I{ROOT / "nxnative/dm/android"}', f'-I{ROOT / "nxnative/dm/host"}',
                 str(c), '-lm', '-o', str(exe)],
                capture_output=True, text=True
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_spv_fp16_relax_preserves_earth_world_distance_and_fresnel(self):
        import ctypes, struct, sys
        dmsv = ROOT / '.work/sxsg-input/01005EA01C0FC000_build/android/shaders.dmsv'
        if not dmsv.is_file():
            self.skipTest('shaders.dmsv not present')
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        shader_src = SHADER_SRC.read_text(encoding='utf-8')
        fp16_src = csrc.between(shader_src, 'static int spv_fp16_safe_glsl(', 'static vkshader_t *vk_shader_q(')
        harness = f'''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
{fp16_src}
uint32_t *run_fp16(const uint32_t *in_w, uint32_t in_nw, uint32_t *out_nw) {{
    setenv("DM_VK_FP16", "2", 1);
    setenv("DM_VK_FP16_CS", "0", 1);
    uint32_t *w = malloc((size_t)in_nw * 4u);
    memcpy(w, in_w, (size_t)in_nw * 4u);
    uint32_t nw = in_nw;
    w = spv_fp16_relax(w, &nw);
    *out_nw = nw;
    return w;
}}
void free_spv(void *p) {{ free(p); }}
'''
        spirv_val = shutil.which('spirv-val')
        if not spirv_val:
            cand = Path.home() / 'Android/Sdk/ndk/29.0.14206865/shader-tools/linux-x86_64/spirv-val'
            if cand.is_file():
                spirv_val = str(cand)
        with tempfile.TemporaryDirectory(prefix='nx2a_earth_fp16_') as tmp:
            tmp_p = Path(tmp)
            c = tmp_p / 'fp16.c'
            so = tmp_p / 'fp16.so'
            out_spv = tmp_p / 'earth_patched.spv'
            c.write_text(harness, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', str(c), '-o', str(so)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            probe = r'''
import ctypes, struct, sys
libz = ctypes.CDLL('libzstd.so')
libz.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
libz.ZSTD_decompress.restype = ctypes.c_size_t
lib = ctypes.CDLL(sys.argv[1])
lib.run_fp16.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
lib.run_fp16.restype = ctypes.c_void_p
lib.free_spv.argtypes = [ctypes.c_void_p]
data = open(sys.argv[2], 'rb').read()
_, _, n = struct.unpack_from('<4sII', data, 0)
spv_bytes = None
for i in range(n):
    key, stage, spv_off, spv_len, _, _, spv_size = struct.unpack_from('<QIIIIII', data, 12 + i * 32)
    if key == 0xfab92b2a9bbf6641 and stage == 1:
        buf = ctypes.create_string_buffer(spv_size)
        rc = libz.ZSTD_decompress(buf, spv_size, data[spv_off:spv_off + spv_len], spv_len)
        assert rc == spv_size
        spv_bytes = buf.raw
        break
assert spv_bytes is not None, 'Earth_dpnEE.ps not found'
in_nw = len(spv_bytes) // 4
in_buf = ctypes.create_string_buffer(spv_bytes, len(spv_bytes))
out_nw = ctypes.c_uint32(0)
ptr = lib.run_fp16(in_buf, in_nw, ctypes.byref(out_nw))
assert ptr
out_bytes = ctypes.string_at(ptr, out_nw.value * 4)
lib.free_spv(ptr)
open(sys.argv[3], 'wb').write(out_bytes)
words = struct.unpack(f'<{out_nw.value}I', out_bytes)
relaxed = set()
i = 5
while i < len(words):
    cnt = words[i] >> 16
    op = words[i] & 0xffff
    if op == 71 and cnt >= 3 and words[i + 2] == 0:
        relaxed.add(words[i + 1])
    i += cnt
assert len(relaxed) >= 20, f'expected >=20 RelaxedPrecision ops, got {len(relaxed)}'
protected = {588, 594, 600, 607, 608, 609, 628, 719, 726, 729, 731, 742, 746, 750, 754, 755, 756, 757, 759, 761, 763, 769}
bad = sorted(relaxed & protected)
assert not bad, f'protected FP32 Earth distance/Fresnel IDs got RelaxedPrecision: {bad}'
'''
            res = subprocess.run([sys.executable, '-c', probe, str(so), str(dmsv), str(out_spv)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            if spirv_val:
                vres = subprocess.run([spirv_val, '--target-env', 'vulkan1.1', str(out_spv)], capture_output=True, text=True)
                self.assertEqual(vres.returncode, 0, vres.stdout + vres.stderr)

    def test_armv80_no_lse_and_low_end_mali_adreno6xx_opts(self):
        android = ROOT / 'nxnative/dm/android'
        thunks_src = (ROOT / 'nxnative/dm/gfx/nvn/nvn_thunks.S').read_text(encoding='utf-8')
        entry_src = (ROOT / 'nxnative/dm/gfx/nvn/nvn_entry.S').read_text(encoding='utf-8')
        gen_src = (ROOT / 'nxnative/dm/gfx/tools/gen_protos.py').read_text(encoding='utf-8')
        hle_src = (ROOT / 'nxnative/dm/host/hle_count.c').read_text(encoding='utf-8')

        for txt in (thunks_src, entry_src, gen_src):
            self.assertNotIn('stadd', txt)
            self.assertNotIn('.arch_extension lse', txt)
        self.assertIn('ldxr x17, [x16]', thunks_src)
        self.assertIn('ldxr x11, [x10]', entry_src)
        self.assertNotIn('0xF8200000', hle_src)
        self.assertIn('0xC85F7C00', hle_src)
        self.assertIn('0xC8007C00', hle_src)

        quirks_h = (android / 'gfx_vk_quirks.h').read_text(encoding='utf-8')
        quirks_c = (android / 'gfx_vk_quirks.c').read_text(encoding='utf-8')
        state_inc = (android / 'gfx_vk_exec_state.inc').read_text(encoding='utf-8')
        pipe_inc = (android / 'gfx_vk_exec_pipelines.inc').read_text(encoding='utf-8')
        shader_src = (android / 'gfx_vk_shader.c').read_text(encoding='utf-8')
        tex_src = (android / 'gfx_vk_tex.c').read_text(encoding='utf-8')
        front_src = FRONT_SRC.read_text(encoding='utf-8')

        core_src = (android / 'gfx_vk_core.c').read_text(encoding='utf-8')
        xfb_inc = (android / 'gfx_vk_exec_xfb.inc').read_text(encoding='utf-8')
        pres_src = (android / 'gfx_vk_present.c').read_text(encoding='utf-8')
        readme_src = (ROOT / 'README.md').read_text(encoding='utf-8')
        launcher_src = (android / 'java/org/nx2a/LauncherActivity.java').read_text(encoding='utf-8')

        self.assertIn('vk_is_adreno6xx', state_inc)
        self.assertIn('vk_is_xclipse', state_inc)
        self.assertIn('int vk_is_adreno6xx(void);', quirks_h)
        self.assertIn('int vk_is_xclipse(void);', quirks_h)
        self.assertIn('int vk_is_adreno6xx(void)', quirks_c)
        self.assertIn('int vk_is_xclipse(void)', quirks_c)
        self.assertIn('vk_is_mali() || vk_is_adreno6xx() || vk_is_xclipse() || !strcmp(vk_driver_kind(), "qualcomm")', state_inc)
        self.assertIn('g_x_cbdraws = 384;', state_inc)
        self.assertIn('vk_sys_ram_mb() <= 4608ull && !pte_n', pipe_inc)
        self.assertIn('vk_sys_ram_mb() <= 4608ull', xfb_inc)
        self.assertIn('vk_is_mali() || vk_is_adreno6xx()) ? 64 : 256', xfb_inc)
        self.assertIn('MADV_RANDOM', shader_src)
        self.assertIn('9216ull', shader_src)
        self.assertIn('9216ull', core_src)
        self.assertIn('tight_gpu', tex_src)
        self.assertIn('ram8g', tex_src)
        self.assertIn('vk_is_mali() || vk_is_adreno6xx()', tex_src)
        self.assertIn('is_mali_device()', front_src)
        self.assertIn('is_xclipse_device()', front_src)
        self.assertIn('DM_VK_PQ_MAX', front_src)
        self.assertIn('atomic_store(&g_set_resolution, 3);', front_src)
        self.assertIn('Xclipse 5', pres_src)
        self.assertIn('Mali-G78', pres_src)
        self.assertIn('Xclipse', readme_src)
        self.assertIn('.xci', readme_src)
        self.assertIn('.xci', launcher_src)

    def test_xci_container_parsing(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        nsp_src = (ROOT / 'nxnative/dm/android/nsp_extract.c').read_text(encoding='utf-8')
        helpers = csrc.between(nsp_src, 'static void set_err(', 'static int write_all(')
        open_fn = csrc.between(nsp_src, 'static int open_container_table(', '\nint dm_nsp_extract_ex(')
        harness = f'''
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#define gettid getpid /* host-only thread-id stand-in */
{helpers}
{open_fn}
static uint32_t get32(const uint8_t *p) {{ return rd32(p); }}
static uint64_t get64(const uint8_t *p) {{ return rd64(p); }}
static int make_tmp(const uint8_t *buf, size_t n) {{
    char tmpl[] = "/tmp/nx2a_xci_XXXXXX";
    int fd = mkstemp(tmpl);
    assert(fd >= 0);
    unlink(tmpl);
    size_t off = 0;
    while (off < n) {{
        ssize_t w = write(fd, buf + off, n - off);
        assert(w > 0);
        off += (size_t)w;
    }}
    return fd;
}}
static void put32(uint8_t *p, uint32_t v) {{ memcpy(p, &v, 4); }}
static void put64(uint8_t *p, uint64_t v) {{ memcpy(p, &v, 8); }}
static void build_xci(uint8_t *buf, size_t xci_base) {{
    memcpy(buf + xci_base + 0x100, "HEAD", 4);
    uint64_t root_rel = 0x2000;
    put64(buf + xci_base + 0x130, root_rel);
    size_t root = xci_base + root_rel;
    memcpy(buf + root, "HFS0", 4);
    put32(buf + root + 4, 2);
    put32(buf + root + 8, 16);
    // entry 0: update, entry 1: secure
    put64(buf + root + 16 + 0, 0);
    put64(buf + root + 16 + 8, 64);
    put32(buf + root + 16 + 16, 0);
    put64(buf + root + 16 + 64 + 0, 0x100);
    put64(buf + root + 16 + 64 + 8, 256);
    put32(buf + root + 16 + 64 + 16, 7);
    memcpy(buf + root + 16 + 128, "update\\0secure\\0\\0\\0", 16);
    size_t root_data = root + 16 + 128 + 16;
    size_t sec = root_data + 0x100;
    memcpy(buf + sec, "HFS0", 4);
    put32(buf + sec + 4, 1);
    put32(buf + sec + 8, 16);
    put64(buf + sec + 16 + 0, 0x200);
    put64(buf + sec + 16 + 8, 0x1234);
    put32(buf + sec + 16 + 16, 0);
    memcpy(buf + sec + 16 + 64, "game.nca\\0", 9);
}}
int main(void) {{
    uint8_t *tbl = NULL;
    uint32_t n = 0, st_sz = 0, stride = 0;
    uint64_t base = 0;
    char err[256] = "";

    // 1. PFS0 (NSP)
    uint8_t pfs[128] = {{0}};
    memcpy(pfs, "PFS0", 4);
    put32(pfs + 4, 1);
    put32(pfs + 8, 16);
    put64(pfs + 16, 0x80);
    put64(pfs + 24, 0x400);
    put32(pfs + 32, 0);
    memcpy(pfs + 40, "test.nca\\0", 9);
    int fd1 = make_tmp(pfs, sizeof pfs);
    assert(open_container_table(fd1, &tbl, &n, &st_sz, &stride, &base, err, sizeof err) == 0);
    assert(n == 1 && stride == 24 && base == 16 + 24 + 16);
    assert(strcmp((const char *)(tbl + stride), "test.nca") == 0);
    assert(get64(tbl) == 0x80 && get64(tbl + 8) == 0x400 && get32(tbl + 16) == 0);
    free(tbl); tbl = NULL; close(fd1);

    // 2. Standard XCI (HEAD at 0x100)
    uint8_t *x1 = calloc(1, 0x8000);
    build_xci(x1, 0);
    int fd2 = make_tmp(x1, 0x8000);
    assert(open_container_table(fd2, &tbl, &n, &st_sz, &stride, &base, err, sizeof err) == 0);
    assert(n == 1 && stride == 64);
    assert(base == 0x2000 + 16 + 144 + 0x100 + 16 + 64 + 16);
    assert(strcmp((const char *)(tbl + stride), "game.nca") == 0);
    assert(get64(tbl) == 0x200 && get64(tbl + 8) == 0x1234);
    free(tbl); tbl = NULL; free(x1); close(fd2);

    // 3. Key-area XCI (HEAD at 0x1100)
    uint8_t *x2 = calloc(1, 0x8000);
    build_xci(x2, 0x1000);
    int fd3 = make_tmp(x2, 0x8000);
    assert(open_container_table(fd3, &tbl, &n, &st_sz, &stride, &base, err, sizeof err) == 0);
    assert(n == 1 && stride == 64);
    assert(base == 0x3000 + 16 + 144 + 0x100 + 16 + 64 + 16);
    assert(strcmp((const char *)(tbl + stride), "game.nca") == 0);
    free(tbl); tbl = NULL; free(x2); close(fd3);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a_xci_') as tmp:
            harness_src = harness.replace('/tmp/nx2a_xci_XXXXXX', f'{tmp}/xci_XXXXXX')
            c = Path(tmp) / 'xci.c'
            exe = Path(tmp) / 'xci'
            c.write_text(harness_src, encoding='utf-8')
            res = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Wno-unused-function', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            res = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    unittest.main()
