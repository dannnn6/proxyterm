package io.github.dannnn6.proxyterm;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** One instance per child. Only direct, non-redirecting HTTP to its loopback API. */
final class Controller {
    final String secret = UUID.randomUUID().toString();
    private volatile int port;

    void listening(int port) {
        this.port = port;
    }

    boolean available() {
        return port != 0;
    }

    String get(String path, int timeout) throws IOException {
        if (!available()) throw new IOException("API port unknown");
        try (Socket client = new Socket(Proxy.NO_PROXY)) {
            client.connect(new InetSocketAddress("127.0.0.1", port), 500);
            client.setSoTimeout(timeout);
            String http = "GET " + path + " HTTP/1.0\r\nHost: 127.0.0.1:" + port
                    + "\r\nAuthorization: Bearer " + secret + "\r\nConnection: close\r\n\r\n";
            client.getOutputStream().write(http.getBytes(StandardCharsets.US_ASCII));
            InputStream in = client.getInputStream();
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            byte[] buf = new byte[2048];
            int len;
            while ((len = in.read(buf)) != -1) {
                if (bytes.size() + len > 65536) throw new IOException("Oversized API response");
                bytes.write(buf, 0, len);
            }
            String response = bytes.toString("UTF-8");
            int boundary = response.indexOf("\r\n\r\n");
            if (boundary < 0 || !response.startsWith("HTTP/1.") || !response.startsWith("200 ", 9)) {
                if (response.startsWith("401 ", 9)) throw new Unauthorized();
                throw new IOException("API error");
            }
            return response.substring(boundary + 4);
        }
    }

    static final class Unauthorized extends IOException {}
}
