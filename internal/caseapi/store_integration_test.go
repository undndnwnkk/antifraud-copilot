//go:build integration

package caseapi_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/caseapi"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/kafka"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/testenv"
)

func pgURL(t *testing.T, db string) string {
	t.Helper()
	return pgURLAs(t, db, testenv.Get(t, "POSTGRES_USER", "antifraud"), testenv.Get(t, "POSTGRES_PASSWORD", ""))
}

func pgURLAs(t *testing.T, db, user, password string) string {
	t.Helper()
	u := url.URL{
		Scheme:   "postgres",
		User:     url.UserPassword(user, password),
		Host:     "localhost:" + testenv.Get(t, "POSTGRES_PORT", "5432"),
		Path:     "/" + db,
		RawQuery: "sslmode=disable",
	}
	return u.String()
}

func scratchStore(t *testing.T) *caseapi.Store {
	t.Helper()
	testenv.Load(t)
	ctx := context.Background()
	admin, err := pgx.Connect(ctx, pgURL(t, testenv.Get(t, "POSTGRES_DB", "cases")))
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close(ctx)
	db := "cases_test_" + strings.ReplaceAll(uuid.NewString()[:8], "-", "")
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+db); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		conn, err := pgx.Connect(context.Background(), pgURL(t, testenv.Get(t, "POSTGRES_DB", "cases")))
		if err == nil {
			_, _ = conn.Exec(context.Background(), "DROP DATABASE IF EXISTS "+db+" WITH (FORCE)")
			_ = conn.Close(context.Background())
		}
	})

	files, err := filepath.Glob("../../migrations/cases/*.sql")
	if err != nil || len(files) == 0 {
		t.Fatalf("migrations: %v", err)
	}
	sort.Strings(files)
	role := testenv.Get(t, "CASE_API_DB_USER", "case_api")
	var up strings.Builder
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		section := string(raw)
		section = section[strings.Index(section, "-- +goose Up"):strings.Index(section, "-- +goose Down")]
		up.WriteString(regexp.MustCompile(`\$\{CASE_API_DB_USER\?[^}]*\}`).ReplaceAllString(section, role) + "\n")
	}

	owner, err := pgx.Connect(ctx, pgURL(t, db))
	if err != nil {
		t.Fatal(err)
	}
	defer owner.Close(ctx)
	if _, err := owner.Exec(ctx, up.String()); err != nil {
		t.Fatalf("apply migration: %v", err)
	}
	pool, err := pgxpool.New(ctx, pgURLAs(t, db, role, testenv.Get(t, "CASE_API_DB_PASSWORD", "")))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return caseapi.NewStore(pool)
}

func alert(rule string) caseapi.Alert {
	return caseapi.Alert{AlertID: uuid.New(), PaymentID: uuid.New(), ClientID: uuid.New(),
		TS: time.Date(2026, 11, 2, 5, 39, 0, 0, time.UTC), Rule: rule}
}

func outboxTypes(t *testing.T, s *caseapi.Store, id uuid.UUID) []string {
	t.Helper()
	rows, err := s.Pool().Query(context.Background(), `SELECT event_type FROM outbox WHERE key = $1 ORDER BY id`, id.String())
	if err != nil {
		t.Fatal(err)
	}
	types, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	return types
}

