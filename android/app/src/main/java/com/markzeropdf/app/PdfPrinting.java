package com.markzeropdf.app;

import android.content.Context;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.ParcelFileDescriptor;
import android.print.PageRange;
import android.print.PrintAttributes;
import android.print.PrintDocumentAdapter;
import android.print.PrintDocumentInfo;
import android.print.PrintManager;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * Android's print dialog for a PDF that MarkZeroPDF laid out (printing.HostPrinters): one page per sheet of paper, in
 * the order and number of copies chosen in MarkZeroPDF's own Print dialog. Android's dialog picks the printer; it starts
 * with the paper and orientation of the first sheet.
 */
final class PdfPrinting {
    private PdfPrinting() {}

    static void print(Context activity, String path, String title, String paper, boolean landscape) {
        PrintManager manager = (PrintManager) activity.getSystemService(Context.PRINT_SERVICE);
        File file = new File(path);
        PrintAttributes.MediaSize size = media(paper);
        PrintAttributes attributes = new PrintAttributes.Builder()
                .setMediaSize(landscape ? size.asLandscape() : size.asPortrait())
                .setColorMode(PrintAttributes.COLOR_MODE_COLOR)
                .build();
        manager.print(title, new Adapter(file, title), attributes);
    }

    static PrintAttributes.MediaSize media(String paper) {
        switch (paper == null ? "" : paper) {
            case "Legal": return PrintAttributes.MediaSize.NA_LEGAL;
            case "Tabloid": return PrintAttributes.MediaSize.NA_TABLOID;
            case "Ledger": return PrintAttributes.MediaSize.NA_LEDGER;
            case "A5": return PrintAttributes.MediaSize.ISO_A5;
            case "A4": return PrintAttributes.MediaSize.ISO_A4;
            case "A3": return PrintAttributes.MediaSize.ISO_A3;
            case "A2": return PrintAttributes.MediaSize.ISO_A2;
            case "A1": return PrintAttributes.MediaSize.ISO_A1;
            case "A0": return PrintAttributes.MediaSize.ISO_A0;
            case "ANSI C": return PrintAttributes.MediaSize.ANSI_C;
            case "ANSI D": return PrintAttributes.MediaSize.ANSI_D;
            case "ANSI E": return PrintAttributes.MediaSize.ANSI_E;
            case "ARCH C": return PrintAttributes.MediaSize.NA_ARCH_C;
            case "ARCH D": return PrintAttributes.MediaSize.NA_ARCH_D;
            case "ARCH E": return PrintAttributes.MediaSize.NA_ARCH_E;
            default: return PrintAttributes.MediaSize.NA_LETTER;
        }
    }

    private static final class Adapter extends PrintDocumentAdapter {
        private final File file;
        private final String title;

        Adapter(File file, String title) { this.file = file; this.title = title; }

        @Override
        public void onLayout(PrintAttributes old, PrintAttributes next, CancellationSignal cancel, LayoutResultCallback callback, Bundle extras) {
            if (cancel.isCanceled()) { callback.onLayoutCancelled(); return; }
            String name = title.toLowerCase().endsWith(".pdf") ? title : title + ".pdf";
            PrintDocumentInfo info = new PrintDocumentInfo.Builder(name)
                    .setContentType(PrintDocumentInfo.CONTENT_TYPE_DOCUMENT)
                    .setPageCount(PrintDocumentInfo.PAGE_COUNT_UNKNOWN).build();
            callback.onLayoutFinished(info, !next.equals(old));
        }

        @Override
        public void onWrite(PageRange[] pages, ParcelFileDescriptor destination, CancellationSignal cancel, WriteResultCallback callback) {
            // The whole PDF; Android's print system takes the pages chosen in its dialog from it.
            try (InputStream in = new FileInputStream(file); OutputStream out = new FileOutputStream(destination.getFileDescriptor())) {
                byte[] buffer = new byte[1 << 16];
                for (int n; (n = in.read(buffer)) > 0; ) {
                    if (cancel.isCanceled()) { callback.onWriteCancelled(); return; }
                    out.write(buffer, 0, n);
                }
                callback.onWriteFinished(new PageRange[]{PageRange.ALL_PAGES});
            } catch (IOException e) {
                callback.onWriteFailed(e.getMessage());
            }
        }
    }
}
