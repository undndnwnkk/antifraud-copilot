package ingest

import (
	"context"
	"fmt"
	"maps"
	"slices"
	"time"

	"github.com/ClickHouse/clickhouse-go/v2"
	"github.com/ClickHouse/clickhouse-go/v2/lib/driver"
	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
)

const insertPayments = `INSERT INTO payments (id, ts, client_id, card_id, merchant_id, device_id, operation, status,
	counterparty_id, amount_kopecks, currency, country, mcc)`

const selectExisting = `SELECT id FROM payments
	WHERE client_id IN (@clients) AND id IN (@ids) AND ts BETWEEN @from AND @to`

type ClickHouseConfig struct {
	Addr        string
	Database    string
	User        string
	Password    string
	DialTimeout time.Duration
	ReadTimeout time.Duration
}

func LoadClickHouseConfig(r *envconfig.Reader) ClickHouseConfig {
	return ClickHouseConfig{
		Addr:        r.String("CLICKHOUSE_HOST", "localhost") + ":" + r.String("CLICKHOUSE_NATIVE_PORT", "9000"),
		Database:    r.String("CLICKHOUSE_DB", "antifraud"),
		User:        r.String("CH_INGEST_USER", "ingest"),
		Password:    r.Required("CH_INGEST_PASSWORD"),
		DialTimeout: r.Duration("CH_DIAL_TIMEOUT", 5*time.Second),
		ReadTimeout: r.Duration("CH_READ_TIMEOUT", 30*time.Second),
	}
}

type ClickHouse struct {
	conn driver.Conn
}

func OpenClickHouse(ctx context.Context, cfg ClickHouseConfig) (*ClickHouse, error) {
	conn, err := clickhouse.Open(&clickhouse.Options{
		Addr: []string{cfg.Addr},
		Auth: clickhouse.Auth{
			Database: cfg.Database,
			Username: cfg.User,
			Password: cfg.Password,
		},
		DialTimeout: cfg.DialTimeout,
		ReadTimeout: cfg.ReadTimeout,
	})
	if err != nil {
		return nil, fmt.Errorf("open clickhouse %s: %w", cfg.Addr, err)
	}
	if err := conn.Ping(ctx); err != nil {
		_ = conn.Close()
		return nil, fmt.Errorf("ping clickhouse %s: %w", cfg.Addr, err)
	}
	return &ClickHouse{conn: conn}, nil
}

func (c *ClickHouse) Close() error {
	if err := c.conn.Close(); err != nil {
		return fmt.Errorf("close clickhouse: %w", err)
	}
	return nil
}

func (c *ClickHouse) Existing(ctx context.Context, payments []payment.Payment) (map[uuid.UUID]bool, error) {
	if len(payments) == 0 {
		return map[uuid.UUID]bool{}, nil
	}
	clients := make([]string, 0, len(payments))
	ids := make([]string, 0, len(payments))
	from, to := payments[0].TS, payments[0].TS
	for _, p := range payments {
		clients = append(clients, p.ClientID.String())
		ids = append(ids, p.ID.String())
		from, to = earlier(from, p.TS), later(to, p.TS)
	}
	rows, err := c.conn.Query(ctx, selectExisting, clickhouse.Named("clients", clients), clickhouse.Named("ids", ids),
		clickhouse.DateNamed("from", from.UTC(), clickhouse.MilliSeconds), clickhouse.DateNamed("to", to.UTC(), clickhouse.MilliSeconds))
	if err != nil {
		return nil, fmt.Errorf("look up %d payment ids: %w", len(ids), err)
	}
	defer func() { _ = rows.Close() }()
	found := make(map[uuid.UUID]bool)
	for rows.Next() {
		var id uuid.UUID
		if err := rows.Scan(&id); err != nil {
			return nil, fmt.Errorf("scan payment id: %w", err)
		}
		found[id] = true
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("read payment ids: %w", err)
	}
	return found, nil
}

func earlier(a, b time.Time) time.Time {
	if b.Before(a) {
		return b
	}
	return a
}

func later(a, b time.Time) time.Time {
	if b.After(a) {
		return b
	}
	return a
}

func (c *ClickHouse) Insert(ctx context.Context, payments []payment.Payment) error {
	byMonth := make(map[string][]payment.Payment)
	for _, p := range payments {
		month := p.TS.UTC().Format("2006-01")
		byMonth[month] = append(byMonth[month], p)
	}
	for _, month := range slices.Sorted(maps.Keys(byMonth)) {
		if err := c.insertPartition(ctx, byMonth[month]); err != nil {
			return fmt.Errorf("month %s: %w", month, err)
		}
	}
	return nil
}

func (c *ClickHouse) insertPartition(ctx context.Context, payments []payment.Payment) error {
	batch, err := c.conn.PrepareBatch(ctx, insertPayments)
	if err != nil {
		return fmt.Errorf("prepare insert: %w", err)
	}
	for _, p := range payments {
		if err := batch.Append(p.ID, p.TS.UTC(), p.ClientID, p.CardID, p.MerchantID, p.DeviceID, p.Operation, p.Status,
			p.CounterpartyID, p.AmountKopecks, p.Currency, p.Country, p.MCC); err != nil {
			_ = batch.Abort()
			return fmt.Errorf("append payment %s: %w", p.ID, err)
		}
	}
	if err := batch.Send(); err != nil {
		return fmt.Errorf("insert %d payments: %w", len(payments), err)
	}
	return nil
}
