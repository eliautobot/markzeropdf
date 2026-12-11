package com.markzeropdf.app;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.Configuration;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.ConsoleMessage;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;

/**
 * The MarkZeroPDF app: one WebView that shows MarkZeroPDF's web UI, served by the service that Engine runs in this
 * process. This class connects the page to Android: files in and out, printing, the microphone, links, sign-in pages,
 * the Back button, updates, and what happens when Android ends the process in the background.
 */
public class MainActivity extends Activity {
    private static final int REQUEST_FILES = 0x4d02;
    private static final int REQUEST_MIC = 0x4d03;
    private static final String TAG = Engine.TAG;

    private FrameLayout root;
    private WebView web;
    private View splash;
    private TextView splashText;
    private Button retry;
    private final Engine engine = Engine.get();
    private Host host;
    private Exports exports;
    private final Handler main = new Handler(Looper.getMainLooper());

    private volatile boolean ownPage;          // the WebView shows the app's own service (see Bridge)
    private boolean loaded;                    // the service's page was loaded into the WebView
    private String startPath = "/";
    private Uri incoming;                      // a PDF handed over by another app, opened once the service runs
    private ValueCallback<Uri[]> fileCallback;
    private PermissionRequest micRequest;
    private String[] pendingInstall;           // {path, version} waiting for "Install unknown apps"
    private boolean installerOpen;             // Android's installer was shown and we are back: it did not update
    private boolean reloadOnResume;
    private long createdAt;

