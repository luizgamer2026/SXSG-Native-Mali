package org.nx2a;

import android.content.res.AssetManager;

public final class NspExtractor {
    static {
        System.loadLibrary("dmhost");
    }

    public interface Progress {
        void onProgress(String stage, long doneBytes, long totalBytes, int doneFiles, int totalFiles);
    }

    public static native String nativeExtract(
            int nspFd,
            byte[] keysBytes,
            AssetManager assets,
            String outDir,
            Progress callback);

    private NspExtractor() {}
}
