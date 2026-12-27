package io.github.dannnn6.proxyterm;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;

/** Synthetic inputs only. No Android runtime, storage or outbound connections. */
public final class SubscriptionParserTest {
    private static final String NODE = "vless://example.invalid#sample";

    private static String base64(String value) {
        return Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }

    private static void rejected(String input, boolean crypt5) {
        try {
            SubscriptionParser.importProfile(input,
                    url -> { throw new AssertionError("Unexpected network request"); },
                    nodes -> { throw new AssertionError("Previous profile overwritten"); });
            throw new AssertionError("Invalid input accepted");
        } catch (IOException error) {
            if ((error instanceof SubscriptionParser.UnsupportedCrypt5) != crypt5)
                throw new AssertionError("Wrong error category", error);
            if (error.toString().contains("SYNTHETIC"))
                throw new AssertionError("Input leaked to diagnostic");
        }
    }

    public static void main(String[] args) throws IOException {
        for (String prefix : new String[]{"happ://crypt5/", "crypt5://", "HaPp://CRyPT5/", "CrYpT5://"}) {
            String sample = " \t\ufeff  " + prefix + "SYNTHETIC \r\n";
            rejected(sample, true);
            rejected(base64(sample), true);
            rejected(NODE + "\n" + sample, true);
        }
        rejected("broken*base64", false);
        rejected("happ://crypt50/SYNTHETIC", false);
        rejected("plain://SYNTHETIC", false);
        for (String input : new String[]{NODE, base64(NODE)}) {
            if (!SubscriptionParser.normalize(input).equals(List.of(NODE)))
                throw new AssertionError("Ordinary subscription changed");
        }
        System.out.println("SubscriptionParser tests passed");
    }
}
