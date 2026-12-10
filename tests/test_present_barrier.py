from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_game_mode import function

ROOT = Path(__file__).resolve().parents[1]

class PresentBarrierTest(unittest.TestCase):
    def test_graphics_shader_writes_visible_to_both_present_paths(self):
        core = (ROOT / "nxnative/dm/android/gfx_vk_core.c").read_text()
        production = function(core, "vk_barrier_present")
        harness = r"""
#include <assert.h>
#include <vulkan/vulkan_core.h>
static VkPipelineStageFlags src, dst; static VkAccessFlags source_access, dest_access;
static int narrow_bar_on(void) { return 1; }
static void vk_img_barrier_all(VkCommandBuffer cb) { (void)cb; assert(0); }
void vkCmdPipelineBarrier(VkCommandBuffer cb, VkPipelineStageFlags s, VkPipelineStageFlags d, VkDependencyFlags f, uint32_t m, const VkMemoryBarrier *b, uint32_t bc, const VkBufferMemoryBarrier *bb, uint32_t ic, const VkImageMemoryBarrier *ib) {
 (void)cb; (void)f; (void)bc; (void)bb; (void)ic; (void)ib; assert(m==1); src=s; dst=d; source_access=b->srcAccessMask; dest_access=b->dstAccessMask;
}
""" + production + r"""
int main(void) {
 for (int cas=0;cas<2;cas++) {
  vk_barrier_present(VK_NULL_HANDLE,cas);
  assert(src & VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT);
  assert(src & VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);
  assert(source_access & VK_ACCESS_SHADER_WRITE_BIT);
  assert(dst & (cas ? VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT : VK_PIPELINE_STAGE_TRANSFER_BIT));
  assert(dest_access & (cas ? VK_ACCESS_SHADER_READ_BIT : VK_ACCESS_TRANSFER_READ_BIT));
 }
 return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="present-barrier-") as temp:
            c, exe = Path(temp)/"test.c", Path(temp)/"test"
            c.write_text(harness)
            subprocess.run(["cc", "-std=gnu11", "-I" + str(ROOT / "nxnative/dm/third_party/vulkan-headers/include"), str(c), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

if __name__ == "__main__": unittest.main()
