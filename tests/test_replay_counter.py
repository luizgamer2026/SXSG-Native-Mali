from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_game_mode import function

ROOT = Path(__file__).resolve().parents[1]

class ReplayCounterTest(unittest.TestCase):
    def test_writer_and_reader_share_accumulated_time(self):
        base = ROOT / "nxnative/dm/android"
        state = (base / "gfx_vk_exec_state.inc").read_text()
        walker = (base / "gfx_vk_exec_walker.inc").read_text()
        getter = function(state, "vk_replay_ns")
        writer = function(walker, "mtl_exec")
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <pthread.h>
#include <stdatomic.h>
static struct { uint64_t ns_exec; } g_vkst;
static uint64_t now;
static uint64_t tnow(void) { return ++now; }
static void prof_tick(void) {}
static void exec_ops(const uint8_t *p) { (void)p; }
""" + getter + writer + r"""
static _Atomic int done;
static void *run(void *arg) { (void)arg; for (int i=0;i<200000;i++) mtl_exec(0); atomic_store(&done, 1); return 0; }
int main(void) {
 pthread_t t; assert(!pthread_create(&t, 0, run, 0)); uint64_t last=0;
 while (!atomic_load(&done)) { uint64_t n=vk_replay_ns(); assert(n>=last); last=n; }
 assert(!pthread_join(t,0)); assert(vk_replay_ns()==200000); return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="replay-counter-") as temp:
            src, exe = Path(temp)/"test.c", Path(temp)/"test"
            src.write_text(harness)
            subprocess.run(["cc", "-std=gnu11", "-O2", "-pthread", str(src), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

if __name__ == "__main__": unittest.main()
