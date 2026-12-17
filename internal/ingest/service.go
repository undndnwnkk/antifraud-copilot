package ingest

import (
	"context"
	"fmt"
	"log/slog"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

type Store interface {
	Existing(ctx context.Context, payments []payment.Payment) (map[uuid.UUID]bool, error)
	Insert(ctx context.Context, payments []payment.Payment) error
}

type DeadLetters interface {
	Send(ctx context.Context, rec *kgo.Record, reason error) error
}

type Stats struct {
	Received   int
	Inserted   int
	Duplicates int
	Invalid    int
}

type Service struct {
	store   Store
	dlq     DeadLetters
	log     *slog.Logger
	backoff retry.Backoff
}

func NewService(store Store, dlq DeadLetters, log *slog.Logger, backoff retry.Backoff) *Service {
	return &Service{store: store, dlq: dlq, log: log, backoff: backoff}
}

func (s *Service) Handle(ctx context.Context, records []*kgo.Record) error {
	stats, err := s.Process(ctx, records)
	if err != nil {
		return err
	}
	s.log.Info("batch stored", "received", stats.Received, "inserted", stats.Inserted,
		"duplicates", stats.Duplicates, "invalid", stats.Invalid)
	return nil
}

func (s *Service) Process(ctx context.Context, records []*kgo.Record) (Stats, error) {
	stats := Stats{Received: len(records)}
	seen := make(map[uuid.UUID]bool, len(records))
	batch := make([]payment.Payment, 0, len(records))
	for _, rec := range records {
		p, decodeErr := payment.Decode(rec.Key, rec.Value)
		if decodeErr != nil {
			stats.Invalid++
			s.log.Warn("payment sent to the dead letter topic", "topic", rec.Topic, "partition", rec.Partition,
				"offset", rec.Offset, "error", decodeErr)
			if err := retry.Until(ctx, s.log, s.backoff, "dead letter", func(ctx context.Context) error {
				return s.dlq.Send(ctx, rec, decodeErr)
			}); err != nil {
				return stats, err
			}
			continue
		}
		if seen[p.ID] {
			stats.Duplicates++
			continue
		}
		seen[p.ID] = true
		batch = append(batch, p)
	}

	var fresh []payment.Payment
	if err := retry.Until(ctx, s.log, s.backoff, "store payments", func(ctx context.Context) error {
		existing, err := s.store.Existing(ctx, batch)
		if err != nil {
			return err
		}
		fresh = make([]payment.Payment, 0, len(batch))
		for _, p := range batch {
			if !existing[p.ID] {
				fresh = append(fresh, p)
			}
		}
		return s.store.Insert(ctx, fresh)
	}); err != nil {
		return stats, fmt.Errorf("store batch: %w", err)
	}
	stats.Duplicates += len(batch) - len(fresh)
	stats.Inserted = len(fresh)
	return stats, nil
}
