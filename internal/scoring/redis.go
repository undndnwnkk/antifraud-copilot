package scoring

import (
	"context"
	_ "embed"
	"errors"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
)

//go:embed score.lua
var scoreSource string

var scoreScript = redis.NewScript(scoreSource)

type RedisConfig struct {
	Addr     string
	Password string
	StateTTL time.Duration
}

func LoadRedisConfig(r *envconfig.Reader) RedisConfig {
	return RedisConfig{
		Addr:     r.String("REDIS_HOST", "localhost") + ":" + r.String("REDIS_PORT", "6379"),
		Password: r.Required("REDIS_PASSWORD"),
		StateTTL: r.Duration("SCORING_STATE_TTL", 90*24*time.Hour),
	}
}

type RedisState struct {
	client *redis.Client
	ttl    time.Duration
}

func OpenRedis(ctx context.Context, cfg RedisConfig) (*RedisState, error) {
	client := redis.NewClient(&redis.Options{
		Addr:         cfg.Addr,
		Password:     cfg.Password,
		DialTimeout:  5 * time.Second,
		ReadTimeout:  5 * time.Second,
		WriteTimeout: 5 * time.Second,
	})
	if err := client.Ping(ctx).Err(); err != nil {
		_ = client.Close()
		return nil, fmt.Errorf("ping redis %s: %w", cfg.Addr, err)
	}
	return NewRedisState(client, cfg.StateTTL), nil
}

func NewRedisState(client *redis.Client, ttl time.Duration) *RedisState {
	return &RedisState{client: client, ttl: ttl}
}

func (s *RedisState) Close() error {
	if err := s.client.Close(); err != nil {
		return fmt.Errorf("close redis: %w", err)
	}
	return nil
}

func keys(in Input) []string {
	prefix := "scoring:{" + in.ClientID + "}:"
	return []string{prefix + "spend", prefix + "devices", prefix + "recent", prefix + "seen:" + in.PaymentID}
}

func (s *RedisState) args(in Input) []any {
	return []any{
		in.PaymentID,
		in.TSMillis,
		boolArg(in.Outgoing),
		in.Amount,
		in.DeviceID,
		boolArg(in.Night),
		SpikeFactor,
		SpikeMinHistory,
		BurstSize,
		BurstWindow.Milliseconds(),
		int64(s.ttl.Seconds()),
	}
}

func boolArg(v bool) string {
	if v {
		return "1"
	}
	return "0"
}

func (s *RedisState) Score(ctx context.Context, inputs []Input) ([][]Rule, error) {
	if len(inputs) == 0 {
		return nil, nil
	}
	if err := scoreScript.Load(ctx, s.client).Err(); err != nil {
		return nil, fmt.Errorf("load scoring script: %w", err)
	}
	pipe := s.client.Pipeline()
	cmds := make([]*redis.Cmd, len(inputs))
	for i, in := range inputs {
		cmds[i] = scoreScript.EvalSha(ctx, pipe, keys(in), s.args(in)...)
	}
	if _, err := pipe.Exec(ctx); err != nil && !errors.Is(err, redis.Nil) {
		return nil, fmt.Errorf("score %d payments: %w", len(inputs), err)
	}
	out := make([][]Rule, len(inputs))
	for i, cmd := range cmds {
		raw, err := cmd.Text()
		if err != nil {
			return nil, fmt.Errorf("score payment %s: %w", inputs[i].PaymentID, err)
		}
		rules, err := ParseRules(raw)
		if err != nil {
			return nil, err
		}
		out[i] = rules
	}
	return out, nil
}
