package com.markzeropdf.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.List;
import java.util.Locale;

/**
 * Lends files of the app to another app for one task: the share sheet, "Open in another app", and Android's installer
 * for an update. Read-only, never exported: another app can read a file only through a grant on its one Intent.
 *
 * content://com.markzeropdf.app.files/exports/<name>   files made to save or share (cache/exports)
 * content://com.markzeropdf.app.files/updates/<v>/<f>  a downloaded, checked update (files/workspace/updates)
 */
public final class FilesProvider extends ContentProvider {

    static Uri uriFor(Context context, File file) throws IOException {
        String path = file.getCanonicalPath();
        for (String root : new String[]{"exports", "updates"}) {
            String base = folder(context, root).getCanonicalPath() + File.separator;
            if (path.startsWith(base)) {
                return new Uri.Builder().scheme("content").authority(context.getPackageName() + ".files")
                        .appendPath(root).appendEncodedPath(Uri.encode(path.substring(base.length()), "/")).build();
            }
        }
        throw new IOException("not a file the app lends: " + path);
    }

    static File folder(Context context, String root) {
        if ("exports".equals(root)) return new File(context.getCacheDir(), "exports");
        if ("updates".equals(root)) return new File(new File(context.getFilesDir(), "workspace"), "updates");
        throw new IllegalArgumentException(root);
    }

    private File fileFor(Uri uri) throws FileNotFoundException {
        List<String> parts = uri.getPathSegments();
        if (parts.size() < 2) throw new FileNotFoundException(uri.toString());
        try {
            File root = folder(getContext(), parts.get(0));
            File file = new File(root, String.join("/", parts.subList(1, parts.size())));
            if (!file.getCanonicalPath().startsWith(root.getCanonicalPath() + File.separator) || !file.isFile())
                throw new FileNotFoundException(uri.toString());
            return file;
        } catch (IllegalArgumentException | IOException e) {
            throw new FileNotFoundException(uri.toString());
        }
    }

    @Override public boolean onCreate() { return true; }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new SecurityException("read only");
        return ParcelFileDescriptor.open(fileFor(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        File file;
        try { file = fileFor(uri); } catch (FileNotFoundException e) { return null; }
        String[] columns = projection != null ? projection : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(columns, 1);
        Object[] row = new Object[columns.length];
        for (int i = 0; i < columns.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(columns[i])) row[i] = file.getName();
            else if (OpenableColumns.SIZE.equals(columns[i])) row[i] = file.length();
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public String getType(Uri uri) {
        return typeOf(uri.getLastPathSegment());
    }

    static String typeOf(String name) {
        String lower = name == null ? "" : name.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".apk")) return "application/vnd.android.package-archive";
        int dot = lower.lastIndexOf('.');
        String type = dot < 0 ? null : MimeTypeMap.getSingleton().getMimeTypeFromExtension(lower.substring(dot + 1));
        return type != null ? type : "application/octet-stream";
    }

    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String selection, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) { throw new UnsupportedOperationException(); }
}
