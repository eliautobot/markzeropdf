package com.markzeropdf.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.util.Base64;
import android.util.Log;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Files that leave the app: Save PDF, the Excel comment register, measurements, extracted pages, print PDFs and other
 * downloads. Each is first written to the app's cache (exports/<id>/<name>), then saved where the person chooses with
 * Android's own "Save to" screen (ACTION_CREATE_DOCUMENT), shared with the share sheet, or opened in another app.
 * No storage permission is needed for any of these. The web page learns how each one ended.
 */
final class Exports {
    static final int REQUEST_CREATE = 0x4d01;
    private final MainActivity activity;
    private final Map<Integer, Item> items = new HashMap<>();
    private int next = 1;
    private Item waiting;

    static final class Item {
        final int id; final File file; final String mime; final String name; OutputStream out;
        Item(int id, File file, String mime, String name) { this.id = id; this.file = file; this.mime = mime; this.name = name; }
    }

    Exports(MainActivity activity) {
        this.activity = activity;
        tidy();
    }

    /** Old exports go: a share target has had a day to read its copy. */
    private void tidy() {
        File root = FilesProvider.folder(activity, "exports");
        File[] old = root.listFiles();
        if (old == null) return;
        long now = System.currentTimeMillis();
        for (File f : old) if (now - f.lastModified() > 24 * 3600 * 1000L) Engine.deleteTree(f);
    }

    static String safeName(String name, String mime) {
        String clean = name == null ? "" : name.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").trim();
        if (clean.isEmpty() || clean.equals(".") || clean.equals("..")) clean = "MarkZeroPDF";
        if (clean.length() > 150) clean = clean.substring(0, 150);
        if (!clean.contains(".")) {
            if ("application/pdf".equals(mime)) clean += ".pdf";
            else if (mime != null && mime.contains("spreadsheetml")) clean += ".xlsx";
        }
        return clean;
    }

    static String mimeFor(String name, String given) {
        if (given != null && !given.isEmpty() && !given.equals("application/octet-stream")) return given.split(";")[0].trim();
        return FilesProvider.typeOf(name);
    }

    synchronized Item begin(String name, String mime) throws IOException {
        int id = next++;
        String type = mimeFor(name, mime);
        String clean = safeName(name, type);
        File folder = new File(FilesProvider.folder(activity, "exports"), String.valueOf(id) + "-" + System.nanoTime());
        if (!folder.mkdirs()) throw new IOException("no room for " + clean);
        Item item = new Item(id, new File(folder, clean), type, clean);
        item.out = new FileOutputStream(item.file);
        items.put(id, item);
        return item;
    }

    synchronized boolean append(int id, String base64) {
        Item item = items.get(id);
        if (item == null || item.out == null) return false;
        try {
            item.out.write(Base64.decode(base64, Base64.DEFAULT));
            return true;
        } catch (IOException | IllegalArgumentException e) {
            Log.w(Engine.TAG, "export " + id + " failed", e);
            return false;
        }
    }

    synchronized Item finish(int id) {
        Item item = items.get(id);
        if (item == null) return null;
        try { if (item.out != null) item.out.close(); } catch (IOException ignored) { }
        item.out = null;
        return item;
    }

    synchronized void drop(int id) {
        Item item = finish(id);
        items.remove(id);
        if (item != null) Engine.deleteTree(item.file.getParentFile());
    }

