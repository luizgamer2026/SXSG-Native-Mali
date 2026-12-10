from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from tests.test_game_mode import function
ROOT = Path(__file__).resolve().parents[1]
class PipelineMapTest(unittest.TestCase):
    def test_growth_collisions_and_replacement(self):
        source = (ROOT / "nxnative/dm/android/gfx_vk_exec_pipelines.inc").read_text()
        start = source.index("static void *pipe_map_get(")
        end = source.index("static VkPipeline build_pipeline(", start)
        funcs = source[start:end]
        code = r"""
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
typedef struct { uint8_t bytes[1000]; } pkey;
typedef struct { uint8_t *keys; void **vals; uint32_t klen, cap, n; } nvn_hmap;
static nvn_hmap g_pipes = {.klen=sizeof(pkey)};
static uint64_t driver_hash(const void *p, size_t n) { (void)p; (void)n; return 0; }
""" + funcs + r"""
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static void *worker(void *arg) {
 uint32_t base=(uint32_t)(uintptr_t)arg; pkey k;
 for (uint32_t i=0;i<200;i++) { uint32_t id=base+i; memset(&k,0,sizeof k); memcpy(k.bytes,&id,4);
  pthread_mutex_lock(&lock); pipe_map_put(&k,0,(void*)(uintptr_t)(id+10)); assert(pipe_map_get(&k,0)==(void*)(uintptr_t)(id+10)); pthread_mutex_unlock(&lock); }
 return 0;
}
int main(void) {
 pkey k;
 for (uint32_t i=0;i<1300;i++) { memset(&k,0,sizeof k); memcpy(k.bytes,&i,4); pipe_map_put(&k,0,(void*)(uintptr_t)(i+10)); }
 assert(g_pipes.n==1300 && g_pipes.cap>=2048);
 for (uint32_t i=0;i<1300;i++) { memset(&k,0,sizeof k); memcpy(k.bytes,&i,4); assert(pipe_map_get(&k,0)==(void*)(uintptr_t)(i+10)); }
 uint32_t i=123; memset(&k,0,sizeof k); memcpy(k.bytes,&i,4); pipe_map_put(&k,0,(void*)2); assert(pipe_map_get(&k,0)==(void*)2 && g_pipes.n==1300);
 i=2000; memcpy(k.bytes,&i,4); assert(!pipe_map_get(&k,0));
 pthread_t threads[4]; for (uintptr_t t=0;t<4;t++) assert(!pthread_create(&threads[t],0,worker,(void*)(uintptr_t)(2000+t*200)));
 for (int t=0;t<4;t++) assert(!pthread_join(threads[t],0));
 assert(g_pipes.n==2100 && g_pipes.cap>=4096);
 for (i=2000;i<2800;i++) { memset(&k,0,sizeof k); memcpy(k.bytes,&i,4); assert(pipe_map_get(&k,0)==(void*)(uintptr_t)(i+10)); }
 free(g_pipes.keys); free(g_pipes.vals); return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="pipeline-map-") as temp:
            c, exe = Path(temp)/"test.c", Path(temp)/"test"
            c.write_text(code)
            subprocess.run(["cc", "-std=gnu11", "-O2", "-pthread", "-Wall", "-Wextra", "-Werror", *(["-fsanitize=address,undefined", "-g"] if os.environ.get("NX2A_TEST_SANITIZERS") else []), str(c), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)
if __name__ == "__main__": unittest.main()
