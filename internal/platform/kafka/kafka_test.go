package kafka_test

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kfake"
	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/kafka"
)

const (
	topic = "in"
	dlq   = "in.dlq"
	group = "workers"
)

var quiet = slog.New(slog.DiscardHandler)

func cluster(t *testing.T) (kafka.Config, *kgo.Client) {
	t.Helper()
	c, err := kfake.NewCluster(kfake.NumBrokers(1), kfake.SeedTopics(1, topic, dlq))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.Close)
	cfg := kafka.Config{Brokers: c.ListenAddrs(), MaxRecords: 2}
	producer, err := kafka.NewProducer(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(producer.Close)
	return cfg, producer
}

func produce(t *testing.T, producer *kgo.Client, values ...string) {
	t.Helper()
	for _, v := range values {
		if err := producer.ProduceSync(t.Context(), &kgo.Record{Topic: topic, Value: []byte(v)}).FirstErr(); err != nil {
			t.Fatal(err)
		}
	}
}

func consume(t *testing.T, cfg kafka.Config, handle kafka.Handler) error {
	t.Helper()
	consumer, err := kafka.NewConsumer(cfg, group, topic)
	if err != nil {
		t.Fatal(err)
	}
	defer consumer.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	return kafka.Consume(ctx, consumer, cfg.MaxRecords, func(ctx context.Context, records []*kgo.Record) error {
		err := handle(ctx, records)
		if errors.Is(err, errStop) {
			cancel()
			return nil
		}
		return err
	}, quiet)
}

var errStop = errors.New("stop after this batch")

func committed(t *testing.T, producer *kgo.Client) int64 {
	t.Helper()
	offsets, err := kadm.NewClient(producer).FetchOffsets(t.Context(), group)
	if err != nil {
		t.Fatal(err)
	}
	offset, ok := offsets.Lookup(topic, 0)
	if !ok {
		return 0
	}
	return offset.At
}

func values(records []*kgo.Record) []string {
	out := make([]string, len(records))
	for i, r := range records {
		out[i] = string(r.Value)
	}
	return out
}

func TestFailedBatchIsNotCommittedAndComesBack(t *testing.T) {
	cfg, producer := cluster(t)
	produce(t, producer, "a", "b", "c")
	broken := errors.New("store is gone")

	var first []string
	err := consume(t, cfg, func(_ context.Context, records []*kgo.Record) error {
		first = append(first, values(records)...)
		if slices.Contains(first, "c") {
			return broken
		}
		return nil
	})
	if !errors.Is(err, broken) {
		t.Fatalf("Consume returned %v, want the handler's error", err)
	}
	if at := committed(t, producer); at != 2 {
		t.Errorf("committed offset %d after the third record failed, want 2", at)
	}

	var again []string
	if err := consume(t, cfg, func(_ context.Context, records []*kgo.Record) error {
		again = append(again, values(records)...)
		return errStop
	}); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(again, []string{"c"}) {
		t.Errorf("a new consumer got %v, want only the failed record", again)
	}
	if at := committed(t, producer); at != 3 {
		t.Errorf("committed offset %d, want 3: the batch finished before the shutdown", at)
	}
}

func TestOffsetsAreCommittedOnlyAfterTheHandler(t *testing.T) {
	cfg, producer := cluster(t)
	produce(t, producer, "a", "b")
	during := int64(-1)
	if err := consume(t, cfg, func(context.Context, []*kgo.Record) error {
		during = committed(t, producer)
		return errStop
	}); err != nil {
		t.Fatal(err)
	}
	if during != 0 {
		t.Errorf("offset %d was committed while the batch was still being handled", during)
	}
}

func deadLetter(t *testing.T, cfg kafka.Config) *kgo.Record {
	t.Helper()
	reader, err := kgo.NewClient(kgo.SeedBrokers(cfg.Brokers...), kgo.ConsumeTopics(dlq), kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()))
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	records := reader.PollFetches(ctx).Records()
	if len(records) != 1 {
		t.Fatalf("%d dead letters, want 1", len(records))
	}
	return records[0]
}

func TestDeadLetterKeepsTheRecordAndItsOrigin(t *testing.T) {
	cfg, producer := cluster(t)
	rec := &kgo.Record{Topic: topic, Partition: 3, Offset: 42, Key: []byte("k"), Value: []byte("{oops"),
		Headers: []kgo.RecordHeader{{Key: "trace", Value: []byte("t1")}}}
	if err := kafka.NewDLQ(producer, dlq).Send(t.Context(), rec, errors.New("not json")); err != nil {
		t.Fatal(err)
	}
	dead := deadLetter(t, cfg)
	if string(dead.Key) != "k" || string(dead.Value) != "{oops" {
		t.Errorf("dead letter = %q %q", dead.Key, dead.Value)
	}
	for header, want := range map[string]string{
		"trace": "t1", kafka.HeaderError: "not json", kafka.HeaderTopic: topic, kafka.HeaderPartition: "3",
		kafka.HeaderOffset: "42", kafka.HeaderValueSize: "",
	} {
		if got := kafka.Header(dead, header); got != want {
			t.Errorf("header %s = %q, want %q", header, got, want)
		}
	}
}

func TestOversizedRecordStillReachesTheDeadLetterTopic(t *testing.T) {
	const megabyte = 1_000_000
	tests := []struct {
		name      string
		rec       *kgo.Record
		reason    string
		truncated bool
	}{
		{name: "huge reason", rec: &kgo.Record{Value: bytes.Repeat([]byte("x"), 200_000)}, reason: strings.Repeat("\\x7f", 200_000)},
		{name: "huge value", rec: &kgo.Record{Value: bytes.Repeat([]byte("x"), megabyte)}, reason: "bad", truncated: true},
		{name: "huge key", rec: &kgo.Record{Key: bytes.Repeat([]byte("k"), megabyte), Value: []byte("v")}, reason: "bad", truncated: true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			cfg, producer := cluster(t)
			tt.rec.Topic, tt.rec.Offset = topic, 7
			if err := kafka.NewDLQ(producer, dlq).Send(t.Context(), tt.rec, errors.New(tt.reason)); err != nil {
				t.Fatalf("the record can never be dead-lettered and blocks its partition: %.200v", err)
			}
			dead := deadLetter(t, cfg)
			if got := kafka.Header(dead, kafka.HeaderOffset); got != "7" {
				t.Errorf("origin offset = %q", got)
			}
			if size := len(kafka.Header(dead, kafka.HeaderError)); size == 0 || size > 1024 {
				t.Errorf("reason is %d bytes", size)
			}
			want := ""
			if tt.truncated {
				want = strconv.Itoa(len(tt.rec.Value))
			}
			if got := kafka.Header(dead, kafka.HeaderValueSize); got != want {
				t.Errorf("%s = %q, want %q", kafka.HeaderValueSize, got, want)
			}
		})
	}
}
