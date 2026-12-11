package com.markzeropdf.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Base64;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Locale;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * MarkZeroPDF's service, run by Python in this process. One per process: Android may end the process while the app is
 * in the background, and the next start makes a new one.
 *
 * The port is chosen at random the first time and kept, because the web page's own storage (the layout, the update
 * notice, the sign-in cookie) belongs to the address; a new port is taken only when another app holds the old one. The
 * access token is new for every process, and only this app's WebView gets it (as a cookie).
 */
final class Engine {
    static final String TAG = "MarkZeroPDF";
    static final String TOKEN_COOKIE = "markzeropdf_token";
    static final String TOKEN_HEADER = "X-MarkZero-Token";
    private static Engine instance;

    final String token;
    private volatile int port;
    private volatile String error;
    private volatile boolean started;
    long startMillis;

    private Engine() {
        byte[] secret = new byte[32];
        new SecureRandom().nextBytes(secret);
        token = Base64.encodeToString(secret, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    static synchronized Engine get() {
        if (instance == null) instance = new Engine();
        return instance;
    }

    String url() { return "http://127.0.0.1:" + port; }
    int port() { return port; }
    String error() { return error; }
    boolean started() { return started; }

    /** Start Python and the service; blocks. Safe to call again: a running service is kept. */
    synchronized void start(Context context, Host host) throws Exception {
        if (started && healthy()) return;
        Context app = context.getApplicationContext();
        long t0 = SystemClock.elapsedRealtime();
        if (!Python.isStarted()) Python.start(new AndroidPlatform(app));
        long python = SystemClock.elapsedRealtime() - t0;
        File program = unpackProgram(app);
        SharedPreferences prefs = app.getSharedPreferences("engine", Context.MODE_PRIVATE);
        int wanted = prefs.getInt("port", 0);
        if (wanted == 0) wanted = 20000 + new SecureRandom().nextInt(40000);
        PyObject module = Python.getInstance().getModule("markzero_android");
        if (started) module.callAttr("stop");
        try {
            port = module.callAttr("start", program.getAbsolutePath(), new File(app.getFilesDir(), "workspace").getAbsolutePath(),
                    new File(app.getCacheDir(), "python").getAbsolutePath(), wanted, token, userName(app), defaultPaper(),
                    host, "intent://signed-in#Intent;scheme=markzeropdf;package=" + app.getPackageName() + ";end",
                    BuildConfig.TEST_UPDATE_API).toInt();
        } catch (Exception e) {
            error = e.getMessage();
            throw e;
        }
        prefs.edit().putInt("port", port).apply();
        started = true;
        error = null;
        startMillis = SystemClock.elapsedRealtime() - t0;
        Log.i(TAG, "service ready on port " + port + " in " + startMillis + " ms (Python " + python + " ms)");
    }

    /** Whether the service answers, with the token. Never on the main thread. */
    boolean healthy() {
        if (port == 0) return false;
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url() + "/health").openConnection();
            c.setConnectTimeout(1500);
            c.setReadTimeout(3000);
            c.setRequestProperty(TOKEN_HEADER, token);
            return c.getResponseCode() == 200;
        } catch (IOException e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** Open a PDF file (a copy of what another app handed over) in the service; returns the review that shows it. */
    String openPdf(File file, String name) {
        return Python.getInstance().getModule("markzero_android").callAttr("open_pdf", file.getAbsolutePath(), name).toString();
    }

    void installerReturned(boolean installed, String message) {
        if (!Python.isStarted()) return;
        Python.getInstance().getModule("markzero_android").callAttr("installer_returned", installed, message);
    }

    /**
     * The program (qc.py, web/...) from assets/markzero.zip, unpacked into the app's files when this build's bundle
     * differs from the one unpacked before. The new copy is complete before it replaces the old one.
     */
    private static File unpackProgram(Context app) throws IOException {
        File program = new File(app.getFilesDir(), "program");
        String stamp = readAsset(app, "markzero.zip.sha256").trim();
        File mark = new File(program, ".bundle-stamp");
        if (mark.isFile() && stamp.equals(readFile(mark).trim())) return program;
        long t0 = SystemClock.elapsedRealtime();
        File fresh = new File(app.getFilesDir(), "program.new");
        deleteTree(fresh);
        String root = fresh.getCanonicalPath() + File.separator;
        try (ZipInputStream zip = new ZipInputStream(app.getAssets().open("markzero.zip"))) {
            byte[] buffer = new byte[1 << 16];
            for (ZipEntry entry; (entry = zip.getNextEntry()) != null; ) {
                File target = new File(fresh, entry.getName());
                if (!target.getCanonicalPath().startsWith(root)) throw new IOException("bad name in bundle: " + entry.getName());
                if (entry.isDirectory()) { target.mkdirs(); continue; }
                target.getParentFile().mkdirs();
                try (OutputStream out = new FileOutputStream(target)) {
                    for (int n; (n = zip.read(buffer)) > 0; ) out.write(buffer, 0, n);
                }
            }
        }
        try (OutputStream out = new FileOutputStream(new File(fresh, ".bundle-stamp"))) {
            out.write(stamp.getBytes(StandardCharsets.UTF_8));
        }
        File old = new File(app.getFilesDir(), "program.old");
        deleteTree(old);
        if (program.exists() && !program.renameTo(old)) throw new IOException("could not move the old program aside");
        if (!fresh.renameTo(program)) throw new IOException("could not put the program in place");
        deleteTree(old);
        Log.i(TAG, "program " + stamp + " unpacked in " + (SystemClock.elapsedRealtime() - t0) + " ms");
        return program;
    }

    private static String readAsset(Context app, String name) throws IOException {
        try (InputStream in = app.getAssets().open(name)) { return read(in); }
    }

    private static String readFile(File f) throws IOException {
        try (InputStream in = new java.io.FileInputStream(f)) { return read(in); }
    }

    private static String read(InputStream in) throws IOException {
        StringBuilder s = new StringBuilder();
        try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            for (String line; (line = r.readLine()) != null; ) s.append(line).append('\n');
        }
        return s.toString();
    }

    static void deleteTree(File f) {
        if (f == null || !f.exists()) return;
        File[] children = f.listFiles();
        if (children != null) for (File c : children) deleteTree(c);
        //noinspection ResultOfMethodCallIgnored
        f.delete();
    }

    /** The device's name, as the person named it (Settings, About), for the activity log until they set their own. */
    private static String userName(Context app) {
        String name = null;
        if (Build.VERSION.SDK_INT >= 25) name = Settings.Global.getString(app.getContentResolver(), Settings.Global.DEVICE_NAME);
        if (name == null || name.trim().isEmpty()) name = Build.MODEL;
        return name == null || name.trim().isEmpty() ? "Reviewer" : name.trim();
    }

    /** The paper the print dialog starts with: Letter where it is the usual paper, A4 elsewhere. */
    private static String defaultPaper() {
        String country = Locale.getDefault().getCountry();
        switch (country) {
            case "US": case "CA": case "MX": case "PH": case "CL": case "CO": case "VE": case "PR": return "Letter";
            default: return "A4";
        }
    }
}
