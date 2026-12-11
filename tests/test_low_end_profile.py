# The low-end profile (opt56): Mali, Snapdragon 695 / 680 / 662 and other weak SoCs. The tier function and the frame-cap helper of
# nxnative/dm/android/front_android.c are compiled from the real source with stubs for the device; the Mali image-creation default of gfx_vk_tex.c
# and the settings round trip are checked in the source text.
import os, re, shutil, subprocess, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANDROID = REPO / 'nxnative/dm/android'
FRONT = (ANDROID / 'front_android.c').read_text(encoding='utf-8')
TEX = (ANDROID / 'gfx_vk_tex.c').read_text(encoding='utf-8')


def func(src, head):
    a = src.index(head)
    return src[a:src.index('\n}\n', a) + 3]


HARNESS = r'''
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#define setenv(name, value, overwrite) _putenv_s((name), (value))
#endif
static long MHZ; static unsigned long long RAM; static int MALI;
static long sxsg_cpu_max_mhz(void) { return MHZ; }
static unsigned long long sxsg_sys_ram_mb(void) { return RAM; }
static int is_mali_device(void) { return MALI; }
static const int TARGET_FPS[] = {0, 30, 60, 120};
static _Atomic int g_target_fps, g_want_display_hz; static int patched, cfg_hz;
static void dm_game_fps_patch(int v) { patched = v; }
static void nvn_present_config(int hz, int m) { cfg_hz = hz; (void)m; }
%s
%s
int main(void) {
    struct { long mhz; unsigned long long ram; int mali, want; } t[] = {
        {2208, 6144, 0, 1},    /* Snapdragon 695: A78 at 2.2 GHz */
        {2400, 8192, 0, 1},
        {2000, 4096, 0, 1},    /* 4 GB */
        {3000, 8192, 1, 0},    /* a flagship Mali / Immortalis phone keeps the flagship defaults */
        {2850, 8192, 1, 1},
        {0,    8192, 1, 1},    /* Mali, clocks unknown */
        {0,    8192, 0, 0},
        {3300, 12288, 0, 0},
        {2800, 8192, 0, 0}};
    for (unsigned i = 0; i < sizeof t / sizeof *t; i++) {
        MHZ = t[i].mhz; RAM = t[i].ram; MALI = t[i].mali;
        if (soc_low_tier() != t[i].want) { printf("tier case %%u\n", i); return 1; }
    }
    apply_target_fps(1);
    if (patched != 30 || cfg_hz != 30 || atomic_load(&g_target_fps) != 1 || atomic_load(&g_want_display_hz) != 30) return 2;
    apply_target_fps(3);
    if (patched != 120 || cfg_hz != 120 || atomic_load(&g_target_fps) != 3) return 3;
    patched = -1; apply_target_fps(0); apply_target_fps(4);
    if (patched != -1) return 4;
    return 0;
}
'''


class LowEndProfile(unittest.TestCase):
    def test_tier_and_fps_helper_compile_and_decide(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('no C compiler')
        src = HARNESS % (func(FRONT, 'static int soc_low_tier(void) {'), func(FRONT, 'static void apply_target_fps(int idx) {'))
        with tempfile.TemporaryDirectory() as d:
            c, exe = os.path.join(d, 'h.c'), os.path.join(d, 'h.exe')
            Path(c).write_text(src)
            r = subprocess.run([cc, '-Wall', '-Wextra', '-Werror', c, '-o', exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_mali_image_format_list_stays_off_by_default(self):
        # opt56 left Mali's DM_VK_UBWC at 0 on purpose (opt28 pins it): the format-list path is an experiment a player turns on with DM_VK_UBWC=11 in env.txt
        ub = func(TEX, 'static int ubwc_mode(void) {')
        self.assertIn('(vk_is_mali() || vk_is_xclipse()) ? 0 : sxsg ? 11 : 3', ub)

    def test_defaults_share_one_tier(self):
        self.assertEqual(FRONT.count('soc_low_tier()'), 6)   # FSR, preset, two resolution defaults, two fps defaults
        self.assertIn('def_preset = soc_low_tier() ? 0', FRONT)
        self.assertIn('graphics_fsr_apply(soc_low_tier() ? 1 : 0)', FRONT)

    def test_fps_choice_survives_a_restart(self):
        # the cap the player chose, "the game's own rate" (0) included, is written, so the low-tier default cannot come back over it
        self.assertIn('fprintf(f, "target_fps=%d\\n", TARGET_FPS[target]);', FRONT)
        parse = FRONT[FRONT.index('sscanf(line, "target_fps=%d"'):]
        parse = parse[:parse.index('render_scale')]
        self.assertIn('target_seen = 1;', parse)
        self.assertIn('if (!target_seen && soc_low_tier()) apply_target_fps(1);', FRONT)

    def test_no_new_env_switch(self):
        # every DM_* name the patch touches is in the registry (a name outside it is logged as a typo)
        reg = (REPO / 'nxnative/dm/settings.tsv').read_text(encoding='utf-8')
        for name in set(re.findall(r'"(DM_[A-Z0-9_]+)"', func(FRONT, 'static void apply_target_fps(int idx) {'))):
            self.assertRegex(reg, r'(?m)^%s\t' % name)


if __name__ == '__main__':
    unittest.main()
