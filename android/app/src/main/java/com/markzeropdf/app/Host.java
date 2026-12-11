package com.markzeropdf.app;

import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import java.lang.ref.WeakReference;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * What MarkZeroPDF's Python side asks of Android (markzero_android.py calls these, on its own threads): print with
 * Android's print dialog, and hand an update to Android's installer. Each is carried out by the activity on screen.
 */
public final class Host {
    private final Context app;
    private static WeakReference<MainActivity> current = new WeakReference<>(null);

    Host(Context context) { app = context.getApplicationContext(); }

    static void attach(MainActivity activity) { current = new WeakReference<>(activity); }

    static void detach(MainActivity activity) {
        if (current.get() == activity) current = new WeakReference<>(null);
    }

    /** printing.host_printer: show Android's print dialog for this PDF of laid-out sheets. */
    public void print(String path, String title, String paper, boolean landscape) {
        MainActivity activity = current.get();
        if (activity == null) throw new IllegalStateException("MarkZeroPDF is not on screen.");
        activity.runOnUiThread(() -> activity.printPdf(path, title, paper, landscape));
    }

    /** updates.host_installer.allowed(): whether Android lets this app install its updates yet. */
    public boolean canInstallPackages() {
        if (Build.VERSION.SDK_INT < 26) return true;      // Android 7 asks with its own "Unknown sources" setting
        PackageManager pm = app.getPackageManager();
        return pm.canRequestPackageInstalls();
    }

    /**
     * updates.host_installer.install(): hand the checked APK to Android's installer. Returns null when it was handed
     * over (or the person is being asked for the permission first), or a sentence saying why not.
     */
    public String installUpdate(String path, String version) {
        MainActivity activity = current.get();
        if (activity == null) return "MarkZeroPDF is not on screen. Open it and tap Update now again.";
        CountDownLatch done = new CountDownLatch(1);
        String[] problem = new String[1];
        activity.runOnUiThread(() -> {
            try { problem[0] = activity.installUpdate(path, version); }
            catch (RuntimeException e) { problem[0] = e.getMessage(); }
            finally { done.countDown(); }
        });
        try {
            if (!done.await(20, TimeUnit.SECONDS)) return "Android's installer did not answer.";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return "Interrupted.";
        }
        return problem[0];
    }
}