func TestCaseLifecycle(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	a, b := alert("burst"), alert("amount_spike")

	created, err := s.CreateFromAlerts(ctx, []caseapi.Alert{a, b}, false)
	if err != nil || created != 2 {
		t.Fatalf("created = %d, %v", created, err)
	}
	if created, err = s.CreateFromAlerts(ctx, []caseapi.Alert{a}, false); err != nil || created != 0 {
		t.Fatalf("redelivered alert created = %d, %v", created, err)
	}

	queued, err := s.RequestInvestigation(ctx, a.AlertID, "anna")
	if err != nil || queued.Status != caseapi.StatusQueued {
		t.Fatalf("request = %+v, %v", queued, err)
	}
	inv, err := caseapi.ParseInvestigation(a.AlertID, []byte(investigationBody(a.AlertID)))
	if err != nil {
		t.Fatal(err)
	}
	reviewed, err := s.SaveInvestigation(ctx, a.AlertID, inv)
	if err != nil || reviewed.Status != caseapi.StatusInReview || *reviewed.Recommendation != "likely_fraud" {
		t.Fatalf("save = %+v, %v", reviewed, err)
	}

	decided, err := s.Decide(ctx, a.AlertID, "anna", caseapi.DecisionInput{Action: "reject", Comment: "confirmed"})
	if err != nil || decided.Status != caseapi.StatusRejected || decided.DecisionInfo.Analyst != "anna" {
		t.Fatalf("decide = %+v, %v", decided, err)
	}
	var doc map[string]any
	if err := json.Unmarshal(decided.Investigation, &doc); err != nil || doc["model"] != "claude-opus-5-5" {
		t.Errorf("investigation body = %s, %v", decided.Investigation, err)
	}

	if _, err := s.Decide(ctx, a.AlertID, "boris", caseapi.DecisionInput{Action: "approve"}); !errors.Is(err, caseapi.ErrDecided) {
		t.Errorf("second decision: %v", err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, inv); !errors.Is(err, caseapi.ErrDecided) {
		t.Errorf("investigation after the decision: %v", err)
	}
	if _, err := s.RequestInvestigation(ctx, uuid.New(), "anna"); !errors.Is(err, caseapi.ErrNotFound) {
		t.Errorf("unknown case: %v", err)
	}

	want := []string{caseapi.EventCreated, caseapi.EventInvestigationRequested, caseapi.EventInvestigated, caseapi.EventDecided}
	if got := outboxTypes(t, s, a.AlertID); strings.Join(got, ",") != strings.Join(want, ",") {
		t.Errorf("outbox = %v, want %v", got, want)
	}

	open, err := s.List(ctx, caseapi.StatusNew, 10, 0)
	if err != nil || len(open) != 1 || open[0].ID != b.AlertID || open[0].Recommendation != nil {
		t.Errorf("new cases = %+v, %v", open, err)
	}
	all, err := s.List(ctx, "", 10, 0)
	if err != nil || len(all) != 2 {
		t.Errorf("all cases = %d, %v", len(all), err)
	}
}

func dossier(t *testing.T, id uuid.UUID, recommendation string) caseapi.Investigation {
	t.Helper()
	inv, err := caseapi.ParseInvestigation(id, []byte(strings.Replace(investigationBody(id), "likely_fraud", recommendation, 1)))
	if err != nil {
		t.Fatal(err)
	}
	return inv
}

func TestDossierIsTakenOnlyWhenSomeoneAskedForIt(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	a := alert("burst")
	if _, err := s.CreateFromAlerts(ctx, []caseapi.Alert{a}, false); err != nil {
		t.Fatal(err)
	}
	first, second := dossier(t, a.AlertID, "likely_legit"), dossier(t, a.AlertID, "likely_fraud")

	if _, err := s.SaveInvestigation(ctx, a.AlertID, first); !errors.Is(err, caseapi.ErrNotQueued) {
		t.Errorf("a dossier for a new case: %v, want ErrNotQueued", err)
	}
	if _, err := s.RequestInvestigation(ctx, a.AlertID, "anna"); err != nil {
		t.Fatal(err)
	}
	saved, err := s.SaveInvestigation(ctx, a.AlertID, first)
	if err != nil {
		t.Fatal(err)
	}
	repeated, err := s.SaveInvestigation(ctx, a.AlertID, first)
	if err != nil || !repeated.UpdatedAt.Equal(saved.UpdatedAt) {
		t.Errorf("the same dossier sent again: %+v, %v; want no change and no error", repeated, err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, second); !errors.Is(err, caseapi.ErrNotQueued) {
		t.Errorf("another dossier while the case is in review: %v, want ErrNotQueued", err)
	}
	d, err := s.Get(ctx, a.AlertID)
	if err != nil || *d.Recommendation != "likely_legit" {
		t.Errorf("stored dossier says %s, %v", *d.Recommendation, err)
	}
	want := []string{caseapi.EventCreated, caseapi.EventInvestigationRequested, caseapi.EventInvestigated}
	if got := outboxTypes(t, s, a.AlertID); !slices.Equal(got, want) {
		t.Errorf("outbox = %v, want %v", got, want)
	}
}

func TestDecisionIsRefusedWhenTheCaseChangedSinceItWasRead(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	a := alert("burst")
	if _, err := s.CreateFromAlerts(ctx, []caseapi.Alert{a}, true); err != nil {
		t.Fatal(err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, dossier(t, a.AlertID, "likely_legit")); err != nil {
		t.Fatal(err)
	}
	seen, err := s.Get(ctx, a.AlertID)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.RequestInvestigation(ctx, a.AlertID, "boris"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, dossier(t, a.AlertID, "likely_fraud")); err != nil {
		t.Fatal(err)
	}

	stale := caseapi.DecisionInput{Action: "approve", SeenUpdatedAt: &seen.UpdatedAt}
	if _, err := s.Decide(ctx, a.AlertID, "anna", stale); !errors.Is(err, caseapi.ErrChanged) {
		t.Fatalf("approving a dossier the analyst never saw: %v, want ErrChanged", err)
	}
	fresh, err := s.Get(ctx, a.AlertID)
	if err != nil {
		t.Fatal(err)
	}
	if fresh.DecisionInfo != nil {
		t.Fatalf("a refused decision was stored: %+v", fresh.DecisionInfo)
	}
	decided, err := s.Decide(ctx, a.AlertID, "anna", caseapi.DecisionInput{Action: "reject", SeenUpdatedAt: &fresh.UpdatedAt})
	if err != nil || decided.Status != caseapi.StatusRejected {
		t.Errorf("deciding on the current dossier: %+v, %v", decided, err)
	}
}

func TestDossierPostgresCannotStoreIsInvalidInput(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	a := alert("burst")
	if _, err := s.CreateFromAlerts(ctx, []caseapi.Alert{a}, true); err != nil {
		t.Fatal(err)
	}
	body := strings.Replace(investigationBody(a.AlertID), `"failure":null`, `"failure":"NUL \u0000 inside"`, 1)
	inv, err := caseapi.ParseInvestigation(a.AlertID, []byte(body))
	if err != nil || !strings.Contains(string(inv.Body), `\u0000`) {
		t.Fatalf("body = %s, %v", inv.Body, err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, inv); !errors.Is(err, caseapi.ErrInvalid) {
		t.Errorf("error = %v, want ErrInvalid, so the agent does not send it again forever", err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, dossier(t, a.AlertID, "likely_legit")); err != nil {
		t.Fatal(err)
	}
	if _, err := s.SaveInvestigation(ctx, a.AlertID, inv); !errors.Is(err, caseapi.ErrInvalid) {
		t.Errorf("error in review = %v, want ErrInvalid", err)
	}
}

func TestServiceRoleCannotDeleteOrChangeDecisions(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	for _, q := range []string{
		"DELETE FROM cases",
		"DELETE FROM outbox",
		"UPDATE decisions SET action = 'approve'",
		"DROP TABLE outbox",
		"CREATE TABLE sneaky (id int)",
	} {
		if _, err := s.Pool().Exec(ctx, q); err == nil {
			t.Errorf("case_api may run %q", q)
		}
	}
}

func TestAutoInvestigateQueuesNewCases(t *testing.T) {
	s := scratchStore(t)
	a := alert("new_device_at_night")
	if _, err := s.CreateFromAlerts(context.Background(), []caseapi.Alert{a}, true); err != nil {
		t.Fatal(err)
	}
	d, err := s.Get(context.Background(), a.AlertID)
	if err != nil || d.Status != caseapi.StatusQueued {
		t.Fatalf("case = %+v, %v", d, err)
	}
	if got := outboxTypes(t, s, a.AlertID); len(got) != 2 || got[1] != caseapi.EventInvestigationRequested {
		t.Errorf("outbox = %v", got)
	}
}

func outboxTopic(t *testing.T) (brokers []string, topic string) {
	t.Helper()
	brokers = strings.Split(testenv.Get(t, "KAFKA_BROKERS", "localhost:9092"), ",")
	topic = "case-events-test-" + uuid.NewString()[:8]
	admin, err := kgo.NewClient(kgo.SeedBrokers(brokers...))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(admin.Close)
	adm := kadm.NewClient(admin)
	if _, err := adm.CreateTopic(context.Background(), 1, 1, nil, topic); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _, _ = adm.DeleteTopics(context.Background(), topic) })
	return brokers, topic
}

func addEvent(t *testing.T, s *caseapi.Store, topic string, n int) {
	t.Helper()
	if _, err := s.Pool().Exec(context.Background(), `INSERT INTO outbox (topic, key, event_type, payload) VALUES ($1, $2, $3, $4)`,
		topic, "case-1", caseapi.EventCreated, `{"n":`+strconv.Itoa(n)+`}`); err != nil {
		t.Fatal(err)
	}
}

func readEvents(t *testing.T, brokers []string, topic string, want int) []string {
	t.Helper()
	consumer, err := kgo.NewClient(kgo.SeedBrokers(brokers...), kgo.ConsumeTopics(topic),
		kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()))
	if err != nil {
		t.Fatal(err)
	}
	defer consumer.Close()
	var got []string
	deadline, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	for len(got) < want {
		fetches := consumer.PollFetches(deadline)
		if deadline.Err() != nil {
			t.Fatalf("got %v before the deadline", got)
		}
		fetches.EachRecord(func(r *kgo.Record) {
			got = append(got, string(r.Value)+"@"+kafka.Header(r, caseapi.HeaderEventID)+":"+kafka.Header(r, caseapi.HeaderEventType))
		})
	}
	return got
}

func TestRelayPublishesTheOutboxOnce(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	brokers, topic := outboxTopic(t)
	for i := range 3 {
		addEvent(t, s, topic, i)
	}
	producer, err := kafka.NewProducer(kafka.Config{Brokers: brokers})
	if err != nil {
		t.Fatal(err)
	}
	defer producer.Close()
	relay := caseapi.NewRelay(s.Pool(), producer, quiet, 10*time.Millisecond, 2)

	for i, want := range []int{2, 1, 0} {
		if n, err := relay.PublishBatch(ctx); err != nil || n != want {
			t.Fatalf("batch %d = %d, %v, want %d", i, n, err, want)
		}
	}
	got := readEvents(t, brokers, topic, 3)
	if strings.Join(got, " ") != `{"n": 0}@1:case.created {"n": 1}@2:case.created {"n": 2}@3:case.created` {
		t.Errorf("published %v", got)
	}
}

type gate struct {
	reached, open chan struct{}
}

func (g gate) OnProduceRecordBuffered(*kgo.Record) {
	close(g.reached)
	<-g.open
}

func TestSecondRelayDoesNotOvertakeTheFirst(t *testing.T) {
	s := scratchStore(t)
	ctx := context.Background()
	brokers, topic := outboxTopic(t)
	slow := gate{reached: make(chan struct{}), open: make(chan struct{})}
	slowProducer, err := kgo.NewClient(kgo.SeedBrokers(brokers...), kgo.WithHooks(slow))
	if err != nil {
		t.Fatal(err)
	}
	defer slowProducer.Close()
	producer, err := kafka.NewProducer(kafka.Config{Brokers: brokers})
	if err != nil {
		t.Fatal(err)
	}
	defer producer.Close()
	first := caseapi.NewRelay(s.Pool(), slowProducer, quiet, 10*time.Millisecond, 10)
	second := caseapi.NewRelay(s.Pool(), producer, quiet, 10*time.Millisecond, 10)

	addEvent(t, s, topic, 0)
	done := make(chan error, 1)
	go func() {
		_, err := first.PublishBatch(ctx)
		done <- err
	}()
	<-slow.reached
	addEvent(t, s, topic, 1)
	overtook, err := second.PublishBatch(ctx)
	close(slow.open)
	if err != nil || overtook != 0 {
		t.Errorf("second relay published %d events, %v, while the first still holds an earlier one", overtook, err)
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if _, err := second.PublishBatch(ctx); err != nil {
		t.Fatal(err)
	}
	got := readEvents(t, brokers, topic, 2)
	if strings.Join(got, " ") != `{"n": 0}@1:case.created {"n": 1}@2:case.created` {
		t.Errorf("events of one case arrived as %v", got)
	}
}
