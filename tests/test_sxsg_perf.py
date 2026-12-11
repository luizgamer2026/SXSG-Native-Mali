"""Exercise SXSG performance policy with production functions and OS thread names."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.test_game_mode import function

ROOT = Path(__file__).resolve().parents[1]
PERF = ROOT / 'nxnative/dm/android/perf_android.c'
PACING = ROOT / 'nxnative/dm/host/dm_pacing.c'


class SXSGPerf(unittest.TestCase):
    def compile_run(self, source, program_id):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is required')
        with tempfile.TemporaryDirectory(prefix='sxsg_perf_') as td:
            src, exe = Path(td)/'test.c', Path(td)/'test'
            src.write_text(source, encoding='utf-8')
            result = subprocess.run([cc, '-std=gnu11', '-pthread', f'-DDM_GAME_PROGRAM_ID={program_id}', str(src), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_explicit_turbo_off_survives_adpf_refusal(self):
        src = PERF.read_text(encoding='utf-8')
        pacing = PACING.read_text(encoding='utf-8')
        harness = r'''
#include <assert.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#ifdef _WIN32
#define setenv(name, value, overwrite) _putenv_s((name), (value))
#define unsetenv(name) _putenv_s((name), "")
#endif
#define LOG(...) ((void)0)
static pthread_mutex_t g_turbo_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_turbo_on, g_turbo_dead, g_adpf_refused, calls, set_value, failures;
static int turbo_auto(int on) { (void)on; calls++; return 1; }
static int turbo_set(int value) { set_value = value; if (failures) { failures--; errno = EIO; return -1; } return 0; }
''' + function(pacing, 'dm_pacing_turbo') + '\n' + function(src, 'gpu_turbo') + r'''
static void check(const char *value, int refused, int auto_calls, int expected_on) {
    if (value) setenv("DM_GPU_TURBO", value, 1); else unsetenv("DM_GPU_TURBO");
    g_turbo_on = g_turbo_dead = calls = set_value = 0; g_adpf_refused = refused;
    gpu_turbo(); assert(calls == auto_calls); assert(g_turbo_on == expected_on);
    if (expected_on) assert(set_value == 1);
}
int main(void) {
    // Flagship profile sets "off"; "off"/"never" suppress fallback even when ADPF is refused.
    check("off", 1, 0, 0); check("never", 1, 0, 0);
    // Legacy Redmi/mid-range env.txt sets "0": upgrades to auto when ADPF is refused, stays off when ADPF works.
    check("0", 1, 1, 1); check("0", 0, 0, 0);
    check(NULL, 1, 1, 1); check(NULL, 0, 0, 0);
    check("auto", 1, 1, 1); check("1", 1, 0, 1);
    setenv("DM_GPU_TURBO", "off", 1); g_turbo_on = 1; g_turbo_dead = calls = 0;
    g_adpf_refused = 1; set_value = -1; gpu_turbo();
    assert(!g_turbo_on && !calls && set_value == 0); // live switch returns control to the governor
    // A transient restore failure must not permanently suppress later retries.
    g_turbo_on = 1; g_turbo_dead = 0; failures = 1; gpu_turbo();
    assert(g_turbo_on && !g_turbo_dead); gpu_turbo(); assert(!g_turbo_on && !g_turbo_dead);
    // An unsupported enable operation remains latched off, as before.
    setenv("DM_GPU_TURBO", "1", 1); failures = 1; gpu_turbo();
    assert(!g_turbo_on && g_turbo_dead); set_value = -1; gpu_turbo(); assert(set_value == -1);
    return 0;
}
'''
        self.compile_run(harness, '0x01005EA01C0FC000ull')

    def test_persistent_pool_invalidation_waits_for_successful_rotation(self):
        src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_descriptors.inc').read_text(encoding='utf-8')
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
static uint64_t g_view_drop_gen=1, g_pset_vdrop, g_pset_pgen, g_pset_gen, pool_gen=1, persist_gen=1;
static size_t g_pset_key_used;
static int g_pset_safe=1, may_rotate, rotations;
static uint32_t vk_pool_gen(void){return (uint32_t)pool_gen;}
static uint64_t vk_persist_pool_gen(void){return persist_gen;}
static int vk_persist_pool_rotate(void){rotations++;if(!may_rotate)return 0;persist_gen++;return 1;}
''' + function(src, 'persist_sync') + r'''
int main(void){
    persist_sync(); assert(g_pset_safe && g_pset_gen==1 && g_pset_vdrop==1 && g_pset_pgen==1);
    g_pset_key_used=42; g_view_drop_gen=2; persist_sync();
    assert(!g_pset_safe && rotations==1 && g_pset_vdrop==1 && g_pset_gen==1 && g_pset_key_used==42);
    persist_sync(); assert(!g_pset_safe && rotations==2 && g_pset_vdrop==1);
    may_rotate=1; persist_sync();
    assert(g_pset_safe && rotations==3 && g_pset_vdrop==2 && g_pset_gen==2 && !g_pset_key_used);
    g_pset_key_used=33; pool_gen=2; may_rotate=0; persist_sync();
    assert(!g_pset_safe && g_pset_pgen==1 && g_pset_gen==2 && g_pset_key_used==33);
    may_rotate=1; persist_sync();
    assert(g_pset_safe && g_pset_pgen==2 && g_pset_gen==3 && !g_pset_key_used);
    return 0;
}
'''
        self.compile_run(harness, '0x01005EA01C0FC000ull')

    def test_clipped_shadow_shader_keeps_attachment_load(self):
        src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_draws.inc').read_text(encoding='utf-8')
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define VK_IMAGE_ASPECT_DEPTH_BIT 1
#define VK_IMAGE_ASPECT_STENCIL_BIT 2
#define VK_ATTACHMENT_LOAD_OP_LOAD 1
#define VK_ATTACHMENT_LOAD_OP_DONT_CARE 2
typedef struct {struct {int x,y;} offset; struct {unsigned width,height;} extent;} VkRect2D;
typedef struct {int vs_fsq, fs_discard, depth_repl; uint64_t key; uint32_t out_locs;} Shader;
static Shader vs={.vs_fsq=1,.key=0x5028faaa79f0220full}, fs={.out_locs=1};
static struct {int pass_open,rast_discard,depth_clamp,samples,ncol; unsigned daspect, pass_w,pass_h;
    Shader *sh[3]; struct {int mode,cull;} poly; struct {int a2c;} ms; struct {int dt,st;} ds;
    unsigned char vp_sw[1][4]; float vp[1][4]; struct {unsigned blend_en;} color; struct {unsigned mask;} chmask;} S;
static int g_fast_load=1, P_can_fast_load=1, g_bis_on; static unsigned g_draw_first,g_draw_count=3;
static struct {int layerCount;} P_ri={1}; static struct {void *imageView; int loadOp;} P_ca[8];
static struct {uint64_t folded;} g_vkst;
static int dbg_draw(void){return 0;}
static VkRect2D scissor_rect(void){VkRect2D r={{0,0},{100,100}};return r;}
''' + function(src, 'try_fast_load') + r'''
int main(void){
    S.pass_open=2; S.sh[0]=&vs; S.sh[1]=&fs; S.poly.mode=2; S.samples=1;
    S.ncol=1; S.pass_w=S.pass_h=100; S.chmask.mask=15; P_ca[0].imageView=(void *)1;
    P_ca[0].loadOp=VK_ATTACHMENT_LOAD_OP_LOAD; try_fast_load(4,0,0);
    assert(P_ca[0].loadOp==VK_ATTACHMENT_LOAD_OP_LOAD && g_vkst.folded==0);
    vs.key=0x05d76c521def48f8ull; try_fast_load(4,0,0);
    assert(P_ca[0].loadOp==VK_ATTACHMENT_LOAD_OP_LOAD && g_vkst.folded==0);
    vs.key=1; try_fast_load(4,0,0);
    assert(P_ca[0].loadOp==VK_ATTACHMENT_LOAD_OP_DONT_CARE && g_vkst.folded==1);
    vs.key=0x5028faaa79f0220full; S.depth_clamp=1; P_ca[0].loadOp=VK_ATTACHMENT_LOAD_OP_LOAD;
    try_fast_load(4,0,0); assert(P_ca[0].loadOp==VK_ATTACHMENT_LOAD_OP_DONT_CARE);
    vs.key=0x05d76c521def48f8ull; P_ca[0].loadOp=VK_ATTACHMENT_LOAD_OP_LOAD;
    try_fast_load(4,0,0); assert(P_ca[0].loadOp==VK_ATTACHMENT_LOAD_OP_LOAD);
    return 0;
}
'''
        self.compile_run(harness, '0x01005EA01C0FC000ull')

    def test_gpu_timing_snapshot_is_consistent_across_threads(self):
        src = (ROOT / 'nxnative/dm/android/gfx_vk_core.c').read_text(encoding='utf-8')
        start = src.index('static uint64_t g_cur_frame, g_frame_gpu[64]')
        end = src.index('double vk_gpu_ms_recent(void)', start)
        harness = r'''
#include <assert.h>
#include <stdint.h>
#include <pthread.h>
''' + src[start:end] + r'''
static void *writer(void *arg) {
    (void)arg;
    for (int i = 0; i < 200000; i++) {
        gpu_frame_add(1, 1000000); gpu_frame_add(65, 3000000);
    }
    return NULL;
}
static void *reader(void *arg) {
    (void)arg;
    for (int i = 0; i < 200000; i++) {
        double a = mtl_gpu_ms(1), b = mtl_gpu_ms(65);
        assert(a == -1 || a == 1); assert(b == -1 || b == 3);
    }
    return NULL;
}
int main(void) {
    assert(mtl_gpu_ms(1) == -1);
    gpu_frame_add(1, 2000000); gpu_frame_add(1, 3000000);
    assert(mtl_gpu_ms(1) == 5); gpu_frame_add(65, 3000000);
    assert(mtl_gpu_ms(1) == -1 && mtl_gpu_ms(65) == 3);
    pthread_t w, r1, r2; assert(!pthread_create(&w, NULL, writer, NULL));
    assert(!pthread_create(&r1, NULL, reader, NULL)); assert(!pthread_create(&r2, NULL, reader, NULL));
    assert(!pthread_join(w, NULL)); assert(!pthread_join(r1, NULL)); assert(!pthread_join(r2, NULL));
    return 0;
}
'''
        self.compile_run(harness, '0x01005EA01C0FC000ull')

    @unittest.skipUnless(sys.platform.startswith(('linux', 'android')), 'requires Linux /proc task names')
    def test_background_compilers_excluded_by_exact_name_for_sxsg(self):
        src = PERF.read_text(encoding='utf-8')
        harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <unistd.h>
#include <sys/syscall.h>
''' + function(src, 'task_ticks') + r'''
int main(void) {
    struct { const char *name; int warm; } cases[] = {
        {"vk prewarm", 1}, {"vk compute warm", 1}, {"vk async pipe", 0},
        {"vk pipe record", 0}, {"main", 0}, {"vk prewarmX", 0}
    };
    for (unsigned i = 0; i < sizeof cases / sizeof *cases; i++) {
        assert(pthread_setname_np(pthread_self(), cases[i].name) == 0);
        int warm = -1; task_ticks((int)syscall(SYS_gettid), &warm);
        int expected = DM_GAME_PROGRAM_ID == 0x01005EA01C0FC000ull ? cases[i].warm : 0;
        assert(warm == expected);
    }
    return 0;
}
'''
        for program in ('0x01005EA01C0FC000ull', '0x0100000000000000ull'):
            with self.subTest(program=program):
                self.compile_run(harness, program)


if __name__ == '__main__':
    unittest.main()
