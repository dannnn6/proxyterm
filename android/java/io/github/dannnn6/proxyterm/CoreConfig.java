package io.github.dannnn6.proxyterm;

import java.util.UUID;

/** Shared by the APK and the host-side checks against the pinned Mihomo parser. */
final class CoreConfig {
    static final String TEST_URL = "https://www.google.com/generate_204";

    private CoreConfig() {}

    // Android JSONObject escapes '/' as '\/', unsupported by the pinned Go YAML scanner.
    // Only a port and a UUID can vary. Profile data belongs in subscription.txt.
    static String render(boolean vpn, int port, UUID secret) {
        if (port < 1024 || port > 65535) throw new IllegalArgumentException("Invalid port");
        String listener = vpn ? String.join("\n",
                "tun:",
                "  enable: true",
                "  stack: gvisor",
                "  file-descriptor: 3",
                "  mtu: 1500",
                "  auto-route: false",
                "  auto-detect-interface: false",
                "  dns-hijack:",
                "    - 'any:53'",
                "    - 'tcp://any:53'") : "mixed-port: " + port;
        return String.join("\n",
                "mode: rule",
                "log-level: info",
                "allow-lan: false",
                "ipv6: false",
                "find-process-mode: 'off'",
                "external-controller: '127.0.0.1:0'",
                "secret: '" + secret.toString() + "'",
                listener,
                "proxy-providers:",
                "  subscription:",
                "    type: file",
                "    path: './subscription.txt'",
                "    health-check:",
                "      enable: true",
                "      url: '" + TEST_URL + "'",
                "      interval: 300",
                "proxy-groups:",
                "  - name: Route",
                "    type: url-test",
                "    url: '" + TEST_URL + "'",
                "    interval: 300",
                "    empty-fallback: REJECT",
                "    use:",
                "      - subscription",
                "rules:",
                "  - MATCH,Route",
                "dns:",
                "  enable: true",
                "  ipv6: false",
                "  enhanced-mode: redir-host",
                "  respect-rules: true",
                "  nameserver:",
                "    - 'https://1.1.1.1/dns-query'",
                "    - 'https://8.8.8.8/dns-query'",
                "  proxy-server-nameserver:",
                // This standalone Android build cannot obtain DNS servers from /etc/resolv.conf.
                // Numeric DoH endpoints bootstrap the proxy host without consulting Route.
                "    - 'https://1.1.1.1/dns-query'",
                "    - 'https://8.8.8.8/dns-query'",
                "");
    }
}
