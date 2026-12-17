package retry

import (
	"context"
	"fmt"
	"log/slog"
	"time"
)

type Backoff struct {
	Initial time.Duration
	Max     time.Duration
}

var Default = Backoff{Initial: 200 * time.Millisecond, Max: 30 * time.Second}

func Until(ctx context.Context, log *slog.Logger, b Backoff, op string, fn func(context.Context) error) error {
	delay := b.Initial
	for attempt := 1; ; attempt++ {
		err := fn(ctx)
		if err == nil {
			return nil
		}
		if ctx.Err() != nil {
			return fmt.Errorf("%s: %w", op, ctx.Err())
		}
		log.Warn("retrying after error", "op", op, "attempt", attempt, "delay", delay, "error", err)
		timer := time.NewTimer(delay)
		select {
		case <-ctx.Done():
			timer.Stop()
			return fmt.Errorf("%s: %w", op, ctx.Err())
		case <-timer.C:
		}
		delay = min(delay*2, b.Max)
	}
}
