// ProxyTerm Android changes to Mihomo, 2026-12-28. GPL-3.0.
package executor

import (
	"context"
	"net"
	"net/netip"
	"sync"
	"time"

	"github.com/metacubex/mihomo/component/resolver"
	"github.com/metacubex/mihomo/log"
)

// Resolve only the upstream proxy host here. Client DNS remains on the routed
// resolver. Mihomo overrides net.DefaultResolver in main, so we need our own.
// Android's cgo resolver uses bionic getaddrinfo and the active network's DNS.
type proxyTermDNS struct {
	resolver.Resolver
	lookup   func(context.Context, string, string) ([]netip.Addr, error)
	systemOK sync.Once
	dohOK    sync.Once
	failed   sync.Once
}

func newProxyTermDNS(fallback resolver.Resolver) *proxyTermDNS {
	system := &net.Resolver{}
	return &proxyTermDNS{Resolver: fallback, lookup: system.LookupNetIP}
}

// ProxyTerm is IPv4-only. Preserve literal addresses without performing DNS.
func (r *proxyTermDNS) LookupIP(ctx context.Context, host string) ([]netip.Addr, error) {
	return r.LookupIPv4(ctx, host)
}

func (r *proxyTermDNS) LookupIPv4(ctx context.Context, host string) ([]netip.Addr, error) {
	if ip, err := netip.ParseAddr(host); err == nil {
		if !ip.Unmap().Is4() {
			return nil, resolver.ErrIPVersion
		}
		return []netip.Addr{ip.Unmap()}, nil
	}
	// Leave time in the original dial context for the configured DoH servers.
	attempt, cancel := context.WithTimeout(ctx, 1800*time.Millisecond)
	addresses, err := r.lookup(attempt, "ip4", host)
	cancel()
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if err == nil {
		v4 := make([]netip.Addr, 0, len(addresses))
		for _, address := range addresses {
			if ip := address.Unmap(); ip.Is4() {
				v4 = append(v4, ip)
			}
		}
		if len(v4) > 0 {
			r.systemOK.Do(func() { log.Infoln("ProxyTerm node DNS: system ok") })
			return v4, nil
		}
	}
	ips, err := r.Resolver.LookupIPv4(ctx, host)
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if err != nil || len(ips) == 0 {
		r.failed.Do(func() { log.Warnln("ProxyTerm node DNS: both failed") })
		return nil, resolver.ErrIPNotFound
	}
	r.dohOK.Do(func() { log.Infoln("ProxyTerm node DNS: DoH ok") })
	return ips, nil
}
