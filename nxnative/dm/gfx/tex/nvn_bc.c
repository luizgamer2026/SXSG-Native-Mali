#include "nvn_bc.h"
#include <limits.h>
#include <pthread.h>
#include <string.h>

#define BCDEC_STATIC
#define BCDEC_BC4BC5_PRECISE
#define BCDEC_IMPLEMENTATION
#include "../../third_party/bcdec/bcdec.h"

unsigned nvn_bc_pixel_size(int f) {
    if (f < 0x41 || f > 0x50) return 0;
    return f == 0x49 || f == 0x4a ? 1 : f == 0x4b || f == 0x4c ? 2 : f >= 0x4f ? 8 : 4;
}
unsigned nvn_bc_block_size(int f) {
    if (!nvn_bc_pixel_size(f)) return 0;
    return f == 0x41 || f == 0x42 || f == 0x45 || f == 0x46 || f == 0x49 || f == 0x4a ? 8 : 16;
}
// Validate with divisions before any pitch multiplication or pointer arithmetic.
static int fits(size_t size, size_t row, size_t slice, size_t bytes, unsigned rows, unsigned depth) {
    if (row < bytes || !rows || !depth || row > SIZE_MAX / rows || slice < row * rows) return 0;
    return slice <= SIZE_MAX / depth && size >= (size_t)(depth - 1) * slice + (size_t)(rows - 1) * row + bytes;
}

typedef struct {
    int f;
    unsigned w, h, z, nx, ny, y0, y1, pixel, block;
    const uint8_t *src; size_t src_row, src_slice;
    uint8_t *dst; size_t dst_row, dst_slice;
} bc_job_t;

static void decode_rows(const bc_job_t *j) {
    int f = j->f;
    unsigned y0 = j->y0, y1 = j->y1, nx = j->nx, z = j->z;
    size_t src_row = j->src_row, dst_row = j->dst_row;
    const uint8_t *src_base = j->src + (size_t)z * j->src_slice;
    uint8_t *dst_base = j->dst + (size_t)z * j->dst_slice;
    int bc1_opaque = (f == 0x41 || f == 0x45);

    for (unsigned y = y0; y < y1; y++) {
        unsigned rows = j->h - y * 4 < 4 ? j->h - y * 4 : 4;
        const uint8_t *srow = src_base + (size_t)y * src_row;
        uint8_t *drow = dst_base + (size_t)y * 4 * dst_row;
        for (unsigned x = 0; x < nx; x++) {
            const uint8_t *blk = srow + (size_t)x * j->block;
            unsigned cols = j->w - x * 4 < 4 ? j->w - x * 4 : 4;
            if (cols == 4 && rows == 4 && f < 0x4f && dst_row <= (size_t)INT_MAX) {
                uint8_t *dp = drow + (size_t)x * 4 * j->pixel;
                switch (f) {
                case 0x41: case 0x42: case 0x45: case 0x46: bcdec_bc1(blk, dp, (int)dst_row); break;
                case 0x43: case 0x47: bcdec_bc2(blk, dp, (int)dst_row); break;
                case 0x44: case 0x48: bcdec_bc3(blk, dp, (int)dst_row); break;
                case 0x49: case 0x4a: bcdec_bc4(blk, dp, (int)dst_row, f == 0x4a); break;
                case 0x4b: case 0x4c: bcdec_bc5(blk, dp, (int)dst_row, f == 0x4c); break;
                case 0x4d: case 0x4e: bcdec_bc7(blk, dp, (int)dst_row); break;
                }
                if (bc1_opaque) {
                    for (unsigned r = 0; r < 4; r++) {
                        uint8_t *rp = dp + (size_t)r * dst_row;
                        rp[3] = 255; rp[7] = 255; rp[11] = 255; rp[15] = 255;
                    }
                }
                continue;
            }
            uint64_t out[16] = {0};
            switch (f) {
            case 0x41: case 0x42: case 0x45: case 0x46: bcdec_bc1(blk, out, 16); break;
            case 0x43: case 0x47: bcdec_bc2(blk, out, 16); break;
            case 0x44: case 0x48: bcdec_bc3(blk, out, 16); break;
            case 0x49: case 0x4a: bcdec_bc4(blk, out, 4, f == 0x4a); break;
            case 0x4b: case 0x4c: bcdec_bc5(blk, out, 8, f == 0x4c); break;
            case 0x4d: case 0x4e: bcdec_bc7(blk, out, 16); break;
            case 0x4f: case 0x50: {
                uint16_t rgb[48]; bcdec_bc6h_half(blk, rgb, 12, f == 0x4f);
                uint16_t *rgba = (uint16_t *)out;
                for (unsigned i = 0; i < 16; i++) {
                    memcpy(rgba + 4 * i, rgb + 3 * i, 6); rgba[4 * i + 3] = 0x3c00; // alpha 1
                }
                break;
            }
            }
            if (bc1_opaque) for (unsigned i = 0; i < 16; i++) ((uint8_t *)out)[4 * i + 3] = 255;
            uint8_t *dp = drow + (size_t)x * 4 * j->pixel;
            for (unsigned r = 0; r < rows; r++)
                memcpy(dp + (size_t)r * dst_row, (uint8_t *)out + (size_t)r * 4 * j->pixel, (size_t)cols * j->pixel);
        }
    }
}

