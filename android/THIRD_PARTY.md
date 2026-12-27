# Third-party software

This APK redistributes [Mihomo v1.19.34](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.34)
by MetaCubeX and contributors, modified for ProxyTerm on 2026-12-27 and 2026-12-28. Mihomo is licensed
under the GNU General Public License, version 3. See `assets/MIHOMO-LICENSE.txt` inside the APK.

* [Pinned source commit](https://github.com/MetaCubeX/mihomo/tree/0455d0d28c4526937380505153e65a843d8612e8)
* ProxyTerm modification: skip reading the privileged Android package database for an
  externally supplied TUN file descriptor. Android VpnService chooses the applications.
* ProxyTerm also adds authenticated routes for aggregate traffic counters, provider readiness,
  an HTTP 204 probe and an optional exit IPv4 lookup via Route in `hub/route/proxyterm.go`.
* Proxy host IPv4 lookup uses the platform resolver before the configured fallback
  in `hub/executor/proxyterm_dns.go`. The Android build enables CGO with the NDK.
* Build command and toolchain: see `android/build.sh` in the matching ProxyTerm source release.
* Distribute the corresponding modified source archive `mihomo-1.19.34-source.tar.gz`
  and the matching ProxyTerm sources alongside the APK. The archive contains the
  applied change and a copy of the patch (`PROXYTERM.patch`).

The APK's `libmihomo.so` is a standalone executable, renamed to let Android install
it into the read-only app native library directory. ProxyTerm starts it as a separate
process. ProxyTerm does not represent or claim endorsement by MetaCubeX.
