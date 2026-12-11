package com.markzeropdf.app;

import android.net.Uri;
import android.os.Build;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import java.io.IOException;

/**
 * window.MarkZeroAndroid in the web page (web/android.js uses it). Answers only while the WebView shows the app's own
 * service: a sign-in page of another website that opens inside the app cannot reach it.
 */
final class Bridge {
    private final MainActivity activity;

    Bridge(MainActivity activity) { this.activity = activity; }

    private boolean allowed() { return activity.onOwnPage(); }

    /** What the page may want to know about the app: platform, version, the WebView's version. */
    @JavascriptInterface
    public String info() {
        if (!allowed()) return "{}";
        android.content.pm.PackageInfo web = Build.VERSION.SDK_INT >= 26 ? WebView.getCurrentWebViewPackage() : null;
        return "{\"platform\":\"android\",\"version\":" + MainActivity.json(BuildConfig.VERSION_NAME) +
                ",\"versionCode\":" + BuildConfig.VERSION_CODE + ",\"sdk\":" + Build.VERSION.SDK_INT +
                ",\"webview\":" + MainActivity.json(web != null ? web.versionName : "") + "}";
    }

    /** Begin a file the page made (a Blob): returns its id, or 0. The bytes follow with fileChunk, base64. */
    @JavascriptInterface
    public int fileStart(String name, String mime) {
        if (!allowed()) return 0;
        try { return activity.exports().begin(name, mime).id; }
        catch (IOException e) { Log.w(Engine.TAG, "export", e); return 0; }
    }

    @JavascriptInterface
    public boolean fileChunk(int id, String base64) {
        return allowed() && activity.exports().append(id, base64);
    }

    /** The file is complete: save, share or open it (purpose save, share, open, or ask). */
    @JavascriptInterface
    public void fileEnd(int id, String purpose) {
        if (!allowed()) return;
        Exports.Item item = activity.exports().finish(id);
        if (item != null) activity.runOnUiThread(() -> activity.exports().offer(item, purpose));
    }

    @JavascriptInterface
    public void fileCancel(int id) {
        if (allowed()) activity.exports().drop(id);
    }

    /** A download link of the app's own service: fetched by the app (with the token), then offered like a file. */
    @JavascriptInterface
    public boolean download(String url, String name, String purpose) {
        if (!allowed() || !activity.isOwn(Uri.parse(url))) return false;
        activity.downloadFromService(url, name, null, purpose);
        return true;
    }

    /** A link to another website: the person's browser opens it. */
    @JavascriptInterface
    public void openExternal(String url) {
        if (allowed()) activity.runOnUiThread(() -> activity.openOutside(Uri.parse(url)));
    }
}
