package org.nx2a;

import android.app.NativeActivity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.widget.Toast;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import org.json.JSONObject;

/** Optional Java text entry; the ordinary NativeActivity APK remains code-less. */
public class GameActivity extends NativeActivity {
    private static final int REQ_PICK_DRIVER = 2001;
    private static final long MAX_DRIVER_BYTES = 128L * 1024L * 1024L;
    private final GameKeyboard keyboard = new GameKeyboard(this);

    private static native void nativeOnDriverImported(String libPath, String displayName, String error);

    private static String text(byte[] value) {
        return value == null ? "" : new String(value, StandardCharsets.UTF_8);
    }

    /** Launch the other embedded ExecuteProgram in its own Android process.
     * The native host exits after this returns true, so only one game process owns the GPU. */
    public boolean openCompanionProgram(int index) {
        return openCompanionProgram(index, null, -1);
    }

    public boolean openCompanionProgram(final int index, final byte[] launchParam, final int prevIndex) {
        android.util.Log.i("NX2A", "openCompanionProgram enter: index=" + index + " prev=" + prevIndex
                + " paramLen=" + (launchParam != null ? launchParam.length : 0)
                + " uiThread=" + (Looper.myLooper() == Looper.getMainLooper()));
        if (index != 0 && index != 1) return false;
        final boolean[] ok = new boolean[1];
        final CountDownLatch latch = new CountDownLatch(1);
        Runnable task = new Runnable() {
            @Override public void run() {
                try {
                    Intent intent = index == 1
                            ? new Intent(GameActivity.this, ProgramActivity.class)
                            : new Intent(GameActivity.this, GameActivity.class);
                    intent.putExtra("dm_program_id", index);
                    if (prevIndex >= 0) intent.putExtra("dm_prev_program", prevIndex);
                    if (launchParam != null && launchParam.length > 0) {
                        intent.putExtra("dm_launch_param", launchParam);
                    }
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                            | Intent.FLAG_ACTIVITY_CLEAR_TASK
                            | Intent.FLAG_ACTIVITY_NO_ANIMATION);
                    startActivity(intent);
                    overridePendingTransition(0, 0);
                    finish();
                    android.util.Log.i("NX2A", "openCompanionProgram launched target=" + intent.getComponent()
                            + " flags=0x" + Integer.toHexString(intent.getFlags()));
                    ok[0] = true;
                } catch (RuntimeException e) {
                    android.util.Log.e("NX2A", "Could not launch ExecuteProgram " + index, e);
                } finally {
                    latch.countDown();
                }
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            task.run();
        } else {
            runOnUiThread(task);
            try {
                latch.await(2000L, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        android.util.Log.i("NX2A", "openCompanionProgram exit: ok=" + ok[0]);
        return ok[0];
    }

    // Guest callers wait off the UI thread. Ordinary UTF-8, not JNI modified UTF-8.
    public byte[] readKeyboard(byte[] title, byte[] subtitle, byte[] guide, byte[] initial, int min, int max) {
        return keyboard.read(text(title), text(subtitle), text(guide), text(initial), min, max);
    }

    /** Request an explicit display refresh mode on the Android UI thread (needed by LTPO panels). */
    public void setPreferredRefreshRate(final float fps) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                try {
                    android.view.Window win = getWindow();
                    if (win == null) return;
                    android.view.WindowManager.LayoutParams lp = win.getAttributes();
                    android.view.Display disp = getWindowManager() != null ? getWindowManager().getDefaultDisplay() : null;
                    if (disp != null) {
                        android.view.Display.Mode cur = disp.getMode();
                        int cw = cur.getPhysicalWidth(), ch = cur.getPhysicalHeight();
                        int bestId = 0; float bestHz = 0.0f, bestDiff = 1e9f;
                        for (android.view.Display.Mode m : disp.getSupportedModes()) {
                            if (m.getPhysicalWidth() != cw || m.getPhysicalHeight() != ch) continue;
                            float hz = m.getRefreshRate();
                            float target = fps > 0.0f ? fps : 60.0f;
                            float diff = Math.abs(hz - target);
                            if (fps > 65.0f && hz <= fps + 1.5f && hz > bestHz) {
                                bestId = m.getModeId(); bestHz = hz; bestDiff = diff;
                            } else if (fps <= 65.0f && diff < bestDiff) {
                                bestId = m.getModeId(); bestHz = hz; bestDiff = diff;
                            }
                        }
                        if (bestId != 0) lp.preferredDisplayModeId = bestId;
                        lp.preferredRefreshRate = bestHz > 0.0f ? bestHz : (fps > 0.0f ? fps : 0.0f);
                    } else {
                        lp.preferredRefreshRate = fps > 0.0f ? fps : 0.0f;
                    }
                    win.setAttributes(lp);
                } catch (RuntimeException e) {
                    android.util.Log.e("NX2A", "setPreferredRefreshRate failed", e);
                }
            }
        });
    }

    public void openDriverPicker() {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                try {
                    Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                    intent.addCategory(Intent.CATEGORY_OPENABLE);
                    intent.setType("*/*");
                    startActivityForResult(intent, REQ_PICK_DRIVER);
                } catch (ActivityNotFoundException e) {
                    notifyDriverImport("", "", "File picker unavailable", "File picker unavailable");
                } catch (RuntimeException e) {
                    notifyDriverImport("", "", "Could not open file picker", "Could not open file picker");
                }
            }
        });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_PICK_DRIVER) {
            if (resultCode != RESULT_OK || data == null || data.getData() == null) return;
            final Uri uri = data.getData();
            Thread t = new Thread(new Runnable() {
                @Override public void run() {
                    importDriverUri(uri);
                }
            }, "driver-import");
            t.start();
        }
    }

    private void showToast(final String message) {
        runOnUiThread(new Runnable() {
            @Override public void run() {
                Toast.makeText(GameActivity.this, message, Toast.LENGTH_LONG).show();
            }
        });
    }

    private void notifyDriverImport(String libPath, String displayName, String error, String toastMessage) {
        if (toastMessage != null && !toastMessage.isEmpty()) showToast(toastMessage);
        try {
            nativeOnDriverImported(libPath != null ? libPath : "", displayName != null ? displayName : "", error != null ? error : "");
        } catch (UnsatisfiedLinkError ignored) {
        }
    }

    private String queryDisplayName(Uri uri) {
        String name = null;
        Cursor c = null;
        try {
            c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
            if (c != null && c.moveToFirst()) {
                int idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0) name = c.getString(idx);
            }
        } catch (RuntimeException ignored) {
        } finally {
            if (c != null) c.close();
        }
        if (name == null || name.isEmpty()) name = uri.getLastPathSegment();
        if (name == null || name.isEmpty()) return "custom_driver";
        int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'));
        if (slash >= 0 && slash + 1 < name.length()) name = name.substring(slash + 1);
        return name;
    }

    private static boolean isArm64Elf(File f) {
        if (f == null || !f.isFile() || f.length() < 20L) return false;
        byte[] hdr = new byte[20];
        try (FileInputStream in = new FileInputStream(f)) {
            int off = 0;
            while (off < hdr.length) {
                int n = in.read(hdr, off, hdr.length - off);
                if (n < 0) return false;
                off += n;
            }
        } catch (IOException e) {
            return false;
        }
        return hdr[0] == 0x7f && hdr[1] == 'E' && hdr[2] == 'L' && hdr[3] == 'F'
                && hdr[4] == 2 && hdr[5] == 1
                && (hdr[18] & 0xff) == 183 && hdr[19] == 0;
    }

    private static String sanitizeSingleLine(String s) {
        if (s == null) return "";
        return s.replace('\r', ' ').replace('\n', ' ').trim();
    }

    private static String sanitizeId(String name) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < name.length() && sb.length() < 48; i++) {
            char ch = name.charAt(i);
            if ((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9')
                    || ch == '.' || ch == '_' || ch == '-') {
                sb.append(ch);
            } else if (sb.length() > 0 && sb.charAt(sb.length() - 1) != '_') {
                sb.append('_');
            }
        }
        String out = sb.toString().replaceAll("^[._-]+|[._-]+$", "");
        return out.isEmpty() ? "driver" : out;
    }

    private static String safeFileName(String raw) {
        if (raw == null) return null;
        String clean = raw.replace('\\', '/');
        if (clean.contains("..")) return null;
        int slash = clean.lastIndexOf('/');
        String base = slash >= 0 ? clean.substring(slash + 1) : clean;
        if (base.isEmpty() || ".".equals(base) || "..".equals(base)) return null;
        return base.replaceAll("[\\r\\n/\\\\]", "_");
    }

    private static void deleteRecursive(File f) {
        if (f == null || !f.exists()) return;
        if (f.isDirectory()) {
            File[] kids = f.listFiles();
            if (kids != null) {
                for (File k : kids) deleteRecursive(k);
            }
        }
        f.delete();
    }

    private void importDriverUri(Uri uri) {
        File tmpFile = null;
        File stageDir = null;
        try {
            String origName = queryDisplayName(uri);
            tmpFile = File.createTempFile("drv_", ".bin", getCacheDir());
            long totalCopied = 0L;
            byte[] buf = new byte[65536];
            try (InputStream in = getContentResolver().openInputStream(uri);
                 FileOutputStream out = new FileOutputStream(tmpFile)) {
                if (in == null) throw new IOException("Cannot open selected file");
                int n;
                while ((n = in.read(buf)) >= 0) {
                    totalCopied += n;
                    if (totalCopied > MAX_DRIVER_BYTES) throw new IOException("Driver file exceeds 128 MB limit");
                    out.write(buf, 0, n);
                }
            }
            if (tmpFile.length() < 20L) throw new IOException("Selected file is empty or too small");

            byte[] magic = new byte[4];
            try (FileInputStream fin = new FileInputStream(tmpFile)) {
                if (fin.read(magic) != 4) throw new IOException("Cannot read file header");
            }
            boolean isZip = (magic[0] == 'P' && magic[1] == 'K' && magic[2] == 3 && magic[3] == 4)
                    || origName.toLowerCase(Locale.US).endsWith(".zip");

            File driversRoot = new File(getFilesDir(), "drivers");
            if (!driversRoot.exists() && !driversRoot.mkdirs()) {
                throw new IOException("Cannot create drivers directory");
            }
            stageDir = new File(driversRoot, ".tmp_" + System.currentTimeMillis());
            if (!stageDir.mkdirs()) throw new IOException("Cannot create staging directory");

            String metaName = "";
            String metaLib = "";
            String mainLib = null;
            List<String> extractedSos = new ArrayList<>();

            if (isZip) {
                long totalUnpacked = 0L;
                try (ZipInputStream zis = new ZipInputStream(new FileInputStream(tmpFile))) {
                    ZipEntry ze;
                    while ((ze = zis.getNextEntry()) != null) {
                        if (ze.isDirectory()) {
                            zis.closeEntry();
                            continue;
                        }
                        String base = safeFileName(ze.getName());
                        if (base == null) {
                            zis.closeEntry();
                            continue;
                        }
                        String lower = base.toLowerCase(Locale.US);
                        if ("meta.json".equals(lower)) {
                            ByteArrayOutputStream baos = new ByteArrayOutputStream();
                            int n;
                            while ((n = zis.read(buf)) >= 0) {
                                if (baos.size() + n > 65536) break;
                                baos.write(buf, 0, n);
                            }
                            try {
                                JSONObject obj = new JSONObject(new String(baos.toByteArray(), StandardCharsets.UTF_8));
                                metaName = sanitizeSingleLine(obj.optString("name", ""));
                                metaLib = safeFileName(obj.optString("libraryName", ""));
                            } catch (Exception ignored) {
                            }
                        } else if (lower.endsWith(".so")) {
                            File outSo = new File(stageDir, base);
                            try (FileOutputStream fos = new FileOutputStream(outSo)) {
                                int n;
                                while ((n = zis.read(buf)) >= 0) {
                                    totalUnpacked += n;
                                    if (totalUnpacked > MAX_DRIVER_BYTES * 2L) throw new IOException("ZIP contents too large");
                                    fos.write(buf, 0, n);
                                }
                            }
                            extractedSos.add(base);
                        }
                        zis.closeEntry();
                    }
                }
                if (metaLib != null && !metaLib.isEmpty()) {
                    for (String so : extractedSos) {
                        if (so.equals(metaLib)) {
                            mainLib = so;
                            break;
                        }
                    }
                }
                if (mainLib == null) {
                    for (String so : extractedSos) {
                        String l = so.toLowerCase(Locale.US);
                        if (l.contains("vulkan") || l.contains("freedreno") || l.contains("adreno")) {
                            mainLib = so;
                            break;
                        }
                    }
                }
                if (mainLib == null && !extractedSos.isEmpty()) mainLib = extractedSos.get(0);
                if (mainLib == null || !isArm64Elf(new File(stageDir, mainLib))) {
                    throw new IOException("No valid ARM64 Vulkan .so found in ZIP");
                }
            } else {
                if (!isArm64Elf(tmpFile)) {
                    throw new IOException("Not a valid ARM64 .so driver");
                }
                String base = safeFileName(origName);
                if (base == null) base = "libvulkan_custom.so";
                if (!base.toLowerCase(Locale.US).endsWith(".so")) base = base + ".so";
                File outSo = new File(stageDir, base);
                try (FileInputStream fin = new FileInputStream(tmpFile);
                     FileOutputStream fos = new FileOutputStream(outSo)) {
                    int n;
                    while ((n = fin.read(buf)) >= 0) fos.write(buf, 0, n);
                }
                mainLib = base;
            }

            String displayName = metaName;
            if (displayName.isEmpty()) {
                displayName = sanitizeSingleLine(origName);
                if (displayName.toLowerCase(Locale.US).endsWith(".zip") || displayName.toLowerCase(Locale.US).endsWith(".so")) {
                    int dot = displayName.lastIndexOf('.');
                    if (dot > 0) displayName = displayName.substring(0, dot);
                }
            }
            if (displayName.isEmpty()) displayName = mainLib;

            try (FileOutputStream infoOut = new FileOutputStream(new File(stageDir, "driver.info"))) {
                String info = "name=" + displayName + "\nlib=" + mainLib + "\n";
                infoOut.write(info.getBytes(StandardCharsets.UTF_8));
            }

            String safeId = sanitizeId(displayName);
            File finalDir = new File(driversRoot, safeId);
            deleteRecursive(finalDir);
            if (!stageDir.renameTo(finalDir)) {
                throw new IOException("Could not finalize driver directory");
            }
            stageDir = null;

            String libPath = new File(finalDir, mainLib).getAbsolutePath();
            notifyDriverImport(libPath, displayName, "", "Driver imported: " + displayName + " (restart to apply)");
        } catch (Exception e) {
            String msg = e.getMessage() != null && !e.getMessage().isEmpty() ? e.getMessage() : "Driver import failed";
            android.util.Log.e("NX2A", "Driver import failed", e);
            notifyDriverImport("", "", msg, "Import failed: " + msg);
        } finally {
            if (tmpFile != null) tmpFile.delete();
            if (stageDir != null) deleteRecursive(stageDir);
        }
    }

    @Override protected void onResume() { super.onResume(); keyboard.pause(false); }
    @Override protected void onPause() { keyboard.pause(true); super.onPause(); }
    @Override protected void onDestroy() { keyboard.pause(true); super.onDestroy(); }
}
