<h1 align="center"><img src="brand/banner.png" alt="ProxyTerm" width="100%"></h1>

A terminal-first Mihomo client for Linux servers, with independent desktop
and Android clients. The current interface is in Russian. The Android app is experimental.

[Releases](https://github.com/dannnn6/proxyterm/releases) · [Russian README](../README.md) · [Security](../SECURITY.md)

## Linux server

Use x86-64 Linux, systemd, Python 3.10+ and sudo. On Ubuntu, from a trusted checkout,
run `sudo bash install.sh`. Enter a standard HTTPS subscription URL at the hidden
prompt. A plain or Base64 list of share URIs is supported. Provider YAML and
Crypt5 links are unsupported.

Open `sudo proxyterm tui`. Use Tab, arrow keys and Enter. Press P to test both ports,
C to toggle traffic, U to update your subscription and Q to exit. The background
service keeps running. Configure your app to use SOCKS5 on 127.0.0.1:18082 or HTTP
on 127.0.0.1:18083. For a remote server, forward the port to your local machine.

```bash
ssh -N -L 127.0.0.1:18082:127.0.0.1:18082 user@server
```

Run `sudo -u proxyterm proxyterm route example.org` on the server to compare HTTPS
over both listeners. A 403 or 429 still indicates an HTTP response. Direct comparison
is optional and can expose your IP. Before trying TUN over SSH, prepare independent
console access. A three-minute rollback timer is a precaution, not a recovery guarantee.

## Other clients

- Linux desktop and Windows portable each run a local proxy on ports 28082/28083.
  Import the profile, install the core from the GUI and connect. Windows can configure
  the current user's system HTTP proxy, which affects apps that honor OS proxy settings.
  Closing the window stops the core and restores any owned proxy settings.
  Check the exit IP for each local port from the app. No desktop TUN is provided.
- Android 9+ ARM64 runs a loopback proxy or an experimental IPv4 VPN. Preview signing
  keys may differ between releases, requiring removal of the previous preview and its data.

Only the Linux server automates subscription updates. Its optional X-HWID header
is disabled by default and uses a random installation ID. Never share credentials or logs
in a public issue. See [contributing](../CONTRIBUTING.md) to build from source.
