"""The external controller consumes the native overlay's real atlas manifest."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]


class ExternalOverlayThemeTest(unittest.TestCase):
    def test_both_layouts_and_invalid_manifest(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            check = root / 'org/nx2a/Check.java'
            check.parent.mkdir(parents=True)
            check.write_text('''package org.nx2a;
import java.io.*;
public class Check {
 public static void main(String[] args) throws Exception {
  for (String layout : new String[]{"phone", "tablet"}) {
   OverlayTheme t = OverlayTheme.read(new FileReader(args[0]), layout);
   if (!t.image.equals(layout + ".png") || t.scale <= 0 || t.sprites.isEmpty()) throw new AssertionError(layout);
   boolean up=false, down=false, left=false, right=false;
   for (OverlayTheme.Sprite s : t.sprites) if (s.control.equals("dpad") && s.state.equals("idle")) {
    up |= s.direction.equals("up"); down |= s.direction.equals("down");
    left |= s.direction.equals("left"); right |= s.direction.equals("right");
   }
   if (!(up && down && left && right)) throw new AssertionError("missing dpad sprite");
  }
  try { OverlayTheme.read(new StringReader("layout\\tphone\\t1\\tbroken\\ta.png\\t2\\t1"), "phone"); throw new AssertionError(); }
  catch (IOException expected) {}
 }
}''')
            source = ROOT / 'nxnative/dm/android/java/org/nx2a/OverlayTheme.java'
            manifest = ROOT / 'nxnative/dm/android/themes/ergo/theme.tsv'
            subprocess.run(['javac', '-d', t, str(source), str(check)], check=True)
            subprocess.run(['java', '-cp', t, 'org.nx2a.Check', str(manifest)], check=True)

    def test_sxsg_xbox_btnimg_asset_and_hooks(self):
        asset = ROOT / 'nxnative/dm/android/themes/sxsg/shadow_xbox_btnimg.bc7.z'
        self.assertTrue(asset.is_file(), f'missing {asset}')
        raw = zlib.decompress(asset.read_bytes())
        self.assertEqual(len(raw), 491520)

        pack_src = (ROOT / 'nxnative/dm/android/tools/pack_sxsg_apk.py').read_text()
        self.assertIn('"shadow_xbox_btnimg.bc7.z"', pack_src)

        pipe_src = (ROOT / 'porter/pipeline.py').read_text()
        self.assertIn("'shadow_xbox_btnimg.bc7.z'", pipe_src)

        loader_src = (ROOT / 'nxnative/dm/host/loader.c').read_text()
        self.assertIn('29245e5bfa9bc355b168da16e9346b2a', loader_src)
        self.assertIn('cf18321e388fe490cdf35e548c70716f', loader_src)
        self.assertIn('game_rodata_word', loader_src)
        self.assertNotIn('if (w[i].was[k] && cur == w[i].was[k])', loader_src)
        for site in ('0x01db4c84u', '0x01eb0ee0u', '0x2195040u'):
            self.assertIn(site, loader_src)
        self.assertLess(loader_src.index('void run_module_inits(void)'), loader_src.index('void dm_game_pad_layout_patch(int xbox)'))

        tex_src = (ROOT / 'nxnative/dm/android/gfx_vk_tex.c').read_text()
        self.assertIn('shadow_xbox_btnimg.bc7.z', tex_src)
        self.assertIn('0x80d7b543a30c4741ULL', tex_src)
        self.assertIn('0x0f6651d8258f8a5bULL', tex_src)
        self.assertIn('0xbd01e817dfeb741fULL', tex_src)
        self.assertIn('0x5d5a2bb80ec406c1ULL', tex_src)
        self.assertIn('btnimg_refresh_upload(im, f)', tex_src)

        cp_src = (ROOT / 'nxnative/dm/android/gfx_vk_exec_copies.inc').read_text()
        self.assertIn('vk_btnimg_copy_b2t', cp_src)


if __name__ == '__main__':
    unittest.main()
