package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	_ "time/tzdata"

	"github.com/joho/godotenv"
	"golang.org/x/sync/errgroup"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/kafka"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/logging"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
	"github.com/undndnwnkk/antifraud-copilot/internal/scoring"
)

const (
	serviceName   = "scoring"
	defaultPort   = 8082
	consumerGroup = "scoring"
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
	redisCfg, redisErr := scoring.LoadRedisConfig(&r)
	if err := errors.Join(r.Err(), redisErr); err != nil {
		return fmt.Errorf("config: %w", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	state, err := scoring.OpenRedis(ctx, redisCfg)
	if err != nil {
		return err
	}
	defer func() { _ = state.Close() }()

	producer, err := kafka.NewProducer(kafkaCfg)
	if err != nil {
		return err
	}
	defer producer.Close()

	consumer, err := kafka.NewConsumer(kafkaCfg, consumerGroup, kafka.TopicPayments)
	if err != nil {
		return err
	}
	defer consumer.Close()

	svc := scoring.NewService(state, scoring.NewKafkaPublisher(producer, kafka.TopicAlerts), log, retry.Default)

	mux := http.NewServeMux()
	health.Register(mux)

	g, ctx := errgroup.WithContext(ctx)
	g.Go(func() error {
		return kafka.Consume(ctx, consumer, kafkaCfg.MaxRecords, svc.Handle, log)
	})
	g.Go(func() error {
		return httpserver.Run(ctx, httpCfg, mux, log)
	})
	if err := g.Wait(); err != nil && !errors.Is(err, context.Canceled) {
		return err
	}
	return nil
}
