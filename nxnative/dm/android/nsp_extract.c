// On-device NSP / NCA3 / IVFC / BKTR-LZ4 / SXMP extractor for Sonic X Shadow Generations.
// Pure C11 + POSIX + CommonCrypto SHA-256 + zstd + optional ARMv8 Crypto AES-CTR acceleration.
#include "nsp_extract.h"

#include <CommonCrypto/CommonDigest.h>
#include "zstd.h"

#include <arm_neon.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef HWCAP_AES
#define HWCAP_AES (1 << 3)
#endif

#define TITLE_SHADOW 0x01005EA01C0FC000ULL
#define TITLE_SONIC  0x01005EA01C0FC001ULL
#define SECTOR_SIZE  0x200U
#define BKTR_NODE_SZ 0x4000U
#define IO_CHUNK_SZ  (1U << 20)

static void set_err(char *buf, size_t cap, const char *fmt, ...) {
    if (!buf || cap == 0) return;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, cap, fmt, ap);
    va_end(ap);
}

static inline uint16_t rd16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static inline uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline uint64_t rd64(const uint8_t *p) {
    return (uint64_t)rd32(p) | ((uint64_t)rd32(p + 4) << 32);
}

static inline void wr_be64(uint8_t *p, uint64_t v) {
    for (int i = 7; i >= 0; i--) {
        p[i] = (uint8_t)(v & 0xffu);
        v >>= 8;
    }
}

static int pread_all(int fd, void *dst, size_t len, uint64_t off) {
    uint8_t *p = (uint8_t *)dst;
    size_t done = 0;
    while (done < len) {
        ssize_t r = pread(fd, p + done, len - done, (off_t)(off + done));
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) {
            errno = EPIPE;
            return -1;
        }
        done += (size_t)r;
    }
    return 0;
}

static int write_all(int fd, const void *src, size_t len) {
    const uint8_t *p = (const uint8_t *)src;
    size_t done = 0;
    while (done < len) {
        ssize_t w = write(fd, p + done, len - done);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        done += (size_t)w;
    }
    return 0;
}

static int mkdir_p(const char *path) {
    char tmp[1024];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof(tmp)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    memcpy(tmp, path, len + 1);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0775) != 0 && errno != EEXIST) return -1;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0775) != 0 && errno != EEXIST) return -1;
    return 0;
}

static int write_file_bytes(const char *path, const uint8_t *data, size_t len, char *err, size_t err_cap) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0664);
    if (fd < 0) {
        set_err(err, err_cap, "Failed to create file %s: %s", path, strerror(errno));
        return -1;
    }
    int rc = write_all(fd, data, len);
    int saved_err = errno;
    close(fd);
    if (rc != 0) {
        set_err(err, err_cap, "Failed to write %s: %s", path, strerror(saved_err));
        return -1;
    }
    return 0;
}

// ============================================================================
// AES-128 (Portable C + ARMv8 Crypto CTR acceleration)
// ============================================================================

static const uint8_t SBOX[256] = {
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16
};

static const uint8_t RSBOX[256] = {
    0x52,0x09,0x6a,0xd5,0x30,0x36,0xa5,0x38,0xbf,0x40,0xa3,0x9e,0x81,0xf3,0xd7,0xfb,
    0x7c,0xe3,0x39,0x82,0x9b,0x2f,0xff,0x87,0x34,0x8e,0x43,0x44,0xc4,0xde,0xe9,0xcb,
    0x54,0x7b,0x94,0x32,0xa6,0xc2,0x23,0x3d,0xee,0x4c,0x95,0x0b,0x42,0xfa,0xc3,0x4e,
    0x08,0x2e,0xa1,0x66,0x28,0xd9,0x24,0xb2,0x76,0x5b,0xa2,0x49,0x6d,0x8b,0xd1,0x25,
    0x72,0xf8,0xf6,0x64,0x86,0x68,0x98,0x16,0xd4,0xa4,0x5c,0xcc,0x5d,0x65,0xb6,0x92,
    0x6c,0x70,0x48,0x50,0xfd,0xed,0xb9,0xda,0x5e,0x15,0x46,0x57,0xa7,0x8d,0x9d,0x84,
    0x90,0xd8,0xab,0x00,0x8c,0xbc,0xd3,0x0a,0xf7,0xe4,0x58,0x05,0xb8,0xb3,0x45,0x06,
    0xd0,0x2c,0x1e,0x8f,0xca,0x3f,0x0f,0x02,0xc1,0xaf,0xbd,0x03,0x01,0x13,0x8a,0x6b,
    0x3a,0x91,0x11,0x41,0x4f,0x67,0xdc,0xea,0x97,0xf2,0xcf,0xce,0xf0,0xb4,0xe6,0x73,
    0x96,0xac,0x74,0x22,0xe7,0xad,0x35,0x85,0xe2,0xf9,0x37,0xe8,0x1c,0x75,0xdf,0x6e,
    0x47,0xf1,0x1a,0x71,0x1d,0x29,0xc5,0x89,0x6f,0xb7,0x62,0x0e,0xaa,0x18,0xbe,0x1b,
    0xfc,0x56,0x3e,0x4b,0xc6,0xd2,0x79,0x20,0x9a,0xdb,0xc0,0xfe,0x78,0xcd,0x5a,0xf4,
    0x1f,0xdd,0xa8,0x33,0x88,0x07,0xc7,0x31,0xb1,0x12,0x10,0x59,0x27,0x80,0xec,0x5f,
    0x60,0x51,0x7f,0xa9,0x19,0xb5,0x4a,0x0d,0x2d,0xe5,0x7a,0x9f,0x93,0xc9,0x9c,0xef,
    0xa0,0xe0,0x3b,0x4d,0xae,0x2a,0xf5,0xb0,0xc8,0xeb,0xbb,0x3c,0x83,0x53,0x99,0x61,
    0x17,0x2b,0x04,0x7e,0xba,0x77,0xd6,0x26,0xe1,0x69,0x14,0x63,0x55,0x21,0x0c,0x7d
};

static const uint8_t RCON[11] = {0x8d,0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36};

typedef struct {
    uint8_t rk[11][16];
} aes128_ctx_t;

static void aes128_init(aes128_ctx_t *ctx, const uint8_t key[16]) {
    memcpy(ctx->rk[0], key, 16);
    uint8_t *w = &ctx->rk[0][0];
    for (int i = 4; i < 44; i++) {
        uint8_t tmp[4];
        memcpy(tmp, w + (i - 1) * 4, 4);
        if ((i & 3) == 0) {
            uint8_t t = tmp[0];
            tmp[0] = SBOX[tmp[1]] ^ RCON[i >> 2];
            tmp[1] = SBOX[tmp[2]];
            tmp[2] = SBOX[tmp[3]];
            tmp[3] = SBOX[t];
        }
        for (int j = 0; j < 4; j++) w[i * 4 + j] = w[(i - 4) * 4 + j] ^ tmp[j];
    }
}

static inline uint8_t xtime(uint8_t x) {
    return (uint8_t)((x << 1) ^ (((x >> 7) & 1) * 0x1bu));
}

static inline uint8_t gmul(uint8_t a, uint8_t b) {
    uint8_t r = 0;
    for (int i = 0; i < 8; i++) {
        if (b & 1) r ^= a;
        a = xtime(a);
        b >>= 1;
    }
    return r;
}

static void aes128_ecb_encrypt(const aes128_ctx_t *ctx, const uint8_t in[16], uint8_t out[16]) {
    uint8_t s[16];
    for (int i = 0; i < 16; i++) s[i] = in[i] ^ ctx->rk[0][i];
    for (int r = 1; r <= 10; r++) {
        uint8_t t[16];
        for (int i = 0; i < 16; i++) s[i] = SBOX[s[i]];
        // ShiftRows
        t[0]=s[0]; t[1]=s[5]; t[2]=s[10]; t[3]=s[15];
        t[4]=s[4]; t[5]=s[9]; t[6]=s[14]; t[7]=s[3];
        t[8]=s[8]; t[9]=s[13]; t[10]=s[2]; t[11]=s[7];
        t[12]=s[12]; t[13]=s[1]; t[14]=s[6]; t[15]=s[11];
        if (r < 10) {
            for (int c = 0; c < 4; c++) {
                uint8_t a0=t[c*4], a1=t[c*4+1], a2=t[c*4+2], a3=t[c*4+3];
                uint8_t all = a0 ^ a1 ^ a2 ^ a3;
                s[c*4+0] = a0 ^ all ^ xtime(a0 ^ a1);
                s[c*4+1] = a1 ^ all ^ xtime(a1 ^ a2);
                s[c*4+2] = a2 ^ all ^ xtime(a2 ^ a3);
                s[c*4+3] = a3 ^ all ^ xtime(a3 ^ a0);
            }
        } else {
            memcpy(s, t, 16);
        }
        for (int i = 0; i < 16; i++) s[i] ^= ctx->rk[r][i];
    }
    memcpy(out, s, 16);
}

static void aes128_ecb_decrypt(const aes128_ctx_t *ctx, const uint8_t in[16], uint8_t out[16]) {
    uint8_t s[16];
    for (int i = 0; i < 16; i++) s[i] = in[i] ^ ctx->rk[10][i];
    for (int r = 9; r >= 0; r--) {
        uint8_t t[16];
        // InvShiftRows
        t[0]=s[0]; t[1]=s[13]; t[2]=s[10]; t[3]=s[7];
        t[4]=s[4]; t[5]=s[1];  t[6]=s[14]; t[7]=s[11];
        t[8]=s[8]; t[9]=s[5];  t[10]=s[2]; t[11]=s[15];
        t[12]=s[12]; t[13]=s[9]; t[14]=s[6]; t[15]=s[3];
        for (int i = 0; i < 16; i++) t[i] = RSBOX[t[i]] ^ ctx->rk[r][i];
        if (r > 0) {
            for (int c = 0; c < 4; c++) {
                uint8_t a0=t[c*4], a1=t[c*4+1], a2=t[c*4+2], a3=t[c*4+3];
                s[c*4+0] = gmul(a0,14) ^ gmul(a1,11) ^ gmul(a2,13) ^ gmul(a3,9);
                s[c*4+1] = gmul(a0,9)  ^ gmul(a1,14) ^ gmul(a2,11) ^ gmul(a3,13);
                s[c*4+2] = gmul(a0,13) ^ gmul(a1,9)  ^ gmul(a2,14) ^ gmul(a3,11);
                s[c*4+3] = gmul(a0,11) ^ gmul(a1,13) ^ gmul(a2,9)  ^ gmul(a3,14);
            }
        } else {
            memcpy(s, t, 16);
        }
    }
    memcpy(out, s, 16);
}

