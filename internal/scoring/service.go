package scoring

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"

	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/retry"
)

type State interface {
	Score(ctx context.Context, inputs []Input) ([]Result, error)
}

type Publisher interface {
	Publish(ctx context.Context, alerts []Alert) error
}

type Stats struct {
	Scored  int
	Skipped int
	Alerts  map[Rule]int
}

type Service struct {
	state     State
	publisher Publisher
	log       *slog.Logger
	backoff   retry.Backoff
}

func NewService(state State, publisher Publisher, log *slog.Logger, backoff retry.Backoff) *Service {
	return &Service{state: state, publisher: publisher, log: log, backoff: backoff}
}

func (s *Service) Handle(ctx context.Context, records []*kgo.Record) error {
	stats, err := s.Process(ctx, records)
	if err != nil {
		return err
	}
	s.log.Info("batch scored", "scored", stats.Scored, "skipped", stats.Skipped,
		"amount_spike", stats.Alerts[RuleAmountSpike], "new_device_at_night", stats.Alerts[RuleNewDeviceAtNight],
		"burst", stats.Alerts[RuleBurst])
	return nil
}

func (s *Service) Process(ctx context.Context, records []*kgo.Record) (Stats, error) {
	stats := Stats{Alerts: map[Rule]int{}}
	payments := make([]payment.Payment, 0, len(records))
	inputs := make([]Input, 0, len(records))
	for _, rec := range records {
		p, err := payment.Decode(rec.Key, rec.Value)
		if err == nil {
			var in Input
			if in, err = NewInput(p); err == nil {
				payments = append(payments, p)
				inputs = append(inputs, in)
				continue
			}
		}
		stats.Skipped++
		s.log.Warn("payment not scored", "topic", rec.Topic, "partition", rec.Partition, "offset", rec.Offset, "error", err)
	}

	var results []Result
	if err := retry.Until(ctx, s.log, s.backoff, "score payments", func(ctx context.Context) error {
		var err error
		results, err = s.state.Score(ctx, inputs)
		return err
	}); err != nil {
		return stats, err
	}

	var alerts []Alert
	for i, result := range results {
		if result.Err != nil {
			stats.Skipped++
			s.log.Error("payment could not be scored and is skipped", "payment_id", payments[i].ID, "error", result.Err)
			continue
		}
		stats.Scored++
		for _, rule := range result.Rules {
			alerts = append(alerts, NewAlert(payments[i], rule))
			stats.Alerts[rule]++
		}
	}
	if len(alerts) == 0 {
		return stats, nil
	}
	if err := retry.Until(ctx, s.log, s.backoff, "publish alerts", func(ctx context.Context) error {
		return s.publisher.Publish(ctx, alerts)
	}); err != nil {
		return stats, err
	}
	return stats, nil
}

type KafkaPublisher struct {
	producer *kgo.Client
	topic    string
}

func NewKafkaPublisher(producer *kgo.Client, topic string) *KafkaPublisher {
	return &KafkaPublisher{producer: producer, topic: topic}
}

func (k *KafkaPublisher) Publish(ctx context.Context, alerts []Alert) error {
	records := make([]*kgo.Record, 0, len(alerts))
	for _, a := range alerts {
		value, err := json.Marshal(a)
		if err != nil {
			return err
		}
		records = append(records, &kgo.Record{Topic: k.topic, Key: []byte(a.ClientID.String()), Value: value})
	}
	if err := k.producer.ProduceSync(ctx, records...).FirstErr(); err != nil {
		return fmt.Errorf("publish %d alerts: %w", len(records), err)
	}
	return nil
}
