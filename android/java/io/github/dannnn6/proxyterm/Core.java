package io.github.dannnn6.proxyterm;

import android.content.Context;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.ParcelFileDescriptor;
import android.util.AtomicFile;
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
import javax.net.ssl.HttpsURLConnection;
import java.util.List;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Launch the verified APK binary. Manage it via an authenticated loopback controller. */
final class Core {
    private static final String TEST_URL = "https://www.google.com/generate_204";
    private static final String PROBE =
            "/proxies/Route/delay?timeout=7000&url=https%3A%2F%2Fwww.google.com%2Fgenerate_204";

    private final File home;
    private final Controller controller = new Controller();
    private final RouteStats stats = new RouteStats();
    private Thread reader;
    private String stage = "подготовка ядра";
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
        JSONObject active = get("/configs", 800);
        if (proxy == null) {
            JSONObject tun = active.optJSONObject("tun");
            return tun != null && tun.optBoolean("enable");
        }
        if (active.optInt("mixed-port") != proxy.getPort()) return false;
        // A successful API call does not imply that the proxy accepted the port.
        try (Socket client = new Socket(Proxy.NO_PROXY)) {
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
    }

    private static JSONObject config(boolean vpn, int port) throws Exception {
        JSONObject provider = new JSONObject().put("type", "file")
                .put("path", "./subscription.txt")
                .put("health-check", new JSONObject().put("enable", true)
                        .put("url", TEST_URL).put("interval", 300));
        JSONObject route = new JSONObject().put("name", "Route").put("type", "url-test")
                .put("url", TEST_URL).put("interval", 300).put("empty-fallback", "REJECT")
                .put("use", new JSONArray().put("subscription"));
        JSONObject config = new JSONObject().put("mode", "rule").put("log-level", "info")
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
        stage = "проверка профиля и порта";
        if (nodes.isEmpty() || choice < 0 || choice > nodes.size() || port < 1024 || port > 65535)
            throw new IOException("Invalid settings");
        if (tun == null) checkPort(port);
        String active = choice == 0 ? String.join("\n", nodes) : nodes.get(choice - 1);
        String token = tun == null ? "-" : "proxyterm-" + UUID.randomUUID();
        synchronized (this) {
            if (closed) throw new IOException("Cancelled");
            stage = "запись конфигурации";
            Profiles.write(new AtomicFile(new File(home, "subscription.txt")), active + "\n");
            JSONObject cfg = config(tun != null, port)
                    .put("external-controller", "127.0.0.1:0").put("secret", controller.secret);
            Profiles.write(new AtomicFile(new File(home, "config.yaml")), cfg.toString());
            stage = "запуск загрузчика Mihomo";
            Journal.add("Конфигурация сохранена · запускаем Mihomo");
            ProcessBuilder builder = new ProcessBuilder(new File(bin, "liblaunch.so").getPath(),
                    String.valueOf(android.os.Process.myPid()), new File(bin, "libmihomo.so").getPath(),
                    home.getPath(), token);
            builder.directory(home);
            builder.environment().put("HOME", home.getPath());
            builder.redirectErrorStream(true);
            child = builder.start();
            reader = Journal.watch(child.getInputStream(), controller::listening);
        }
        if (tun != null) {
            stage = "передача дескриптора VPN";
            sendTun(token, tun.getFileDescriptor());
            Journal.add("Дескриптор VPN передан загрузчику");
        }
        stage = "ожидание порта API";
        long deadline = android.os.SystemClock.elapsedRealtime() + 8000;
        while (alive() && android.os.SystemClock.elapsedRealtime() < deadline) {
            if (controller.available()) {
                try {
                    stage = "проверка API";
                    if (listenerReady()) return;
                    stage = tun == null ? "ожидание HTTP / SOCKS5" : "ожидание TUN";
                } catch (Controller.Unauthorized denied) {
                    stage = "авторизация API";
                    throw denied;
                } catch (IOException waiting) {
                    // API readiness and listener initialization are asynchronous.
                }
            }
            Thread.sleep(100);
        }
        throw new IOException("Core startup");
    }

    String failure(Exception cause) {
        String exit = "";
        if (child != null && !alive()) {
            try {
                if (reader != null) reader.join(200);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
            exit = " · код " + child.exitValue();
        }
        String hint = Journal.failure();
        if (hint.isEmpty()) hint = stage + " · " + cause.getClass().getSimpleName();
        return hint + exit;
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

    private JSONObject get(String path, int timeout) throws Exception {
        if (!alive()) throw new IOException("Core stopped");
        return new JSONObject(controller.get(path, timeout));
    }

    String sample() throws Exception {
        JSONObject data = get("/proxyterm/stats", 1200);
        return stats.update(data.getLong("down"), data.getLong("up"), data.getInt("active"),
                android.os.SystemClock.elapsedRealtime());
    }

    String exitIp() throws Exception {
        return get("/proxyterm/ip", 7500).getString("ip");
    }

    int test() throws Exception {
        if (!listenerReady()) throw new IOException("Listener unavailable");
        if (proxy == null) return get(PROBE, 9000).getInt("delay");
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

    int exitCode() {
        return child.exitValue();
    }

    boolean alive() {
        return child != null && child.isAlive();
    }

    synchronized void close() {
        if (closed) return;
        closed = true;
        if (alive()) child.destroyForcibly();
        new File(home, "subscription.txt").delete();
        new File(home, "config.yaml").delete();
    }
}
