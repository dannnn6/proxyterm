package io.github.dannnn6.proxyterm;

import java.io.IOException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Locale;

/** Pure Java import pipeline. No network access or writes until explicitly requested. */
final class SubscriptionParser {
    static final int LIMIT = 2 * 1024 * 1024;
    private static final String SCHEMES = "vless|vmess|ss|trojan|hysteria2|hy2|tuic";

    static final class UnsupportedCrypt5 extends IOException {
        private static final long serialVersionUID = 1L;
    }

    interface Downloader {
        String download(URL url) throws IOException;
    }

    interface Storage {
        void replace(List<String> nodes) throws IOException;
    }

    private static String clean(String input) {
        String text = input.trim();
        return text.startsWith("\ufeff") ? text.substring(1).trim() : text;
    }

    private static void rejectCrypt5(String text) throws UnsupportedCrypt5 {
        for (String prefix : new String[]{"happ://crypt5/", "crypt5://"}) {
            if (text.regionMatches(true, 0, prefix, 0, prefix.length())) {
                throw new UnsupportedCrypt5();
            }
        }
    }

    static void importProfile(String input, Downloader downloader, Storage storage) throws IOException {
        String text = clean(input);
        rejectCrypt5(text);
        if (text.startsWith("https://")) text = downloader.download(new URL(text));
        storage.replace(normalize(text));
    }

    static String decode(String encoded) {
        String compact = encoded.replaceAll("\\s+", "").replace('-', '+').replace('_', '/');
        return new String(Base64.getDecoder().decode(compact), StandardCharsets.UTF_8);
    }

    static List<String> normalize(String raw) throws IOException {
        if (raw.getBytes(StandardCharsets.UTF_8).length > LIMIT) throw new IOException("Size");
        raw = clean(raw);
        rejectCrypt5(raw);
        if (!raw.contains("://")) {
            try {
                raw = decode(raw);
            } catch (IllegalArgumentException ex) {
                throw new IOException("Base64");
            }
        }
        List<String> nodes = new ArrayList<>();
        for (String line : raw.split("\n")) {
            String node = clean(line);
            rejectCrypt5(node);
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

    private SubscriptionParser() {}
}
