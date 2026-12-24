package caseapi

import (
	"context"
	"fmt"
	"log/slog"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/twmb/franz-go/pkg/kgo"
)

const (
	HeaderEventID   = "event-id"
	HeaderEventType = "event-type"

	relayLock = 0x6f7574626f78
)

type Relay struct {
	pool     *pgxpool.Pool
	producer *kgo.Client
	log      *slog.Logger
	interval time.Duration
	batch    int
}

func NewRelay(pool *pgxpool.Pool, producer *kgo.Client, log *slog.Logger, interval time.Duration, batch int) *Relay {
	return &Relay{pool: pool, producer: producer, log: log, interval: interval, batch: batch}
}

func (r *Relay) Run(ctx context.Context) error {
	backoff := r.interval
	for {
		n, err := r.PublishBatch(ctx)
		if ctx.Err() != nil {
			return nil
		}
		wait := r.interval
		switch {
		case err != nil:
			r.log.Warn("outbox publish failed, will retry", "delay", backoff, "error", err)
			wait, backoff = backoff, min(backoff*2, 30*time.Second)
		case n == r.batch:
			wait, backoff = 0, r.interval
		default:
			backoff = r.interval
		}
		if wait == 0 {
			continue
		}
		timer := time.NewTimer(wait)
		select {
		case <-ctx.Done():
			timer.Stop()
			return nil
		case <-timer.C:
		}
	}
}

func (r *Relay) PublishBatch(ctx context.Context) (int, error) {
	tx, err := r.pool.Begin(ctx)
	if err != nil {
		return 0, fmt.Errorf("begin: %w", err)
	}
	defer func() { _ = tx.Rollback(context.WithoutCancel(ctx)) }()

	var alone bool
	if err := tx.QueryRow(ctx, `SELECT pg_try_advisory_xact_lock($1)`, int64(relayLock)).Scan(&alone); err != nil {
		return 0, fmt.Errorf("lock outbox: %w", err)
	}
	if !alone {
		return 0, nil
	}

	rows, err := tx.Query(ctx, `SELECT id, topic, key, event_type, payload FROM outbox
		WHERE published_at IS NULL ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED`, r.batch)
	if err != nil {
		return 0, fmt.Errorf("read outbox: %w", err)
	}
	var ids []int64
	var records []*kgo.Record
	for rows.Next() {
		var (
			id                    int64
			topic, key, eventType string
			payload               []byte
		)
		if err := rows.Scan(&id, &topic, &key, &eventType, &payload); err != nil {
			rows.Close()
			return 0, fmt.Errorf("scan outbox row: %w", err)
		}
		ids = append(ids, id)
		records = append(records, &kgo.Record{
			Topic: topic, Key: []byte(key), Value: payload,
			Headers: []kgo.RecordHeader{
				{Key: HeaderEventID, Value: []byte(strconv.FormatInt(id, 10))},
				{Key: HeaderEventType, Value: []byte(eventType)},
			},
		})
	}
	rows.Close()
	if err := rows.Err(); err != nil {
		return 0, fmt.Errorf("read outbox: %w", err)
	}
	if len(records) == 0 {
		return 0, nil
	}
	if err := r.producer.ProduceSync(ctx, records...).FirstErr(); err != nil {
		return 0, fmt.Errorf("publish %d events: %w", len(records), err)
	}
	if _, err := tx.Exec(ctx, `UPDATE outbox SET published_at = now() WHERE id = ANY($1)`, ids); err != nil {
		return 0, fmt.Errorf("mark %d events published: %w", len(ids), err)
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, fmt.Errorf("commit outbox: %w", err)
	}
	return len(records), nil
}
