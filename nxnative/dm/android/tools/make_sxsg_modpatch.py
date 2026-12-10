#!/usr/bin/env python3
"""Generate SXMP compact binary mod-patch asset for Sonic X Shadow Generations.

Reads raw ExeFS NSOs (directly from the v0 NSP with prod.keys, or from ExeFS dirs)
and the rewritten Android patched_v0 directories, diffs the decompressed NSO images
against <mod>.patched.bin, bundles companion TSV metadata, and compresses with zstd.
No unmodified Nintendo/SEGA code is stored in the resulting patch asset.
"""
import argparse
import hashlib
import os
import struct
import sys
from pathlib import Path

import compression.zstd
import lz4.block

try:
    from Crypto.Cipher import AES
except ImportError:
    AES = None

MODULES = ("main", "subsdk0", "sdk")
AUX_EXTS = (".fixups.tsv", ".gates.tsv", ".sites.tsv", ".cuts.tsv", ".obs.tsv")
MAGIC = b"SXMP"
VERSION = 1


def load_prod_keys(path: Path) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if "=" not in line:
            continue
        k, v = (part.strip().lower() for part in line.split("=", 1))
        if len(v) % 2 == 0 and all(c in "0123456789abcdef" for c in v):
            keys[k] = bytes.fromhex(v)
    return keys


