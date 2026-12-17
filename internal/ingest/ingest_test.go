package ingest_test

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/ingest"
	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

var (
	quiet  = slog.New(slog.DiscardHandler)
	fast   = retry.Backoff{Initial: time.Millisecond, Max: time.Millisecond}
	client = uuid.MustParse("11111111-1111-1111-1111-111111111111")
	valid  = map[string]any{
		"id":              "22222222-2222-2222-2222-222222222222",
		"ts":              "2026-11-01T10:00:00.123+00:00",
		"client_id":       client.String(),
		"card_id":         "33333333-3333-3333-3333-333333333333",
		"merchant_id":     "44444444-4444-4444-4444-444444444444",
		"device_id":       nil,
		"operation":       "purchase",
		"status":          "approved",
		"counterparty_id": nil,
		"amount_kopecks":  150000,
		"currency":        "RUB",
		"country":         "RU",
		"mcc":             "5411",
		"client_timezone": "Europe/Moscow",
	}
)

func record(t *testing.T, changes map[string]any) *kgo.Record {
	t.Helper()
	body := map[string]any{}
	for k, v := range valid {
		body[k] = v
	}
	for k, v := range changes {
		if v == nil {
			delete(body, k)
			continue
		}
		body[k] = v
	}
	value, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	return &kgo.Record{Topic: "payments", Key: []byte(client.String()), Value: value}
}

type fakeStore struct {
	stored    map[uuid.UUID]bool
	inserts   [][]payment.Payment
	failures  int
	lookups   int
	insertErr error
}

func (f *fakeStore) Existing(_ context.Context, payments []payment.Payment) (map[uuid.UUID]bool, error) {
	f.lookups++
	if f.failures > 0 {
		f.failures--
		return nil, errors.New("clickhouse is down")
	}
	found := map[uuid.UUID]bool{}
	for _, p := range payments {
		if f.stored[p.ID] {
			found[p.ID] = true
		}
	}
	return found, nil
}

func (f *fakeStore) Insert(_ context.Context, payments []payment.Payment) error {
	if f.insertErr != nil {
		return f.insertErr
	}
	f.inserts = append(f.inserts, payments)
	for _, p := range payments {
		f.stored[p.ID] = true
	}
	return nil
}

type fakeDLQ struct {
	sent []string
}

func (f *fakeDLQ) Send(_ context.Context, rec *kgo.Record, reason error) error {
	f.sent = append(f.sent, string(rec.Value)+" | "+reason.Error())
	return nil
}

func TestProcessStoresEachPaymentOnce(t *testing.T) {
	store := &fakeStore{stored: map[uuid.UUID]bool{}, failures: 2}
	dlq := &fakeDLQ{}
	svc := ingest.NewService(store, dlq, quiet, fast)

	second := map[string]any{"id": "55555555-5555-5555-5555-555555555555"}
	stats, err := svc.Process(context.Background(), []*kgo.Record{
		record(t, nil), record(t, nil), record(t, second), record(t, map[string]any{"amount_kopecks": -1}),
	})
	if err != nil {
		t.Fatalf("Process: %v", err)
	}
	if stats != (ingest.Stats{Received: 4, Inserted: 2, Duplicates: 1, Invalid: 1}) {
		t.Errorf("stats = %+v", stats)
	}
	if store.lookups != 3 || len(dlq.sent) != 1 {
		t.Errorf("lookups = %d, dead letters = %d", store.lookups, len(dlq.sent))
	}

	stats, err = svc.Process(context.Background(), []*kgo.Record{record(t, nil), record(t, second)})
	if err != nil {
		t.Fatalf("Process again: %v", err)
	}
	if stats.Inserted != 0 || stats.Duplicates != 2 {
		t.Errorf("redelivery stats = %+v", stats)
	}
}

func TestProcessGivesUpWhenStopped(t *testing.T) {
	store := &fakeStore{stored: map[uuid.UUID]bool{}, insertErr: errors.New("too many parts")}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()

	_, err := ingest.NewService(store, &fakeDLQ{}, quiet, fast).Process(ctx, []*kgo.Record{record(t, nil)})
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("err = %v, want deadline exceeded", err)
	}
}
