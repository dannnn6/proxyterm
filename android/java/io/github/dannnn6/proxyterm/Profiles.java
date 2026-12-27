package io.github.dannnn6.proxyterm;

import android.content.Context;
import android.net.Uri;
import android.util.AtomicFile;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Private, no-backup node cache. A URL is used for one import only. */
final class Profiles {
    static File home(Context context) {
        return context.getNoBackupFilesDir();
    }

    private static AtomicFile cache(Context context) {
        return new AtomicFile(new File(home(context), "nodes.txt"));
    }

    static void clear(Context context) {
        cache(context).delete();
        new File(home(context), "subscription.txt").delete();
    }

    static List<String> read(Context context) throws IOException {
        return SubscriptionParser.normalize(new String(cache(context).readFully(), StandardCharsets.UTF_8));
    }

    static void write(AtomicFile file, String text) throws IOException {
        FileOutputStream out = file.startWrite();
        try {
            out.write(text.getBytes(StandardCharsets.UTF_8));
            file.finishWrite(out);
        } catch (IOException | RuntimeException error) {
            file.failWrite(out);
            throw error;
        }
    }

    static void save(Context context, String input) throws IOException {
        SubscriptionParser.importProfile(input, Profiles::download, nodes ->
                write(cache(context), String.join("\n", nodes) + "\n"));
    }

    private static String download(URL url) throws IOException {
        for (int step = 0; step < 6; step++) {
            if (!"https".equals(url.getProtocol()) || url.getHost().isEmpty() ||
                    url.getUserInfo() != null) throw new IOException("HTTPS required");
            HttpsURLConnection conn = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(15000);
            try {
                int status = conn.getResponseCode();
                if (status >= 300 && status < 400 && conn.getHeaderField("Location") != null) {
                    url = new URL(url, conn.getHeaderField("Location"));
                    continue;
                }
                if (status != 200) throw new IOException("HTTP " + status);
                try (InputStream stream = conn.getInputStream()) {
                    ByteArrayOutputStream buffer = new ByteArrayOutputStream();
                    byte[] block = new byte[8192];
                    int size;
                    while ((size = stream.read(block)) != -1) {
                        if (buffer.size() + size > SubscriptionParser.LIMIT) throw new IOException("Size");
                        buffer.write(block, 0, size);
                    }
                    return buffer.toString("UTF-8");
                }
            } finally {
                conn.disconnect();
            }
        }
        throw new IOException("Redirects");
    }

    static String label(String node, int number) {
        String label = "";
        int nameStart = node.indexOf('#');
        if (nameStart >= 0) {
            label = Uri.decode(node.substring(nameStart + 1));
        } else if (node.startsWith("vmess://")) {
            try {
                label = new JSONObject(SubscriptionParser.decode(node.substring(8))).optString("ps", "");
            } catch (Exception ignored) {
                // A missing human-readable title is not a connection failure.
            }
        }
        label = label.split("[?&]serverDescription=", 2)[0]
                .replaceAll("[\\p{Cntrl}\\p{Cf}]", "").trim();
        if (label.length() > 56) label = label.substring(0, 55) + "…";
        String protocol = node.substring(0, node.indexOf(':')).toUpperCase(Locale.ROOT);
        return (label.isEmpty() ? "Сервер " + number : label) + "   ·   " + protocol;
    }

    private Profiles() {}
}
