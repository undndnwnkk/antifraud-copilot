package retry_test

import (
	"context"
	"errors"
	"log/slog"
	"testing"
	"time"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

var quiet = slog.New(slog.DiscardHandler)

func TestUntilRetriesUntilSuccess(t *testing.T) {
	calls := 0
	err := retry.Until(context.Background(), quiet, retry.Backoff{Initial: time.Millisecond, Max: 2 * time.Millisecond}, "op",
		func(context.Context) error {
			calls++
			if calls < 3 {
				return errors.New("transient")
			}
			return nil
		})
	if err != nil || calls != 3 {
		t.Fatalf("err = %v, calls = %d", err, calls)
	}
}

func TestUntilStopsOnCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	calls := 0
	err := retry.Until(ctx, quiet, retry.Backoff{Initial: time.Hour, Max: time.Hour}, "op",
		func(context.Context) error {
			calls++
			cancel()
			return errors.New("down")
		})
	if !errors.Is(err, context.Canceled) || calls != 1 {
		t.Fatalf("err = %v, calls = %d", err, calls)
	}
}
