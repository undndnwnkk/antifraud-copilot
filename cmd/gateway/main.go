package main

import (
	"context"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"syscall"

	"github.com/joho/godotenv"

	"github.com/undndnwnkk/antifraud-copilot/internal/gateway"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/logging"
)

const (
	serviceName = "gateway"
	defaultPort = 8080
)

func main() {
	log := logging.New(serviceName)
	slog.SetDefault(log)

	if len(os.Args) > 1 && os.Args[1] == health.ProbeCommand {
		os.Exit(probe())
	}

	if err := run(log); err != nil {
		log.Error("service failed", "error", err)
		os.Exit(1)
	}
}

func probe() int {
	cfg, err := httpserver.LoadConfig(defaultPort)
	if err != nil {
		return 1
	}
	if err := health.Probe(context.Background(), cfg.Port); err != nil {
		return 1
	}
	return 0
}

func run(log *slog.Logger) error {
	_ = godotenv.Load()

	httpCfg, err := httpserver.LoadConfig(defaultPort)
	if err != nil {
		return err
	}
	var r envconfig.Reader
	authCfg := auth.LoadConfig(&r)
	cfg, cfgErr := gateway.LoadConfig(&r)
	if err := r.Err(); err != nil {
		return fmt.Errorf("config: %w", err)
	}
	if cfgErr != nil {
		return fmt.Errorf("config: %w", cfgErr)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	verifier, err := auth.NewVerifier(ctx, authCfg, log)
	if err != nil {
		return err
	}
	log.Info("starting", "case_api", cfg.CaseAPIURL.String(), "issuer", authCfg.Issuer)
	return httpserver.Run(ctx, httpCfg, gateway.NewHandler(cfg, verifier, log), log)
}
