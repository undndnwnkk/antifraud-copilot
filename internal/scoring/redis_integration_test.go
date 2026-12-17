//go:build integration

package scoring_test

import (
	"context"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/redis/go-redis/v9"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/testenv"
	"github.com/undndnwnkk/antifraud-copilot/internal/scoring"
)

func TestRealRedisRunsTheScript(t *testing.T) {
	testenv.Load(t)
	rdb := redis.NewClient(&redis.Options{
		Addr:     testenv.Get(t, "REDIS_HOST", "localhost") + ":" + testenv.Get(t, "REDIS_PORT", "6379"),
		Password: testenv.Get(t, "REDIS_PASSWORD", ""),
	})
	defer rdb.Close()
	ctx := context.Background()
	if err := rdb.ScriptFlush(ctx).Err(); err != nil {
		t.Fatalf("script flush: %v", err)
	}

	s := scoring.NewRedisState(rdb, time.Minute)
	clientID := uuid.New()
	device := uuid.New()
	var inputs []scoring.Input
	for i := range 6 {
		p := pay(i, 1000, "purchase", &device)
		p.ClientID = clientID
		in, err := scoring.NewInput(p)
		if err != nil {
			t.Fatal(err)
		}
		inputs = append(inputs, in)
	}
	t.Cleanup(func() {
		prefix := "scoring:{" + clientID.String() + "}:"
		keys, _ := rdb.Keys(context.Background(), prefix+"*").Result()
		if len(keys) > 0 {
			rdb.Del(context.Background(), keys...)
		}
	})

	got, err := s.Score(ctx, inputs)
	if err != nil {
		t.Fatal(err)
	}
	if got[5].Err != nil || len(got[5].Rules) != 1 || got[5].Rules[0] != scoring.RuleBurst {
		t.Fatalf("rules = %+v", got)
	}
	again, err := s.Score(ctx, inputs[5:])
	if err != nil || again[0].Err != nil || len(again[0].Rules) != 1 {
		t.Fatalf("redelivery = %+v, %v", again, err)
	}
	spend := "scoring:{" + clientID.String() + "}:spend"
	if err := rdb.HSet(ctx, spend, "total", "9223372036854775800").Err(); err != nil {
		t.Fatal(err)
	}
	overflow := pay(30, 1000, "purchase", &device)
	overflow.ClientID = clientID
	in, err := scoring.NewInput(overflow)
	if err != nil {
		t.Fatal(err)
	}
	results, err := s.Score(ctx, []scoring.Input{in})
	if err != nil || results[0].Err == nil {
		t.Fatalf("an int64 overflow in Redis must fail only that payment: %+v, %v", results, err)
	}
	ttl, err := rdb.TTL(ctx, "scoring:{"+clientID.String()+"}:spend").Result()
	if err != nil || ttl <= 0 || ttl > time.Minute {
		t.Errorf("spend TTL = %v, %v", ttl, err)
	}
}
