package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/joho/godotenv"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
)

type Config struct {
	Port string
}

func LoadConfig() (*Config, error) {
	_ = godotenv.Load()
	portStr, ok := os.LookupEnv("PORT")
	if !ok || portStr == "" {
		portStr = ":8080"
	}

	return &Config{
		Port: portStr,
	}, nil
}

func main() {
	cfg, err := LoadConfig()
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()

	if err != nil {
		slog.Error("error loading config", "error", err)
	}

	mux := http.NewServeMux()
	health.Register(mux)
	srv := http.Server{
		Addr:              cfg.Port,
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}
	go func() {
		slog.Info("server successfully started", "port", srv.Addr)

		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			slog.Error("error starting server", "error", err)
		}
	}()

	<-ctx.Done()
	slog.Info("signal received, stopping server...")

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	if err := srv.Shutdown(shutdownCtx); err != nil {
		slog.Info("forced shutdown", "error", err)
	}

	slog.Info("server exited gracefully")
}
