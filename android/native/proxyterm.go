// ProxyTerm additions to Mihomo, 2026-12-27. Compiled in hub/route under GPL-3.0.
package route

import (
	"context"
	"crypto/tls"
	"errors"
	"io"
	"net"
	stdhttp "net/http"
	"net/netip"
	"strings"
	"time"

	"github.com/metacubex/chi"
	"github.com/metacubex/chi/render"
	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/component/resolver"
	C "github.com/metacubex/mihomo/constant"
	"github.com/metacubex/mihomo/tunnel"
	"github.com/metacubex/mihomo/tunnel/statistic"
)

// Register inside the controller's authenticated group. No separate listener.
func init() {
	Register(func(r chi.Router) {
		r.Get("/proxyterm/stats", proxyTermStats)
		r.Get("/proxyterm/ip", proxyTermIP)
		r.Get("/proxyterm/probe", proxyTermProbe)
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
	running := tunnel.Status() == tunnel.Running
	nodes := 0
	if running {
		if provider := tunnel.Providers()["subscription"]; provider != nil {
			nodes = provider.Count()
		}
	}
	render.JSON(w, r, render.M{
		"up": up, "down": down, "active": count, "running": running, "nodes": nodes,
	})
}

// The VPN excludes our UID. Only use Route, without a direct fallback.
// Callers supply fixed HTTPS endpoints. RoundTrip does not follow redirects.
func proxyTermRequest(ctx context.Context, endpoint string) (*stdhttp.Response, string) {
	proxy, ok := tunnel.Proxies()["Route"]
	if !ok || proxy.Type() != C.URLTest {
		return nil, "missing"
	}
	req, err := stdhttp.NewRequestWithContext(ctx, stdhttp.MethodGet, endpoint, nil)
	if err != nil {
		return nil, "network"
	}
	metadata := C.Metadata{NetWork: C.TCP, Host: req.URL.Hostname(), DstPort: 443}
	node := proxy.Unwrap(&metadata, false)
	if node == nil {
		return nil, "missing"
	}
	switch node.Type() {
	case C.Reject, C.RejectDrop, C.Direct, C.Pass, C.PassRule:
		return nil, "rejected"
	}
	transport := &stdhttp.Transport{
		DisableKeepAlives: true,
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			target := metadata
			return proxy.DialContext(ctx, &target)
		},
	}
	res, err := transport.RoundTrip(req)
	if err != nil {
		return nil, proxyTermFailure(err)
	}
	return res, "ok"
}

// No raw errors leave the core. They can contain upstream credentials and addresses.
func proxyTermFailure(err error) string {
	var dnsErr *net.DNSError
	var timeout net.Error
	var certErr *tls.CertificateVerificationError
	var op *net.OpError
	switch {
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &timeout) && timeout.Timeout():
		return "timeout"
	case errors.As(err, &dnsErr), errors.Is(err, resolver.ErrIPNotFound),
		strings.Contains(err.Error(), "dns resolve failed"), strings.Contains(err.Error(), "/etc/resolv.conf"):
		return "dns"
	case errors.As(err, &certErr), strings.Contains(err.Error(), "tls:"), strings.Contains(err.Error(), "x509:"):
		return "tls"
	case errors.As(err, &op) && op.Op == "dial", strings.Contains(err.Error(), "connect failed"):
		return "connect"
	default:
		return "network"
	}
}

func proxyTermProbe(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 7*time.Second)
	defer cancel()
	start := time.Now()
	res, result := proxyTermRequest(ctx, "https://www.google.com/generate_204")
	var delay int64
	status := 0
	if res != nil {
		defer res.Body.Close()
		status = res.StatusCode
		if status == stdhttp.StatusNoContent {
			delay = time.Since(start).Milliseconds()
			if delay == 0 {
				delay = 1
			}
		} else {
			result = "http"
		}
	}
	render.JSON(w, r, render.M{"result": result, "delay": delay, "status": status})
}

func proxyTermIP(w http.ResponseWriter, r *http.Request) {
	ip := proxyTermExitIP(r.Context())
	if ip == "" {
		render.Status(r, http.StatusBadGateway)
	}
	render.JSON(w, r, render.M{"ip": ip})
}

func proxyTermExitIP(ctx context.Context) string {
	ctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	res, _ := proxyTermRequest(ctx, "https://api.ipify.org/")
	if res == nil {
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
