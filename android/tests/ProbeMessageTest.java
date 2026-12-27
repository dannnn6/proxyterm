package io.github.dannnn6.proxyterm;

public final class ProbeMessageTest {
    private static void expect(String code, int status, String marker) {
        String report = ProbeMessage.format(code, status, 321);
        if (!report.contains(marker) || report.contains("SECRET")) throw new AssertionError(report);
    }

    public static void main(String[] args) {
        expect("ok", 204, "HTTP 204 · 321 мс");
        expect("ok", 403, "неожиданный");
        expect("http", 403, "HTTP 403");
        expect("timeout", 0, "время");
        expect("dns", 0, "DNS");
        expect("tls", 0, "TLS");
        expect("connect", 0, "подключиться");
        expect("rejected", 0, "отклонило");
        expect("missing", 0, "Route");
        expect("SECRET", 0, "Сетевая");
        System.out.println("ProbeMessage tests passed");
    }
}