static void *decode_worker(void *arg) {
#ifdef __ANDROID__
    extern __attribute__((weak)) void dm_perf_guest_thread(void);
    if (dm_perf_guest_thread) dm_perf_guest_thread();
#endif
    decode_rows((const bc_job_t *)arg);
    return NULL;
}

int nvn_bc_decode(int f, unsigned w, unsigned h, unsigned d,
                  const void *src, size_t src_size, size_t src_row, size_t src_slice,
                  void *dst, size_t dst_size, size_t dst_row, size_t dst_slice) {
    unsigned pixel = nvn_bc_pixel_size(f), block = nvn_bc_block_size(f);
    if (!pixel || !src || !dst || !w || !h || !d || w > UINT_MAX - 3 || h > UINT_MAX - 3) return -1;
    unsigned nx = (w + 3) / 4, ny = (h + 3) / 4;
    if ((size_t)nx > SIZE_MAX / block || (size_t)w > SIZE_MAX / pixel ||
        !fits(src_size, src_row, src_slice, (size_t)nx * block, ny, d) ||
        !fits(dst_size, dst_row, dst_slice, (size_t)w * pixel, h, d)) return -1;
    int mt = (size_t)d * nx * ny >= 2048 && ny >= 8;
    for (unsigned z = 0; z < d; z++) {
        if (!mt) {
            bc_job_t job = {f, w, h, z, nx, ny, 0, ny, pixel, block, src, src_row, src_slice, dst, dst_row, dst_slice};
            decode_rows(&job);
            continue;
        }
        pthread_t th[3]; int spawned[3] = {0}; bc_job_t jobs[4];
        for (int t = 0; t < 4; t++) {
            unsigned y0 = (ny * (unsigned)t) / 4, y1 = (ny * (unsigned)(t + 1)) / 4;
            jobs[t] = (bc_job_t){f, w, h, z, nx, ny, y0, y1, pixel, block, src, src_row, src_slice, dst, dst_row, dst_slice};
            if (t < 3 && y1 > y0) spawned[t] = !pthread_create(&th[t], NULL, decode_worker, &jobs[t]);
        }
        for (int t = 0; t < 3; t++) if (!spawned[t] && jobs[t].y1 > jobs[t].y0) decode_rows(&jobs[t]);
        if (jobs[3].y1 > jobs[3].y0) decode_rows(&jobs[3]);
        for (int t = 0; t < 3; t++) if (spawned[t]) pthread_join(th[t], NULL);
    }
    return 0;
}
