package main

import (
	"context"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"github.com/joho/godotenv"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/logging"
)

const (
	serviceName = "case-api"
	defaultPort = 8083
)

func main() {
	log := logging.New(serviceName)
	slog.SetDefault(log)

	if err := run(log); err != nil {
		log.Error("service failed", "error", err)
		os.Exit(1)
	}
}

func run(log *slog.Logger) error {
	_ = godotenv.Load() // optional .env for local runs

	cfg, err := httpserver.LoadConfig(defaultPort)
	if err != nil {
		return err
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	mux := http.NewServeMux()
	health.Register(mux)

	return httpserver.Run(ctx, cfg, mux, log)
}
