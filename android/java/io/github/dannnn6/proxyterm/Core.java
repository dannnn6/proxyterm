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
import org.json.JSONObject;

/** Launch the verified APK binary. Manage it via an authenticated loopback controller. */
final class Core {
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
            Profiles.write(new AtomicFile(new File(home, "config.yaml")),
                    CoreConfig.render(tun != null, port, controller.secret));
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
                    if (listenerReady()) {
                        // Mihomo creates TUN before initializing file providers. Probing too
                        // early can cache the empty group's REJECT fallback in url-test.
                        stage = "загрузка серверов";
                        JSONObject state = get("/proxyterm/stats", 800);
                        if (state.getBoolean("running")) {
                            int count = state.getInt("nodes");
                            if (count < 1) {
                                stage = "в подписке нет доступных для импорта узлов";
                                throw new IllegalStateException();
                            }
                            Journal.add("Mihomo · загружено узлов " + count);
                            return;
                        }
                    } else {
                        stage = tun == null ? "ожидание HTTP / SOCKS5" : "ожидание TUN";
                    }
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

    String test() throws Exception {
        if (!listenerReady()) return "Локальный интерфейс недоступен";
        if (proxy == null) {
            JSONObject probe = get("/proxyterm/probe", 10000);
            return ProbeMessage.format(probe.getString("result"), probe.optInt("status"), probe.optInt("delay"));
        }
        long start = android.os.SystemClock.elapsedRealtime();
        HttpsURLConnection conn = (HttpsURLConnection) new URL(CoreConfig.TEST_URL)
                .openConnection(new Proxy(Proxy.Type.HTTP, proxy));
        conn.setConnectTimeout(7000);
        conn.setReadTimeout(7000);
        conn.setInstanceFollowRedirects(false);
        conn.setUseCaches(false);
        try {
            int code = conn.getResponseCode();
            return ProbeMessage.format(code == 204 ? "ok" : "http", code,
                    (int) (android.os.SystemClock.elapsedRealtime() - start));
        } catch (java.net.SocketTimeoutException error) {
            return ProbeMessage.format("timeout", 0, 0);
        } catch (javax.net.ssl.SSLException error) {
            return ProbeMessage.format("tls", 0, 0);
        } catch (IOException error) {
            return "Прокси · запрос к Google не выполнен";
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
