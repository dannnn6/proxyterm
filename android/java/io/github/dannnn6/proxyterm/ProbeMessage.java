package io.github.dannnn6.proxyterm;

/** Only display known results. Never print raw network errors, hostnames or credentials. */
final class ProbeMessage {
    private ProbeMessage() {}

    static String format(String result, int status, int delay) {
        switch (result) {
            case "ok":
                if (status == 204 && delay >= 0) return "Google · HTTP 204 · " + delay + " мс";
                return "Проверка маршрута · неожиданный ответ API";
            case "missing": return "Группа Route не загружена";
            case "dns": return "Ошибка DNS при подключении через узел";
            case "timeout": return "Google · истекло время ожидания ответа через узел";
            case "connect": return "Не удалось подключиться к узлу";
            case "tls": return "Ошибка защищённого соединения TLS";
            case "rejected": return "Ядро отклонило подключение через узел";
            case "http": return "Google · получен HTTP " + status + " вместо 204";
            default: return "Сетевая ошибка при проверке Google через узел";
        }
    }
}
