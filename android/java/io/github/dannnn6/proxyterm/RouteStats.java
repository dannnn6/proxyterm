package io.github.dannnn6.proxyterm;

import java.util.Locale;

/** One instance per core session. Keep aggregate counters only. */
final class RouteStats {
    private static final Locale RU = Locale.forLanguageTag("ru");
    private long previousMillis = -1;
    private long previousDown, previousUp;

    String update(long downloadTotal, long uploadTotal, int count, long nowMillis) {
        long elapsed = nowMillis - previousMillis;
        String down = "—", up = "—";
        if (previousMillis >= 0 && elapsed > 0 && downloadTotal >= previousDown && uploadTotal >= previousUp) {
            down = speed(downloadTotal - previousDown, elapsed);
            up = speed(uploadTotal - previousUp, elapsed);
        }
        previousMillis = nowMillis;
        previousDown = downloadTotal;
        previousUp = uploadTotal;
        return "↓ " + down + "   ↑ " + up + "   ·   Соединений " + count;
    }

    private static String speed(long bytes, long elapsedMillis) {
        double bits = bytes * 8000.0 / elapsedMillis;
        if (bits >= 1_000_000) return String.format(RU, "%.1f Мбит/с", bits / 1_000_000);
        if (bits >= 1000) return String.format(RU, "%.1f кбит/с", bits / 1000);
        return String.format(RU, "%.0f бит/с", bits);
    }
}