def _xts_decrypt(k1: bytes, k2: bytes, data: bytes, start_sector: int = 0) -> bytes:
    e1 = AES.new(k1, AES.MODE_ECB)
    e2 = AES.new(k2, AES.MODE_ECB)
    out = bytearray(len(data))
    for s in range(len(data) // 0x200):
        tweak = bytearray(e2.encrypt(struct.pack(">QQ", 0, start_sector + s)))
        chunk = data[s * 0x200 : (s + 1) * 0x200]
        for b in range(0, 0x200, 16):
            blk = bytes(x ^ t for x, t in zip(chunk[b : b + 16], tweak))
            dec = e1.decrypt(blk)
            out[s * 0x200 + b : s * 0x200 + b + 16] = bytes(x ^ t for x, t in zip(dec, tweak))
            carry = 0
            for i in range(16):
                nc = (tweak[i] >> 7) & 1
                tweak[i] = ((tweak[i] << 1) & 0xFF) | carry
                carry = nc
            if carry:
                tweak[0] ^= 0x87
    return bytes(out)


def _ctr_decrypt(key: bytes, ctr_hi: int, file_offset: int, data: bytes) -> bytes:
    blk = file_offset >> 4
    skip = file_offset & 15
    iv = struct.pack(">QQ", ctr_hi, blk)
    cipher = AES.new(key, AES.MODE_CTR, nonce=b"", initial_value=iv)
    return cipher.encrypt(b"\x00" * skip + data)[skip:]


def _derive_key_area_key(keys: dict[str, bytes], rev: int, ka_idx: int) -> bytes:
    kind = ("application", "ocean", "system")[ka_idx if ka_idx < 3 else 0]
    direct = keys.get(f"key_area_key_{kind}_{rev:02x}")
    if direct:
        return direct
    mk = keys[f"master_key_{rev:02x}"]
    kek_src = keys["aes_kek_generation_source"]
    ka_src = keys[f"key_area_key_{kind}_source"]
    key_src = keys["aes_key_generation_source"]
    k1 = AES.new(mk, AES.MODE_ECB).decrypt(kek_src)
    k2 = AES.new(k1, AES.MODE_ECB).decrypt(ka_src)
    return AES.new(k2, AES.MODE_ECB).decrypt(key_src)


def _parse_pfs0_dir(raw: bytes) -> dict[str, tuple[int, int]]:
    magic, n, st_sz, _ = struct.unpack_from("<4sIII", raw, 0)
    if magic != b"PFS0":
        raise ValueError(f"Expected PFS0, got {magic!r}")
    ents = [struct.unpack_from("<QQII", raw, 16 + i * 24) for i in range(n)]
    st_off = 16 + n * 24
    st = raw[st_off : st_off + st_sz]
    base = st_off + st_sz
    out = {}
    for off, sz, noff, _ in ents:
        end = st.index(b"\x00", noff)
        name = st[noff:end].decode("utf-8")
        out[name] = (base + off, sz)
    return out


def extract_exefs_from_nsp(nsp_path: Path, keys: dict[str, bytes]) -> dict[int, dict[str, bytes]]:
    if AES is None:
        raise RuntimeError("PyCryptodome (Crypto.Cipher.AES) is required to read NSP directly")
    hk = keys["header_key"]
    k1, k2 = hk[:16], hk[16:32]
    tickets: dict[bytes, bytes] = {}
    programs: dict[int, dict[str, bytes]] = {}
    with nsp_path.open("rb") as f:
        hdr_peek = f.read(16)
        magic, n, st_sz, _ = struct.unpack("<4sIII", hdr_peek)
        if magic != b"PFS0":
            raise ValueError(f"{nsp_path}: not a PFS0 NSP container")
        raw_hdr = hdr_peek + f.read(n * 24 + st_sz)
        entries = _parse_pfs0_dir(raw_hdr)
        for name, (off, sz) in entries.items():
            if name.lower().endswith(".tik") and sz >= 0x2C0:
                f.seek(off)
                t = f.read(0x2C0)
                if t[0x281] == 0:
                    tickets[t[0x2A0:0x2B0]] = t[0x180:0x190]
        for name, (off, sz) in entries.items():
            if not name.lower().endswith(".nca") or sz < 0xC00:
                continue
            f.seek(off)
            nca_hdr = _xts_decrypt(k1, k2, f.read(0xC00), 0)
            if nca_hdr[0x200:0x204] != b"NCA3":
                continue
            ct = nca_hdr[0x205]
            if ct != 0:  # Program only
                continue
            tid = struct.unpack_from("<Q", nca_hdr, 0x210)[0]
            if tid not in (0x01005EA01C0FC000, 0x01005EA01C0FC001):
                continue
            # Check section 0 is PFS0 code and section 1 is not BKTR patch
            fs0 = nca_hdr[0x400:0x600]
            fs1 = nca_hdr[0x600:0x800]
            if fs0[2] != 1:
                continue
            if fs1[2] == 0 and fs1[4] == 4:  # Aes128CtrEx patch section
                continue
            c = max(nca_hdr[0x206], nca_hdr[0x220])
            rev = 0 if c <= 1 else c - 1
            rights_id = nca_hdr[0x230:0x240]
            if any(rights_id):
                tkek = keys.get(f"titlekek_{rev:02x}")
                if not tkek:
                    tkek = AES.new(keys[f"master_key_{rev:02x}"], AES.MODE_ECB).decrypt(keys["titlekek_source"])
                ctr_key = AES.new(tkek, AES.MODE_ECB).decrypt(tickets[rights_id])
            else:
                kak = _derive_key_area_key(keys, rev, nca_hdr[0x207])
                ka = AES.new(kak, AES.MODE_ECB).decrypt(nca_hdr[0x300:0x340])
                ctr_key = ka[0x20:0x30]
            sb, _ = struct.unpack_from("<II", nca_hdr, 0x240)
            sec_off = sb * 0x200
            ctr_hi = int.from_bytes(fs0[0x140:0x148][::-1], "big")
            pfs0_off, pfs0_sz = struct.unpack_from("<QQ", fs0, 0x40)
            f.seek(off + sec_off + pfs0_off)
            exefs_raw = _ctr_decrypt(ctr_key, ctr_hi, sec_off + pfs0_off, f.read(pfs0_sz))
            pfs_map = _parse_pfs0_dir(exefs_raw)
            prog_idx = tid & 0xFFF
            programs[prog_idx] = {
                m: exefs_raw[pfs_map[m][0] : pfs_map[m][0] + pfs_map[m][1]]
                for m in MODULES
                if m in pfs_map
            }
    return programs


def load_nso_image(nso: bytes, out_size: int) -> tuple[bytes, bytearray]:
    if nso[:4] != b"NSO0":
        raise ValueError(f"Expected NSO0 magic, got {nso[:4]!r}")
    flags = struct.unpack_from("<I", nso, 0x0C)[0]
    segs = [struct.unpack_from("<III", nso, 0x10 + i * 0x10) for i in range(3)]
    csz = struct.unpack_from("<III", nso, 0x60)
    build_id = nso[0x40:0x50]
    img = bytearray(out_size)
    for i, (fo, mo, sz) in enumerate(segs):
        raw = nso[fo : fo + csz[i]]
        if (flags >> i) & 1:
            raw = lz4.block.decompress(raw, uncompressed_size=sz)
        if mo + sz > len(img):
            raise ValueError(f"Segment {i} exceeds out_size ({mo + sz:#x} > {len(img):#x})")
        img[mo : mo + sz] = raw
    return build_id, img


def compute_diff_runs(base: bytearray, patched: bytes, page_size: int = 4096, merge_gap: int = 8) -> list[tuple[int, bytes]]:
    if len(base) != len(patched):
        raise ValueError(f"Length mismatch: {len(base)} vs {len(patched)}")
    raw_runs: list[tuple[int, int]] = []
    n = len(patched)
    base_mv = memoryview(base)
    pat_mv = memoryview(patched)
    pos = 0
    while pos < n:
        end = min(pos + page_size, n)
        if base_mv[pos:end] == pat_mv[pos:end]:
            pos = end
            continue
        i = pos
        while i < end:
            if base[i] != patched[i]:
                start = i
                i += 1
                while i < end and base[i] != patched[i]:
                    i += 1
                if raw_runs and raw_runs[-1][0] + raw_runs[-1][1] == start:
                    prev_s, prev_l = raw_runs[-1]
                    raw_runs[-1] = (prev_s, prev_l + (i - start))
                else:
                    raw_runs.append((start, i - start))
            else:
                i += 1
        pos = end

    merged: list[tuple[int, int]] = []
    for s, l in raw_runs:
        if merged and s - (merged[-1][0] + merged[-1][1]) <= merge_gap:
            ps, _ = merged[-1]
            merged[-1] = (ps, (s + l) - ps)
        else:
            merged.append((s, l))
    return [(s, patched[s : s + l]) for s, l in merged]


def build_sxmp(entries: list[tuple[bytes, bytes, Path]]) -> bytes:
    """entries: list of (nso_bytes, patched_dir, mod_name_path) -> actually (nso_bytes, patched_file_path, aux_map)."""
    raise NotImplementedError


def generate_sxmp(
    pairs: list[tuple[str, bytes, Path]],
    out_path: Path,
    zstd_level: int = 19,
) -> dict[str, dict]:
    """pairs: [(mod_name, nso_bytes, patched_dir), ...]"""
    by_bid: dict[bytes, tuple[bytes, bytes, list[tuple[int, bytes]], list[tuple[str, bytes]], str]] = {}
    summary: dict[str, dict] = {}
    for idx, (mod_name, nso_bytes, mod_dir) in enumerate(pairs):
        patched_path = mod_dir / f"{mod_name}.patched.bin"
        patched = patched_path.read_bytes()
        build_id, base_img = load_nso_image(nso_bytes, len(patched))
        expected_sha = hashlib.sha256(patched).digest()
        aux_files: list[tuple[str, bytes]] = []
        for ext in AUX_EXTS:
            p = mod_dir / f"{mod_name}{ext}"
            if not p.is_file():
                raise FileNotFoundError(f"Missing companion metadata file: {p}")
            aux_files.append((ext, p.read_bytes()))
        # Optional build_src.sha256 for completeness (attached only if identical across deduplicated entries)
        bs = mod_dir / "build_src.sha256"
        if bs.is_file() and mod_name == "main":
            aux_files.append(("build_src.sha256", bs.read_bytes()))

        if build_id in by_bid:
            prev_sha, prev_pat_bytes, _, prev_aux, prev_label = by_bid[build_id]
            if prev_sha != expected_sha or prev_aux != aux_files:
                raise ValueError(
                    f"Module {mod_name} in {mod_dir} shares build_id {build_id.hex()} with {prev_label}, "
                    f"but patched bytes or aux files differ!"
                )
            summary[f"{idx}:{mod_name}"] = {
                "build_id": build_id.hex(),
                "deduped": True,
                "out_size": len(patched),
                "sha256": expected_sha.hex(),
            }
            continue

        runs = compute_diff_runs(base_img, patched)
        # Round-trip verify in-memory before packing
        test_img = bytearray(base_img)
        for off, data in runs:
            test_img[off : off + len(data)] = data
        if hashlib.sha256(test_img).digest() != expected_sha:
            raise AssertionError(f"Round-trip patch verification failed for {mod_name} ({build_id.hex()})")

        by_bid[build_id] = (expected_sha, patched, runs, aux_files, f"{mod_dir}/{mod_name}")
        summary[f"{idx}:{mod_name}"] = {
            "build_id": build_id.hex(),
            "deduped": False,
            "out_size": len(patched),
            "num_runs": len(runs),
            "diff_bytes": sum(len(d) for _, d in runs),
            "sha256": expected_sha.hex(),
        }

    payload = bytearray()
    payload += struct.pack("<I", len(by_bid))
    for build_id, (expected_sha, patched, runs, aux_files, _) in by_bid.items():
        payload += build_id
        payload += expected_sha
        payload += struct.pack("<III", len(patched), len(runs), len(aux_files))
        for off, data in runs:
            payload += struct.pack("<II", off, len(data)) + data
        for name, data in aux_files:
            nb = name.encode("utf-8")
            payload += struct.pack("<HI", len(nb), len(data)) + nb + data

    comp = compression.zstd.compress(bytes(payload), level=zstd_level)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<4sIII", MAGIC, VERSION, len(payload), len(comp))
    out_path.write_bytes(header + comp)
    return summary


def apply_sxmp(sxmp_bytes: bytes, nso_bytes: bytes, mod_name: str) -> tuple[bytes, dict[str, bytes]]:
    """Python reference decoder/applier for verification and tests."""
    magic, ver, raw_sz, comp_sz = struct.unpack_from("<4sIII", sxmp_bytes, 0)
    if magic != MAGIC or ver != VERSION:
        raise ValueError(f"Invalid SXMP header: {magic!r} v{ver}")
    payload = compression.zstd.decompress(sxmp_bytes[16 : 16 + comp_sz])
    if len(payload) != raw_sz:
        raise ValueError(f"SXMP raw size mismatch: {len(payload)} != {raw_sz}")

    nso_bid = nso_bytes[0x40:0x50]
    pos = 4
    num_mods = struct.unpack_from("<I", payload, 0)[0]
    for _ in range(num_mods):
        bid = payload[pos : pos + 16]
        exp_sha = payload[pos + 16 : pos + 48]
        out_sz, n_runs, n_aux = struct.unpack_from("<III", payload, pos + 48)
        pos += 60
        runs = []
        for _ in range(n_runs):
            off, rlen = struct.unpack_from("<II", payload, pos)
            pos += 8
            runs.append((off, payload[pos : pos + rlen]))
            pos += rlen
        aux = {}
        for _ in range(n_aux):
            nlen, dlen = struct.unpack_from("<HI", payload, pos)
            pos += 6
            nm = payload[pos : pos + nlen].decode("utf-8")
            pos += nlen
            dt = payload[pos : pos + dlen]
            pos += dlen
            out_name = f"{mod_name}{nm}" if nm.startswith(".") else nm
            aux[out_name] = dt
        if bid == nso_bid:
            _, img = load_nso_image(nso_bytes, out_sz)
            for off, dt in runs:
                img[off : off + len(dt)] = dt
            if hashlib.sha256(img).digest() != exp_sha:
                raise ValueError(f"SHA-256 mismatch applying SXMP to {mod_name}")
            return bytes(img), aux
    raise KeyError(f"Build ID {nso_bid.hex()} not found in SXMP")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build SXMP compact mod-patch asset for SXSG.")
    ap.add_argument("--nsp", type=Path, help="Path to SXSG v0 base NSP")
    ap.add_argument("--keys", type=Path, help="Path to prod.keys (required with --nsp)")
    ap.add_argument("--shadow-exefs", type=Path, help="Extracted Shadow ExeFS directory (if not using --nsp)")
    ap.add_argument("--sonic-exefs", type=Path, help="Extracted Sonic ExeFS directory (if not using --nsp)")
    ap.add_argument("--shadow-mods", type=Path, required=True, help="Shadow patched_v0 directory")
    ap.add_argument("--sonic-mods", type=Path, required=True, help="Sonic patched_v0 directory")
    ap.add_argument("--out", type=Path, required=True, help="Output sxsg_mods.bin path")
    ap.add_argument("--zstd-level", type=int, default=19)
    args = ap.parse_args()

    if args.nsp:
        if not args.keys:
            ap.error("--keys is required when using --nsp")
        progs = extract_exefs_from_nsp(args.nsp, load_prod_keys(args.keys))
        if 0 not in progs or 1 not in progs:
            raise SystemExit(f"Expected both program 0 and program 1 in {args.nsp}, got {sorted(progs)}")
        sh_exefs, so_exefs = progs[0], progs[1]
    else:
        if not (args.shadow_exefs and args.sonic_exefs):
            ap.error("Provide either --nsp + --keys OR --shadow-exefs + --sonic-exefs")
        sh_exefs = {m: (args.shadow_exefs / m).read_bytes() for m in MODULES}
        so_exefs = {m: (args.sonic_exefs / m).read_bytes() for m in MODULES}

    pairs: list[tuple[str, bytes, Path]] = []
    for m in MODULES:
        pairs.append((m, sh_exefs[m], args.shadow_mods))
    for m in MODULES:
        pairs.append((m, so_exefs[m], args.sonic_mods))

    summary = generate_sxmp(pairs, args.out, zstd_level=args.zstd_level)
    # Full verification using apply_sxmp
    sxmp_bytes = args.out.read_bytes()
    for prog_label, exefs, mods_dir in (("shadow", sh_exefs, args.shadow_mods), ("sonic", so_exefs, args.sonic_mods)):
        for m in MODULES:
            rebuilt, aux = apply_sxmp(sxmp_bytes, exefs[m], m)
            if rebuilt != (mods_dir / f"{m}.patched.bin").read_bytes():
                raise SystemExit(f"Verification mismatch on {prog_label}/{m}.patched.bin")
            for k, v in aux.items():
                if v != (mods_dir / k).read_bytes():
                    raise SystemExit(f"Verification mismatch on {prog_label}/{k}")

    print(f"Wrote {args.out} ({args.out.stat().st_size} bytes):")
    for k, info in summary.items():
        print(f"  {k}: {info}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
