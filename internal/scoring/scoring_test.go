package scoring_test

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/alicebob/miniredis/v2"
	"github.com/google/uuid"
	"github.com/redis/go-redis/v9"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
	"github.com/undndnwnkk/antifraud-copilot/internal/scoring"
)

var (
	quiet  = slog.New(slog.DiscardHandler)
	fast   = retry.Backoff{Initial: time.Millisecond, Max: time.Millisecond}
	client = uuid.MustParse("11111111-1111-1111-1111-111111111111")
	start  = time.Date(2026, 11, 1, 12, 0, 0, 0, time.UTC)
)

func TestAlertIDMatchesTheGenerator(t *testing.T) {
	p := payment.Payment{ID: uuid.MustParse("22222222-2222-2222-2222-222222222222")}
	want := map[scoring.Rule]string{
		scoring.RuleAmountSpike:      "4161274b-04c4-553c-ad9d-6d0707accf6a",
		scoring.RuleNewDeviceAtNight: "3ed84d82-1374-5f6a-a36e-20cc9aa827a3",
		scoring.RuleBurst:            "df9f7ae7-3a63-5fe5-a189-1c71939f81d0",
	}
	for rule, id := range want {
		if got := scoring.NewAlert(p, rule).AlertID.String(); got != id {
			t.Errorf("%s: alert id %s, want %s", rule, got, id)
		}
	}
}

func TestNightIsInTheClientTimezone(t *testing.T) {
	p := pay(0, 100, "purchase", nil)
	p.TS = time.Date(2026, 11, 1, 16, 30, 0, 0, time.UTC)
	p.ClientTimezone = "Asia/Vladivostok"
	in, err := scoring.NewInput(p)
	if err != nil || !in.Night {
		t.Fatalf("16:30 UTC is 02:30 in Vladivostok: night = %v, err = %v", in.Night, err)
	}
	p.ClientTimezone = "Europe/Moscow"
	if in, _ := scoring.NewInput(p); in.Night {
		t.Error("16:30 UTC is 19:30 in Moscow, not night")
	}
}

func pay(minute int, amount int64, operation string, device *uuid.UUID) payment.Payment {
	return payment.Payment{
		ID: uuid.New(), TS: start.Add(time.Duration(minute) * time.Minute), ClientID: client,
		CardID: uuid.New(), MerchantID: uuid.New(), DeviceID: device, Operation: operation, Status: "approved",
		AmountKopecks: amount, Currency: "RUB", Country: "RU", MCC: "5411", ClientTimezone: "Europe/Moscow",
	}
}

func state(t *testing.T) (*scoring.RedisState, *miniredis.Miniredis) {
	t.Helper()
	srv := miniredis.RunT(t)
	rdb := redis.NewClient(&redis.Options{Addr: srv.Addr()})
	t.Cleanup(func() { _ = rdb.Close() })
	return scoring.NewRedisState(rdb, 24*time.Hour), srv
}

func score(t *testing.T, s *scoring.RedisState, payments ...payment.Payment) [][]scoring.Rule {
	t.Helper()
	inputs := make([]scoring.Input, len(payments))
	for i, p := range payments {
		in, err := scoring.NewInput(p)
		if err != nil {
			t.Fatal(err)
		}
		inputs[i] = in
	}
	results, err := s.Score(context.Background(), inputs)
	if err != nil {
		t.Fatal(err)
	}
	out := make([][]scoring.Rule, len(results))
	for i, r := range results {
		if r.Err != nil {
			t.Fatalf("payment %d: %v", i, r.Err)
		}
		out[i] = r.Rules
	}
	return out
}

func TestAmountSpikeNeedsHistory(t *testing.T) {
	s, _ := state(t)
	history := make([]payment.Payment, 0, 5)
	for i := range 5 {
		history = append(history, pay(i*60, 1000, "purchase", nil))
	}
	for i, rules := range score(t, s, history...) {
		if len(rules) != 0 {
			t.Fatalf("payment %d raised %v", i, rules)
		}
	}
	incoming := pay(400, 1_000_000, "transfer_in", nil)
	exactlyFive := pay(500, 5000, "purchase", nil)
	spike := pay(600, 9000, "purchase", nil)
	got := score(t, s, incoming, exactlyFive, spike)
	if len(got[0]) != 0 || len(got[1]) != 0 {
		t.Errorf("incoming or 5x average raised %v %v", got[0], got[1])
	}
	if len(got[2]) != 1 || got[2][0] != scoring.RuleAmountSpike {
		t.Errorf("9000 after an average of 1666 raised %v", got[2])
	}
}

