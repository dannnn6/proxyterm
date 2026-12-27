package io.github.dannnn6.proxyterm;

/** Offline checks with synthetic data. */
public final class RouteStatsTest {
    private static void expect(String expected, String actual) {
        if (!expected.equals(actual)) throw new AssertionError("Unexpected value: " + actual);
    }

    public static void main(String[] args) {
        RouteStats stats = new RouteStats();
        expect("↓ —   ↑ —   ·   Соединений 0", stats.update(1_000_000, 20, 0, 0));
        expect("↓ 2,0 Мбит/с   ↑ 1,0 кбит/с   ·   Соединений 3",
                stats.update(1_500_000, 270, 3, 2000));
        expect("↓ 0 бит/с   ↑ 80 бит/с   ·   Соединений 1",
                stats.update(1_500_000, 275, 1, 2500));
        expect("↓ —   ↑ —   ·   Соединений 0", stats.update(0, 0, 0, 3000));
        expect("↓ —   ↑ —   ·   Соединений 0", stats.update(0, 0, 0, 3000));

        System.out.println("RouteStats tests passed");
    }
}
