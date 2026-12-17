package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/joho/godotenv"
	"golang.org/x/sync/errgroup"

	"github.com/undndnwnkk/antifraud-copilot/internal/caseapi"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/kafka"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/logging"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

const (
	serviceName   = "case-api"
	defaultPort   = 8083
	consumerGroup = "case-api"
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
	kafkaCfg := kafka.LoadConfig(&r)
	dbCfg := caseapi.LoadDBConfig(&r)
	authCfg := auth.LoadConfig(&r)
	autoInvestigate := r.Bool("AUTO_INVESTIGATE", false)
	outboxInterval := r.Duration("OUTBOX_POLL_INTERVAL", 500*time.Millisecond)
	if err := r.Err(); err != nil {
		return fmt.Errorf("config: %w", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	store, err := caseapi.OpenStore(ctx, dbCfg)
	if err != nil {
		return err
	}
	defer store.Close()

	verifier, err := auth.NewVerifier(ctx, authCfg, log)
	if err != nil {
		return err
	}

	producer, err := kafka.NewProducer(kafkaCfg)
	if err != nil {
		return err
	}
	defer producer.Close()

	consumer, err := kafka.NewConsumer(kafkaCfg, consumerGroup, kafka.TopicAlerts)
	if err != nil {
		return err
	}
	defer consumer.Close()

	alerts := caseapi.NewAlertHandler(store, kafka.NewDLQ(producer, kafka.TopicAlertsDLQ), autoInvestigate, log, retry.Default)
	relay := caseapi.NewRelay(store.Pool(), producer, log, outboxInterval, 500)
	handler := caseapi.NewHandler(store, verifier, log)
	log.Info("starting", "auto_investigate", autoInvestigate, "issuer", authCfg.Issuer)

	g, ctx := errgroup.WithContext(ctx)
	g.Go(func() error { return kafka.Consume(ctx, consumer, kafkaCfg.MaxRecords, alerts.Handle, log) })
	g.Go(func() error { return relay.Run(ctx) })
	g.Go(func() error { return httpserver.Run(ctx, httpCfg, handler, log) })
	if err := g.Wait(); err != nil && !errors.Is(err, context.Canceled) {
		return err
	}
	return nil
}