func TestNewDeviceAtNight(t *testing.T) {
	s, _ := state(t)
	home, other := uuid.New(), uuid.New()
	first := pay(0, 100, "purchase", &other)
	first.TS = time.Date(2026, 11, 1, 23, 0, 0, 0, time.UTC)
	known := pay(0, 100, "purchase", &home)
	known.TS = time.Date(2026, 11, 2, 9, 0, 0, 0, time.UTC)
	night := pay(0, 100, "purchase", &home)
	night.ID, night.DeviceID = uuid.New(), ptr(uuid.New())
	night.TS = time.Date(2026, 11, 2, 22, 0, 0, 0, time.UTC)

	got := score(t, s, first, known, night)
	if len(got[0]) != 0 {
		t.Errorf("the first device ever raised %v", got[0])
	}
	if len(got[1]) != 0 {
		t.Errorf("a new device at 12:00 Moscow raised %v", got[1])
	}
	if len(got[2]) != 1 || got[2][0] != scoring.RuleNewDeviceAtNight {
		t.Errorf("a new device at 01:00 Moscow raised %v", got[2])
	}
}

func ptr[T any](v T) *T { return &v }

func TestBurstOnTheSixthPaymentInTenMinutes(t *testing.T) {
	s, _ := state(t)
	var burst []payment.Payment
	for i := range 6 {
		burst = append(burst, pay(i, 100, "purchase", nil))
	}
	got := score(t, s, burst...)
	for i := range 5 {
		if len(got[i]) != 0 {
			t.Fatalf("payment %d raised %v", i, got[i])
		}
	}
	if len(got[5]) != 1 || got[5][0] != scoring.RuleBurst {
		t.Fatalf("sixth payment raised %v", got[5])
	}
	if later := score(t, s, pay(15, 100, "purchase", nil)); len(later[0]) != 0 {
		t.Errorf("a payment 10 minutes after the window raised %v", later[0])
	}
}

func TestRedeliveryGivesTheSameAnswerAndCountsOnce(t *testing.T) {
	s, srv := state(t)
	var payments []payment.Payment
	for i := range 6 {
		payments = append(payments, pay(i, 1000, "purchase", nil))
	}
	first := score(t, s, payments...)
	again := score(t, s, payments...)
	if len(first[5]) != 1 || len(again[5]) != 1 || again[5][0] != first[5][0] {
		t.Fatalf("first %v, again %v", first, again)
	}
	key := "scoring:{" + client.String() + "}:spend"
	if count := srv.HGet(key, "count"); count != "6" {
		t.Errorf("spend count = %s after a redelivery, want 6", count)
	}
}

type flakyState struct {
	inner    scoring.State
	failures int
}

func (f *flakyState) Score(ctx context.Context, inputs []scoring.Input) ([]scoring.Result, error) {
	if f.failures > 0 {
		f.failures--
		return nil, errors.New("redis is down")
	}
	return f.inner.Score(ctx, inputs)
}

type memPublisher struct {
	alerts []scoring.Alert
}

func (m *memPublisher) Publish(_ context.Context, alerts []scoring.Alert) error {
	m.alerts = append(m.alerts, alerts...)
	return nil
}

func record(t *testing.T, p payment.Payment) *kgo.Record {
	t.Helper()
	value, err := json.Marshal(p)
	if err != nil {
		t.Fatal(err)
	}
	return &kgo.Record{Key: []byte(p.ClientID.String()), Value: value}
}

