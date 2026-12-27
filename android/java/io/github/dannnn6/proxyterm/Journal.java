package io.github.dannnn6.proxyterm;

import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayDeque;
import java.util.Locale;
import java.util.function.IntConsumer;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** In-memory events for the most recent attempt. Never store raw core output. */
final class Journal {
    private static final DateTimeFormatter CLOCK = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT);
    private static final String LISTEN = "RESTful API listening at: 127\\.0\\.0\\.1:([1-9][0-9]{0,4})";
    private static final Pattern API = Pattern.compile("(?:" + LISTEN
            + "|time=\"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            + "(?:\\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})\" level=info msg=\"" + LISTEN + "\")\\r?");
    private static final Pattern YAML_LINE = Pattern.compile(
            "^yaml: (?:unmarshal errors:\\\\n +)?line ([1-9][0-9]{0,3}):");
    private static final ArrayDeque<String> lines = new ArrayDeque<>();
    private static long attempt;
    private static String lastFailure = "";

    private Journal() {}

    static synchronized void clear() {
        attempt++;
        lines.clear();
        lastFailure = "";
    }

    /** Only for app-generated descriptions, never exception messages or profile data. */
    static synchronized void add(String trustedText) {
        if (lines.size() == 60) lines.removeFirst();
        String text = trustedText.length() > 200 ? trustedText.substring(0, 199) + "…" : trustedText;
        lines.addLast(CLOCK.format(LocalTime.now()) + "  " + text);
    }

    static synchronized String snapshot() {
        return lines.isEmpty() ? "Событий пока нет" : String.join("\n", lines);
    }

    static synchronized String failure() {
        return lastFailure;
    }

    static synchronized Thread watch(InputStream input, IntConsumer onApi) {
        long session = attempt;
        Thread reader = new Thread(() -> drain(input, session, onApi), "ProxyTerm-journal");
        reader.setDaemon(true);
        reader.start();
        return reader;
    }

    private static void drain(InputStream input, long session, IntConsumer onApi) {
        try (InputStreamReader reader = new InputStreamReader(input, StandardCharsets.UTF_8)) {
            // A malformed node can cause a very long diagnostic. Keep only a bounded prefix.
            char[] buf = new char[4096];
            StringBuilder line = new StringBuilder();
            int n;
            while ((n = reader.read(buf)) != -1) {
                for (int i = 0; i < n; i++) {
                    if (buf[i] == '\n') {
                        if (record(session, line.toString(), onApi)) onApi = null;
                        line.setLength(0);
                    } else if (line.length() < 1024) {
                        line.append(buf[i]);
                    }
                }
            }
            if (line.length() > 0) record(session, line.toString(), onApi);
        } catch (IOException ignored) {
            // Process termination can close the pipe while a read is pending.
        }
    }

    /** Parse only known diagnostics. The original error may quote the entire profile. */
    private static String configFailure(String message) {
        String detail = message.substring(message.indexOf(':') + 1).trim().toLowerCase(Locale.ROOT);
        if (detail.startsWith("yaml:")) {
            Matcher line = YAML_LINE.matcher(detail);
            String where = line.find() ? " · строка " + Integer.parseInt(line.group(1)) : "";
            if (detail.contains("unknown escape"))
                return "YAML · ошибка экранирования" + where;
            if (detail.contains("cannot unmarshal"))
                return "YAML · неверный тип значения" + where;
            if (detail.contains("already defined"))
                return "YAML · повторяющийся ключ" + where;
            return "YAML · ошибка синтаксиса" + where;
        }
        if (detail.contains("path is not subpath of home directory"))
            return "Файл вне разрешённого каталога";
        if (detail.contains("no such file or directory")) return "Файл конфигурации не найден";
        if (detail.startsWith("configuration file") && detail.contains("is empty"))
            return "Пустая конфигурация";
        if (detail.startsWith("open ") || detail.startsWith("read ") || detail.startsWith("stat "))
            return "Не удалось прочитать конфигурацию";
        if (detail.contains("proxy provider")) return "Ошибка источника списка серверов";
        if (detail.contains("proxy group")) return "Ошибка группы серверов";
        if (detail.startsWith("proxy ")) return "Ошибка параметров узла";
        if (detail.startsWith("rules[") || detail.startsWith("rule["))
            return "Ошибка правил маршрутизации";
        if (detail.contains("dns") || detail.contains("nameserver")) return "Ошибка настройки DNS";
        if (detail.startsWith("tun ") || detail.contains("tun stack") || detail.contains("file-descriptor"))
            return "Ошибка параметров TUN";
        return "Конфигурация отклонена";
    }

    private static synchronized boolean record(long session, String line, IntConsumer onApi) {
        if (session != attempt) return false;
        if (onApi != null) {
            Matcher match = API.matcher(line);
            if (match.matches()) {
                int port = Integer.parseInt(match.group(1) != null ? match.group(1) : match.group(2));
                if (port <= 65535) {
                    onApi.accept(port);
                    add("Mihomo · API запущен");
                    return true;
                }
            }
        }
        int marker = line.indexOf(" msg=\"");
        String message = marker < 0 ? line : line.substring(marker + 6);
        String error;
        if (message.startsWith("ProxyTerm node DNS: system ok")) {
            add("DNS узла · адрес получен через Android");
            return false;
        } else if (message.startsWith("ProxyTerm node DNS: DoH ok")) {
            add("DNS узла · адрес получен через резервный DoH");
            return false;
        } else if (message.startsWith("ProxyTerm node DNS: both failed")) {
            add("DNS узла · Android и резервный DoH не вернули IPv4");
            return false;
        } else if (message.startsWith("Start initial configuration in progress")) {
            add("Mihomo · проверка параметров конфигурации");
            return false;
        } else if (message.startsWith("Initial configuration complete")) {
            add("Mihomo · конфигурация загружена");
            return false;
        } else if (message.startsWith("Mixed(http+socks) proxy listening at:")) {
            add("Mihomo · порт HTTP и SOCKS5 открыт");
            return false;
        } else if (message.startsWith("[TUN] Tun adapter listening at:")) {
            add("Mihomo · интерфейс TUN запущен");
            return false;
        } else if (message.startsWith("External controller ") && message.contains("error:")) {
            error = "Сбой локального API";
        } else if (message.startsWith("Start Mixed(http+socks) server error:")) {
            error = "Не удалось открыть порт прокси";
        } else if (message.startsWith("Start TUN listening error:")) {
            error = "Не удалось запустить TUN";
        } else if (message.startsWith("initial proxy provider ")) {
            error = "Не удалось загрузить список серверов";
        } else if (message.startsWith("Parse config error:") || message.startsWith("Initial configuration error:")) {
            error = configFailure(message);
        } else if (message.startsWith("Initial configuration directory error:")) {
            error = "Каталог конфигурации недоступен";
        } else if (message.startsWith("CANNOT LINK EXECUTABLE")) {
            error = "Android не смог загрузить исполняемый файл";
        } else if (message.startsWith("panic:") || message.startsWith("fatal error:") || line.contains(" level=fatal ")) {
            error = "Критическая ошибка ядра";
        } else {
            return false;
        }
        if (message.contains("permission denied")) error += " · доступ запрещён";
        else if (message.contains("address already in use")) error += " · адрес занят";
        else if (message.contains("bad file descriptor")) error += " · неверный дескриптор";
        lastFailure = error;
        add("Mihomo · " + error);
        return false;
    }
}
