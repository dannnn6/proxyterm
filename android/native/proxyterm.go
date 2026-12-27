// ProxyTerm additions to Mihomo, 2026-12-27. Compiled in hub/route under GPL-3.0.
package route

import (
	"context"
	"io"
	"net"
	stdhttp "net/http"
	"net/netip"
	"strings"
	"time"

	"github.com/metacubex/chi"
	"github.com/metacubex/chi/render"
	"github.com/metacubex/http"
	C "github.com/metacubex/mihomo/constant"
	"github.com/metacubex/mihomo/tunnel"
	"github.com/metacubex/mihomo/tunnel/statistic"
)

// Register inside the controller's authenticated group. No separate listener.
func init() {
	Register(func(r chi.Router) {
		r.Get("/proxyterm/stats", proxyTermStats)
		r.Get("/proxyterm/ip", proxyTermIP)
	})
}

func proxyTermStats(w http.ResponseWriter, r *http.Request) {
	manager := statistic.DefaultManager
	up, down := manager.Total()
	count := 0
	manager.Range(func(statistic.Tracker) bool {
		count++
		return true
	})
	render.JSON(w, r, render.M{"up": up, "down": down, "active": count})
}

// The VPN excludes our UID. Always dial through Route, never the default network.
// Keep the destination fixed and reject redirects, even for an authenticated caller.
func proxyTermIP(w http.ResponseWriter, r *http.Request) {
	ip := proxyTermExitIP(r.Context())
	if ip == "" {
		render.Status(r, http.StatusBadGateway)
	}
	render.JSON(w, r, render.M{"ip": ip})
}

func proxyTermExitIP(ctx context.Context) string {
	const host = "api.ipify.org"
	proxy, ok := tunnel.Proxies()["Route"]
	if !ok {
		return ""
	}
	transport := &stdhttp.Transport{
		DisableKeepAlives: true,
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return proxy.DialContext(ctx, &C.Metadata{NetWork: C.TCP, Host: host, DstPort: 443})
		},
	}
	ctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	req, err := stdhttp.NewRequestWithContext(ctx, stdhttp.MethodGet, "https://"+host+"/", nil)
	if err != nil {
		return ""
	}
	res, err := transport.RoundTrip(req)
	if err != nil {
		return ""
	}
	defer res.Body.Close()
	if res.StatusCode != stdhttp.StatusOK {
		return ""
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, 33))
	if err != nil || len(body) > 32 {
		return ""
	}
	ip, err := netip.ParseAddr(strings.TrimSpace(string(body)))
	if err != nil || !ip.Is4() {
		return ""
	}
	return ip.String()
}