    // ---- lifecycle -------------------------------------------------------------------------------------------------

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        createdAt = SystemClock.elapsedRealtime();
        host = new Host(this);
        Host.attach(this);
        exports = new Exports(this);
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.window));
        web = newWebView();
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        splash = newSplash();
        root.addView(splash, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        fitInsets();
        clearCacheAfterUpdate();
        if (state != null) {
            String path = state.getString("path");
            if (path != null && path.startsWith("/") && !path.startsWith("//")) startPath = path;
        }
        accept(getIntent());
        startService();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        String url = web != null ? web.getUrl() : null;
        if (url != null && isOwn(Uri.parse(url))) {
            Uri u = Uri.parse(url);
            out.putString("path", u.getEncodedPath() + (u.getEncodedQuery() != null ? "?" + u.getEncodedQuery() : ""));
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        accept(intent);
        if (engine.started()) openIncoming();
    }

    @Override
    protected void onResume() {
        super.onResume();
        Host.attach(this);
        if (pendingInstall != null && host.canInstallPackages()) {
            String[] job = pendingInstall;
            pendingInstall = null;
            String problem = launchInstaller(job[0]);
            if (problem != null) installerReturned(problem);
        } else if (pendingInstall != null) {
            pendingInstall = null;
            installerReturned(getString(R.string.install_not_allowed));
        } else if (installerOpen) {
            // Back from Android's installer and still the old version: the person cancelled, or it failed.
            installerOpen = false;
            installerReturned("");
        }
        if (reloadOnResume && loaded) { reloadOnResume = false; web.reload(); }
        // Android may have ended the service's thread, or the whole process while the app was away. Check it.
        if (loaded && SystemClock.elapsedRealtime() - createdAt > 2000) {
            new Thread(() -> {
                if (!engine.healthy()) main.post(() -> startService());
            }, "markzeropdf-check").start();
        }
    }

    @Override
    protected void onDestroy() {
        Host.detach(this);
        if (web != null) { root.removeView(web); web.destroy(); web = null; }
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (web == null || !loaded) { super.onBackPressed(); return; }
        // The page first: a dialog or a drawer closes. Then the WebView's own history, then Android's Back.
        web.evaluateJavascript("(function(){try{return !!(window.markzeroBack&&window.markzeroBack())}catch(e){return false}})()", handled -> {
            if ("true".equals(handled)) return;
            if (web != null && web.canGoBack()) web.goBack();
            else moveTaskToBack(true);
        });
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        // The page lays itself out for the new size; nothing is restarted when the phone turns.
    }

    // ---- the service -----------------------------------------------------------------------------------------------

    private void startService() {
        showSplash(getString(R.string.starting), false);
        new Thread(() -> {
            try {
                engine.start(this, host);
                main.post(this::serviceReady);
            } catch (Exception e) {
                Log.e(TAG, "the service did not start", e);
                main.post(() -> showSplash(getString(R.string.start_failed) + "\n\n" + e.getMessage(), true));
            }
        }, "markzeropdf-start").start();
    }

    private void serviceReady() {
        if (web == null) return;
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        // Only this WebView holds the access token: a cookie for the service's address, sent with every request.
        cookies.setCookie(engine.url(), Engine.TOKEN_COOKIE + "=" + engine.token + "; Path=/; HttpOnly; SameSite=Lax");
        cookies.flush();
        boolean first = !loaded;
        loaded = true;
        if (incoming != null) openIncoming();
        else web.loadUrl(engine.url() + (first ? startPath : currentPath()));
        Log.i(TAG, "STARTUP_MS " + (SystemClock.elapsedRealtime() - createdAt) + " (service " + engine.startMillis + ")");
    }

    private String currentPath() {
        String url = web != null ? web.getUrl() : null;
        if (url == null || !url.startsWith("http://127.0.0.1:")) return "/";
        Uri u = Uri.parse(url);
        return u.getEncodedPath() + (u.getEncodedQuery() != null ? "?" + u.getEncodedQuery() : "");
    }

    boolean isOwn(Uri u) {
        return u != null && "http".equals(u.getScheme()) && "127.0.0.1".equals(u.getHost()) && u.getPort() == engine.port() && engine.port() != 0;
    }

    boolean onOwnPage() { return ownPage; }

    Exports exports() { return exports; }

    // ---- the WebView -----------------------------------------------------------------------------------------------

    @SuppressLint("SetJavaScriptEnabled")
    private WebView newWebView() {
        WebView view = new WebView(this);
        WebSettings s = view.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);     // the assistant reads replies aloud after you spoke to it
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setGeolocationEnabled(false);
        s.setSupportMultipleWindows(true);                // links that open a new window arrive in onCreateWindow
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setSupportZoom(false);                          // the sheet zooms itself (pinch); the page does not
        s.setBuiltInZoomControls(false);
        s.setUserAgentString(s.getUserAgentString() + " MarkZeroPDF-Android/" + BuildConfig.VERSION_NAME);
        view.setOverScrollMode(View.OVER_SCROLL_NEVER);
        view.addJavascriptInterface(new Bridge(this), "MarkZeroAndroid");
        view.setWebViewClient(new Client());
        view.setWebChromeClient(new Chrome());
        view.setDownloadListener((url, agent, disposition, mime, length) -> {
            Uri u = Uri.parse(url);
            if (isOwn(u)) downloadFromService(url, URLUtil.guessFileName(url, disposition, mime), mime, "ask");
            else if ("https".equals(u.getScheme())) openOutside(u);
        });
        return view;
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri u = request.getUrl();
            if (isOwn(u)) return false;
            String scheme = u.getScheme() == null ? "" : u.getScheme();
            if (scheme.equals("https") && isSignIn(u) && request.isForMainFrame()) {
                // ChatGPT's sign-in: in the person's browser (Custom Tab), where their passwords and Google sign-in work.
                // OpenAI sends the browser back to the service, which accepts the answer to this one sign-in and links
                // back to the app (markzeropdf://signed-in). With no browser at all, the page opens here instead.
                if (openSignIn(u)) return true;
                return false;
            }
            if (!ownPage && scheme.equals("https") && isSignIn(Uri.parse(view.getUrl() == null ? "" : view.getUrl()))) {
                return false;                                 // a sign-in that runs inside the app moves between its pages
            }
            openOutside(u);
            return true;
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            ownPage = isOwn(Uri.parse(url));
        }

        @Override
        public void doUpdateVisitedHistory(WebView view, String url, boolean reload) {
            ownPage = isOwn(Uri.parse(url));
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (isOwn(Uri.parse(url))) hideSplash();
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            // The page of the service does not load at all: the service has gone. Start it again and reload.
            if (request.isForMainFrame() && isOwn(request.getUrl())) {
                Log.w(TAG, "page failed: " + error.getDescription());
                startService();
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (request.isForMainFrame() && isOwn(request.getUrl()) && response.getStatusCode() == 401) {
                Log.w(TAG, "401: giving the WebView the token again");
                serviceReady();
            }
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // The WebView's renderer was ended (memory). Make a new WebView and show the page again.
            Log.w(TAG, "WebView renderer gone; recreating");
            String path = currentPath();
            root.removeView(view);
            view.destroy();
            web = newWebView();
            root.addView(web, 0, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            startPath = path;
            loaded = false;
            startService();
            return true;
        }
    }

    private final class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (fileCallback != null) fileCallback.onReceiveValue(null);
            fileCallback = callback;
            List<String> types = new ArrayList<>();
            for (String t : params.getAcceptTypes()) {
                for (String one : t.split(",")) {
                    String v = one.trim().toLowerCase(Locale.ROOT);
                    if (v.isEmpty()) continue;
                    if (v.equals(".pdf")) v = "application/pdf";
                    else if (v.equals(".png")) v = "image/png";
                    else if (v.equals(".jpg") || v.equals(".jpeg")) v = "image/jpeg";
                    else if (v.equals(".xlsx")) v = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
                    else if (v.equals(".csv")) v = "text/csv";
                    else if (v.equals(".json")) v = "application/json";
                    else if (v.startsWith(".")) continue;
                    if (!types.contains(v)) types.add(v);
                }
            }
            Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE);
            pick.setType(types.size() == 1 ? types.get(0) : "*/*");
            if (types.size() > 1) pick.putExtra(Intent.EXTRA_MIME_TYPES, types.toArray(new String[0]));
            if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
            try {
                startActivityForResult(pick, REQUEST_FILES);
            } catch (ActivityNotFoundException e) {
                Intent get = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType(pick.getType());
                try { startActivityForResult(get, REQUEST_FILES); }
                catch (ActivityNotFoundException again) { fileCallback = null; return false; }
            }
            return true;
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            boolean ours = isOwn(request.getOrigin());
            boolean audio = false;
            for (String r : request.getResources()) if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)) audio = true;
            if (!ours || !audio) { request.deny(); return; }
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            } else {
                if (micRequest != null) micRequest.deny();
                micRequest = request;
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQUEST_MIC);
            }
        }

        @Override
        public void onPermissionRequestCanceled(PermissionRequest request) {
            if (micRequest == request) micRequest = null;
        }

        @Override
        public boolean onCreateWindow(WebView view, boolean dialog, boolean gesture, Message result) {
            // A link that opens a new window: this app has one window, so decide by where the link goes.
            WebView probe = new WebView(MainActivity.this);
            probe.setWebViewClient(new WebViewClient() {
                boolean done;
                private void go(Uri u) {
                    if (done) return;
                    done = true;
                    newWindow(u);
                    main.post(probe::destroy);
                }
                @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) { go(r.getUrl()); return true; }
                @Override public void onPageStarted(WebView v, String url, Bitmap icon) { go(Uri.parse(url)); v.stopLoading(); }
            });
            ((WebView.WebViewTransport) result.obj).setWebView(probe);
            result.sendToTarget();
            return true;
        }

        @Override
        public boolean onConsoleMessage(ConsoleMessage m) {
            if (BuildConfig.DEBUG) Log.i(TAG + "-JS", m.messageLevel() + " " + m.sourceId() + ":" + m.lineNumber() + " " + m.message());
            return true;
        }
    }

    /** A new window: a file of the service opens in another app (or is saved), a page of the service shows in a
     *  window over the app, anything else opens in the browser. */
    private void newWindow(Uri u) {
        if (!isOwn(u)) { openOutside(u); return; }
        String path = u.getPath() == null ? "" : u.getPath();
        if (path.startsWith("/file/") || path.startsWith("/export/") || path.startsWith("/markup-pdf/") || path.startsWith("/pages-pdf/")) {
            downloadFromService(u.toString(), null, null, path.startsWith("/file/") ? "open" : "ask");
        } else {
            showPage(u.toString());
        }
    }

    /** A page of the service (the guide, the API schema) in a window of its own over the app; Back closes it. */
    @SuppressLint("SetJavaScriptEnabled")
    private void showPage(String url) {
        Dialog dialog = new Dialog(this, android.R.style.Theme_Material_Light_NoActionBar);
        WebView page = new WebView(this);
        page.getSettings().setJavaScriptEnabled(false);
        page.getSettings().setAllowFileAccess(false);
        page.getSettings().setAllowContentAccess(false);
        page.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                if (isOwn(r.getUrl())) return false;
                openOutside(r.getUrl());
                return true;
            }
        });
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        Button close = new Button(this);
        close.setText("Close");
        close.setOnClickListener(v -> dialog.dismiss());
        box.addView(close, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        box.addView(page, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        box.setFitsSystemWindows(true);
        dialog.setContentView(box);
        dialog.setOnDismissListener(d -> page.destroy());
        dialog.show();
        page.loadUrl(url);
    }

    /** A download of the service: fetched by the app (it has the token), then saved, shared or opened. */
    void downloadFromService(String url, String name, String mime, String purpose) {
        new Thread(() -> {
            try {
                Exports.Item item = exports.fetch(url, name, mime);
                main.post(() -> exports.offer(item, purpose));
            } catch (IOException e) {
                Log.w(TAG, "download failed", e);
                main.post(() -> Toast.makeText(this, getString(R.string.open_failed, name == null ? "The file" : name, e.getMessage()), Toast.LENGTH_LONG).show());
            }
        }, "markzeropdf-download").start();
    }

    /** Tell the page something happened, as a DOM event with JSON detail. */
    void tellPage(String event, String detailJson) {
        if (web == null) return;
        web.evaluateJavascript("window.dispatchEvent(new CustomEvent(" + json(event) + ",{detail:" + detailJson + "}))", null);
    }

    static String json(String s) {
        if (s == null) return "null";
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20 || c == 0x2028 || c == 0x2029) b.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    // ---- links and sign-in pages -----------------------------------------------------------------------------------

    static boolean isSignIn(Uri u) {
        String h = u.getHost() == null ? "" : u.getHost().toLowerCase(Locale.ROOT);
        return h.equals("auth.openai.com") || h.endsWith(".auth.openai.com");
    }

    /** ChatGPT's sign-in page in a Custom Tab of the person's browser. False when this device has no browser. */
    private boolean openSignIn(Uri u) {
        Intent tab = new Intent(Intent.ACTION_VIEW, u);
        Bundle extras = new Bundle();
        extras.putBinder("android.support.customtabs.extra.SESSION", null);     // the Custom Tabs protocol, no library
        tab.putExtras(extras);
        tab.putExtra("android.support.customtabs.extra.TOOLBAR_COLOR", getColor(R.color.window));
        tab.addCategory(Intent.CATEGORY_BROWSABLE);
        List<ResolveInfo> browsers = getPackageManager().queryIntentActivities(tab, 0);
        if (browsers.isEmpty()) return false;
        try {
            startActivity(tab);
            reloadOnResume = true;       // the connection shows as signed in when the person comes back
            return true;
        } catch (ActivityNotFoundException e) {
            return false;
        }
    }

    /** Links to other websites (and mail, phone) open in the app made for them. */
    void openOutside(Uri u) {
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
        try {
            Intent intent;
            if (scheme.equals("intent")) {
                intent = Intent.parseUri(u.toString(), Intent.URI_INTENT_SCHEME);
                intent.addCategory(Intent.CATEGORY_BROWSABLE).setComponent(null).setSelector(null);
            } else if (scheme.equals("https") || scheme.equals("http") || scheme.equals("mailto") || scheme.equals("tel")) {
                intent = new Intent(Intent.ACTION_VIEW, u).addCategory(Intent.CATEGORY_BROWSABLE);
            } else {
                return;
            }
            startActivity(intent);
        } catch (ActivityNotFoundException | java.net.URISyntaxException e) {
            Toast.makeText(this, R.string.no_app, Toast.LENGTH_SHORT).show();
        }
    }

    // ---- PDFs from other apps --------------------------------------------------------------------------------------

    private void accept(Intent intent) {
        if (intent == null) return;
        String action = intent.getAction();
        Uri data = intent.getData();
        if (Intent.ACTION_VIEW.equals(action) && data != null && "markzeropdf".equals(data.getScheme())) {
            // Back from the browser after a ChatGPT sign-in: show the connection as it is now.
            reloadOnResume = true;
            return;
        }
        if (Intent.ACTION_VIEW.equals(action) && data != null) incoming = data;
        else if (Intent.ACTION_SEND.equals(action)) {
            Uri stream = Build.VERSION.SDK_INT >= 33 ? intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class) : intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (stream != null) incoming = stream;
        }
    }

    /** Copy the PDF another app handed over into the app (as the desktop's Open with does) and show it. */
    private void openIncoming() {
        Uri uri = incoming;
        incoming = null;
        if (uri == null) return;
        String name = displayName(uri);
        Toast.makeText(this, getString(R.string.opening, name), Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            File copy = new File(new File(getCacheDir(), "incoming"), UUID.randomUUID() + ".pdf");
            try {
                copy.getParentFile().mkdirs();
                try (InputStream in = getContentResolver().openInputStream(uri); OutputStream out = new FileOutputStream(copy)) {
                    if (in == null) throw new IOException("the other app gave no file");
                    byte[] buffer = new byte[1 << 16];
                    for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
                }
                String review = engine.openPdf(copy, name);
                main.post(() -> { if (web != null) web.loadUrl(engine.url() + "/?pdf=" + Uri.encode(review)); });
            } catch (Exception e) {
                Log.w(TAG, "open failed", e);
                String why = e.getMessage() == null ? e.toString() : e.getMessage();
                int cut = why.lastIndexOf("Problem: ");
                String said = cut >= 0 ? why.substring(cut + 9) : why;
                main.post(() -> {
                    Toast.makeText(this, getString(R.string.open_failed, name, said), Toast.LENGTH_LONG).show();
                    if (web != null && web.getUrl() == null) web.loadUrl(engine.url() + "/");
                });
            } finally {
                //noinspection ResultOfMethodCallIgnored
                copy.delete();
            }
        }, "markzeropdf-open").start();
    }

    private String displayName(Uri uri) {
        String name = null;
        if ("content".equals(uri.getScheme())) {
            try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
                if (c != null && c.moveToFirst() && !c.isNull(0)) name = c.getString(0);
            } catch (RuntimeException ignored) { }
        }
        if (name == null) name = uri.getLastPathSegment();
        if (name == null || name.trim().isEmpty()) name = "Document.pdf";
        if (!name.toLowerCase(Locale.ROOT).endsWith(".pdf")) name += ".pdf";
        return name;
    }

    // ---- results ---------------------------------------------------------------------------------------------------

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == REQUEST_FILES) {
            ValueCallback<Uri[]> callback = fileCallback;
            fileCallback = null;
            if (callback == null) return;
            Uri[] chosen = null;
            if (result == RESULT_OK && data != null) {
                ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    chosen = new Uri[clip.getItemCount()];
                    for (int i = 0; i < chosen.length; i++) chosen[i] = clip.getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    chosen = new Uri[]{data.getData()};
                }
            }
            callback.onReceiveValue(chosen);
        } else if (request == Exports.REQUEST_CREATE) {
            exports.saved(result, data);
        } else {
            super.onActivityResult(request, result, data);
        }
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        if (request != REQUEST_MIC) return;
        PermissionRequest pending = micRequest;
        micRequest = null;
        boolean granted = results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED;
        if (pending != null) {
            if (granted) pending.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            else pending.deny();
        }
        if (!granted && !shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) {
            Toast.makeText(this, R.string.mic_denied, Toast.LENGTH_LONG).show();
        }
    }

    // ---- printing and updates (called through Host from the service) ------------------------------------------------

    void printPdf(String path, String title, String paper, boolean landscape) {
        PdfPrinting.print(this, path, title, paper, landscape);
    }

    /** Hand a checked update to Android's installer. Null when handed over (or the person is asked first). */
    String installUpdate(String path, String version) {
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            pendingInstall = new String[]{path, version};
            new AlertDialog.Builder(this)
                    .setTitle(R.string.install_permission_title)
                    .setMessage(R.string.install_permission_text)
                    .setPositiveButton(R.string.install_permission_go, (d, w) -> {
                        try {
                            startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
                        } catch (ActivityNotFoundException e) {
                            pendingInstall = null;
                            installerReturned(getString(R.string.install_not_allowed));
                        }
                    })
                    .setNegativeButton(R.string.cancel, (d, w) -> { pendingInstall = null; installerReturned(getString(R.string.install_not_allowed)); })
                    .setCancelable(false)
                    .show();
            return null;
        }
        return launchInstaller(path);
    }

    private String launchInstaller(String path) {
        try {
            Uri uri = FilesProvider.uriFor(this, new File(path));
            Intent install = new Intent(Intent.ACTION_VIEW)
                    .setDataAndType(uri, "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(install);
            installerOpen = true;
            return null;
        } catch (IOException | ActivityNotFoundException e) {
            return getString(R.string.install_failed, String.valueOf(e.getMessage()));
        }
    }

    private void installerReturned(String message) {
        new Thread(() -> {
            try { engine.installerReturned(false, message); }
            catch (Exception e) { Log.w(TAG, "installer_returned", e); }
        }, "markzeropdf-installer").start();
    }

    // ---- look ------------------------------------------------------------------------------------------------------

    /** Android 15 draws apps under the status and navigation bars, and the keyboard: keep the page clear of them. */
    private void fitInsets() {
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            }
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(), insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
    }

    /** A new version of the app brings a new web page: what the WebView cached of the old one must not shadow it. */
    private void clearCacheAfterUpdate() {
        try {
            PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
            String now = BuildConfig.VERSION_CODE + "/" + BuildConfig.VERSION_NAME + "/" + info.lastUpdateTime;
            SharedPreferences prefs = getSharedPreferences("webview", Context.MODE_PRIVATE);
            if (!now.equals(prefs.getString("build", ""))) {
                web.clearCache(true);
                prefs.edit().putString("build", now).apply();
                Log.i(TAG, "WebView cache cleared for " + now);
            }
        } catch (PackageManager.NameNotFoundException ignored) { }
    }

    private View newSplash() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(getColor(R.color.window));
        box.setClickable(true);
        ProgressBar spinner = new ProgressBar(this);
        spinner.setIndeterminate(true);
        box.addView(spinner);
        splashText = new TextView(this);
        splashText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        splashText.setTextColor(getColor(R.color.ink));
        splashText.setGravity(Gravity.CENTER);
        int pad = (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 24, getResources().getDisplayMetrics());
        splashText.setPadding(pad, pad, pad, pad);
        box.addView(splashText);
        retry = new Button(this);
        retry.setText(R.string.try_again);
        retry.setVisibility(View.GONE);
        retry.setOnClickListener(v -> startService());
        box.addView(retry);
        return box;
    }

    private void showSplash(String text, boolean failed) {
        splash.setVisibility(View.VISIBLE);
        splashText.setText(text);
        retry.setVisibility(failed ? View.VISIBLE : View.GONE);
        ((LinearLayout) splash).getChildAt(0).setVisibility(failed ? View.GONE : View.VISIBLE);
    }

    private void hideSplash() {
        splash.setVisibility(View.GONE);
    }
}
