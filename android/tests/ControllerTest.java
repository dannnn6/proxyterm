package io.github.dannnn6.proxyterm;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.atomic.AtomicInteger;

/** Exercise the actual pinned core on the build host with an offline test profile. */
public final class ControllerTest {
    public static void main(String[] args) throws Exception {
        Path home = Files.createTempDirectory(Path.of(args[1]), "launch-");
        Controller controller = new Controller();
        Files.writeString(home.resolve("config.yaml"), "{\"external-controller\":\"127.0.0.1:0\","
                + "\"secret\":\"" + controller.secret + "\",\"log-level\":\"info\","
                + "\"mode\":\"rule\",\"rules\":[\"MATCH,REJECT\"]}");
        Process child = new ProcessBuilder(args[0], "-d", home.toString())
                .directory(home.toFile()).redirectErrorStream(true).start();
        try {
            AtomicInteger port = new AtomicInteger();
            Journal.watch(child.getInputStream(), value -> {
                port.set(value);
                controller.listening(value);
            });
            for (int i = 0; i < 100 && child.isAlive() && !controller.available(); i++) Thread.sleep(100);
            if (!controller.available()) throw new AssertionError(Journal.snapshot());
            Controller stranger = new Controller();
            stranger.listening(port.get());
            try {
                stranger.get("/proxyterm/stats", 1500);
                throw new AssertionError("Invalid bearer accepted");
            } catch (Controller.Unauthorized expected) {
                // A different session cannot access the API.
            }
            if (!controller.get("/configs", 1500).contains("\"mixed-port\""))
                throw new AssertionError("Controller not ready");
            String stats = controller.get("/proxyterm/stats", 1500);
            if (!stats.contains("\"active\"") || !stats.contains("\"down\"") || !stats.contains("\"up\""))
                throw new AssertionError("Incomplete statistics");
            try {
                controller.get("/proxyterm/ip", 1500);
                throw new AssertionError("IP lookup bypassed absent Route");
            } catch (IOException expected) {
                // No Route, no direct fallback.
            }
            String probe = controller.get("/proxyterm/probe", 1500).replace(" ", "");
            if (!probe.contains("\"result\":\"missing\"")) throw new AssertionError("Probe bypassed absent Route");
            if (Journal.snapshot().contains(controller.secret.toString())) throw new AssertionError("Secret in log");
            System.out.println("Mihomo controller smoke test passed");
        } finally {
            Thread.currentThread().interrupt();
            ChildProcess.stop(child);
            if (!Thread.interrupted() || child.isAlive()) throw new AssertionError("Interrupted shutdown failed");
        }
    }
}
