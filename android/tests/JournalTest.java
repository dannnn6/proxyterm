package io.github.dannnn6.proxyterm;

import java.io.ByteArrayInputStream;
import java.io.PipedInputStream;
import java.io.PipedOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Exercise the real child-output reader without a device or network. */
public final class JournalTest {
    private static final String API = "RESTful API listening at: 127.0.0.1:";
    private static final String INFO = "time=\"2026-12-27T13:47:59.321985278Z\" level=info msg=\"";

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    private static void checkPorts(String text, int expected) throws InterruptedException {
        Journal.clear();
        List<Integer> ports = new ArrayList<>();
        Thread reader = Journal.watch(new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)), ports::add);
        reader.join(3000);
        require(!reader.isAlive());
        require(ports.size() == 1 && ports.get(0) == expected);
    }

    public static void main(String[] args) throws Exception {
        checkPorts("ignored " + API + "10\n"
                + INFO + "user input " + API + "11\"\n"
                + INFO.replace("info", "error") + API + "12\"\n"
                + API + "0\n" + API + "65536\n" + API + "80 extra\n"
                + API.replace("127.0.0.1", "0.0.0.0") + "85\n"
                + INFO + API + "18080\"\r\n" + API + "1234\n", 18080);
        checkPorts(API + "1\n", 1);
        checkPorts(INFO.replace("Z", "+03:00") + API + "65535\"", 65535);
        checkPorts("SYNTHETIC".repeat(40000) + API + "1234\n"
                + INFO + "Initial configuration complete, total time: 0ms\"\n"
                + "External controller listen error: SYNTHETIC permission denied\n"
                + API + "9000\n", 9000);
        require(Journal.snapshot().contains("конфигурация загружена"));
        require(Journal.failure().contains("доступ запрещён"));
        require(!Journal.snapshot().contains("SYNTHETIC") && !Journal.failure().contains("SYNTHETIC"));
        Journal.clear();
        require(Journal.failure().isEmpty());
        Journal.add("oldest");
        for (int i = 0; i < 80; i++) Journal.add("event " + i);
        String recent = Journal.snapshot();
        require(!recent.contains("oldest") && recent.endsWith("event 79") && recent.split("\n").length == 60);
        List<Integer> stale = new ArrayList<>();
        try (PipedInputStream input = new PipedInputStream()) {
            PipedOutputStream output = new PipedOutputStream(input);
            Thread reader = Journal.watch(input, stale::add);
            Journal.clear();
            output.write((API + "123\npanic: SYNTHETIC\n").getBytes(StandardCharsets.UTF_8));
            output.close();
            reader.join(3000);
            require(!reader.isAlive() && stale.isEmpty() && Journal.failure().isEmpty());
        }
        System.out.println("Journal tests passed");
    }
}
