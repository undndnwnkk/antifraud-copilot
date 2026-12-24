package caseapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/kafka"
)

const summaryColumns = `c.id, c.payment_id, c.client_id, c.rule, c.alert_ts, c.status, c.created_at, c.updated_at,
	i.status, i.recommendation, i.scenario, i.risk_score, d.action`

const summaryFrom = `FROM cases c
	LEFT JOIN investigations i ON i.case_id = c.id
	LEFT JOIN decisions d ON d.case_id = c.id`

const dataException = "22"

type DBConfig struct {
	URL string
}

func LoadDBConfig(r *envconfig.Reader) DBConfig {
	if raw := r.String("CASE_API_DB_URL", ""); raw != "" {
		return DBConfig{URL: raw}
	}
	u := url.URL{
		Scheme:   "postgres",
		User:     url.UserPassword(r.String("CASE_API_DB_USER", "case_api"), r.Required("CASE_API_DB_PASSWORD")),
		Host:     r.String("POSTGRES_HOST", "localhost") + ":" + r.String("POSTGRES_PORT", "5432"),
		Path:     "/" + r.String("POSTGRES_DB", "cases"),
		RawQuery: "sslmode=disable&pool_max_conns=10",
	}
	return DBConfig{URL: u.String()}
}

type Store struct {
	pool *pgxpool.Pool
}

func OpenStore(ctx context.Context, cfg DBConfig) (*Store, error) {
	pool, err := pgxpool.New(ctx, cfg.URL)
	if err != nil {
		return nil, fmt.Errorf("open postgres: %w", err)
	}
	if err := pool.Ping(ctx); err != nil {
		pool.Close()
		return nil, fmt.Errorf("ping postgres: %w", err)
	}
	return &Store{pool: pool}, nil
}

func NewStore(pool *pgxpool.Pool) *Store {
	return &Store{pool: pool}
}

func (s *Store) Close() {
	s.pool.Close()
}

func (s *Store) Pool() *pgxpool.Pool {
	return s.pool
}

func scanSummary(row pgx.Row) (Summary, error) {
	var c Summary
	err := row.Scan(&c.ID, &c.PaymentID, &c.ClientID, &c.Rule, &c.AlertTS, &c.Status, &c.CreatedAt, &c.UpdatedAt,
		&c.InvestigationStatus, &c.Recommendation, &c.Scenario, &c.RiskScore, &c.Decision)
	if err != nil {
		return Summary{}, err
	}
	c.AlertTS, c.CreatedAt, c.UpdatedAt = c.AlertTS.UTC(), c.CreatedAt.UTC(), c.UpdatedAt.UTC()
	return c, nil
}

func summary(ctx context.Context, q pgx.Tx, id uuid.UUID) (Summary, error) {
	c, err := scanSummary(q.QueryRow(ctx, "SELECT "+summaryColumns+" "+summaryFrom+" WHERE c.id = $1", id))
	if errors.Is(err, pgx.ErrNoRows) {
		return Summary{}, ErrNotFound
	}
	if err != nil {
		return Summary{}, fmt.Errorf("load case %s: %w", id, err)
	}
	return c, nil
}

func enqueue(ctx context.Context, tx pgx.Tx, e Event) error {
	payload, err := json.Marshal(e)
	if err != nil {
		return fmt.Errorf("encode %s event: %w", e.Type, err)
	}
	if _, err := tx.Exec(ctx, `INSERT INTO outbox (topic, key, event_type, payload) VALUES ($1, $2, $3, $4)`,
		kafka.TopicCaseEvents, e.CaseID.String(), e.Type, payload); err != nil {
		return fmt.Errorf("enqueue %s event of case %s: %w", e.Type, e.CaseID, err)
	}
	return nil
}

func (s *Store) inTx(ctx context.Context, fn func(pgx.Tx) error) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return fmt.Errorf("begin: %w", err)
	}
	defer func() { _ = tx.Rollback(context.WithoutCancel(ctx)) }()
	if err := fn(tx); err != nil {
		return err
	}
	if err := tx.Commit(ctx); err != nil {
		return fmt.Errorf("commit: %w", err)
	}
	return nil
}

