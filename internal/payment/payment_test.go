package payment_test

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
)

var (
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
		"client_timezone": "Asia/Vladivostok",
	}
)

type rec struct {
	Key   []byte
	Value []byte
}

func record(t *testing.T, changes map[string]any) rec {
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
	return rec{Key: []byte(client.String()), Value: value}
}

func TestDecodeValidPayment(t *testing.T) {
	rec := record(t, nil)
	p, err := payment.Decode(rec.Key, rec.Value)
	if err != nil {
		t.Fatalf("Decode: %v", err)
	}
	if p.AmountKopecks != 150000 || p.ClientID != client || p.DeviceID != nil {
		t.Errorf("unexpected payment %+v", p)
	}
	if p.ClientTimezone != "Asia/Vladivostok" {
		t.Errorf("ClientTimezone = %q", p.ClientTimezone)
	}
	if want := time.Date(2026, 11, 1, 10, 0, 0, 123_000_000, time.UTC); !p.TS.Equal(want) {
		t.Errorf("TS = %v, want %v", p.TS, want)
	}
}

func TestDecodeRejectsBadPayments(t *testing.T) {
	tests := []struct {
		name    string
		changes map[string]any
		key     string
		raw     string
		want    string
	}{
		{name: "fractional amount", changes: map[string]any{"amount_kopecks": 10.5}, want: "amount_kopecks"},
		{name: "zero amount", changes: map[string]any{"amount_kopecks": 0}, want: "amount_kopecks must be from 1"},
		{name: "absurd amount", changes: map[string]any{"amount_kopecks": int64(9223372036854775807)}, want: "amount_kopecks must be from 1"},
		{name: "unknown operation", changes: map[string]any{"operation": "refund"}, want: "operation"},
		{name: "missing id", changes: map[string]any{"id": nil}, want: "id is missing"},
		{name: "ts before ClickHouse can store it", changes: map[string]any{"ts": "0001-06-01T00:00:00Z"}, want: "ts must be from"},
		{name: "ts in the far future", changes: map[string]any{"ts": "9999-06-01T00:00:00Z"}, want: "ts must be from"},
		{name: "bad mcc", changes: map[string]any{"mcc": "54"}, want: "mcc"},
		{name: "bad currency", changes: map[string]any{"currency": "rub"}, want: "currency"},
		{name: "unknown time zone", changes: map[string]any{"client_timezone": "Mars/Olympus"}, want: "IANA"},
		{name: "no time zone", changes: map[string]any{"client_timezone": nil}, want: "client_timezone is missing"},
		{name: "key is not the client", key: "someone-else", want: "record key"},
		{name: "not json", raw: "{oops", want: "invalid payment"},
		{name: "two objects", raw: `{} {}`, want: "trailing"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			rec := record(t, tt.changes)
			if tt.key != "" {
				rec.Key = []byte(tt.key)
			}
			if tt.raw != "" {
				rec.Value = []byte(tt.raw)
			}
			_, err := payment.Decode(rec.Key, rec.Value)
			if !errors.Is(err, payment.ErrInvalid) {
				t.Fatalf("err = %v, want ErrInvalid", err)
			}
			if !strings.Contains(err.Error(), tt.want) {
				t.Errorf("err = %v, want it to mention %q", err, tt.want)
			}
		})
	}
}

func TestLocationIsCached(t *testing.T) {
	first, err := payment.Location("Europe/Moscow")
	if err != nil {
		t.Fatal(err)
	}
	second, err := payment.Location("Europe/Moscow")
	if err != nil || first != second {
		t.Fatalf("second lookup = %p, %v; first %p", second, err, first)
	}
}
