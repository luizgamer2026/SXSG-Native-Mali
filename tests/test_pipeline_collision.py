import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

class PipelineCollisionTest(unittest.TestCase):
    def test_colliding_keys_keep_their_own_pipelines(self):
        source = (ROOT / "nxnative/dm/android/gfx_vk_exec_pipelines.inc").read_text()
        start = source.index("static VkPipeline graphics_pipeline(")
        pos = source.index("{", start) + 1
        depth = 1
        while depth:
            depth += (source[pos] == "{") - (source[pos] == "}")
            pos += 1
        function = source[start:pos]
        with tempfile.TemporaryDirectory(prefix="pipeline-collision-") as temp:
            src = pathlib.Path(temp) / "test.c"
            exe = pathlib.Path(temp) / "test"
            src.write_text(PREFIX + function + SUFFIX)
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            *(["-fsanitize=address,undefined", "-g"] if os.environ.get("NX2A_TEST_SANITIZERS") else []),
                            "-pthread", str(src),
                            "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

PREFIX = '#include <stdint.h>\n#include <string.h>\n#include <pthread.h>\n#include <assert.h>\ntypedef void *VkPipeline; typedef void *VkPipelineLayout; typedef struct { unsigned char bytes[1000]; } pkey; typedef int vkshader_t;\n#define VK_NULL_HANDLE ((void*)0)\n#define PIPE_PENDING ((void*)(uintptr_t)2)\n#define PIPE_L1 64\nstatic struct { uint64_t h; pkey k; VkPipeline p; } g_pipe_l1[PIPE_L1];\nstatic pthread_mutex_t g_pipe_mu = PTHREAD_MUTEX_INITIALIZER; static int g_prof_on; static uint64_t g_prof_ns[1]; static struct {vkshader_t *sh[3];} S; static struct {int dev;} V;\nstatic pkey keys[2]; static void *values[2]; static int n, builds;\nstatic uint64_t driver_hash(const void *p, size_t z){(void)p;(void)z;return 0;}\nstatic void *pipe_map_get(const pkey *k,uint64_t h){(void)h;for(int i=0;i<n;i++)if(!memcmp(&keys[i],k,sizeof *k))return values[i];return 0;}\nstatic void pipe_map_put(const pkey *k,uint64_t h,void *v){(void)h;keys[n]=*k;values[n++]=v;}\nstatic int async_pipe(const pkey *k){(void)k;return 0;}\nstatic uint64_t tick(void){return 0;}\nstatic VkPipeline build_pipeline(const pkey *k,VkPipelineLayout l,vkshader_t *const stg[3]){(void)k;(void)l;(void)stg;return (void*)(uintptr_t)(++builds+10);}\nstatic void vkDestroyPipeline(int d,VkPipeline p,void *a){(void)d;(void)p;(void)a;assert(0);}\nstatic void pipe_record(const pkey *k){(void)k;}\n'
SUFFIX = '\nint main(void){pkey a={{0}},b={{0}};b.bytes[999]=1;VkPipeline pa=graphics_pipeline(&a,0),pb=graphics_pipeline(&b,0);assert(pa!=pb);for(int i=0;i<1000;i++){assert(graphics_pipeline(&a,0)==pa);assert(graphics_pipeline(&b,0)==pb);}assert(builds==2);return 0;}\n'

if __name__ == "__main__":
    unittest.main()
