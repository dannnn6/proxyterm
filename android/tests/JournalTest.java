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

    private static void checkConfig(String detail, String expected) throws InterruptedException {
        Journal.clear();
        String text = INFO + "Start initial configuration in progress\"\n"
                + INFO.replace("info", "fatal") + "Parse config error: " + detail
                + " https://example.invalid/SYNTHETIC\"\n";
        Thread reader = Journal.watch(new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)), null);
        reader.join(3000);
        require(!reader.isAlive());
        require(Journal.failure().equals(expected));
        String log = Journal.snapshot();
        require(log.contains("проверка параметров конфигурации"));
        require(log.endsWith("Mihomo · " + expected) && !log.contains("Mihomo · Mihomo"));
        require(!log.contains("SYNTHETIC") && !log.contains("example.invalid"));
    }

    public static void main(String[] args) throws Exception {
        checkConfig("yaml: line 7: found unknown escape character", "YAML · ошибка экранирования · строка 7");
        checkConfig("yaml: unmarshal errors:\\n  line 14: cannot unmarshal !!str SYNTHETIC into int",
                "YAML · неверный тип значения · строка 14");
        checkConfig("yaml: line 123456789: syntax error", "YAML · ошибка синтаксиса");
        checkConfig("parse proxy provider SYNTHETIC error: path is not subpath of home directory or SAFE_PATHS",
                "Файл вне разрешённого каталога");
        checkConfig("open /private/SYNTHETIC: permission denied", "Не удалось прочитать конфигурацию · доступ запрещён");
        checkConfig("stat /private/SYNTHETIC: no such file or directory", "Файл конфигурации не найден");
        checkConfig("parse proxy provider SYNTHETIC error: bad type", "Ошибка источника списка серверов");
        checkConfig("proxy group[0]: SYNTHETIC", "Ошибка группы серверов");
        checkConfig("DNS NameServer[0] format error: SYNTHETIC", "Ошибка настройки DNS");
        checkConfig("invalid tun stack SYNTHETIC", "Ошибка параметров TUN");
        checkConfig("opaque SYNTHETIC line 45: abc", "Конфигурация отклонена");
        checkPorts("ignored " + API + "10\n"
                + INFO + "user input " + API + "11\"\n"
                + INFO.replace("info", "error") + API + "12\"\n"
                + API + "0\n" + API + "65536\n" + API + "80 extra\n"
                + API.replace("127.0.0.1", "0.0.0.0") + "85\n"
                + INFO + API + "18080\"\r\n" + API + "1234\n", 18080);
        checkPorts(API + "1\n", 1);
        checkPorts(INFO + "ProxyTerm node DNS: system ok\"\n"
                + INFO + "ProxyTerm node DNS: DoH ok\"\n"
                + INFO + "ProxyTerm node DNS: both failed\"\n"
                + INFO + "SYNTHETIC private host\"\n" + API + "8001\n", 8001);
        require(Journal.snapshot().contains("адрес получен через Android"));
        require(Journal.snapshot().contains("резервный DoH не вернули IPv4"));
        require(Journal.snapshot().contains("через резервный DoH"));
        require(Journal.failure().isEmpty() && !Journal.snapshot().contains("SYNTHETIC"));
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
