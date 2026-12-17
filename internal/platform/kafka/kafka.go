package kafka

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strconv"
	"time"

	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
)

const (
	TopicPayments    = "payments"
	TopicPaymentsDLQ = "payments.dlq"
	TopicAlerts      = "alerts"
	TopicAlertsDLQ   = "alerts.dlq"
	TopicCaseEvents  = "case-events"

	HeaderError     = "dlq-error"
	HeaderTopic     = "dlq-topic"
	HeaderPartition = "dlq-partition"
	HeaderOffset    = "dlq-offset"

	commitTimeout = 10 * time.Second
)

type Config struct {
	Brokers    []string
	MaxRecords int
}

func LoadConfig(r *envconfig.Reader) Config {
	return Config{
		Brokers:    r.List("KAFKA_BROKERS", "localhost:9092"),
		MaxRecords: r.Int("KAFKA_MAX_POLL_RECORDS", 1000, 1, 100_000),
	}
}

func NewConsumer(cfg Config, group string, topics ...string) (*kgo.Client, error) {
	client, err := kgo.NewClient(
		kgo.SeedBrokers(cfg.Brokers...),
		kgo.ConsumerGroup(group),
		kgo.ConsumeTopics(topics...),
		kgo.DisableAutoCommit(),
		kgo.BlockRebalanceOnPoll(),
		kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()),
		kgo.FetchMaxWait(500*time.Millisecond),
	)
	if err != nil {
		return nil, fmt.Errorf("kafka consumer %s: %w", group, err)
	}
	return client, nil
}

func NewProducer(cfg Config) (*kgo.Client, error) {
	client, err := kgo.NewClient(
		kgo.SeedBrokers(cfg.Brokers...),
		kgo.RequiredAcks(kgo.AllISRAcks()),
		kgo.ProducerLinger(5*time.Millisecond),
		kgo.RecordDeliveryTimeout(30*time.Second),
		kgo.RecordPartitioner(kgo.StickyKeyPartitioner(nil)),
	)
	if err != nil {
		return nil, fmt.Errorf("kafka producer: %w", err)
	}
	return client, nil
}

type Handler func(ctx context.Context, records []*kgo.Record) error

func Consume(ctx context.Context, client *kgo.Client, maxRecords int, handle Handler, log *slog.Logger) error {
	for {
		fetches := client.PollRecords(ctx, maxRecords)
		if fetches.IsClientClosed() || ctx.Err() != nil {
			client.AllowRebalance()
			return nil
		}
		fetches.EachError(func(topic string, partition int32, err error) {
			if !errors.Is(err, context.Canceled) {
				log.Error("kafka fetch failed", "topic", topic, "partition", partition, "error", err)
			}
		})
		records := fetches.Records()
		if len(records) > 0 {
			if err := handle(ctx, records); err != nil {
				client.AllowRebalance()
				if ctx.Err() != nil {
					return nil
				}
				return fmt.Errorf("handle %d records: %w", len(records), err)
			}
			commitCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), commitTimeout)
			err := client.CommitRecords(commitCtx, records...)
			cancel()
			if err != nil {
				log.Warn("offset commit failed, records will be delivered again", "records", len(records), "error", err)
			}
		}
		client.AllowRebalance()
	}
}

type DLQ struct {
	producer *kgo.Client
	topic    string
}

func NewDLQ(producer *kgo.Client, topic string) DLQ {
	return DLQ{producer: producer, topic: topic}
}

func (d DLQ) Send(ctx context.Context, rec *kgo.Record, reason error) error {
	dead := &kgo.Record{
		Topic: d.topic,
		Key:   rec.Key,
		Value: rec.Value,
		Headers: append(append([]kgo.RecordHeader(nil), rec.Headers...),
			kgo.RecordHeader{Key: HeaderError, Value: []byte(reason.Error())},
			kgo.RecordHeader{Key: HeaderTopic, Value: []byte(rec.Topic)},
			kgo.RecordHeader{Key: HeaderPartition, Value: []byte(strconv.Itoa(int(rec.Partition)))},
			kgo.RecordHeader{Key: HeaderOffset, Value: []byte(strconv.FormatInt(rec.Offset, 10))},
		),
	}
	if err := d.producer.ProduceSync(ctx, dead).FirstErr(); err != nil {
		return fmt.Errorf("send record %s/%d/%d to %s: %w", rec.Topic, rec.Partition, rec.Offset, d.topic, err)
	}
	return nil
}

func Header(rec *kgo.Record, key string) string {
	for _, h := range rec.Headers {
		if h.Key == key {
			return string(h.Value)
		}
	}
	return ""
}
