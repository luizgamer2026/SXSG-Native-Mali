// On-device NSP / NCA3 / IVFC / BKTR-LZ4 / SXMP extractor for Sonic X Shadow Generations.
#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*dm_extract_progress_fn)(
    void *ctx,
    const char *stage,
    uint64_t done_bytes,
    uint64_t total_bytes,
    uint32_t done_files,
    uint32_t total_files);

typedef void (*dm_extract_file_hash_fn)(
    void *ctx,
    int program_index,
    const char *rel_path,
    uint64_t size,
    const uint8_t sha256[32]);

enum {
    // Stream and decompress all RomFS files in memory without writing RomFS files to disk.
    DM_EXTRACT_VERIFY_ONLY = 1u << 0,
    // Only extract ExeFS and apply SXMP mods (skip RomFS).
    DM_EXTRACT_EXEFS_ONLY  = 1u << 1,
};

typedef int (*dm_extract_want_hash_fn)(void *ctx, int program_index, const char *rel_path);

typedef struct {
    dm_extract_progress_fn progress_cb;
    void *progress_ctx;
    // Optional callback invoked with SHA-256 for sampled/verified files during DM_EXTRACT_VERIFY_ONLY.
    dm_extract_want_hash_fn want_hash_cb;
    dm_extract_file_hash_fn file_hash_cb;
    void *file_hash_ctx;
} dm_extract_callbacks_t;

// Extract both Program 0 (Shadow, 01005ea01c0fc000) and Program 1 (Sonic, 01005ea01c0fc001)
// from an open NSP (PFS0) or XCI (HEAD + HFS0 secure partition, with or without 0x1000 key area) fd, applying SXMP mod patches to ExeFS NSOs and unpacking RomFS.
// Writes <out_dir>/mods + <out_dir>/RomFS (Program 0) and <out_dir>/program1/mods + <out_dir>/program1/RomFS (Program 1).
// Returns 0 on success, -1 on error (with UTF-8 message in err_buf).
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
    size_t err_cap);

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
    size_t err_cap);

#ifdef __cplusplus
}
#endif
