package io.github.dannnn6.proxyterm;

import android.content.Context;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.ParcelFileDescriptor;
import android.util.AtomicFile;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import java.util.List;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Launch the verified APK binary. Never open a TCP management port. */
final class Core {
    private static final String TEST_URL = "https://www.google.com/generate_204";
    private static final String PROBE =
            "/proxies/Route/delay?timeout=7000&url=https%3A%2F%2Fwww.google.com%2Fgenerate_204";

    private final File home;
    private final File socket;
    private final File bin;
    private volatile Process child;
    private boolean closed;
    private InetSocketAddress proxy;

    static final class PortUnavailable extends IOException {}

    private void checkPort(int port) throws PortUnavailable {
        proxy = new InetSocketAddress("127.0.0.1", port);
        try (ServerSocket tcp = new ServerSocket(); DatagramSocket udp = new DatagramSocket(null)) {
            tcp.setReuseAddress(false);
            udp.setReuseAddress(false);
            tcp.bind(proxy);
            udp.bind(proxy);
        } catch (IOException error) {
            throw new PortUnavailable();
        }
    }

    private boolean listenerReady() throws Exception {
        JSONObject active = get("/configs");
        if (proxy == null) {
            JSONObject tun = active.optJSONObject("tun");
            return tun != null && tun.optBoolean("enable");
        }
        if (active.optInt("mixed-port") != proxy.getPort()) return false;
        // A successful API call does not imply that the proxy accepted the port.
        try (Socket client = new Socket()) {
            client.connect(proxy, 500);
            client.setSoTimeout(500);
            client.getOutputStream().write(new byte[]{5, 1, 0});
            InputStream response = client.getInputStream();
            return response.read() == 5 && response.read() == 0;
        }
    }

    Core(Context context) {
        home = Profiles.home(context);
        bin = new File(context.getApplicationInfo().nativeLibraryDir);
        socket = new File(home, "api.sock");
    }

    private static JSONObject config(boolean vpn, int port) throws Exception {
        JSONObject provider = new JSONObject().put("type", "file")
                .put("path", "./subscription.txt")
                .put("health-check", new JSONObject().put("enable", true)
                        .put("url", TEST_URL).put("interval", 300));
        JSONObject route = new JSONObject().put("name", "Route").put("type", "url-test")
                .put("url", TEST_URL).put("interval", 300).put("empty-fallback", "REJECT")
                .put("use", new JSONArray().put("subscription"));
        JSONObject config = new JSONObject().put("mode", "rule").put("log-level", "warning")
                .put("allow-lan", false).put("ipv6", false).put("find-process-mode", "off")
                .put("proxy-providers", new JSONObject().put("subscription", provider))
                .put("proxy-groups", new JSONArray().put(route))
                .put("rules", new JSONArray().put("MATCH,Route"));
        if (vpn) {
            config.put("tun", new JSONObject().put("enable", true).put("stack", "gvisor")
                    .put("file-descriptor", 3).put("mtu", 1500).put("auto-route", false)
                    .put("auto-detect-interface", false)
                    .put("dns-hijack", new JSONArray().put("any:53").put("tcp://any:53")));
        } else {
            config.put("mixed-port", port);
        }
        config.put("dns", new JSONObject().put("enable", true).put("ipv6", false)
                .put("enhanced-mode", "redir-host").put("respect-rules", true)
                .put("nameserver", new JSONArray().put("https://1.1.1.1/dns-query")
                        .put("https://8.8.8.8/dns-query"))
                .put("proxy-server-nameserver", new JSONArray().put("system")));
        return config;
    }

