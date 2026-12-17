package caseapi

import (
	"context"
	"log/slog"

	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

type CaseCreator interface {
	CreateFromAlerts(ctx context.Context, alerts []Alert, autoInvestigate bool) (int, error)
}

type DeadLetters interface {
	Send(ctx context.Context, rec *kgo.Record, reason error) error
}

type AlertHandler struct {
	store   CaseCreator
	dlq     DeadLetters
	auto    bool
	log     *slog.Logger
	backoff retry.Backoff
}

func NewAlertHandler(store CaseCreator, dlq DeadLetters, autoInvestigate bool, log *slog.Logger, backoff retry.Backoff) *AlertHandler {
	return &AlertHandler{store: store, dlq: dlq, auto: autoInvestigate, log: log, backoff: backoff}
}

func (h *AlertHandler) Handle(ctx context.Context, records []*kgo.Record) error {
	alerts := make([]Alert, 0, len(records))
	invalid := 0
	for _, rec := range records {
		a, decodeErr := DecodeAlert(rec.Value)
		if decodeErr != nil {
			invalid++
			h.log.Warn("alert sent to the dead letter topic", "partition", rec.Partition, "offset", rec.Offset, "error", decodeErr)
			if err := retry.Until(ctx, h.log, h.backoff, "dead letter", func(ctx context.Context) error {
				return h.dlq.Send(ctx, rec, decodeErr)
			}); err != nil {
				return err
			}
			continue
		}
		alerts = append(alerts, a)
	}
	created := 0
	if err := retry.Until(ctx, h.log, h.backoff, "create cases", func(ctx context.Context) error {
		var err error
		created, err = h.store.CreateFromAlerts(ctx, alerts, h.auto)
		return err
	}); err != nil {
		return err
	}
	h.log.Info("alerts handled", "received", len(records), "created", created,
		"duplicates", len(alerts)-created, "invalid", invalid)
	return nil
}
