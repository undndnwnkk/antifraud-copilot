package httpserver_test

import (
	"context"
	"io"
	"log/slog"
	"net"
	"net/http"
	"testing"
	"time"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
)

func discardLogger() *slog.Logger { return slog.New(slog.DiscardHandler) }

func listenLocal(t *testing.T) net.Listener {
	t.Helper()
	var lc net.ListenConfig
	ln, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	return ln
}

func TestRun_PortInUse(t *testing.T) {
	busy := listenLocal(t)
	defer busy.Close()

	cfg := httpserver.Config{Port: busy.Addr().(*net.TCPAddr).Port}

	done := make(chan error, 1)
	go func() {
		done <- httpserver.Run(t.Context(), cfg, http.NotFoundHandler(), discardLogger())
	}()

	select {
	case err := <-done:
		if err == nil {
			t.Fatal("Run returned nil on a busy port, want error")
		}
	case <-time.After(2 * time.Second):
		t.Fatal("Run did not return on a busy port; process would hang alive")
	}
}

func TestServe_GracefulShutdown(t *testing.T) {
	ln := listenLocal(t)

	handler := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = io.WriteString(w, "pong")
	})

	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)
	go func() {
		done <- httpserver.Serve(ctx, ln, handler, discardLogger())
	}()

	req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, "http://"+ln.Addr().String()+"/", http.NoBody)
	if err != nil {
		t.Fatal(err)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("request to running server: %v", err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if string(body) != "pong" {
		t.Fatalf("body = %q, want %q", body, "pong")
	}

	cancel()

	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("Serve returned %v after graceful shutdown, want nil", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("Serve did not return after context cancel")
	}
}