    void launch(List<String> nodes, int choice, int port, ParcelFileDescriptor tun) throws Exception {
        if (choice < 0 || choice > nodes.size() || port < 1024 || port > 65535)
            throw new IOException("Invalid settings");
        if (tun == null) checkPort(port);
        String active = choice == 0 ? String.join("\n", nodes) : nodes.get(choice - 1);
        String token = tun == null ? "-" : "proxyterm-" + UUID.randomUUID();
        synchronized (this) {
            if (closed) throw new IOException("Cancelled");
            Profiles.write(new AtomicFile(new File(home, "subscription.txt")), active + "\n");
            JSONObject cfg = config(tun != null, port).put("external-controller-unix", socket.getPath());
            Profiles.write(new AtomicFile(new File(home, "config.yaml")), cfg.toString());
            if (socket.exists() && !socket.delete()) throw new IOException("Socket");
            ProcessBuilder builder = new ProcessBuilder(new File(bin, "liblaunch.so").getPath(),
                    String.valueOf(android.os.Process.myPid()), new File(bin, "libmihomo.so").getPath(),
                    home.getPath(), token);
            builder.directory(home);
            builder.environment().put("HOME", home.getPath());
            builder.redirectErrorStream(true);
            builder.redirectOutput(new File("/dev/null"));
            child = builder.start();
        }
        if (tun != null) sendTun(token, tun.getFileDescriptor());
        for (int i = 0; i < 80 && child.isAlive(); i++) {
            if (socket.exists()) {
                try {
                    if (listenerReady()) return;
                } catch (IOException ignored) {
                    // API socket may exist briefly before the core begins accepting requests.
                }
            }
            Thread.sleep(100);
        }
        throw new IOException("Core startup");
    }

    private void sendTun(String token, FileDescriptor fd) throws Exception {
        for (int i = 0; i < 50 && child.isAlive(); i++) {
            try (LocalSocket channel = new LocalSocket()) {
                try {
                    channel.connect(new LocalSocketAddress(token, LocalSocketAddress.Namespace.ABSTRACT));
                } catch (IOException waiting) {
                    Thread.sleep(50);
                    continue;
                }
                if (channel.getPeerCredentials().getUid() != android.os.Process.myUid())
                    throw new IOException("Unexpected UID");
                channel.setFileDescriptorsForSend(new FileDescriptor[]{fd});
                channel.getOutputStream().write(1);
                return;
            }
        }
        throw new IOException("TUN handshake");
    }

    private JSONObject get(String path) throws Exception {
        try (LocalSocket client = new LocalSocket()) {
            client.connect(new LocalSocketAddress(socket.getPath(), LocalSocketAddress.Namespace.FILESYSTEM));
            client.setSoTimeout(9000);
            String http = "GET " + path + " HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n";
            client.getOutputStream().write(http.getBytes(StandardCharsets.US_ASCII));
            InputStream in = client.getInputStream();
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            int len;
            byte[] buf = new byte[2048];
            while ((len = in.read(buf)) != -1) {
                if (bytes.size() + len > 65536) throw new IOException("Oversized API response");
                bytes.write(buf, 0, len);
            }
            String response = bytes.toString("UTF-8");
            int boundary = response.indexOf("\r\n\r\n");
            if (boundary < 0 || !response.startsWith("HTTP/1.") || !response.startsWith("200 ", 9))
                throw new IOException("API error");
            return new JSONObject(response.substring(boundary + 4));
        }
    }

    int test() throws Exception {
        if (!listenerReady()) throw new IOException("Listener unavailable");
        if (proxy == null) return get(PROBE).getInt("delay");
        long start = android.os.SystemClock.elapsedRealtime();
        HttpsURLConnection conn = (HttpsURLConnection) new URL(TEST_URL)
                .openConnection(new Proxy(Proxy.Type.HTTP, proxy));
        conn.setConnectTimeout(7000);
        conn.setReadTimeout(7000);
        conn.setInstanceFollowRedirects(false);
        conn.setUseCaches(false);
        try {
            if (conn.getResponseCode() != 204) throw new IOException("Unexpected HTTP status");
            return (int) (android.os.SystemClock.elapsedRealtime() - start);
        } finally {
            conn.disconnect();
        }
    }

    boolean alive() {
        return child != null && child.isAlive();
    }

    synchronized void close() {
        if (closed) return;
        closed = true;
        if (alive()) child.destroyForcibly();
        new File(home, "subscription.txt").delete();
        socket.delete();
    }
}
