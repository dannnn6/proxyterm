package io.github.dannnn6.proxyterm;

import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

/** Regression for Android JSONStringer escaping slashes in YAML consumed by Mihomo. */
public final class CoreConfigTest {
    private static void require(boolean condition, String reason) {
        if (!condition) throw new AssertionError(reason);
    }

    private static void parse(String binary, Path home, String text, boolean valid) throws Exception {
        Files.writeString(home.resolve("config.yaml"), text);
        Path output = home.resolve("parser.log");
        Process process = new ProcessBuilder(binary, "-d", home.toString(), "-f", "config.yaml", "-t")
                .directory(home.toFile()).redirectErrorStream(true).redirectOutput(output.toFile()).start();
        try {
            require(process.waitFor(15, TimeUnit.SECONDS), "Parser timed out");
            String log = Files.readString(output);
            if (valid) {
                require(process.exitValue() == 0 && log.contains("test is successful"), log);
            } else {
                require(process.exitValue() != 0 && log.contains("unknown escape character"), log);
                System.out.println("Reproduced previous Android config failure: unknown escape character");
            }
        } finally {
            process.destroyForcibly();
        }
    }

    private static void launchProxy(String binary, Path home) throws Exception {
        InetAddress local = InetAddress.getByName("127.0.0.1");
        int mixed;
        try (ServerSocket free = new ServerSocket(0, 1, local)) {
            mixed = free.getLocalPort();
        }
        Controller controller = new Controller();
        Files.writeString(home.resolve("config.yaml"), CoreConfig.render(false, mixed, controller.secret));
        Process child = new ProcessBuilder(binary, "-d", home.toString(), "-f", "config.yaml")
                .directory(home.toFile()).redirectErrorStream(true).start();
        try {
            Journal.clear();
            Journal.watch(child.getInputStream(), controller::listening);
            for (int i = 0; i < 100 && child.isAlive(); i++) {
                if (controller.available()) {
                    try {
                        String active = controller.get("/configs", 1000);
                        if (active.replace(" ", "").contains("\"mixed-port\":" + mixed)) {
                            try (Socket client = new Socket(local, mixed)) {
                                client.setSoTimeout(1000);
                                client.getOutputStream().write(new byte[]{5, 1, 0});
                                if (client.getInputStream().read() == 5 && client.getInputStream().read() == 0) {
                                    String state = controller.get("/proxyterm/stats", 1000).replace(" ", "");
                                    if (!state.contains("\"running\":true") || !state.contains("\"nodes\":1")) {
                                        Thread.sleep(100);
                                        continue;
                                    }
                                    System.out.println("Generated proxy config: API, 1 loaded node and SOCKS5 passed");
                                    String probe = controller.get("/proxyterm/probe", 10000).replace(" ", "");
                                    require(probe.contains("\"result\":\"connect\"")
                                            || probe.contains("\"result\":\"network\"")
                                            || probe.contains("\"result\":\"timeout\""),
                                            "Expected failure through closed loopback node: " + probe);
                                    require(!probe.contains("127.0.0.1") && !probe.contains("Smoke"), "Probe leak");
                                    System.out.println("Unavailable proxy reported without exposing node details");
                                    return;
                                }
                            }
                        }
                    } catch (java.io.IOException pending) {
                        // API and mixed port are asynchronous.
                    }
                }
                Thread.sleep(100);
            }
            throw new AssertionError(Journal.snapshot());
        } finally {
            ChildProcess.stop(child);
            require(!child.isAlive(), "Mihomo still running after stop");
            try (ServerSocket reopened = new ServerSocket()) {
                reopened.setReuseAddress(true);
                reopened.bind(new java.net.InetSocketAddress(local, mixed));
            }
            System.out.println("Mihomo stopped and local port released");
        }
    }

    public static void main(String[] args) throws Exception {
        UUID key = UUID.randomUUID();
        String proxy = CoreConfig.render(false, 18082, key);
        String vpn = CoreConfig.render(true, 18082, key);
        for (String config : new String[]{proxy, vpn}) {
            require(config.contains("'./subscription.txt'") && !config.contains("\\/"), "Escaped slash");
            require(!config.contains("- system") && config.contains("proxy-server-nameserver:\n"
                    + "    - 'https://1.1.1.1/dns-query'\n    - 'https://8.8.8.8/dns-query'"), "Proxy DNS");
            require(config.contains("secret: '" + key + "'"), "Wrong controller credential");
            require(config.contains("external-controller: '127.0.0.1:0'"), "Controller binding");
        }
        require(vpn.contains("file-descriptor: 3") && !vpn.contains("mixed-port:"), "VPN listener");
        require(proxy.contains("mixed-port: 18082") && !proxy.contains("tun:"), "Proxy listener");
        System.out.println("CoreConfig tests passed");
        if (args.length == 0) return;

        Path home = Files.createTempDirectory(Path.of(args[1]), "config-");
        Files.writeString(home.resolve("subscription.txt"),
                "vless://11111111-1111-4111-8111-111111111111@127.0.0.1:1?encryption=none&type=tcp#Smoke\n");
        // Same initial file path as JSONObject.toString() on Android, tested against the pinned parser.
        String legacy = "{\"proxy-providers\":{\"subscription\":{\"type\":\"file\","
                + "\"path\":\".\\/subscription.txt\"}}}";
        parse(args[0], home, legacy, false);
        parse(args[0], home, legacy.replace("\\/", "/"), true);
        parse(args[0], home, vpn, true);
        parse(args[0], home, proxy, true);
        System.out.println("Mihomo -t passed for both generated Android configs");
        launchProxy(args[0], home);
    }
}
