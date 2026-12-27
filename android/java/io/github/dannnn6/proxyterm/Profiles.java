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
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Private, no-backup node cache. A URL is used for one import only. */
final class Profiles {
    private static final int LIMIT = 2 * 1024 * 1024;
    private static final String SCHEMES = "vless|vmess|ss|trojan|hysteria2|hy2|tuic";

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
        return normalize(new String(cache(context).readFully(), StandardCharsets.UTF_8));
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

    static List<String> save(Context context, String input) throws IOException {
        String text = input.trim();
        if (text.startsWith("https://")) text = download(new URL(text));
        List<String> nodes = normalize(text);
        write(cache(context), String.join("\n", nodes) + "\n");
        return nodes;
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
                        if (buffer.size() + size > LIMIT) throw new IOException("Size");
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

    private static String decode(String encoded) {
        String compact = encoded.replaceAll("\\s+", "").replace('-', '+').replace('_', '/');
        return new String(Base64.getDecoder().decode(compact), StandardCharsets.UTF_8);
    }

    static List<String> normalize(String raw) throws IOException {
        if (raw.getBytes(StandardCharsets.UTF_8).length > LIMIT) throw new IOException("Size");
        if (raw.startsWith("\ufeff")) raw = raw.substring(1);
        if (!raw.contains("://")) {
            try {
                raw = decode(raw);
            } catch (IllegalArgumentException ex) {
                throw new IOException("Base64");
            }
        }
        List<String> nodes = new ArrayList<>();
        for (String line : raw.split("\n")) {
            String node = line.trim();
            if (node.isEmpty() || node.startsWith("#") || node.startsWith("happ://routing/")) continue;
            int pos = node.indexOf("://");
            if (pos < 1 || pos + 3 >= node.length() || nodes.size() >= 256 ||
                    !node.substring(0, pos).toLowerCase(Locale.ROOT).matches(SCHEMES) ||
                    node.chars().anyMatch(Character::isISOControl)) throw new IOException("Node");
            nodes.add(node);
        }
        if (nodes.isEmpty()) throw new IOException("Empty");
        return nodes;
    }

    static String label(String node, int number) {
        String label = "";
        int nameStart = node.indexOf('#');
        if (nameStart >= 0) {
            label = Uri.decode(node.substring(nameStart + 1));
        } else if (node.startsWith("vmess://")) {
            try {
                label = new JSONObject(decode(node.substring(8))).optString("ps", "");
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