func (s *Store) CreateFromAlerts(ctx context.Context, alerts []Alert, autoInvestigate bool) (int, error) {
	created := 0
	status := StatusNew
	if autoInvestigate {
		status = StatusQueued
	}
	err := s.inTx(ctx, func(tx pgx.Tx) error {
		created = 0
		for _, a := range alerts {
			tag, err := tx.Exec(ctx, `INSERT INTO cases (id, payment_id, client_id, rule, alert_ts, status)
				VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (id) DO NOTHING`,
				a.AlertID, a.PaymentID, a.ClientID, a.Rule, a.TS, status)
			if err != nil {
				return fmt.Errorf("insert case %s: %w", a.AlertID, err)
			}
			if tag.RowsAffected() == 0 {
				continue
			}
			created++
			c, err := summary(ctx, tx, a.AlertID)
			if err != nil {
				return err
			}
			if err := enqueue(ctx, tx, Event{Type: EventCreated, CaseID: c.ID, OccurredAt: c.CreatedAt, Case: &c}); err != nil {
				return err
			}
			if autoInvestigate {
				if err := enqueue(ctx, tx, Event{Type: EventInvestigationRequested, CaseID: c.ID,
					OccurredAt: c.CreatedAt, RequestedBy: RequestedByAuto}); err != nil {
					return err
				}
			}
		}
		return nil
	})
	return created, err
}

func (s *Store) List(ctx context.Context, status Status, limit, offset int) ([]Summary, error) {
	rows, err := s.pool.Query(ctx, "SELECT "+summaryColumns+" "+summaryFrom+
		` WHERE ($1 = '' OR c.status = $1) ORDER BY c.alert_ts DESC, c.id LIMIT $2 OFFSET $3`,
		string(status), limit, offset)
	if err != nil {
		return nil, fmt.Errorf("list cases: %w", err)
	}
	defer rows.Close()
	out := []Summary{}
	for rows.Next() {
		c, err := scanSummary(rows)
		if err != nil {
			return nil, fmt.Errorf("scan case: %w", err)
		}
		out = append(out, c)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("list cases: %w", err)
	}
	return out, nil
}

func (s *Store) Get(ctx context.Context, id uuid.UUID) (Detail, error) {
	var d Detail
	err := s.inTx(ctx, func(tx pgx.Tx) error {
		c, err := summary(ctx, tx, id)
		if err != nil {
			return err
		}
		d = Detail{Summary: c}
		var body []byte
		err = tx.QueryRow(ctx, `SELECT body FROM investigations WHERE case_id = $1`, id).Scan(&body)
		switch {
		case errors.Is(err, pgx.ErrNoRows):
		case err != nil:
			return fmt.Errorf("load investigation of case %s: %w", id, err)
		default:
			d.Investigation = body
		}
		var dec Decision
		err = tx.QueryRow(ctx, `SELECT action, analyst, comment, decided_at FROM decisions WHERE case_id = $1`, id).
			Scan(&dec.Action, &dec.Analyst, &dec.Comment, &dec.DecidedAt)
		switch {
		case errors.Is(err, pgx.ErrNoRows):
		case err != nil:
			return fmt.Errorf("load decision of case %s: %w", id, err)
		default:
			dec.DecidedAt = dec.DecidedAt.UTC()
			d.DecisionInfo = &dec
		}
		return nil
	})
	return d, err
}

type openCase struct {
	status    Status
	updatedAt time.Time
}

func lockOpen(ctx context.Context, tx pgx.Tx, id uuid.UUID) (openCase, error) {
	var c openCase
	err := tx.QueryRow(ctx, `SELECT status, updated_at FROM cases WHERE id = $1 FOR UPDATE`, id).Scan(&c.status, &c.updatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return openCase{}, ErrNotFound
	}
	if err != nil {
		return openCase{}, fmt.Errorf("lock case %s: %w", id, err)
	}
	if c.status == StatusApproved || c.status == StatusRejected {
		return openCase{}, ErrDecided
	}
	return c, nil
}

func refusedData(err error) error {
	if pgErr := (*pgconn.PgError)(nil); errors.As(err, &pgErr) && strings.HasPrefix(pgErr.Code, dataException) {
		return fmt.Errorf("%w: Postgres cannot store it: %s", ErrInvalid, pgErr.Message)
	}
	return err
}