static void xts_decrypt_sectors(
    const aes128_ctx_t *k1, const aes128_ctx_t *k2,
    const uint8_t *in, uint8_t *out, size_t n_sectors, uint64_t start_sector) {
    for (size_t s = 0; s < n_sectors; s++) {
        uint8_t iv[16] = {0}, tweak[16];
        wr_be64(iv + 8, start_sector + s);
        aes128_ecb_encrypt(k2, iv, tweak);
        const uint8_t *src = in + s * SECTOR_SIZE;
        uint8_t *dst = out + s * SECTOR_SIZE;
        for (size_t b = 0; b < SECTOR_SIZE; b += 16) {
            uint8_t blk[16];
            for (int i = 0; i < 16; i++) blk[i] = src[b + i] ^ tweak[i];
            aes128_ecb_decrypt(k1, blk, blk);
            for (int i = 0; i < 16; i++) dst[b + i] = blk[i] ^ tweak[i];
            uint8_t carry = 0;
            for (int i = 0; i < 16; i++) {
                uint8_t nc = (uint8_t)(tweak[i] >> 7);
                tweak[i] = (uint8_t)(((tweak[i] << 1) & 0xffu) | carry);
                carry = nc;
            }
            if (carry) tweak[0] ^= 0x87u;
        }
    }
}

__attribute__((target("aes")))
static void ctr_xor_hw(const aes128_ctx_t *ctx, const uint8_t ctr_hi[8], uint64_t nca_off, uint8_t *buf, size_t len) {
    uint8x16_t rk[11];
    for (int i = 0; i < 11; i++) rk[i] = vld1q_u8(ctx->rk[i]);
    uint64_t blk = nca_off >> 4;
    size_t skip = (size_t)(nca_off & 15u);
    size_t pos = 0;

    if (skip != 0) {
        uint8_t iv[16], ks[16];
        memcpy(iv, ctr_hi, 8);
        wr_be64(iv + 8, blk++);
        uint8x16_t s = vld1q_u8(iv);
        for (int r = 0; r < 9; r++) s = vaesmcq_u8(vaeseq_u8(s, rk[r]));
        s = veorq_u8(vaeseq_u8(s, rk[9]), rk[10]);
        vst1q_u8(ks, s);
        size_t take = 16 - skip;
        if (take > len) take = len;
        for (size_t i = 0; i < take; i++) buf[i] ^= ks[skip + i];
        pos += take;
    }

    while (pos + 64 <= len) {
        uint8_t iv0[16], iv1[16], iv2[16], iv3[16];
        memcpy(iv0, ctr_hi, 8); wr_be64(iv0 + 8, blk + 0);
        memcpy(iv1, ctr_hi, 8); wr_be64(iv1 + 8, blk + 1);
        memcpy(iv2, ctr_hi, 8); wr_be64(iv2 + 8, blk + 2);
        memcpy(iv3, ctr_hi, 8); wr_be64(iv3 + 8, blk + 3);
        blk += 4;
        uint8x16_t s0 = vld1q_u8(iv0), s1 = vld1q_u8(iv1), s2 = vld1q_u8(iv2), s3 = vld1q_u8(iv3);
        for (int r = 0; r < 9; r++) {
            s0 = vaesmcq_u8(vaeseq_u8(s0, rk[r]));
            s1 = vaesmcq_u8(vaeseq_u8(s1, rk[r]));
            s2 = vaesmcq_u8(vaeseq_u8(s2, rk[r]));
            s3 = vaesmcq_u8(vaeseq_u8(s3, rk[r]));
        }
        s0 = veorq_u8(vaeseq_u8(s0, rk[9]), rk[10]);
        s1 = veorq_u8(vaeseq_u8(s1, rk[9]), rk[10]);
        s2 = veorq_u8(vaeseq_u8(s2, rk[9]), rk[10]);
        s3 = veorq_u8(vaeseq_u8(s3, rk[9]), rk[10]);
        vst1q_u8(buf + pos +  0, veorq_u8(vld1q_u8(buf + pos +  0), s0));
        vst1q_u8(buf + pos + 16, veorq_u8(vld1q_u8(buf + pos + 16), s1));
        vst1q_u8(buf + pos + 32, veorq_u8(vld1q_u8(buf + pos + 32), s2));
        vst1q_u8(buf + pos + 48, veorq_u8(vld1q_u8(buf + pos + 48), s3));
        pos += 64;
    }

    while (pos < len) {
        uint8_t iv[16], ks[16];
        memcpy(iv, ctr_hi, 8);
        wr_be64(iv + 8, blk++);
        uint8x16_t s = vld1q_u8(iv);
        for (int r = 0; r < 9; r++) s = vaesmcq_u8(vaeseq_u8(s, rk[r]));
        s = veorq_u8(vaeseq_u8(s, rk[9]), rk[10]);
        vst1q_u8(ks, s);
        size_t take = len - pos;
        if (take > 16) take = 16;
        for (size_t i = 0; i < take; i++) buf[pos + i] ^= ks[i];
        pos += take;
    }
}

static void ctr_xor_sw(const aes128_ctx_t *ctx, const uint8_t ctr_hi[8], uint64_t nca_off, uint8_t *buf, size_t len) {
    uint64_t blk = nca_off >> 4;
    size_t skip = (size_t)(nca_off & 15u);
    size_t pos = 0;
    while (pos < len) {
        uint8_t iv[16], ks[16];
        memcpy(iv, ctr_hi, 8);
        wr_be64(iv + 8, blk++);
        aes128_ecb_encrypt(ctx, iv, ks);
        size_t take = 16 - skip;
        if (take > len - pos) take = len - pos;
        for (size_t i = 0; i < take; i++) buf[pos + i] ^= ks[skip + i];
        pos += take;
        skip = 0;
    }
}

static void ctr_xor(const aes128_ctx_t *ctx, const uint8_t ctr_hi[8], uint64_t nca_off, uint8_t *buf, size_t len) {
    static int has_hw = -1;
    if (has_hw < 0) has_hw = (getauxval(AT_HWCAP) & HWCAP_AES) != 0;
    if (has_hw) ctr_xor_hw(ctx, ctr_hi, nca_off, buf, len);
    else ctr_xor_sw(ctx, ctr_hi, nca_off, buf, len);
}

// ============================================================================
// LZ4 Raw Block Decompressor
// ============================================================================

static int lz4_block_decompress(const uint8_t *src, size_t src_len, uint8_t *dst, size_t dst_len) {
    const uint8_t *ip = src, *iend = src + src_len;
    uint8_t *op = dst, *oend = dst + dst_len;
    while (ip < iend) {
        uint8_t tok = *ip++;
        size_t lit = (size_t)(tok >> 4);
        if (lit == 15) {
            uint8_t s;
            do {
                if (ip >= iend) return -1;
                s = *ip++;
                lit += s;
            } while (s == 255);
        }
        if ((size_t)(iend - ip) < lit || (size_t)(oend - op) < lit) return -1;
        if (lit) memcpy(op, ip, lit);
        ip += lit;
        op += lit;
        if (ip == iend) break;
        if ((size_t)(iend - ip) < 2) return -1;
        uint16_t dist = rd16(ip);
        ip += 2;
        if (dist == 0 || (size_t)(op - dst) < dist) return -1;
        size_t mlen = (size_t)(tok & 15u) + 4;
        if ((tok & 15u) == 15u) {
            uint8_t s;
            do {
                if (ip >= iend) return -1;
                s = *ip++;
                mlen += s;
            } while (s == 255);
        }
        if ((size_t)(oend - op) < mlen) return -1;
        const uint8_t *m = op - dist;
        while (mlen--) *op++ = *m++;
    }
    return (op == oend) ? 0 : -1;
}

// ============================================================================
// prod.keys Parser & Nintendo Key Derivation
// ============================================================================

#define MAX_KEY_REV 32

typedef struct {
    int has_header_key;
    uint8_t header_key[32];
    int has_master[MAX_KEY_REV];
    uint8_t master[MAX_KEY_REV][16];
    int has_kak[3][MAX_KEY_REV];
    uint8_t kak[3][MAX_KEY_REV][16];
    int has_titlekek[MAX_KEY_REV];
    uint8_t titlekek[MAX_KEY_REV][16];
    int has_aes_kek_src, has_aes_key_src, has_titlekek_src;
    uint8_t aes_kek_src[16], aes_key_src[16], titlekek_src[16];
    int has_kak_src[3];
    uint8_t kak_src[3][16];
} keyset_t;

static int hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int parse_hex(const char *s, size_t slen, uint8_t *out, size_t nbytes) {
    if (slen != nbytes * 2) return -1;
    for (size_t i = 0; i < nbytes; i++) {
        int hi = hex_val(s[i * 2]), lo = hex_val(s[i * 2 + 1]);
        if (hi < 0 || lo < 0) return -1;
        out[i] = (uint8_t)((hi << 4) | lo);
    }
    return 0;
}

