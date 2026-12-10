"""Run actual Vulkan barriers through Lavapipe, without running a game."""
from pathlib import Path
import glob
import os
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DM = ROOT / 'nxnative/dm'


class BarrierExecution(unittest.TestCase):
    def test_transfer_compute_and_copy_visibility(self):
        cc, glslang = shutil.which('cc'), shutil.which('glslangValidator')
        if not cc or not glslang:
            self.skipTest('C compiler and glslangValidator are required')
        choices = []
        for base in (os.environ.get('PREFIX', ''), '/usr', '/usr/local'):
            if base:
                choices.extend(glob.glob(str(Path(base) / 'share/vulkan/icd.d/lvp_icd*.json')))
        if not choices:
            self.skipTest('Lavapipe ICD is required for a headless software-only test')
        core = (DM / 'android/gfx_vk_core.c').read_text(encoding='utf-8')
        start = core.index('static _Thread_local VkCommandBuffer tl_bar_cb;')
        end = core.index('void vk_gpu_wrote(uint64_t a, uint64_t n);', start)
        barriers = core[start:end]
        with tempfile.TemporaryDirectory(prefix='nx2a-vk-barrier-') as td:
            t = Path(td); shader=t/'test.comp'; spv=t/'test.spv'; c=t/'test.c'; exe=t/'test'
            shader.write_text('''#version 450
layout(local_size_x=1) in;
layout(set=0,binding=0) buffer B { uint data[]; } b;
layout(push_constant) uniform P { uint src; uint dst; uint mul; } p;
void main() { b.data[p.dst] = b.data[p.src] * p.mul + 1; }
''', encoding='utf-8')
            subprocess.run([glslang, '-V', str(shader), '-o', str(spv)], check=True, capture_output=True, text=True)
            raw=spv.read_bytes(); self.assertEqual(len(raw)%4, 0)
            words=struct.unpack(f'<{len(raw)//4}I',raw)
            array='static const uint32_t shader_spv[]={' + ','.join(hex(x) for x in words) + '};\n'
            source=(ROOT/'tests/vk_compute_barrier_harness.c').read_text(encoding='utf-8')
            source=source.replace('/* PRODUCTION_BARRIERS */',barriers).replace('/* SPIRV */',array)
            c.write_text(source,encoding='utf-8')
            result=subprocess.run([cc,'-std=gnu11','-O2','-Wall','-Wextra','-Werror','-I'+str(DM/'third_party/vulkan-headers/include'),str(c),'-lvulkan','-o',str(exe)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            for narrow in ('0','1'):
                with self.subTest(narrow=narrow):
                    env=os.environ.copy(); env['VK_ICD_FILENAMES']=choices[0]; env['VK_DRIVER_FILES']=choices[0]; env['DM_VK_NARROW_BAR']=narrow
                    result=subprocess.run([str(exe)],env=env,capture_output=True,text=True,timeout=30)
                    if result.returncode==77: self.skipTest('Lavapipe lacks compute or coherent host memory')
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