func sameInvestigation(ctx context.Context, tx pgx.Tx, id uuid.UUID, inv Investigation) (bool, error) {
	var same bool
	err := tx.QueryRow(ctx, `SELECT body = $2 FROM investigations WHERE case_id = $1`, id, inv.Body).Scan(&same)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return false, fmt.Errorf("compare investigation of case %s: %w", id, refusedData(err))
	}
	return same, nil
}

func setStatus(ctx context.Context, tx pgx.Tx, id uuid.UUID, status Status) error {
	if _, err := tx.Exec(ctx, `UPDATE cases SET status = $2, updated_at = now() WHERE id = $1`, id, status); err != nil {
		return fmt.Errorf("set status of case %s: %w", id, err)
	}
	return nil
}

func (s *Store) RequestInvestigation(ctx context.Context, id uuid.UUID, by string) (Summary, error) {
	var c Summary
	err := s.inTx(ctx, func(tx pgx.Tx) error {
		if _, err := lockOpen(ctx, tx, id); err != nil {
			return err
		}
		if err := setStatus(ctx, tx, id, StatusQueued); err != nil {
			return err
		}
		var err error
		if c, err = summary(ctx, tx, id); err != nil {
			return err
		}
		return enqueue(ctx, tx, Event{Type: EventInvestigationRequested, CaseID: id, OccurredAt: c.UpdatedAt, RequestedBy: by})
	})
	return c, err
}

func (s *Store) SaveInvestigation(ctx context.Context, id uuid.UUID, inv Investigation) (Summary, error) {
	var c Summary
	err := s.inTx(ctx, func(tx pgx.Tx) error {
		open, err := lockOpen(ctx, tx, id)
		if err != nil {
			return err
		}
		if open.status != StatusQueued {
			same, err := sameInvestigation(ctx, tx, id, inv)
			if err != nil {
				return err
			}
			if !same {
				return ErrNotQueued
			}
			c, err = summary(ctx, tx, id)
			return err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO investigations (case_id, status, recommendation, scenario, risk_score, model, body)
			VALUES ($1, $2, $3, $4, $5, $6, $7)
			ON CONFLICT (case_id) DO UPDATE SET status = excluded.status, recommendation = excluded.recommendation,
				scenario = excluded.scenario, risk_score = excluded.risk_score, model = excluded.model,
				body = excluded.body, created_at = now()`,
			id, inv.Status, inv.Recommendation, inv.Scenario, inv.RiskScore, inv.Model, inv.Body); err != nil {
			return fmt.Errorf("save investigation of case %s: %w", id, refusedData(err))
		}
		if err := setStatus(ctx, tx, id, StatusInReview); err != nil {
			return err
		}
		if c, err = summary(ctx, tx, id); err != nil {
			return err
		}
		return enqueue(ctx, tx, Event{Type: EventInvestigated, CaseID: id, OccurredAt: c.UpdatedAt, Recommendation: inv.Recommendation})
	})
	return c, err
}

func (s *Store) Decide(ctx context.Context, id uuid.UUID, analyst string, in DecisionInput) (Detail, error) {
	err := s.inTx(ctx, func(tx pgx.Tx) error {
		open, err := lockOpen(ctx, tx, id)
		if err != nil {
			return err
		}
		if in.SeenUpdatedAt != nil && !in.SeenUpdatedAt.Equal(open.updatedAt) {
			return ErrChanged
		}
		var dec Decision
		if err := tx.QueryRow(ctx, `INSERT INTO decisions (case_id, action, analyst, comment) VALUES ($1, $2, $3, $4)
			RETURNING action, analyst, comment, decided_at`, id, in.Action, analyst, in.Comment).
			Scan(&dec.Action, &dec.Analyst, &dec.Comment, &dec.DecidedAt); err != nil {
			return fmt.Errorf("save decision of case %s: %w", id, err)
		}
		dec.DecidedAt = dec.DecidedAt.UTC()
		status := StatusApproved
		if in.Action == "reject" {
			status = StatusRejected
		}
		if err := setStatus(ctx, tx, id, status); err != nil {
			return err
		}
		return enqueue(ctx, tx, Event{Type: EventDecided, CaseID: id, OccurredAt: dec.DecidedAt, Decision: &dec})
	})
	if err != nil {
		return Detail{}, err
	}
	return s.Get(ctx, id)
}
