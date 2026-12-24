//go:build integration

package ingest_test

import (
	"context"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/ingest"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/testenv"
)

func TestOneBatchMaySpanMoreMonthsThanClickHouseTakesInOneInsert(t *testing.T) {
	conn, addr := ownerConn(t)
	db := scratchDatabase(t, conn)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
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

	const months = 101
	records := make([]*kgo.Record, 0, months)
	for i := range months {
		ts := time.Date(2010, time.Month(1+i), 1, 0, 0, 0, 0, time.UTC)
		records = append(records, record(t, map[string]any{"id": uuid.NewString(), "ts": ts.Format(time.RFC3339)}))
	}
	stats, err := ingest.NewService(store, &fakeDLQ{}, quiet, fast).Process(ctx, records)
	if err != nil || stats.Inserted != months {
		t.Fatalf("stats = %+v, err = %v", stats, err)
	}
}
