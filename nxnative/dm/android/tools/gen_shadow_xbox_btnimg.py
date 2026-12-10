#!/usr/bin/env python3
"""Generate Shadow Generations Xbox button prompt atlas (shadow_xbox_btnimg.bc7.z).

Produces a 768x640 RGBA8 (6x5 grid of 128x128 cells) matching the exact UV cell
positions of Shadow's Switch button atlas (ui_cmn_btnimg_pltf_nx64.dds),
encoded into BC7 Mode 6 (491,520 bytes) and compressed with zlib level 9.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[4]
OUT_PATH = ROOT / "nxnative/dm/android/themes/sxsg/shadow_xbox_btnimg.bc7.z"

W, H = 768, 640
CELL = 128
SS = 4  # 4x supersampling on premultiplied alpha for halo-free edges

FONT_CANDIDATES = (
    "/system/fonts/SourceSansPro-Bold.ttf",
    "/system/fonts/DroidSans-Bold.ttf",
    "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/system/fonts/RobotoStatic-Regular.ttf",
    "/system/fonts/Roboto-Regular.ttf",
)

WHITE = (255, 255, 255, 255)
BLACK = (8, 8, 12, 255)
CYAN = (32, 212, 255, 255)
DIM_WHITE = (205, 208, 214, 255)
DIM_PAD = (58, 62, 68, 255)


def load_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size_px)
    return ImageFont.load_default()


def draw_centered_text(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    stroke_w: int = 0,
) -> None:
    bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_w)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    x = cx - tw / 2.0 - bb[0]
    y = cy - th / 2.0 - bb[1]
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_w, stroke_fill=fill)


def new_cell() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    s = CELL * SS
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)


def finish_cell(im: Image.Image) -> Image.Image:
    # Un-premultiply before downsampling? Better: render opaque shapes inside
    # the white outline so outer pixels fade cleanly to white-transparent,
    # then LANCZOS-downsample directly.
    return im.resize((CELL, CELL), Image.Resampling.LANCZOS)


def draw_circle_button(label: str | None = None, glyph: str | None = None, compact_rect: bool = False) -> Image.Image:
    im, d = new_cell()
    S = SS
    if compact_rect:
        # Wide rounded pill centered inside [25,25..102,103] area (View button / pill)
        x0, y0, x1, y1 = 24 * S, 28 * S, 104 * S, 100 * S
        r = 18 * S
        d.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=WHITE)
        b = 6.5 * S
        d.rounded_rectangle((x0 + b, y0 + b, x1 - b, y1 - b), radius=r - b, fill=BLACK)
    else:
        # Standard circle matching bbox [25,25..102,103]
        x0, y0, x1, y1 = 25 * S, 25 * S, 103 * S, 103 * S
        d.ellipse((x0, y0, x1, y1), fill=WHITE)
        b = 6.5 * S
        d.ellipse((x0 + b, y0 + b, x1 - b, y1 - b), fill=BLACK)

    cx, cy = 64 * S, 64 * S
    if label:
        font = load_font(int(42 * S))
        draw_centered_text(d, cx, cy, label, font, WHITE, stroke_w=int(1.2 * S))
    elif glyph == "menu":
        # Three rounded horizontal bars
        bw = 34 * S
        bh = 5.5 * S
        for dy in (-12 * S, 0, 12 * S):
            d.rounded_rectangle((cx - bw / 2, cy + dy - bh / 2, cx + bw / 2, cy + dy + bh / 2), radius=bh / 2, fill=WHITE)
    elif glyph == "view":
        # Two overlapping rectangles (Xbox View icon)
        t = 4.5 * S
        # Back window (top-left)
        bx0, by0, bx1, by1 = 44 * S, 44 * S, 69 * S, 67 * S
        d.rounded_rectangle((bx0, by0, bx1, by1), radius=3 * S, outline=WHITE, width=int(t))
        # Front window (bottom-right) with dark cutout behind it so overlap looks crisp
        fx0, fy0, fx1, fy1 = 56 * S, 55 * S, 84 * S, 81 * S
        d.rounded_rectangle((fx0 - 2 * S, fy0 - 2 * S, fx1, fy1), radius=3 * S, fill=BLACK)
        d.rounded_rectangle((fx0, fy0, fx1, fy1), radius=3 * S, outline=WHITE, width=int(t))
    return finish_cell(im)


def draw_bumper(label: str, is_right: bool) -> Image.Image:
    im, d = new_cell()
    S = SS
    # Rounded shoulder bumper matching Switch L/R bbox [22..105, 32..95]
    x0, y0, x1, y1 = 22 * S, 32 * S, 106 * S, 96 * S
    # Asymmetric bumper silhouette using polygon/ellipse blend, or clean curved top
    r = 16 * S
    d.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=WHITE)
    b = 6.0 * S
    d.rounded_rectangle((x0 + b, y0 + b, x1 - b, y1 - b), radius=r - b, fill=BLACK)
    font = load_font(int(36 * S))
    draw_centered_text(d, 64 * S, 64 * S, label, font, WHITE, stroke_w=int(1.0 * S))
    return finish_cell(im)


def draw_trigger(label: str, is_right: bool) -> Image.Image:
    im, d = new_cell()
    S = SS
    # Tall trigger badge matching Switch ZL/ZR bbox [25..102, 26..101]
    x0, y0, x1, y1 = 25 * S, 26 * S, 103 * S, 102 * S
    # Trapezoid-like top / rounded bottom silhouette
    pts = [
        (x0 + 18 * S, y0) if not is_right else (x0 + 6 * S, y0),
        (x1 - 6 * S, y0) if not is_right else (x1 - 18 * S, y0),
        (x1, y0 + 20 * S),
        (x1, y1 - 8 * S),
        (x1 - 8 * S, y1),
        (x0 + 8 * S, y1),
        (x0, y1 - 8 * S),
        (x0, y0 + 20 * S),
    ]
    d.polygon(pts, fill=WHITE)
    b = 6.0 * S
    pts_in = [
        (x0 + 20 * S, y0 + b) if not is_right else (x0 + 6 * S + b * 0.5, y0 + b),
        (x1 - 6 * S - b * 0.5, y0 + b) if not is_right else (x1 - 20 * S, y0 + b),
        (x1 - b, y0 + 21 * S),
        (x1 - b, y1 - 8 * S - b * 0.4),
        (x1 - 8 * S - b * 0.4, y1 - b),
        (x0 + 8 * S + b * 0.4, y1 - b),
        (x0 + b, y1 - 8 * S - b * 0.4),
        (x0 + b, y0 + 21 * S),
    ]
    d.polygon(pts_in, fill=BLACK)
    font = load_font(int(36 * S))
    draw_centered_text(d, 64 * S, 65 * S, label, font, WHITE, stroke_w=int(1.0 * S))
    return finish_cell(im)


def draw_dpad(active_dir: str) -> Image.Image:
    im, d = new_cell()
    S = SS
    # Xbox cross D-Pad matching bbox [24,24..103,103]
    cx, cy = 64 * S, 64 * S
    arm_len = 40 * S  # outer 24..104
    arm_half = 14 * S
    # Outer white silhouette (plus sign)
    b = 5.0 * S
    d.rectangle((cx - arm_half, cy - arm_len, cx + arm_half, cy + arm_len), fill=WHITE)
    d.rectangle((cx - arm_len, cy - arm_half, cx + arm_len, cy + arm_half), fill=WHITE)
    # Inner black fill
    ih = arm_half - b
    il = arm_len - b
    d.rectangle((cx - ih, cy - il, cx + ih, cy + il), fill=BLACK)
    d.rectangle((cx - il, cy - ih, cx + il, cy + ih), fill=BLACK)
    # Subtle dark gray base arms
    gap = 12 * S
    if active_dir == "up":
        d.rectangle((cx - ih, cy - il, cx + ih, cy - gap), fill=CYAN)
    elif active_dir == "down":
        d.rectangle((cx - ih, cy + gap, cx + ih, cy + il), fill=CYAN)
    elif active_dir == "right":
        d.rectangle((cx + gap, cy - ih, cx + il, cy + ih), fill=CYAN)
    elif active_dir == "left":
        d.rectangle((cx - il, cy - ih, cx - gap, cy + ih), fill=CYAN)
    return finish_cell(im)


def draw_stick(label: str, active_dir: str) -> Image.Image:
    im, d = new_cell()
    S = SS
    cx, cy = 64 * S, 64 * S
    r = 35 * S  # matches circle x=29..99, y=29..99

    def draw_arrow(direction: str, inset: float = 0.0, press_in: bool = False) -> None:
        tip = 13 * S + inset
        base = 29 * S + inset
        hw = 17 * S
        if direction == "up":
            if press_in:
                # Arrow pointing DOWN into the top rim of the stick (Click)
                pts = [(cx, 38 * S), (cx - 16 * S, 18 * S), (cx + 16 * S, 18 * S)]
            else:
                pts = [(cx, tip), (cx - hw, base), (cx + hw, base)]
        elif direction == "down":
            pts = [(cx, 128 * S - tip), (cx - hw, 128 * S - base), (cx + hw, 128 * S - base)]
        elif direction == "right":
            pts = [(128 * S - tip, cy), (128 * S - base, cy - hw), (128 * S - base, cy + hw)]
        elif direction == "left":
            pts = [(tip, cy), (base, cy - hw), (base, cy + hw)]
        else:
            return
        d.polygon(pts, fill=CYAN)

    if active_dir == "all4":
        # Circle centered at (64,64), smaller r=29S, 4 white arrows outside at 6..121
        r4 = 28 * S
        d.ellipse((cx - r4, cy - r4, cx + r4, cy + r4), fill=WHITE)
        d.ellipse((cx - r4 + 5.5 * S, cy - r4 + 5.5 * S, cx + r4 - 5.5 * S, cy + r4 - 5.5 * S), fill=BLACK)
        # 4 directional arrows in white around the stick
        for dx, dy in ((0, -1), (0, 1), (1, 0), (-1, 0)):
            if dx == 0:
                ty = cy + dy * 58 * S
                by = cy + dy * 36 * S
                d.polygon([(cx, ty), (cx - 14 * S, by), (cx + 14 * S, by)], fill=WHITE)
            else:
                tx = cx + dx * 58 * S
                bx = cx + dx * 36 * S
                d.polygon([(tx, cy), (bx, cy - 14 * S), (bx, cy + 14 * S)], fill=WHITE)
        font = load_font(int(30 * S))
        draw_centered_text(d, cx, cy, label, font, WHITE, stroke_w=int(0.8 * S))
        return finish_cell(im)

    # Stick body circle
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=WHITE)
    b = 6.0 * S
    d.ellipse((cx - r + b, cy - r + b, cx + r - b, cy + r - b), fill=BLACK)

    if active_dir == "click":
        draw_arrow("up", press_in=True)
    else:
        draw_arrow(active_dir)

    font = load_font(int(33 * S))
    draw_centered_text(d, cx, cy + (3 * S if active_dir == "click" else 0), label, font, WHITE, stroke_w=int(0.9 * S))
    return finish_cell(im)


def build_atlas() -> Image.Image:
    atlas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cells: dict[tuple[int, int], Image.Image] = {
        # Row 0: A, B, X, Y, Menu
        (0, 0): draw_circle_button(label="A"),
        (1, 0): draw_circle_button(label="B"),
        (2, 0): draw_circle_button(label="X"),
        (3, 0): draw_circle_button(label="Y"),
        (4, 0): draw_circle_button(glyph="menu"),
        # Row 1: LB, RB, LT, RT, View
        (0, 1): draw_bumper("LB", is_right=False),
        (1, 1): draw_bumper("RB", is_right=True),
        (2, 1): draw_trigger("LT", is_right=False),
        (3, 1): draw_trigger("RT", is_right=True),
        (4, 1): draw_circle_button(glyph="view"),
        # Row 2: D-Pad + fallback SL
        (0, 2): draw_dpad("up"),
        (1, 2): draw_dpad("down"),
        (2, 2): draw_dpad("right"),
        (3, 2): draw_dpad("left"),
        (4, 2): draw_bumper("LB", is_right=False),
        # Row 3: Right Stick directions + fallback SR + 4-way LS
        (0, 3): draw_stick("RS", "up"),
        (1, 3): draw_stick("RS", "down"),
        (2, 3): draw_stick("RS", "right"),
        (3, 3): draw_stick("RS", "left"),
        (4, 3): draw_bumper("RB", is_right=True),
        (5, 3): draw_stick("LS", "all4"),
        # Row 4: Left Stick directions + LS/RS Click
        (0, 4): draw_stick("LS", "up"),
        (1, 4): draw_stick("LS", "down"),
        (2, 4): draw_stick("LS", "right"),
        (3, 4): draw_stick("LS", "left"),
        (4, 4): draw_stick("LS", "click"),
        (5, 4): draw_stick("RS", "click"),
    }
    for (col, row), cell in cells.items():
        atlas.paste(cell, (col * CELL, row * CELL))
    return atlas


BC7_ENC_C = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

static const int W6[16] = {0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64};

static inline uint8_t clamp8(int v) { return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v); }

static void put_bits(uint8_t *blk, int *bitpos, uint64_t val, int count) {
    for (int i = 0; i < count; i++) {
        int p = (*bitpos)++;
        if ((val >> i) & 1ULL) blk[p >> 3] |= (uint8_t)(1U << (p & 7));
    }
}

static uint64_t eval_mode6(const uint8_t px[16][4], const int e0[4], const int e1[4], int p0, int p1, uint8_t idxs[16]) {
    uint8_t c0[4], c1[4];
    for (int k = 0; k < 4; k++) {
        c0[k] = (uint8_t)(((e0[k] & 0x7f) << 1) | (p0 & 1));
        c1[k] = (uint8_t)(((e1[k] & 0x7f) << 1) | (p1 & 1));
    }
    uint64_t total = 0;
    for (int i = 0; i < 16; i++) {
        uint64_t best_e = UINT64_MAX;
        int best_j = 0;
        for (int j = 0; j < 16; j++) {
            int w = W6[j];
            int dr = ((64 - w) * c0[0] + w * c1[0] + 32) / 64 - px[i][0];
            int dg = ((64 - w) * c0[1] + w * c1[1] + 32) / 64 - px[i][1];
            int db = ((64 - w) * c0[2] + w * c1[2] + 32) / 64 - px[i][2];
            int da = ((64 - w) * c0[3] + w * c1[3] + 32) / 64 - px[i][3];
            uint64_t err = (uint64_t)(dr*dr + dg*dg + db*db + 2*da*da);
            if (err < best_e) { best_e = err; best_j = j; }
        }
        idxs[i] = (uint8_t)best_j;
        total += best_e;
    }
    return total;
}

static void encode_block_mode6(const uint8_t px[16][4], uint8_t out[16]) {
    int same = 1;
    for (int i = 1; i < 16; i++) {
        if (memcmp(px[0], px[i], 4) != 0) { same = 0; break; }
    }
    int best_e0[4] = {0}, best_e1[4] = {0}, best_p0 = 0, best_p1 = 0;
    uint8_t best_idx[16] = {0};

    if (same) {
        for (int k = 0; k < 4; k++) {
            best_e0[k] = best_e1[k] = px[0][k] >> 1;
        }
        best_p0 = best_p1 = (px[0][0] ^ px[0][3]) & 1;
        uint64_t be = UINT64_MAX;
        for (int p = 0; p < 2; p++) {
            int t0[4], t1[4];
            for (int k = 0; k < 4; k++) { t0[k] = t1[k] = px[0][k] >> 1; }
            uint8_t tmp[16];
            uint64_t e = eval_mode6(px, t0, t1, p, p, tmp);
            if (e < be) { be = e; best_p0 = best_p1 = p; memcpy(best_e0, t0, sizeof t0); memcpy(best_e1, t1, sizeof t1); memcpy(best_idx, tmp, 16); }
        }
    } else {
        // Compute mean & principal axis over RGBA (with alpha weighted slightly higher).
        double mean[4] = {0};
        for (int i = 0; i < 16; i++) for (int k = 0; k < 4; k++) mean[k] += px[i][k];
        for (int k = 0; k < 4; k++) mean[k] /= 16.0;

        double dir[4] = {0};
        // Power iteration on 4x4 covariance matrix
        double cov[4][4] = {{0}};
        for (int i = 0; i < 16; i++) {
            double d[4];
            for (int k = 0; k < 4; k++) d[k] = px[i][k] - mean[k];
            for (int r = 0; r < 4; r++) for (int c = 0; c < 4; c++) cov[r][c] += d[r] * d[c];
        }
        dir[0] = 1.0; dir[1] = 1.0; dir[2] = 1.0; dir[3] = 1.0;
        for (int it = 0; it < 12; it++) {
            double nd[4] = {0};
            for (int r = 0; r < 4; r++) for (int c = 0; c < 4; c++) nd[r] += cov[r][c] * dir[c];
            double norm = sqrt(nd[0]*nd[0] + nd[1]*nd[1] + nd[2]*nd[2] + nd[3]*nd[3]);
            if (norm < 1e-9) { nd[0] = nd[1] = nd[2] = 0; nd[3] = 1; break; }
            for (int r = 0; r < 4; r++) dir[r] = nd[r] / norm;
        }
        double tmin = 1e30, tmax = -1e30;
        int imin = 0, imax = 0;
        for (int i = 0; i < 16; i++) {
            double proj = 0;
            for (int k = 0; k < 4; k++) proj += (px[i][k] - mean[k]) * dir[k];
            if (proj < tmin) { tmin = proj; imin = i; }
            if (proj > tmax) { tmax = proj; imax = i; }
        }
        int e0[4], e1[4];
        for (int k = 0; k < 4; k++) {
            e0[k] = px[imin][k] >> 1;
            e1[k] = px[imax][k] >> 1;
        }
        int p0 = 0, p1 = 0;
        uint8_t idx[16];
        uint64_t best_err = UINT64_MAX;
        for (int a = 0; a < 2; a++) for (int b = 0; b < 2; b++) {
            uint8_t tmp[16];
            uint64_t err = eval_mode6(px, e0, e1, a, b, tmp);
            if (err < best_err) { best_err = err; p0 = a; p1 = b; memcpy(idx, tmp, 16); }
        }
        // Coordinate refinement on endpoints and p-bits (4 passes)
        for (int pass = 0; pass < 4; pass++) {
            for (int ch = 0; ch < 4; ch++) {
                for (int step = 4; step >= 1; step >>= 1) {
                    for (int side = 0; side < 2; side++) {
                        int *ep = side ? &e1[ch] : &e0[ch];
                        int orig = *ep;
                        for (int delta = -step; delta <= step; delta += 2 * step) {
                            int cand = orig + delta;
                            if (cand < 0 || cand > 127) continue;
                            *ep = cand;
                            uint8_t tmp[16];
                            uint64_t err = eval_mode6(px, e0, e1, p0, p1, tmp);
                            if (err < best_err) { best_err = err; orig = cand; memcpy(idx, tmp, 16); }
                        }
                        *ep = orig;
                    }
                }
            }
            for (int a = 0; a < 2; a++) for (int b = 0; b < 2; b++) {
                uint8_t tmp[16];
                uint64_t err = eval_mode6(px, e0, e1, a, b, tmp);
                if (err < best_err) { best_err = err; p0 = a; p1 = b; memcpy(idx, tmp, 16); }
            }
        }
        memcpy(best_e0, e0, sizeof e0);
        memcpy(best_e1, e1, sizeof e1);
        best_p0 = p0; best_p1 = p1;
        memcpy(best_idx, idx, 16);
    }

    // Anchor pixel 0 must have MSB == 0 (value < 8).
    if (best_idx[0] >= 8) {
        for (int k = 0; k < 4; k++) { int t = best_e0[k]; best_e0[k] = best_e1[k]; best_e1[k] = t; }
        int tp = best_p0; best_p0 = best_p1; best_p1 = tp;
        for (int i = 0; i < 16; i++) best_idx[i] = (uint8_t)(15 - best_idx[i]);
    }

    memset(out, 0, 16);
    int bp = 0;
    put_bits(out, &bp, 0x40, 7); // Mode 6: 0b1000000
    for (int k = 0; k < 4; k++) {
        put_bits(out, &bp, (uint64_t)(best_e0[k] & 0x7f), 7);
        put_bits(out, &bp, (uint64_t)(best_e1[k] & 0x7f), 7);
    }
    put_bits(out, &bp, (uint64_t)(best_p0 & 1), 1);
    put_bits(out, &bp, (uint64_t)(best_p1 & 1), 1);
    put_bits(out, &bp, (uint64_t)(best_idx[0] & 7), 3);
    for (int i = 1; i < 16; i++) put_bits(out, &bp, (uint64_t)(best_idx[i] & 0xf), 4);
}

int main(int argc, char **argv) {
    if (argc != 5) return 2;
    int w = atoi(argv[1]), h = atoi(argv[2]);
    FILE *fi = fopen(argv[3], "rb"), *fo = fopen(argv[4], "wb");
    if (!fi || !fo) return 3;
    size_t nrgba = (size_t)w * (size_t)h * 4;
    uint8_t *rgba = malloc(nrgba);
    if (!rgba || fread(rgba, 1, nrgba, fi) != nrgba) return 4;
    fclose(fi);
    for (int by = 0; by < h / 4; by++) {
        for (int bx = 0; bx < w / 4; bx++) {
            uint8_t px[16][4], blk[16];
            for (int y = 0; y < 4; y++) for (int x = 0; x < 4; x++) {
                memcpy(px[y * 4 + x], &rgba[((by * 4 + y) * w + (bx * 4 + x)) * 4], 4);
            }
            encode_block_mode6(px, blk);
            fwrite(blk, 1, 16, fo);
        }
    }
    fclose(fo);
    free(rgba);
    return 0;
}
"""


def encode_bc7_mode6(rgba_bytes: bytes) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        c_path = os.path.join(tmp, "bc7enc.c")
        bin_path = os.path.join(tmp, "bc7enc")
        in_path = os.path.join(tmp, "in.rgba")
        out_path = os.path.join(tmp, "out.bc7")
        Path(c_path).write_text(BC7_ENC_C)
        Path(in_path).write_bytes(rgba_bytes)
        subprocess.run(["clang", "-O2", c_path, "-lm", "-o", bin_path], check=True)
        subprocess.run([bin_path, str(W), str(H), in_path, out_path], check=True)
        return Path(out_path).read_bytes()


def main() -> int:
    atlas = build_atlas()
    bc7 = encode_bc7_mode6(atlas.tobytes())
    expected = (W // 4) * (H // 4) * 16
    if len(bc7) != expected:
        raise RuntimeError(f"Expected {expected} BC7 bytes, got {len(bc7)}")
    compressed = zlib.compress(bc7, 9)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_bytes(compressed)
    print(f"Wrote {OUT_PATH} ({len(compressed)} bytes compressed -> {len(bc7)} bytes BC7)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