static int parse_rev_suffix(const char *p) {
    if (!p[0] || !p[1] || p[2]) return -1;
    int hi = hex_val(p[0]), lo = hex_val(p[1]);
    if (hi < 0 || lo < 0) return -1;
    int rev = (hi << 4) | lo;
    return (rev >= 0 && rev < MAX_KEY_REV) ? rev : -1;
}

static int parse_prod_keys(const uint8_t *buf, size_t len, keyset_t *ks, char *err, size_t err_cap) {
    memset(ks, 0, sizeof(*ks));
    size_t pos = 0;
    while (pos < len) {
        size_t eol = pos;
        while (eol < len && buf[eol] != '\n' && buf[eol] != '\r') eol++;
        const char *line = (const char *)(buf + pos);
        size_t llen = eol - pos;
        pos = eol + 1;

        const char *hash = memchr(line, '#', llen);
        if (hash) llen = (size_t)(hash - line);
        const char *eq = memchr(line, '=', llen);
        if (!eq) continue;

        size_t kl = (size_t)(eq - line);
        while (kl > 0 && (line[kl - 1] == ' ' || line[kl - 1] == '\t')) kl--;
        size_t ks_i = 0;
        while (ks_i < kl && (line[ks_i] == ' ' || line[ks_i] == '\t')) ks_i++;
        if (ks_i >= kl) continue;
        char kname[96];
        size_t knlen = kl - ks_i;
        if (knlen >= sizeof(kname)) continue;
        for (size_t i = 0; i < knlen; i++) {
            char c = line[ks_i + i];
            kname[i] = (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c;
        }
        kname[knlen] = '\0';

        const char *vs = eq + 1;
        size_t vl = llen - (size_t)(vs - line);
        while (vl > 0 && (*vs == ' ' || *vs == '\t')) { vs++; vl--; }
        while (vl > 0 && (vs[vl - 1] == ' ' || vs[vl - 1] == '\t')) vl--;

        int rev;
        if (!strcmp(kname, "header_key")) {
            if (!parse_hex(vs, vl, ks->header_key, 32)) ks->has_header_key = 1;
        } else if (!strcmp(kname, "aes_kek_generation_source")) {
            if (!parse_hex(vs, vl, ks->aes_kek_src, 16)) ks->has_aes_kek_src = 1;
        } else if (!strcmp(kname, "aes_key_generation_source")) {
            if (!parse_hex(vs, vl, ks->aes_key_src, 16)) ks->has_aes_key_src = 1;
        } else if (!strcmp(kname, "titlekek_source")) {
            if (!parse_hex(vs, vl, ks->titlekek_src, 16)) ks->has_titlekek_src = 1;
        } else if (!strcmp(kname, "key_area_key_application_source")) {
            if (!parse_hex(vs, vl, ks->kak_src[0], 16)) ks->has_kak_src[0] = 1;
        } else if (!strcmp(kname, "key_area_key_ocean_source")) {
            if (!parse_hex(vs, vl, ks->kak_src[1], 16)) ks->has_kak_src[1] = 1;
        } else if (!strcmp(kname, "key_area_key_system_source")) {
            if (!parse_hex(vs, vl, ks->kak_src[2], 16)) ks->has_kak_src[2] = 1;
        } else if (!strncmp(kname, "master_key_", 11) && (rev = parse_rev_suffix(kname + 11)) >= 0) {
            if (!parse_hex(vs, vl, ks->master[rev], 16)) ks->has_master[rev] = 1;
        } else if (!strncmp(kname, "key_area_key_application_", 25) && (rev = parse_rev_suffix(kname + 25)) >= 0) {
            if (!parse_hex(vs, vl, ks->kak[0][rev], 16)) ks->has_kak[0][rev] = 1;
        } else if (!strncmp(kname, "key_area_key_ocean_", 19) && (rev = parse_rev_suffix(kname + 19)) >= 0) {
            if (!parse_hex(vs, vl, ks->kak[1][rev], 16)) ks->has_kak[1][rev] = 1;
        } else if (!strncmp(kname, "key_area_key_system_", 20) && (rev = parse_rev_suffix(kname + 20)) >= 0) {
            if (!parse_hex(vs, vl, ks->kak[2][rev], 16)) ks->has_kak[2][rev] = 1;
        } else if (!strncmp(kname, "titlekek_", 9) && (rev = parse_rev_suffix(kname + 9)) >= 0) {
            if (!parse_hex(vs, vl, ks->titlekek[rev], 16)) ks->has_titlekek[rev] = 1;
        }
    }
    if (!ks->has_header_key) {
        set_err(err, err_cap, "header_key not found in prod.keys. Please select a valid prod.keys file.");
        return -1;
    }
    return 0;
}

static int get_key_area_key(const keyset_t *ks, int rev, int ka_idx, uint8_t out[16], char *err, size_t err_cap) {
    if (ka_idx < 0 || ka_idx > 2) ka_idx = 0;
    if (rev >= 0 && rev < MAX_KEY_REV && ks->has_kak[ka_idx][rev]) {
        memcpy(out, ks->kak[ka_idx][rev], 16);
        return 0;
    }
    if (rev >= 0 && rev < MAX_KEY_REV && ks->has_master[rev] &&
        ks->has_aes_kek_src && ks->has_aes_key_src && ks->has_kak_src[ka_idx]) {
        aes128_ctx_t c;
        uint8_t k1[16], k2[16];
        aes128_init(&c, ks->master[rev]);
        aes128_ecb_decrypt(&c, ks->aes_kek_src, k1);
        aes128_init(&c, k1);
        aes128_ecb_decrypt(&c, ks->kak_src[ka_idx], k2);
        aes128_init(&c, k2);
        aes128_ecb_decrypt(&c, ks->aes_key_src, out);
        return 0;
    }
    set_err(err, err_cap,
            "Missing keys in prod.keys for revision 0x%02x (master_key_%02x or key_area_key_application_%02x required).",
            rev, rev, rev);
    return -1;
}

static int get_titlekek(const keyset_t *ks, int rev, uint8_t out[16], char *err, size_t err_cap) {
    if (rev >= 0 && rev < MAX_KEY_REV && ks->has_titlekek[rev]) {
        memcpy(out, ks->titlekek[rev], 16);
        return 0;
    }
    if (rev >= 0 && rev < MAX_KEY_REV && ks->has_master[rev] && ks->has_titlekek_src) {
        aes128_ctx_t c;
        aes128_init(&c, ks->master[rev]);
        aes128_ecb_decrypt(&c, ks->titlekek_src, out);
        return 0;
    }
    set_err(err, err_cap, "Missing titlekek_%02x / master_key_%02x in prod.keys.", rev, rev);
    return -1;
}

// ============================================================================
// SXMP Patcher
// ============================================================================

typedef struct {
    uint32_t offset;
    uint32_t len;
    const uint8_t *data;
} sxmp_run_t;

typedef struct {
    const char *name;
    size_t name_len;
    const uint8_t *data;
    uint32_t data_len;
} sxmp_aux_t;

typedef struct {
    uint8_t build_id[16];
    uint8_t expected_sha256[32];
    uint32_t out_size;
    uint32_t num_runs;
    sxmp_run_t *runs;
    uint32_t num_aux;
    sxmp_aux_t *aux;
} sxmp_mod_t;

typedef struct {
    uint8_t *raw_payload;
    uint32_t num_mods;
    sxmp_mod_t *mods;
} sxmp_table_t;

static void sxmp_free(sxmp_table_t *t) {
    if (!t) return;
    if (t->mods) {
        for (uint32_t i = 0; i < t->num_mods; i++) {
            free(t->mods[i].runs);
            free(t->mods[i].aux);
        }
        free(t->mods);
    }
    free(t->raw_payload);
    memset(t, 0, sizeof(*t));
}

static int sxmp_load(const uint8_t *buf, size_t len, sxmp_table_t *out, char *err, size_t err_cap) {
    memset(out, 0, sizeof(*out));
    if (!buf || len < 16 || memcmp(buf, "SXMP", 4) != 0) {
        set_err(err, err_cap, "Embedded SXMP patch bundle is corrupted.");
        return -1;
    }
    uint32_t ver = rd32(buf + 4), raw_sz = rd32(buf + 8), comp_sz = rd32(buf + 12);
    if (ver != 1 || 16u + (size_t)comp_sz > len || raw_sz == 0 || raw_sz > (64u << 20)) {
        set_err(err, err_cap, "Invalid SXMP patch bundle header (v%u).", ver);
        return -1;
    }
    out->raw_payload = malloc(raw_sz);
    if (!out->raw_payload) {
        set_err(err, err_cap, "Out of memory while decompressing SXMP patches.");
        return -1;
    }
    size_t dec = ZSTD_decompress(out->raw_payload, raw_sz, buf + 16, comp_sz);
    if (ZSTD_isError(dec) || dec != raw_sz) {
        set_err(err, err_cap, "Zstd decompression failed for SXMP patches.");
        sxmp_free(out);
        return -1;
    }
    const uint8_t *p = out->raw_payload, *end = p + raw_sz;
    if ((size_t)(end - p) < 4) { sxmp_free(out); set_err(err, err_cap, "Truncated SXMP."); return -1; }
    out->num_mods = rd32(p); p += 4;
    if (out->num_mods == 0 || out->num_mods > 64) { sxmp_free(out); set_err(err, err_cap, "Invalid SXMP module count."); return -1; }
    out->mods = calloc(out->num_mods, sizeof(sxmp_mod_t));
    if (!out->mods) { sxmp_free(out); set_err(err, err_cap, "Out of memory for SXMP table."); return -1; }

    for (uint32_t i = 0; i < out->num_mods; i++) {
        if ((size_t)(end - p) < 60) { sxmp_free(out); set_err(err, err_cap, "Truncated SXMP record."); return -1; }
        sxmp_mod_t *m = &out->mods[i];
        memcpy(m->build_id, p, 16);
        memcpy(m->expected_sha256, p + 16, 32);
        m->out_size = rd32(p + 48);
        m->num_runs = rd32(p + 52);
        m->num_aux = rd32(p + 56);
        p += 60;
        if (m->num_runs > 1000000 || m->num_aux > 64) {
            sxmp_free(out); set_err(err, err_cap, "Invalid SXMP counts."); return -1;
        }
        m->runs = calloc(m->num_runs ? m->num_runs : 1, sizeof(sxmp_run_t));
        m->aux = calloc(m->num_aux ? m->num_aux : 1, sizeof(sxmp_aux_t));
        if (!m->runs || !m->aux) { sxmp_free(out); set_err(err, err_cap, "Out of memory for SXMP."); return -1; }
        for (uint32_t r = 0; r < m->num_runs; r++) {
            if ((size_t)(end - p) < 8) { sxmp_free(out); set_err(err, err_cap, "Truncated SXMP diff run."); return -1; }
            uint32_t off = rd32(p), rlen = rd32(p + 4);
            p += 8;
            if ((size_t)(end - p) < rlen || off > m->out_size || rlen > m->out_size - off) {
                sxmp_free(out); set_err(err, err_cap, "Out-of-bounds SXMP diff run."); return -1;
            }
            m->runs[r].offset = off;
            m->runs[r].len = rlen;
            m->runs[r].data = p;
            p += rlen;
        }
        for (uint32_t a = 0; a < m->num_aux; a++) {
            if ((size_t)(end - p) < 6) { sxmp_free(out); set_err(err, err_cap, "Truncated SXMP aux entry."); return -1; }
            uint16_t nlen = rd16(p);
            uint32_t dlen = rd32(p + 2);
            p += 6;
            if ((size_t)(end - p) < (size_t)nlen + dlen || nlen == 0 || nlen > 128) {
                sxmp_free(out); set_err(err, err_cap, "Invalid SXMP aux entry."); return -1;
            }
            m->aux[a].name = (const char *)p;
            m->aux[a].name_len = nlen;
            p += nlen;
            m->aux[a].data = p;
            m->aux[a].data_len = dlen;
            p += dlen;
        }
    }
    return 0;
}

static const sxmp_mod_t *sxmp_find(const sxmp_table_t *t, const uint8_t build_id[16]) {
    for (uint32_t i = 0; i < t->num_mods; i++) {
        if (memcmp(t->mods[i].build_id, build_id, 16) == 0) return &t->mods[i];
    }
    return NULL;
}

static int apply_nso_sxmp_and_write(
    const char *mod_name,
    const uint8_t *nso,
    size_t nso_len,
    const sxmp_table_t *sxmp,
    const char *mods_dir,
    char *err,
    size_t err_cap) {
    if (nso_len < 0x100 || memcmp(nso, "NSO0", 4) != 0) {
        set_err(err, err_cap, "ExeFS module '%s' is not an NSO0.", mod_name);
        return -1;
    }
    uint32_t flags = rd32(nso + 0x0c);
    uint32_t file_off[3], mem_off[3], dec_sz[3], comp_sz[3];
    for (int i = 0; i < 3; i++) {
        file_off[i] = rd32(nso + 0x10 + i * 0x10);
        mem_off[i]  = rd32(nso + 0x14 + i * 0x10);
        dec_sz[i]   = rd32(nso + 0x18 + i * 0x10);
        comp_sz[i]  = rd32(nso + 0x60 + i * 4);
    }
    const uint8_t *build_id = nso + 0x40;
    const sxmp_mod_t *m = sxmp_find(sxmp, build_id);
    if (!m) {
        set_err(err, err_cap,
                "Unsupported game version in NSP (base v0 / 1.00 Sonic X Shadow Generations required; module %s).",
                mod_name);
        return -1;
    }
    uint8_t *img = calloc(1, m->out_size);
    if (!img) {
        set_err(err, err_cap, "Out of RAM (%" PRIu32 " B) while patching module %s.", m->out_size, mod_name);
        return -1;
    }
    for (int i = 0; i < 3; i++) {
        if ((size_t)file_off[i] + comp_sz[i] > nso_len ||
            (size_t)mem_off[i] + dec_sz[i] > m->out_size) {
            free(img);
            set_err(err, err_cap, "Invalid NSO0 segments in module %s.", mod_name);
            return -1;
        }
        if ((flags >> i) & 1u) {
            if (lz4_block_decompress(nso + file_off[i], comp_sz[i], img + mem_off[i], dec_sz[i]) != 0) {
                free(img);
                set_err(err, err_cap, "LZ4 decompression error in segment %d of module %s.", i, mod_name);
                return -1;
            }
        } else {
            if (comp_sz[i] != dec_sz[i]) {
                free(img);
                set_err(err, err_cap, "Segment %d size mismatch in module %s.", i, mod_name);
                return -1;
            }
            memcpy(img + mem_off[i], nso + file_off[i], dec_sz[i]);
        }
    }
    for (uint32_t r = 0; r < m->num_runs; r++) {
        memcpy(img + m->runs[r].offset, m->runs[r].data, m->runs[r].len);
    }
    uint8_t sha[32];
    CC_SHA256(img, (CC_LONG)m->out_size, sha);
    if (memcmp(sha, m->expected_sha256, 32) != 0) {
        free(img);
        set_err(err, err_cap, "Checksum mismatch for module %s after patching. The NSP file may be corrupted.", mod_name);
        return -1;
    }
    char path[1024];
    snprintf(path, sizeof(path), "%s/%s.patched.bin", mods_dir, mod_name);
    int rc = write_file_bytes(path, img, m->out_size, err, err_cap);
    free(img);
    if (rc != 0) return -1;

    for (uint32_t a = 0; a < m->num_aux; a++) {
        char aname[192];
        if (m->aux[a].name_len >= sizeof(aname) - 32) continue;
        memcpy(aname, m->aux[a].name, m->aux[a].name_len);
        aname[m->aux[a].name_len] = '\0';
        if (aname[0] == '.') {
            snprintf(path, sizeof(path), "%s/%s%s", mods_dir, mod_name, aname);
        } else {
            snprintf(path, sizeof(path), "%s/%s", mods_dir, aname);
        }
        if (write_file_bytes(path, m->aux[a].data, m->aux[a].data_len, err, err_cap) != 0) return -1;
    }
    return 0;
}

// ============================================================================
// NCA3 Container + Encrypted / BKTR-LZ4 Section Reader
// ============================================================================

typedef struct {
    uint64_t virt_off;
    uint64_t phys_off;
    uint32_t phys_size;
    uint8_t comp_type;
} bktr_entry_t;

typedef struct {
    int nsp_fd;
    uint64_t nca_file_off;
    uint64_t data_base;     // NCA-relative offset of IVFC L5 (0 of RomFS virtual space)
    uint64_t ivfc_l5_size;
    uint8_t ctr_hi[8];
    aes128_ctx_t aes_ctr;
    int encrypted;          // 1 if enc_type == 3, 0 if enc_type == 1

    int is_bktr;
    uint32_t num_entries;
    bktr_entry_t *entries;  // num_entries + 1 sentinel with virt_off = end_off
    uint32_t cache_idx;
    uint8_t *cache_buf;
    size_t cache_len;
    size_t cache_cap;
} romfs_src_t;

static void romfs_src_free(romfs_src_t *s) {
    if (!s) return;
    free(s->entries);
    free(s->cache_buf);
    memset(s, 0, sizeof(*s));
}

static int nca_read_raw_ctr(
    int nsp_fd,
    uint64_t nca_file_off,
    int encrypted,
    const aes128_ctx_t *aes_ctr,
    const uint8_t ctr_hi[8],
    uint64_t nca_rel_off,
    uint8_t *dst,
    size_t len,
    char *err,
    size_t err_cap) {
    if (pread_all(nsp_fd, dst, len, nca_file_off + nca_rel_off) != 0) {
        set_err(err, err_cap, "Failed to read NSP at offset %" PRIu64 ": %s", nca_file_off + nca_rel_off, strerror(errno));
        return -1;
    }
    if (encrypted) ctr_xor(aes_ctr, ctr_hi, nca_rel_off, dst, len);
    return 0;
}

static int romfs_src_init(
    romfs_src_t *s,
    int nsp_fd,
    uint64_t nca_file_off,
    uint64_t sec_rel_off,
    const uint8_t fs_hdr[0x200],
    const aes128_ctx_t *aes_ctr,
    int encrypted,
    char *err,
    size_t err_cap) {
    memset(s, 0, sizeof(*s));
    s->nsp_fd = nsp_fd;
    s->nca_file_off = nca_file_off;
    s->encrypted = encrypted;
    s->aes_ctr = *aes_ctr;
    for (int k = 0; k < 8; k++) s->ctr_hi[k] = fs_hdr[0x147 - k];
    s->cache_idx = UINT32_MAX;

    if (memcmp(fs_hdr + 0x08, "IVFC", 4) != 0) {
        set_err(err, err_cap, "Missing IVFC header in NCA section 1.");
        return -1;
    }
    uint32_t num_levels = rd32(fs_hdr + 0x14);
    if (num_levels < 6) {
        set_err(err, err_cap, "Invalid IVFC level count (%u).", num_levels);
        return -1;
    }
    uint64_t l5_off = rd64(fs_hdr + 0x18 + 5 * 24);
    uint64_t l5_sz  = rd64(fs_hdr + 0x18 + 5 * 24 + 8);
    s->data_base = sec_rel_off + l5_off;
    s->ivfc_l5_size = l5_sz;

    uint64_t bkt_off = rd64(fs_hdr + 0x178);
    uint64_t bkt_sz  = rd64(fs_hdr + 0x180);
    if (bkt_sz > 0 && memcmp(fs_hdr + 0x188, "BKTR", 4) == 0) {
        uint8_t *hdr_node = malloc(BKTR_NODE_SZ);
        if (!hdr_node) { set_err(err, err_cap, "Out of memory for BKTR header."); return -1; }
        if (nca_read_raw_ctr(nsp_fd, nca_file_off, encrypted, &s->aes_ctr, s->ctr_hi,
                             s->data_base + bkt_off, hdr_node, BKTR_NODE_SZ, err, err_cap) != 0) {
            free(hdr_node);
            return -1;
        }
        uint32_t node_cnt = rd32(hdr_node + 4);
        uint64_t end_off  = rd64(hdr_node + 8);
        free(hdr_node);

        if (node_cnt == 0 || node_cnt > 2046 || (uint64_t)(node_cnt + 1) * BKTR_NODE_SZ > bkt_sz) {
            set_err(err, err_cap, "Unsupported BKTR compression table (node_cnt=%u).", node_cnt);
            return -1;
        }
        size_t nodes_bytes = (size_t)node_cnt * BKTR_NODE_SZ;
        uint8_t *nodes_buf = malloc(nodes_bytes);
        if (!nodes_buf) { set_err(err, err_cap, "Out of memory for BKTR table."); return -1; }
        if (nca_read_raw_ctr(nsp_fd, nca_file_off, encrypted, &s->aes_ctr, s->ctr_hi,
                             s->data_base + bkt_off + BKTR_NODE_SZ, nodes_buf, nodes_bytes, err, err_cap) != 0) {
            free(nodes_buf);
            return -1;
        }
        uint32_t max_entries = node_cnt * ((BKTR_NODE_SZ - 16) / 24);
        s->entries = malloc((size_t)(max_entries + 1) * sizeof(bktr_entry_t));
        if (!s->entries) {
            free(nodes_buf);
            set_err(err, err_cap, "Out of memory for BKTR entries.");
            return -1;
        }
        uint32_t total = 0;
        for (uint32_t ni = 0; ni < node_cnt; ni++) {
            const uint8_t *nb = nodes_buf + (size_t)ni * BKTR_NODE_SZ;
            uint32_t ecnt = rd32(nb + 4);
            if (ecnt > (BKTR_NODE_SZ - 16) / 24) {
                free(nodes_buf);
                romfs_src_free(s);
                set_err(err, err_cap, "Corrupted BKTR node %u (cnt=%u).", ni, ecnt);
                return -1;
            }
            for (uint32_t j = 0; j < ecnt; j++) {
                const uint8_t *eb = nb + 16 + (size_t)j * 24;
                s->entries[total].virt_off  = rd64(eb + 0);
                s->entries[total].phys_off  = rd64(eb + 8);
                s->entries[total].comp_type = eb[16];
                s->entries[total].phys_size = rd32(eb + 20);
                total++;
            }
        }
        free(nodes_buf);
        s->entries[total].virt_off = end_off;
        s->entries[total].phys_off = 0;
        s->entries[total].phys_size = 0;
        s->entries[total].comp_type = 0;
        s->num_entries = total;
        s->is_bktr = 1;
    }
    return 0;
}

static uint32_t bktr_find_entry(const romfs_src_t *s, uint64_t virt_off) {
    uint32_t lo = 0, hi = s->num_entries;
    while (lo + 1 < hi) {
        uint32_t mid = lo + (hi - lo) / 2;
        if (s->entries[mid].virt_off <= virt_off) lo = mid;
        else hi = mid;
    }
    return lo;
}

static int romfs_read(romfs_src_t *s, uint64_t virt_off, uint8_t *dst, size_t len, char *err, size_t err_cap) {
    if (!s->is_bktr) {
        return nca_read_raw_ctr(s->nsp_fd, s->nca_file_off, s->encrypted, &s->aes_ctr, s->ctr_hi,
                                s->data_base + virt_off, dst, len, err, err_cap);
    }
    uint64_t end_limit = s->entries[s->num_entries].virt_off;
    if (virt_off + len > end_limit) {
        set_err(err, err_cap, "Read past end of compressed RomFS (%" PRIu64 " + %zu > %" PRIu64 ").",
                virt_off, len, end_limit);
        return -1;
    }
    size_t done = 0;
    while (done < len) {
        uint64_t cur = virt_off + done;
        uint32_t idx = bktr_find_entry(s, cur);
        const bktr_entry_t *e = &s->entries[idx];
        uint64_t next_virt = s->entries[idx + 1].virt_off;
        if (cur < e->virt_off || cur >= next_virt) {
            set_err(err, err_cap, "BKTR index error at offset %" PRIu64 ".", cur);
            return -1;
        }
        uint64_t block_virt_len = next_virt - e->virt_off;
        size_t in_block = (size_t)(cur - e->virt_off);
        size_t take = (size_t)(block_virt_len - in_block);
        if (take > len - done) take = len - done;

        if (e->comp_type == 0) {
            if (nca_read_raw_ctr(s->nsp_fd, s->nca_file_off, s->encrypted, &s->aes_ctr, s->ctr_hi,
                                 s->data_base + e->phys_off + in_block, dst + done, take, err, err_cap) != 0) {
                return -1;
            }
        } else if (e->comp_type == 1) {
            memset(dst + done, 0, take);
        } else if (e->comp_type == 3) {
            if (s->cache_idx != idx) {
                if (block_virt_len > (16u << 20) || e->phys_size > (16u << 20)) {
                    set_err(err, err_cap, "Invalid LZ4 block size in BKTR.");
                    return -1;
                }
                if (block_virt_len > s->cache_cap) {
                    size_t ncap = (size_t)block_virt_len;
                    uint8_t *nb = realloc(s->cache_buf, ncap);
                    if (!nb) { set_err(err, err_cap, "Out of memory for RomFS LZ4 cache."); return -1; }
                    s->cache_buf = nb;
                    s->cache_cap = ncap;
                }
                uint8_t *cbuf = malloc(e->phys_size ? e->phys_size : 1);
                if (!cbuf) { set_err(err, err_cap, "Out of memory for compressed LZ4 block."); return -1; }
                int rc = nca_read_raw_ctr(s->nsp_fd, s->nca_file_off, s->encrypted, &s->aes_ctr, s->ctr_hi,
                                          s->data_base + e->phys_off, cbuf, e->phys_size, err, err_cap);
                if (rc != 0) { free(cbuf); return -1; }
                rc = lz4_block_decompress(cbuf, e->phys_size, s->cache_buf, (size_t)block_virt_len);
                free(cbuf);
                if (rc != 0) {
                    s->cache_idx = UINT32_MAX;
                    set_err(err, err_cap, "RomFS LZ4 block decompression error (idx=%u). Invalid keys or corrupted NSP.", idx);
                    return -1;
                }
                s->cache_len = (size_t)block_virt_len;
                s->cache_idx = idx;
            }
            memcpy(dst + done, s->cache_buf + in_block, take);
        } else {
            set_err(err, err_cap, "Unknown BKTR compression type: %u.", e->comp_type);
            return -1;
        }
        done += take;
    }
    return 0;
}

// ============================================================================
// RomFS Tree Walker & Unpacker
// ============================================================================

typedef struct {
    uint32_t dir_off;
    size_t path_len;
} dir_stack_item_t;

static int valid_entry_name(const char *name, uint32_t len) {
    if (len == 0 || len > 512) return 0;
    if ((len == 1 && name[0] == '.') || (len == 2 && name[0] == '.' && name[1] == '.')) return 0;
    for (uint32_t i = 0; i < len; i++) {
        if (name[i] == '/' || name[i] == '\0') return 0;
    }
    return 1;
}

static int extract_romfs_tree(
    romfs_src_t *src,
    const char *romfs_dir,
    int program_index,
    const char *stage_label,
    unsigned flags,
    const dm_extract_callbacks_t *cbs,
    uint64_t *out_files,
    uint64_t *out_bytes,
    char *err,
    size_t err_cap) {
    uint8_t rhdr[80];
    if (romfs_read(src, 0, rhdr, sizeof(rhdr), err, err_cap) != 0) return -1;
    uint64_t hdr_sz       = rd64(rhdr + 0x00);
    uint64_t dir_meta_off = rd64(rhdr + 0x18);
    uint64_t dir_meta_sz  = rd64(rhdr + 0x20);
    uint64_t file_meta_off = rd64(rhdr + 0x38);
    uint64_t file_meta_sz  = rd64(rhdr + 0x40);
    uint64_t data_off     = rd64(rhdr + 0x48);

    if (hdr_sz < 80 || dir_meta_sz < 0x18 || dir_meta_sz > (64u << 20) || file_meta_sz > (64u << 20)) {
        set_err(err, err_cap, "Corrupted RomFS header (invalid keys or NSP file).");
        return -1;
    }
    uint8_t *dir_meta = malloc((size_t)dir_meta_sz);
    uint8_t *file_meta = file_meta_sz ? malloc((size_t)file_meta_sz) : NULL;
    if (!dir_meta || (file_meta_sz && !file_meta)) {
        free(dir_meta); free(file_meta);
        set_err(err, err_cap, "Out of memory for RomFS metadata.");
        return -1;
    }
    if (romfs_read(src, dir_meta_off, dir_meta, (size_t)dir_meta_sz, err, err_cap) != 0 ||
        (file_meta_sz && romfs_read(src, file_meta_off, file_meta, (size_t)file_meta_sz, err, err_cap) != 0)) {
        free(dir_meta); free(file_meta);
        return -1;
    }

    int verify_only = (flags & DM_EXTRACT_VERIFY_ONLY) != 0;
    uint64_t total_files = 0, total_bytes = 0;

    size_t st_cap = 256, st_len = 0;
    dir_stack_item_t *st = malloc(st_cap * sizeof(dir_stack_item_t));
    uint8_t *io_buf = malloc(IO_CHUNK_SZ);
    if (!st || !io_buf) {
        free(st); free(io_buf); free(dir_meta); free(file_meta);
        set_err(err, err_cap, "Out of memory while unpacking RomFS.");
        return -1;
    }

    // Two passes: pass 0 counts files/bytes, pass 1 extracts (or streams+hashes in verify_only mode).
    int rc = 0;
    for (int pass = 0; pass < 2 && rc == 0; pass++) {
        uint64_t done_files = 0, done_bytes = 0, last_cb_bytes = 0;
        uint32_t visited_dirs = 0;
        char path_buf[4096];
        size_t base_len = 0;
        if (pass == 1 && !verify_only) {
            if (mkdir_p(romfs_dir) != 0) {
                set_err(err, err_cap, "Failed to create directory %s: %s", romfs_dir, strerror(errno));
                rc = -1;
                break;
            }
            base_len = snprintf(path_buf, sizeof(path_buf), "%s", romfs_dir);
        }

        if (pass == 1 && cbs && cbs->progress_cb) {
            cbs->progress_cb(cbs->progress_ctx, stage_label, 0, total_bytes, 0, (uint32_t)total_files);
        }

        st_len = 0;
        st[st_len++] = (dir_stack_item_t){0u, 0u};
        char rel_buf[2048];
        rel_buf[0] = '\0';

        while (st_len > 0 && rc == 0) {
            dir_stack_item_t cur = st[--st_len];
            if (++visited_dirs > 200000u) {
                set_err(err, err_cap, "Cyclic RomFS directory tree.");
                rc = -1;
                break;
            }
            if ((uint64_t)cur.dir_off + 0x18 > dir_meta_sz) {
                set_err(err, err_cap, "RomFS directory offset out of bounds.");
                rc = -1;
                break;
            }
            const uint8_t *d = dir_meta + cur.dir_off;
            uint32_t child_dir  = rd32(d + 0x08);
            uint32_t child_file = rd32(d + 0x0c);
            uint32_t name_len   = rd32(d + 0x14);
            if ((uint64_t)cur.dir_off + 0x18 + name_len > dir_meta_sz) {
                set_err(err, err_cap, "RomFS directory name out of bounds.");
                rc = -1;
                break;
            }
            size_t parent_rel_len = cur.path_len;
            size_t this_rel_len = parent_rel_len;
            if (cur.dir_off != 0) {
                const char *dname = (const char *)(d + 0x18);
                if (!valid_entry_name(dname, name_len)) {
                    set_err(err, err_cap, "Invalid RomFS directory name.");
                    rc = -1;
                    break;
                }
                if (this_rel_len + 1 + name_len + 1 >= sizeof(rel_buf) ||
                    (!verify_only && base_len + 1 + this_rel_len + 1 + name_len + 1 >= sizeof(path_buf))) {
                    set_err(err, err_cap, "RomFS path too long.");
                    rc = -1;
                    break;
                }
                if (this_rel_len > 0) rel_buf[this_rel_len++] = '/';
                memcpy(rel_buf + this_rel_len, dname, name_len);
                this_rel_len += name_len;
                rel_buf[this_rel_len] = '\0';

                if (pass == 1 && !verify_only) {
                    snprintf(path_buf + base_len, sizeof(path_buf) - base_len, "/%s", rel_buf);
                    if (mkdir(path_buf, 0775) != 0 && errno != EEXIST) {
                        set_err(err, err_cap, "Failed to create directory %s: %s", path_buf, strerror(errno));
                        rc = -1;
                        break;
                    }
                }
            }

            // Push sibling dirs of current dir? Wait: we push sibling when enumerating children below,
            // OR let's push child_dir chain in reverse/forward? Actually push all sibling dirs of cur?
            // Notice: root has no siblings, and pushing child_dir + siblings works cleanest if each popped dir
            // pushes ONLY its first child_dir AND we iterate child_dir -> sibling here before files, OR push sibling on pop!
            uint32_t sib_dir = rd32(d + 0x04);
            if (cur.dir_off != 0 && sib_dir != UINT32_MAX) {
                if (st_len == st_cap) {
                    st_cap *= 2;
                    dir_stack_item_t *ns = realloc(st, st_cap * sizeof(dir_stack_item_t));
                    if (!ns) { set_err(err, err_cap, "Out of memory for directory stack."); rc = -1; break; }
                    st = ns;
                }
                st[st_len++] = (dir_stack_item_t){sib_dir, parent_rel_len};
            }
            if (child_dir != UINT32_MAX) {
                if (st_len == st_cap) {
                    st_cap *= 2;
                    dir_stack_item_t *ns = realloc(st, st_cap * sizeof(dir_stack_item_t));
                    if (!ns) { set_err(err, err_cap, "Out of memory for directory stack."); rc = -1; break; }
                    st = ns;
                }
                st[st_len++] = (dir_stack_item_t){child_dir, this_rel_len};
            }

            // Iterate child files of this directory
            uint32_t foff = child_file;
            uint32_t guard = 0;
            while (foff != UINT32_MAX && rc == 0) {
                if (++guard > 200000u || (uint64_t)foff + 0x20 > file_meta_sz) {
                    set_err(err, err_cap, "Corrupted RomFS file table.");
                    rc = -1;
                    break;
                }
                const uint8_t *fe = file_meta + foff;
                uint32_t next_sib  = rd32(fe + 0x04);
                uint64_t fdata_off = rd64(fe + 0x08);
                uint64_t fdata_sz  = rd64(fe + 0x10);
                uint32_t fname_len = rd32(fe + 0x1c);
                if ((uint64_t)foff + 0x20 + fname_len > file_meta_sz) {
                    set_err(err, err_cap, "RomFS file name out of bounds.");
                    rc = -1;
                    break;
                }
                const char *fname = (const char *)(fe + 0x20);
                if (!valid_entry_name(fname, fname_len)) {
                    set_err(err, err_cap, "Invalid RomFS file name.");
                    rc = -1;
                    break;
                }
                if (pass == 0) {
                    total_files++;
                    total_bytes += fdata_sz;
                } else {
                    char full_rel[2560];
                    if (this_rel_len > 0) {
                        snprintf(full_rel, sizeof(full_rel), "%s/%.*s", rel_buf, (int)fname_len, fname);
                    } else {
                        snprintf(full_rel, sizeof(full_rel), "%.*s", (int)fname_len, fname);
                    }
                    int out_fd = -1;
                    if (!verify_only) {
                        char fpath[4096];
                        snprintf(fpath, sizeof(fpath), "%s/%s", romfs_dir, full_rel);
                        out_fd = open(fpath, O_WRONLY | O_CREAT | O_TRUNC, 0664);
                        if (out_fd < 0) {
                            set_err(err, err_cap, "Failed to create file %s: %s", fpath, strerror(errno));
                            rc = -1;
                            break;
                        }
                    }
                    CC_SHA256_CTX shactx;
                    int want_hash = (verify_only && cbs && cbs->file_hash_cb != NULL &&
                                     (!cbs->want_hash_cb || cbs->want_hash_cb(cbs->file_hash_ctx, program_index, full_rel)));
                    if (want_hash) CC_SHA256_Init(&shactx);

                    uint64_t fpos = 0;
                    while (fpos < fdata_sz) {
                        size_t chunk = (fdata_sz - fpos > IO_CHUNK_SZ) ? IO_CHUNK_SZ : (size_t)(fdata_sz - fpos);
                        if (romfs_read(src, data_off + fdata_off + fpos, io_buf, chunk, err, err_cap) != 0) {
                            rc = -1;
                            break;
                        }
                        if (!verify_only && write_all(out_fd, io_buf, chunk) != 0) {
                            set_err(err, err_cap, "Failed to write RomFS file %s: %s (disk may be full)",
                                    full_rel, strerror(errno));
                            rc = -1;
                            break;
                        }
                        if (want_hash) CC_SHA256_Update(&shactx, io_buf, (CC_LONG)chunk);
                        fpos += chunk;
                        done_bytes += chunk;
                        if (cbs && cbs->progress_cb && (done_bytes - last_cb_bytes >= (2u << 20))) {
                            last_cb_bytes = done_bytes;
                            cbs->progress_cb(cbs->progress_ctx, stage_label, done_bytes, total_bytes,
                                             (uint32_t)done_files, (uint32_t)total_files);
                        }
                    }
                    if (out_fd >= 0) close(out_fd);
                    if (rc == 0) {
                        done_files++;
                        if (want_hash) {
                            uint8_t digest[32];
                            CC_SHA256_Final(digest, &shactx);
                            cbs->file_hash_cb(cbs->file_hash_ctx, program_index, full_rel, fdata_sz, digest);
                        }
                    }
                }
                foff = next_sib;
            }
        }
        if (pass == 1 && rc == 0 && cbs && cbs->progress_cb) {
            cbs->progress_cb(cbs->progress_ctx, stage_label, done_bytes, total_bytes,
                             (uint32_t)done_files, (uint32_t)total_files);
        }
    }

    free(st);
    free(io_buf);
    free(dir_meta);
    free(file_meta);
    if (rc == 0) {
        if (out_files) *out_files = total_files;
        if (out_bytes) *out_bytes = total_bytes;
    }
    return rc;
}

// ============================================================================
// Top-level NSP Extraction Driver
// ============================================================================

typedef struct {
    uint8_t rights_id[16];
    uint8_t enc_title_key[16];
} tik_entry_t;

typedef struct {
    int found;
    uint64_t file_off;
    uint64_t size;
    uint8_t hdr[0xC00];
    aes128_ctx_t ctr_ctx;
} nca_prog_t;

static int decrypt_nca_ctr_key(
    const uint8_t hdr[0xC00],
    const keyset_t *ks,
    const tik_entry_t *tiks,
    size_t ntiks,
    aes128_ctx_t *out_ctx,
    char *err,
    size_t err_cap) {
    uint8_t c1 = hdr[0x206], c2 = hdr[0x220];
    uint8_t c = c2 > c1 ? c2 : c1;
    int rev = (c <= 1) ? 0 : (int)(c - 1);

    int has_rid = 0;
    for (int i = 0; i < 16; i++) if (hdr[0x230 + i]) { has_rid = 1; break; }

    uint8_t ctr_key[16];
    if (has_rid) {
        const tik_entry_t *found = NULL;
        for (size_t i = 0; i < ntiks; i++) {
            if (memcmp(tiks[i].rights_id, hdr + 0x230, 16) == 0) { found = &tiks[i]; break; }
        }
        if (!found) {
            set_err(err, err_cap, "Missing common ticket (.tik) in NSP to decrypt NCA.");
            return -1;
        }
        uint8_t tkek[16];
        if (get_titlekek(ks, rev, tkek, err, err_cap) != 0) return -1;
        aes128_ctx_t c_tkek;
        aes128_init(&c_tkek, tkek);
        aes128_ecb_decrypt(&c_tkek, found->enc_title_key, ctr_key);
    } else {
        uint8_t kak[16], ka[0x40];
        if (get_key_area_key(ks, rev, hdr[0x207], kak, err, err_cap) != 0) return -1;
        aes128_ctx_t c_kak;
        aes128_init(&c_kak, kak);
        for (int b = 0; b < 4; b++) aes128_ecb_decrypt(&c_kak, hdr + 0x300 + b * 16, ka + b * 16);
        memcpy(ctr_key, ka + 0x20, 16);
    }
    aes128_init(out_ctx, ctr_key);
    return 0;
}

static int extract_program_exefs(
    int nsp_fd,
    const nca_prog_t *prog,
    const sxmp_table_t *sxmp,
    const char *mods_dir,
    char *err,
    size_t err_cap) {
    if (mkdir_p(mods_dir) != 0) {
        set_err(err, err_cap, "Failed to create directory %s: %s", mods_dir, strerror(errno));
        return -1;
    }
    const uint8_t *fs0 = prog->hdr + 0x400;
    uint32_t sb = rd32(prog->hdr + 0x240);
    uint64_t sec_off = (uint64_t)sb * SECTOR_SIZE;
    uint8_t enc_type = fs0[0x04];
    if (enc_type != 1 && enc_type != 3) {
        set_err(err, err_cap, "Unsupported ExeFS section encryption (%u).", enc_type);
        return -1;
    }
    int encrypted = (enc_type == 3);
    uint8_t ctr_hi[8];
    for (int k = 0; k < 8; k++) ctr_hi[k] = fs0[0x147 - k];

    uint64_t pfs0_off = rd64(fs0 + 0x40);
    uint64_t pfs0_sz  = rd64(fs0 + 0x48);
    if (pfs0_sz < 16 || pfs0_sz > (256u << 20)) {
        set_err(err, err_cap, "Invalid ExeFS size (%" PRIu64 " B).", pfs0_sz);
        return -1;
    }
    uint8_t *exefs = malloc((size_t)pfs0_sz);
    if (!exefs) {
        set_err(err, err_cap, "Out of memory for ExeFS (%" PRIu64 " B).", pfs0_sz);
        return -1;
    }
    if (nca_read_raw_ctr(nsp_fd, prog->file_off, encrypted, &prog->ctr_ctx, ctr_hi,
                         sec_off + pfs0_off, exefs, (size_t)pfs0_sz, err, err_cap) != 0) {
        free(exefs);
        return -1;
    }
    if (memcmp(exefs, "PFS0", 4) != 0) {
        free(exefs);
        set_err(err, err_cap, "Failed to decrypt ExeFS (PFS0 magic mismatch). Check prod.keys and NSP integrity.");
        return -1;
    }
    uint32_t n = rd32(exefs + 4), st_sz = rd32(exefs + 8);
    uint64_t base = 16ull + (uint64_t)n * 24ull + st_sz;
    if (n == 0 || n > 64 || base > pfs0_sz) {
        free(exefs);
        set_err(err, err_cap, "Corrupted ExeFS PFS0 header.");
        return -1;
    }
    const char *st = (const char *)(exefs + 16 + n * 24);
    static const char *const mods[3] = {"main", "subsdk0", "sdk"};
    for (int mi = 0; mi < 3; mi++) {
        int found = 0;
        for (uint32_t i = 0; i < n; i++) {
            uint64_t off  = rd64(exefs + 16 + i * 24);
            uint64_t sz   = rd64(exefs + 16 + i * 24 + 8);
            uint32_t noff = rd32(exefs + 16 + i * 24 + 16);
            if (noff >= st_sz || base + off + sz > pfs0_sz) continue;
            const char *nm = st + noff;
            size_t maxl = st_sz - noff;
            if (strnlen(nm, maxl) == maxl) continue;
            if (strcmp(nm, mods[mi]) == 0) {
                found = 1;
                if (apply_nso_sxmp_and_write(mods[mi], exefs + base + off, (size_t)sz, sxmp, mods_dir, err, err_cap) != 0) {
                    free(exefs);
                    return -1;
                }
                break;
            }
        }
        if (!found) {
            free(exefs);
            set_err(err, err_cap, "Missing module '%s' in ExeFS.", mods[mi]);
            return -1;
        }
    }
    free(exefs);
    return 0;
}

static int extract_program_romfs(
    int nsp_fd,
    const nca_prog_t *prog,
    int program_index,
    const char *romfs_dir,
    const char *stage_label,
    unsigned flags,
    const dm_extract_callbacks_t *cbs,
    char *err,
    size_t err_cap) {
    const uint8_t *fs1 = prog->hdr + 0x600;
    uint32_t sb = rd32(prog->hdr + 0x250);
    uint32_t eb = rd32(prog->hdr + 0x254);
    if (eb <= sb) {
        set_err(err, err_cap, "Missing RomFS section (sec1) in NCA.");
        return -1;
    }
    uint8_t enc_type = fs1[0x04];
    if (enc_type != 1 && enc_type != 3) {
        set_err(err, err_cap, "Unsupported RomFS section encryption (%u).", enc_type);
        return -1;
    }
    romfs_src_t src;
    if (romfs_src_init(&src, nsp_fd, prog->file_off, (uint64_t)sb * SECTOR_SIZE,
                       fs1, &prog->ctr_ctx, enc_type == 3, err, err_cap) != 0) {
        return -1;
    }
    int rc = extract_romfs_tree(&src, romfs_dir, program_index, stage_label, flags, cbs,
                                NULL, NULL, err, err_cap);
    romfs_src_free(&src);
    return rc;
}

static int open_container_table(
    int fd,
    uint8_t **out_tbl,
    uint32_t *out_n,
    uint32_t *out_st_sz,
    uint32_t *out_stride,
    uint64_t *out_data_base,
    char *err,
    size_t err_cap) {
    uint8_t hdr[16];
    if (pread_all(fd, hdr, sizeof(hdr), 0) == 0 && memcmp(hdr, "PFS0", 4) == 0) {
        uint32_t n_ents = rd32(hdr + 4), st_sz = rd32(hdr + 8);
        if (n_ents == 0 || n_ents > 1024 || st_sz > (1u << 20)) {
            set_err(err, err_cap, "Corrupted NSP table (PFS0).");
            return -1;
        }
        size_t tbl_sz = (size_t)n_ents * 24u + st_sz;
        uint8_t *tbl = malloc(tbl_sz);
        if (!tbl) { set_err(err, err_cap, "Out of memory for NSP header."); return -1; }
        if (pread_all(fd, tbl, tbl_sz, 16) != 0) {
            free(tbl); set_err(err, err_cap, "Failed to read NSP entry table."); return -1;
        }
        *out_tbl = tbl; *out_n = n_ents; *out_st_sz = st_sz; *out_stride = 24u;
        *out_data_base = 16ull + tbl_sz;
        return 0;
    }

    static const uint64_t xci_bases[2] = {0ull, 0x1000ull};
    for (size_t bi = 0; bi < 2; bi++) {
        uint64_t xci_base = xci_bases[bi];
        uint8_t head[0x40];
        if (pread_all(fd, head, sizeof(head), xci_base + 0x100u) != 0 || memcmp(head, "HEAD", 4) != 0) continue;
        uint64_t root_off = xci_base + rd64(head + 0x30);
        uint8_t rh[16];
        if (pread_all(fd, rh, sizeof(rh), root_off) != 0 || memcmp(rh, "HFS0", 4) != 0) {
            set_err(err, err_cap, "Corrupted XCI root HFS0 header.");
            return -1;
        }
        uint32_t rn = rd32(rh + 4), rst_sz = rd32(rh + 8);
        if (rn == 0 || rn > 64 || rst_sz > (1u << 20)) {
            set_err(err, err_cap, "Corrupted XCI root HFS0 table.");
            return -1;
        }
        size_t rtbl_sz = (size_t)rn * 64u + rst_sz;
        uint8_t *rtbl = malloc(rtbl_sz);
        if (!rtbl) { set_err(err, err_cap, "Out of memory for XCI root table."); return -1; }
        if (pread_all(fd, rtbl, rtbl_sz, root_off + 16ull) != 0) {
            free(rtbl); set_err(err, err_cap, "Failed to read XCI root table."); return -1;
        }
        uint64_t root_data = root_off + 16ull + rtbl_sz;
        const char *rst = (const char *)(rtbl + (size_t)rn * 64u);
        int found_sec = 0;
        uint64_t sec_off = 0;
        for (uint32_t i = 0; i < rn; i++) {
            uint64_t poff = rd64(rtbl + (size_t)i * 64u);
            uint32_t pnoff = rd32(rtbl + (size_t)i * 64u + 16u);
            if (pnoff >= rst_sz) continue;
            const char *pnm = rst + pnoff;
            size_t maxl = rst_sz - pnoff;
            if (strnlen(pnm, maxl) < maxl && strcasecmp(pnm, "secure") == 0) {
                sec_off = root_data + poff;
                found_sec = 1;
                break;
            }
        }
        free(rtbl);
        if (!found_sec) {
            set_err(err, err_cap, "Missing secure HFS0 partition in XCI.");
            return -1;
        }
        uint8_t sh[16];
        if (pread_all(fd, sh, sizeof(sh), sec_off) != 0 || memcmp(sh, "HFS0", 4) != 0) {
            set_err(err, err_cap, "Corrupted XCI secure HFS0 header.");
            return -1;
        }
        uint32_t sn = rd32(sh + 4), sst_sz = rd32(sh + 8);
        if (sn == 0 || sn > 1024 || sst_sz > (1u << 20)) {
            set_err(err, err_cap, "Corrupted XCI secure HFS0 table.");
            return -1;
        }
        size_t stbl_sz = (size_t)sn * 64u + sst_sz;
        uint8_t *stbl = malloc(stbl_sz);
        if (!stbl) { set_err(err, err_cap, "Out of memory for XCI secure header."); return -1; }
        if (pread_all(fd, stbl, stbl_sz, sec_off + 16ull) != 0) {
            free(stbl); set_err(err, err_cap, "Failed to read XCI secure entry table."); return -1;
        }
        *out_tbl = stbl; *out_n = sn; *out_st_sz = sst_sz; *out_stride = 64u;
        *out_data_base = sec_off + 16ull + stbl_sz;
        return 0;
    }

    set_err(err, err_cap, "Selected file is not an NSP (PFS0) or XCI (HEAD/HFS0) game dump.");
    return -1;
}

int dm_nsp_extract_ex(
    int nsp_fd,
    const uint8_t *keys_buf,
    size_t keys_len,
    const uint8_t *sxmp_buf,
    size_t sxmp_len,
    const char *out_dir,
    unsigned flags,
    const dm_extract_callbacks_t *cbs,
    char *err_buf,
    size_t err_cap) {
    if (err_buf && err_cap) err_buf[0] = '\0';
    if (nsp_fd < 0 || !keys_buf || !keys_len || !out_dir || !*out_dir) {
        set_err(err_buf, err_cap, "Invalid extraction arguments.");
        return -1;
    }

    keyset_t ks;
    if (parse_prod_keys(keys_buf, keys_len, &ks, err_buf, err_cap) != 0) return -1;

    sxmp_table_t sxmp;
    if (sxmp_load(sxmp_buf, sxmp_len, &sxmp, err_buf, err_cap) != 0) return -1;

    uint8_t *tbl = NULL;
    uint32_t n_ents = 0, st_sz = 0, stride = 0;
    uint64_t pfs_data_base = 0;
    if (open_container_table(nsp_fd, &tbl, &n_ents, &st_sz, &stride, &pfs_data_base, err_buf, err_cap) != 0) {
        sxmp_free(&sxmp);
        return -1;
    }
    const char *st = (const char *)(tbl + (size_t)n_ents * stride);

    tik_entry_t *tiks = calloc(n_ents, sizeof(tik_entry_t));
    size_t ntiks = 0;
    if (!tiks) {
        free(tbl);
        sxmp_free(&sxmp);
        set_err(err_buf, err_cap, "Out of memory for ticket list.");
        return -1;
    }
    for (uint32_t i = 0; i < n_ents; i++) {
        uint64_t off  = rd64(tbl + (size_t)i * stride);
        uint64_t sz   = rd64(tbl + (size_t)i * stride + 8);
        uint32_t noff = rd32(tbl + (size_t)i * stride + 16);
        if (noff >= st_sz) continue;
        const char *nm = st + noff;
        size_t maxl = st_sz - noff;
        size_t nml = strnlen(nm, maxl);
        if (nml == maxl || nml < 4) continue;
        if (strcasecmp(nm + nml - 4, ".tik") == 0 && sz >= 0x2c0) {
            uint8_t t[0x2c0];
            if (pread_all(nsp_fd, t, sizeof(t), pfs_data_base + off) == 0 && t[0x281] == 0) {
                memcpy(tiks[ntiks].rights_id, t + 0x2a0, 16);
                memcpy(tiks[ntiks].enc_title_key, t + 0x180, 16);
                ntiks++;
            }
        }
    }

    aes128_ctx_t hk1, hk2;
    aes128_init(&hk1, ks.header_key);
    aes128_init(&hk2, ks.header_key + 16);

    nca_prog_t progs[2];
    memset(progs, 0, sizeof(progs));
    int saw_any_nca3 = 0;

    for (uint32_t i = 0; i < n_ents; i++) {
        uint64_t off  = rd64(tbl + (size_t)i * stride);
        uint64_t sz   = rd64(tbl + (size_t)i * stride + 8);
        uint32_t noff = rd32(tbl + (size_t)i * stride + 16);
        if (noff >= st_sz || sz < 0xC00) continue;
        const char *nm = st + noff;
        size_t maxl = st_sz - noff;
        size_t nml = strnlen(nm, maxl);
        if (nml == maxl || nml < 4 || strcasecmp(nm + nml - 4, ".nca") != 0) continue;

        uint8_t enc_hdr[0xC00], hdr[0xC00];
        if (pread_all(nsp_fd, enc_hdr, sizeof(enc_hdr), pfs_data_base + off) != 0) continue;
        xts_decrypt_sectors(&hk1, &hk2, enc_hdr, hdr, 0xC00 / SECTOR_SIZE, 0);
        if (memcmp(hdr + 0x200, "NCA3", 4) != 0) {
            if (memcmp(hdr + 0x200, "NCA2", 4) == 0) {
                for (int s = 0; s < 4; s++) {
                    xts_decrypt_sectors(&hk1, &hk2, enc_hdr + 0x400 + s * 0x200, hdr + 0x400 + s * 0x200, 1, 0);
                }
            } else {
                continue;
            }
        }
        saw_any_nca3 = 1;
        if (hdr[0x205] != 0) continue; // ContentType Program only
        uint64_t tid = rd64(hdr + 0x210);
        int pidx = (tid == TITLE_SHADOW) ? 0 : (tid == TITLE_SONIC) ? 1 : -1;
        if (pidx < 0) continue;
        // Skip update BKTR patch NCAs (sec1 fs_type==0 && enc==4)
        if (hdr[0x602] == 0 && hdr[0x604] == 4) continue;
        if (hdr[0x402] != 1) continue; // Expect sec0 PFS0 ExeFS

        progs[pidx].found = 1;
        progs[pidx].file_off = pfs_data_base + off;
        progs[pidx].size = sz;
        memcpy(progs[pidx].hdr, hdr, 0xC00);
    }

    free(tbl);
    if (!saw_any_nca3) {
        free(tiks);
        sxmp_free(&sxmp);
        set_err(err_buf, err_cap, "Failed to decrypt NCA headers in NSP/XCI. Check header_key in prod.keys.");
        return -1;
    }
    if (!progs[0].found || !progs[1].found) {
        free(tiks);
        sxmp_free(&sxmp);
        set_err(err_buf, err_cap,
                "Missing Sonic X Shadow Generations Program NCA(s) in NSP/XCI (%s%s%s).",
                progs[0].found ? "" : "Shadow 01005ea01c0fc000",
                (!progs[0].found && !progs[1].found) ? " and " : "",
                progs[1].found ? "" : "Sonic 01005ea01c0fc001");
        return -1;
    }

    for (int p = 0; p < 2; p++) {
        if (decrypt_nca_ctr_key(progs[p].hdr, &ks, tiks, ntiks, &progs[p].ctr_ctx, err_buf, err_cap) != 0) {
            free(tiks);
            sxmp_free(&sxmp);
            return -1;
        }
    }
    free(tiks);

    // Phase 1: ExeFS + SXMP patching for both games FIRST (fail-fast in <1s on key/version mismatch)
    if (cbs && cbs->progress_cb) {
        cbs->progress_cb(cbs->progress_ctx, "Patching ExeFS (Shadow + Sonic)...", 0, 1, 0, 6);
    }
    char pdir[1024];
    snprintf(pdir, sizeof(pdir), "%s/mods", out_dir);
    if (extract_program_exefs(nsp_fd, &progs[0], &sxmp, pdir, err_buf, err_cap) != 0) {
        sxmp_free(&sxmp);
        return -1;
    }
    snprintf(pdir, sizeof(pdir), "%s/program1/mods", out_dir);
    if (extract_program_exefs(nsp_fd, &progs[1], &sxmp, pdir, err_buf, err_cap) != 0) {
        sxmp_free(&sxmp);
        return -1;
    }
    sxmp_free(&sxmp);

    if (flags & DM_EXTRACT_EXEFS_ONLY) return 0;

    // Phase 2: RomFS extraction for Program 0 (Shadow) & Program 1 (Sonic)
    snprintf(pdir, sizeof(pdir), "%s/RomFS", out_dir);
    if (extract_program_romfs(nsp_fd, &progs[0], 0, pdir, "Shadow Generations: RomFS", flags, cbs, err_buf, err_cap) != 0) {
        return -1;
    }
    snprintf(pdir, sizeof(pdir), "%s/program1/RomFS", out_dir);
    if (extract_program_romfs(nsp_fd, &progs[1], 1, pdir, "Sonic Generations: RomFS", flags, cbs, err_buf, err_cap) != 0) {
        return -1;
    }
    return 0;
}

int dm_nsp_extract(
    int nsp_fd,
    const uint8_t *keys_buf,
    size_t keys_len,
    const uint8_t *sxmp_buf,
    size_t sxmp_len,
    const char *out_dir,
    unsigned flags,
    dm_extract_progress_fn cb,
    void *cb_ctx,
    char *err_buf,
    size_t err_cap) {
    dm_extract_callbacks_t cbs = {
        .progress_cb = cb,
        .progress_ctx = cb_ctx,
        .file_hash_cb = NULL,
        .file_hash_ctx = NULL,
    };
    return dm_nsp_extract_ex(nsp_fd, keys_buf, keys_len, sxmp_buf, sxmp_len, out_dir, flags, &cbs, err_buf, err_cap);
}
