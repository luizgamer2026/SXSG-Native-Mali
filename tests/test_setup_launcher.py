import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import lz4.block

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "nxnative/dm/android/tools"
MKAPK = ROOT / "nxnative/dm/android/apk/mkapk.py"
AAPT2 = Path("/data/data/com.termux/files/home/Android/Sdk/build-tools/36.0.0/aapt2")
SIGNER_KEY = Path("/data/data/com.termux/files/home/.config/nx2android/signing-key.json")

sys.path.insert(0, str(TOOLS_DIR))
import make_sxsg_modpatch  # noqa: E402


def build_synthetic_nso(build_id: bytes, text: bytes, ro: bytes, data: bytes, compress_text: bool = True) -> bytes:
    """Build a minimal NSO0 image with optional LZ4 compression on text segment."""
    assert len(build_id) == 16
    hdr_sz = 0x100
    t_blob = lz4.block.compress(text, store_size=False) if compress_text else text
    r_blob = ro
    d_blob = data
    t_off = hdr_sz
    r_off = t_off + len(t_blob)
    d_off = r_off + len(r_blob)
    hdr = bytearray(hdr_sz)
    hdr[0:4] = b"NSO0"
    flags = 1 if compress_text else 0
    struct.pack_into("<I", hdr, 0x0C, flags)
    # Segments: (file_off, mem_off, decomp_sz)
    struct.pack_into("<III", hdr, 0x10, t_off, 0x0, len(text))
    struct.pack_into("<III", hdr, 0x20, r_off, 0x2000, len(ro))
    struct.pack_into("<III", hdr, 0x30, d_off, 0x4000, len(data))
    hdr[0x40:0x50] = build_id
    struct.pack_into("<III", hdr, 0x60, len(t_blob), len(r_blob), len(d_blob))
    return bytes(hdr) + t_blob + r_blob + d_blob


class SetupLauncherTest(unittest.TestCase):
    def test_sxmp_roundtrip_with_synthetic_nso(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            bid = bytes.fromhex("00112233445566778899aabbccddeeff")
            text = b"\x1f\x20\x03\xd5" * 1024  # 4096 B NOPs
            ro = b"HELLO_NX2A_RODATA\x00" * 64
            data = b"\xaa\x55\x00\xff" * 256
            nso = build_synthetic_nso(bid, text, ro, data, compress_text=True)

            # Reconstructed patched binary (same base segments + patch mutations + trailing patch area)
            patched = bytearray(0x7000)
            patched[0 : len(text)] = text
            patched[0x2000 : 0x2000 + len(ro)] = ro
            patched[0x4000 : 0x4000 + len(data)] = data
            patched[0x100:0x108] = b"\x01\x02\x03\x04\x05\x06\x07\x08"
            patched[0x6000:0x6040] = b"PATCH_STUB" * 6 + b"ABCD"

            mods_dir = d / "mods"
            mods_dir.mkdir()
            (mods_dir / "main.patched.bin").write_bytes(bytes(patched))
            for ext in (".fixups.tsv", ".gates.tsv", ".sites.tsv", ".cuts.tsv", ".obs.tsv"):
                (mods_dir / f"main{ext}").write_text(f"# {ext}\n", encoding="utf-8")

            sxmp_path = d / "test.sxmp"
            make_sxsg_modpatch.generate_sxmp([("main", nso, mods_dir)], sxmp_path)
            rebuilt, aux = make_sxsg_modpatch.apply_sxmp(sxmp_path.read_bytes(), nso, "main")
            self.assertEqual(hashlib.sha256(rebuilt).digest(), hashlib.sha256(patched).digest())
            self.assertEqual(aux["main.fixups.tsv"].replace(b"\r\n", b"\n"), b"# .fixups.tsv\n")

    def test_mkapk_setup_launcher_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fake_so = d / "libdmhost.so"
            fake_so.write_bytes(b"\x7fELF" + b"\x00" * 4096)
            fake_dex = d / "classes.dex"
            fake_dex.write_bytes(b"dex\n035\x00" + b"\x00" * 64)
            out_apk = d / "test.apk"
            key_arg = [str(SIGNER_KEY)] if SIGNER_KEY.is_file() else []

            subprocess.run(
                [
                    sys.executable,
                    str(MKAPK),
                    str(fake_so),
                    str(out_apk),
                    *key_arg,
                    "--package", "org.nx2a.testsetup",
                    "--label", "Test Setup",
                    "--lib", "dmhost",
                    "--landscape",
                    "--dex", str(fake_dex),
                    "--activity", "org.nx2a.GameActivity",
                    "--companion-program",
                    "--setup-launcher",
                    "--release",
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            with zipfile.ZipFile(out_apk) as z:
                self.assertIn("classes.dex", z.namelist())
                self.assertIn("AndroidManifest.xml", z.namelist())
                self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist()))

            if AAPT2.is_file():
                xml = subprocess.check_output(
                    [str(AAPT2), "dump", "xmltree", str(out_apk), "--file", "AndroidManifest.xml"],
                    text=True,
                )
                self.assertIn('org.nx2a.LauncherActivity', xml)
                self.assertIn('android.intent.action.MAIN', xml)
                self.assertIn('android.intent.category.LAUNCHER', xml)
                self.assertIn('org.nx2a.GameActivity', xml)
                self.assertIn('org.nx2a.ProgramActivity', xml)


if __name__ == "__main__":
    unittest.main()
