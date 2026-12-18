package health_test

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
)

func port(t *testing.T, srv *httptest.Server) int {
	t.Helper()
	_, raw, err := net.SplitHostPort(srv.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	p, err := strconv.Atoi(raw)
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func TestProbe(t *testing.T) {
	ok := httptest.NewServer(newMux())
	defer ok.Close()
	if err := health.Probe(context.Background(), port(t, ok)); err != nil {
		t.Errorf("healthy server: %v", err)
	}

	broken := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer broken.Close()
	if err := health.Probe(context.Background(), port(t, broken)); err == nil {
		t.Error("503 accepted")
	}

	closed := httptest.NewServer(newMux())
	p := port(t, closed)
	closed.Close()
	if err := health.Probe(context.Background(), p); err == nil {
		t.Error("closed port accepted")
	}
}
