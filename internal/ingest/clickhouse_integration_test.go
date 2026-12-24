//go:build integration

package ingest_test

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/ClickHouse/clickhouse-go/v2"
	"github.com/ClickHouse/clickhouse-go/v2/lib/driver"
	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/ingest"
	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/testenv"
)

func ownerConn(t *testing.T) (driver.Conn, string) {
	t.Helper()
	testenv.Load(t)
	addr := testenv.Get(t, "CLICKHOUSE_HOST", "localhost") + ":" + testenv.Get(t, "CLICKHOUSE_NATIVE_PORT", "9000")
	conn, err := clickhouse.Open(&clickhouse.Options{
		Addr: []string{addr},
		Auth: clickhouse.Auth{
			Username: testenv.Get(t, "CLICKHOUSE_USER", "default"),
			Password: testenv.Get(t, "CLICKHOUSE_PASSWORD", ""),
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	return conn, addr
}

func scratchDatabase(t *testing.T, conn driver.Conn) string {
	t.Helper()
	ctx := context.Background()
	db := "ingest_test_" + strings.ReplaceAll(uuid.NewString()[:8], "-", "")
	source := testenv.Get(t, "CLICKHOUSE_DB", "antifraud")
	for _, q := range []string{
		"CREATE DATABASE " + db,
		fmt.Sprintf("CREATE TABLE %s.payments AS %s.payments", db, source),
	} {
		if err := conn.Exec(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() { _ = conn.Exec(context.Background(), "DROP DATABASE IF EXISTS "+db) })
	return db
}

func TestClickHouseStoreFindsStoredPayments(t *testing.T) {
	conn, addr := ownerConn(t)
	db := scratchDatabase(t, conn)
	ctx := context.Background()

	store, err := ingest.OpenClickHouse(ctx, ingest.ClickHouseConfig{
		Addr:        addr,
		Database:    db,
		User:        testenv.Get(t, "CLICKHOUSE_USER", "default"),
		Password:    testenv.Get(t, "CLICKHOUSE_PASSWORD", ""),
		DialTimeout: 5 * time.Second,
		ReadTimeout: 10 * time.Second,
	})
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	device := uuid.New()
	first := payment.Payment{
		ID: uuid.New(), TS: time.Date(2026, 11, 1, 10, 0, 0, 123_000_000, time.UTC), ClientID: uuid.New(),
		CardID: uuid.New(), MerchantID: uuid.New(), DeviceID: &device, Operation: "purchase", Status: "approved",
		AmountKopecks: 123_456, Currency: "RUB", Country: "RU", MCC: "5411",
	}
	second := first
	second.ID, second.DeviceID, second.Operation, second.TS = uuid.New(), nil, "transfer_in", first.TS.AddDate(0, 1, 0)

	if err := store.Insert(ctx, []payment.Payment{first}); err != nil {
		t.Fatalf("Insert: %v", err)
	}
	found, err := store.Existing(ctx, []payment.Payment{first, second})
	if err != nil {
		t.Fatalf("Existing: %v", err)
	}
	if !found[first.ID] || found[second.ID] || len(found) != 1 {
		t.Fatalf("found = %v", found)
	}

	var amount int64
	var device2 *uuid.UUID
	var ts time.Time
	row := conn.QueryRow(ctx, fmt.Sprintf("SELECT amount_kopecks, device_id, ts FROM %s.payments WHERE id = ?", db), first.ID)
	if err := row.Scan(&amount, &device2, &ts); err != nil {
		t.Fatal(err)
	}
	if amount != 123_456 || device2 == nil || *device2 != device || !ts.Equal(first.TS) {
		t.Errorf("stored amount=%d device=%v ts=%v", amount, device2, ts)
	}
}

func TestRedeliveredPaymentIsStoredOnceAtAnyPrecision(t *testing.T) {
	conn, addr := ownerConn(t)
	db := scratchDatabase(t, conn)
	ctx := context.Background()
	store, err := ingest.OpenClickHouse(ctx, ingest.ClickHouseConfig{
		Addr:        addr,
		Database:    db,
		User:        testenv.Get(t, "CLICKHOUSE_USER", "default"),
		Password:    testenv.Get(t, "CLICKHOUSE_PASSWORD", ""),
		DialTimeout: 5 * time.Second,
		ReadTimeout: 10 * time.Second,
	})
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	svc := ingest.NewService(store, &fakeDLQ{}, quiet, fast)

	for _, ts := range []string{
		"2026-11-01T10:00:00Z", "2026-11-01T10:00:00.500Z", "2026-11-01T10:00:00.999999Z", "2026-11-01T13:00:00.001+03:00",
	} {
		t.Run(ts, func(t *testing.T) {
			id := uuid.New()
			rec := record(t, map[string]any{"id": id.String(), "ts": ts})
			for delivery := range 2 {
				stats, err := svc.Process(ctx, []*kgo.Record{rec})
				if err != nil {
					t.Fatal(err)
				}
				if want := 1 - delivery; stats.Inserted != want {
					t.Errorf("delivery %d inserted %d rows, want %d", delivery+1, stats.Inserted, want)
				}
			}
			var rows uint64
			row := conn.QueryRow(ctx, fmt.Sprintf("SELECT count() FROM %s.payments WHERE id = ?", db), id)
			if err := row.Scan(&rows); err != nil {
				t.Fatal(err)
			}
			if rows != 1 {
				t.Errorf("%d rows for one payment", rows)
			}
		})
	}
}

func TestIngestUserMayOnlyWritePayments(t *testing.T) {
	_, addr := ownerConn(t)
	ctx := context.Background()
	conn, err := clickhouse.Open(&clickhouse.Options{
		Addr: []string{addr},
		Auth: clickhouse.Auth{
			Database: testenv.Get(t, "CLICKHOUSE_DB", "antifraud"),
			Username: testenv.Get(t, "CH_INGEST_USER", "ingest"),
			Password: testenv.Get(t, "CH_INGEST_PASSWORD", ""),
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()

	if err := conn.Exec(ctx, "SELECT id, client_id FROM payments LIMIT 1"); err != nil {
		t.Fatalf("ingest cannot read ids: %v", err)
	}
	truth := testenv.Get(t, "CLICKHOUSE_TRUTH_DB", "antifraud_truth")
	for _, q := range []string{
		"SELECT * FROM client_daily LIMIT 1",
		"SELECT * FROM " + truth + ".fraud_labels LIMIT 1",
		"TRUNCATE TABLE payments",
		"DROP TABLE payments",
	} {
		if err := conn.Exec(ctx, q); err == nil {
			t.Errorf("ingest may run %q", q)
		}
	}
}
