package executor

import (
	"context"
	"errors"
	"net/netip"
	"testing"

	"github.com/metacubex/mihomo/component/resolver"
)

type testProxyDNS struct {
	resolver.Resolver
	calls int
	fail  bool
}

func (d *testProxyDNS) LookupIPv4(ctx context.Context, host string) ([]netip.Addr, error) {
	d.calls++
	if d.fail {
		return nil, errors.New("unavailable")
	}
	return []netip.Addr{netip.MustParseAddr("192.0.2.2")}, nil
}

func TestProxyTermNodeDNS(t *testing.T) {
	fallback := &testProxyDNS{}
	r := newProxyTermDNS(fallback)
	ctx := context.Background()
	calls := 0
	r.lookup = func(ctx context.Context, network, host string) ([]netip.Addr, error) {
		calls++
		if _, ok := ctx.Deadline(); !ok || network != "ip4" || host != "node.invalid" {
			t.Fatal("invalid lookup")
		}
		return []netip.Addr{netip.MustParseAddr("::ffff:192.0.2.1")}, nil
	}
	ips, err := r.LookupIP(ctx, "192.0.2.3")
	if err != nil || len(ips) != 1 || ips[0].String() != "192.0.2.3" || calls != 0 {
		t.Fatal("literal address should never be resolved")
	}
	ips, err = r.LookupIPv4(ctx, "node.invalid")
	if err != nil || len(ips) != 1 || ips[0].String() != "192.0.2.1" || calls != 1 || fallback.calls != 0 {
		t.Fatal("system resolution must precede DoH and normalize IPv4")
	}
	r.lookup = func(context.Context, string, string) ([]netip.Addr, error) {
		return nil, context.DeadlineExceeded
	}
	ips, err = r.LookupIP(ctx, "node.invalid")
	if err != nil || len(ips) != 1 || ips[0].String() != "192.0.2.2" || fallback.calls != 1 {
		t.Fatal("DoH fallback failed")
	}
	fallback.fail = true
	if _, err = r.LookupIP(ctx, "node.invalid"); !errors.Is(err, resolver.ErrIPNotFound) {
		t.Fatal("missing failure classification")
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if _, err = r.LookupIPv4(stopped, "node.invalid"); !errors.Is(err, context.Canceled) || fallback.calls != 2 {
		t.Fatal("lookup after disconnect")
	}
}