func TestServicePublishesAlertsAndSkipsBadRecords(t *testing.T) {
	s, _ := state(t)
	pub := &memPublisher{}
	svc := scoring.NewService(&flakyState{inner: s, failures: 1}, pub, quiet, fast)

	records := []*kgo.Record{{Key: []byte("x"), Value: []byte("{")}}
	for i := range 6 {
		records = append(records, record(t, pay(i, 100, "purchase", nil)))
	}
	stats, err := svc.Process(context.Background(), records)
	if err != nil {
		t.Fatal(err)
	}
	if stats.Scored != 6 || stats.Skipped != 1 || stats.Alerts[scoring.RuleBurst] != 1 {
		t.Errorf("stats = %+v", stats)
	}
	if len(pub.alerts) != 1 || pub.alerts[0].Rule != scoring.RuleBurst {
		t.Fatalf("published %+v", pub.alerts)
	}
	body, err := json.Marshal(pub.alerts[0])
	if err != nil {
		t.Fatal(err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(body, &decoded); err != nil {
		t.Fatal(err)
	}
	if decoded["rule"] != "burst" || decoded["ts"] != "2026-11-01T12:05:00Z" {
		t.Errorf("alert JSON = %s", body)
	}
}

func TestSpikeIsExactForHugeNumbers(t *testing.T) {
	const big = 9_000_000_000_000_000_000
	if !scoring.Spike(payment.MaxAmountKopecks, 1_000_000, 1) {
		t.Error("10^13 x 10^6 overflows int64 and must still compare as larger")
	}
	if scoring.Spike(1, 5, big) {
		t.Error("5 x 9e18 overflows int64 and must still compare as larger")
	}
	if scoring.Spike(5000, 5, 5000) || !scoring.Spike(5001, 5, 5000) {
		t.Error("the boundary is strictly more than five times the average")
	}
}

func TestBrokenStateSkipsOnlyThatPayment(t *testing.T) {
	s, srv := state(t)
	poisoned := pay(0, 100, "purchase", nil)
	if err := srv.Set("scoring:{"+client.String()+"}:spend", "not a hash"); err != nil {
		t.Fatal(err)
	}
	other := pay(1, 100, "purchase", nil)
	other.ClientID = uuid.New()

	inputs := make([]scoring.Input, 0, 2)
	for _, p := range []payment.Payment{poisoned, other} {
		in, err := scoring.NewInput(p)
		if err != nil {
			t.Fatal(err)
		}
		inputs = append(inputs, in)
	}
	results, err := s.Score(context.Background(), inputs)
	if err != nil {
		t.Fatalf("one bad payment failed the batch: %v", err)
	}
	if results[0].Err == nil || results[1].Err != nil {
		t.Fatalf("results = %+v", results)
	}
}

type refusal string

func (r refusal) Error() string { return string(r) }
func (r refusal) RedisError()   {}

type refusingHook struct {
	reply refusal
	left  int
}

func (h *refusingHook) DialHook(next redis.DialHook) redis.DialHook          { return next }
func (h *refusingHook) ProcessHook(next redis.ProcessHook) redis.ProcessHook { return next }

func (h *refusingHook) ProcessPipelineHook(next redis.ProcessPipelineHook) redis.ProcessPipelineHook {
	return func(ctx context.Context, cmds []redis.Cmder) error {
		if h.left == 0 {
			return next(ctx, cmds)
		}
		h.left--
		for _, cmd := range cmds {
			cmd.SetErr(h.reply)
		}
		return h.reply
	}
}

func TestRedisRefusingWritesDelaysAlertsButLosesNone(t *testing.T) {
	for _, reply := range []refusal{
		"OOM command not allowed when used memory > 'maxmemory'. script: 6f1e, on @user_script:25.",
		"READONLY You can't write against a read only replica. script: 6f1e, on @user_script:25.",
		"MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk.",
		"NOSCRIPT No matching script.",
		"ERR max number of clients reached",
	} {
		name, _, _ := strings.Cut(string(reply), " ")
		t.Run(name, func(t *testing.T) {
			srv := miniredis.RunT(t)
			rdb := redis.NewClient(&redis.Options{Addr: srv.Addr()})
			t.Cleanup(func() { _ = rdb.Close() })
			hook := &refusingHook{reply: reply, left: 2}
			rdb.AddHook(hook)
			pub := &memPublisher{}
			svc := scoring.NewService(scoring.NewRedisState(rdb, 24*time.Hour), pub, quiet, fast)

			records := make([]*kgo.Record, 0, 6)
			for i := range 6 {
				records = append(records, record(t, pay(i, 100, "purchase", nil)))
			}
			stats, err := svc.Process(context.Background(), records)
			if err != nil {
				t.Fatal(err)
			}
			if hook.left != 0 || stats.Scored != 6 || stats.Skipped != 0 || len(pub.alerts) != 1 {
				t.Errorf("refusals left %d, stats %+v, alerts %d; want 0, 6 scored, 1", hook.left, stats, len(pub.alerts))
			}
		})
	}
}

func TestStateTTLMustCoverTheBurstWindow(t *testing.T) {
	t.Setenv("REDIS_PASSWORD", "x")
	t.Setenv("SCORING_STATE_TTL", "5m")
	var r envconfig.Reader
	if _, err := scoring.LoadRedisConfig(&r); err == nil {
		t.Error("a TTL shorter than the burst window was accepted")
	}
}