    /** A file of the app's own service (a download link), fetched with the access token. Never on the main thread. */
    Item fetch(String url, String name, String mime) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestProperty(Engine.TOKEN_HEADER, Engine.get().token);
        c.setConnectTimeout(5000);
        c.setReadTimeout(180000);
        try {
            int status = c.getResponseCode();
            if (status != 200) throw new IOException("the service answered " + status);
            String disposition = c.getHeaderField("Content-Disposition");
            String suggested = name;
            if ((suggested == null || suggested.isEmpty()) && disposition != null) {
                int at = disposition.indexOf("filename*=UTF-8''");
                if (at >= 0) suggested = Uri.decode(disposition.substring(at + 17).split(";")[0].trim());
            }
            if (suggested == null || suggested.isEmpty()) suggested = Uri.parse(url).getLastPathSegment();
            Item item = begin(suggested, mime != null && !mime.isEmpty() ? mime : c.getContentType());
            try (InputStream in = c.getInputStream()) {
                byte[] buffer = new byte[1 << 16];
                for (int n; (n = in.read(buffer)) > 0; ) item.out.write(buffer, 0, n);
            }
            finish(item.id);
            return item;
        } finally {
            c.disconnect();
        }
    }

    /**
     * Ask what to do with a finished file: purpose "save" goes straight to Android's Save screen, "share" to the share
     * sheet, "open" to another app; anything else asks.
     */
    void offer(Item item, String purpose) {
        if ("save".equals(purpose)) { save(item); return; }
        if ("share".equals(purpose)) { share(item); return; }
        if ("open".equals(purpose)) { open(item); return; }
        List<String> labels = new ArrayList<>();
        List<Runnable> actions = new ArrayList<>();
        labels.add(activity.getString(R.string.save_to_device)); actions.add(() -> save(item));
        labels.add(activity.getString(R.string.share)); actions.add(() -> share(item));
        if (item.mime.equals("application/pdf") || item.mime.contains("spreadsheet") || item.mime.startsWith("image/") || item.mime.startsWith("text/")) {
            labels.add(activity.getString(R.string.open_with)); actions.add(() -> open(item));
        }
        new AlertDialog.Builder(activity)
                .setTitle(item.name)
                .setItems(labels.toArray(new String[0]), (d, which) -> actions.get(which).run())
                .setNegativeButton(R.string.cancel, (d, w) -> done(item, "cancelled"))
                .setOnCancelListener(d -> done(item, "cancelled"))
                .show();
    }

    private void save(Item item) {
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType(item.mime)
                .putExtra(Intent.EXTRA_TITLE, item.name);
        try {
            waiting = item;
            activity.startActivityForResult(intent, REQUEST_CREATE);
        } catch (ActivityNotFoundException e) {
            waiting = null;
            share(item);           // a device without a document picker can still share the file
        }
    }

    /** Android's Save screen came back: copy the file there, or say it was not saved. */
    void saved(int resultCode, Intent data) {
        Item item = waiting;
        waiting = null;
        if (item == null) return;
        Uri target = data != null ? data.getData() : null;
        if (resultCode != Activity.RESULT_OK || target == null) { done(item, "cancelled"); return; }
        new Thread(() -> {
            String outcome = "saved";
            try (InputStream in = new FileInputStream(item.file); OutputStream out = activity.getContentResolver().openOutputStream(target, "wt")) {
                if (out == null) throw new IOException("the place chosen cannot be written");
                byte[] buffer = new byte[1 << 16];
                for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
            } catch (IOException | SecurityException e) {
                Log.w(Engine.TAG, "save failed", e);
                outcome = "failed";
            }
            String result = outcome;
            activity.runOnUiThread(() -> {
                Toast.makeText(activity, activity.getString("saved".equals(result) ? R.string.saved : R.string.not_saved, item.name), Toast.LENGTH_SHORT).show();
                done(item, result);
            });
        }, "markzeropdf-save").start();
    }

    private void share(Item item) {
        try {
            Uri uri = FilesProvider.uriFor(activity, item.file);
            Intent send = new Intent(Intent.ACTION_SEND)
                    .setType(item.mime)
                    .putExtra(Intent.EXTRA_STREAM, uri)
                    .putExtra(Intent.EXTRA_TITLE, item.name)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            send.setClipData(ClipData.newRawUri(item.name, uri));
            activity.startActivity(Intent.createChooser(send, item.name));
            done(item, "shared");
        } catch (IOException | ActivityNotFoundException e) {
            Toast.makeText(activity, R.string.no_app, Toast.LENGTH_SHORT).show();
            done(item, "failed");
        }
    }

    private void open(Item item) {
        try {
            Uri uri = FilesProvider.uriFor(activity, item.file);
            Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, item.mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            activity.startActivity(Intent.createChooser(view, item.name));
            done(item, "opened");
        } catch (IOException | ActivityNotFoundException e) {
            Toast.makeText(activity, R.string.no_app, Toast.LENGTH_SHORT).show();
            done(item, "failed");
        }
    }

    private void done(Item item, String outcome) {
        synchronized (this) { items.remove(item.id); }
        activity.tellPage("markzero-android-file", "{\"id\":" + item.id + ",\"outcome\":\"" + outcome + "\",\"name\":" + MainActivity.json(item.name) + "}");
    }

    static String lower(String s) { return s == null ? "" : s.toLowerCase(Locale.ROOT); }

    /** Bytes of a finished file, for tests and small things. */
    static byte[] read(File f) throws IOException {
        try (InputStream in = new FileInputStream(f)) {
            byte[] all = new byte[(int) f.length()];
            int at = 0;
            for (int n; at < all.length && (n = in.read(all, at, all.length - at)) > 0; ) at += n;
            return all;
        }
    }
}
