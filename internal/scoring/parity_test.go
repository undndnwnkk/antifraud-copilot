package scoring_test

import (
	"bufio"
	"compress/gzip"
	"context"
	"encoding/json"
	"os"
	"testing"

	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
	"github.com/undndnwnkk/antifraud-copilot/internal/scoring"
)

func readLines(t *testing.T, path string, gz bool) [][]byte {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var src interface{ Read([]byte) (int, error) } = f
	if gz {
		zr, err := gzip.NewReader(f)
		if err != nil {
			t.Fatal(err)
		}
		defer zr.Close()
		src = zr
	}
	var lines [][]byte
	sc := bufio.NewScanner(src)
	sc.Buffer(make([]byte, 64<<10), 1<<20)
	for sc.Scan() {
		lines = append(lines, append([]byte(nil), sc.Bytes()...))
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	return lines
}

func TestScoringReproducesTheGeneratorsAlerts(t *testing.T) {
	s, _ := state(t)
	pub := &memPublisher{}
	svc := scoring.NewService(s, pub, quiet, fast)

	var records []*kgo.Record
	for _, line := range readLines(t, "testdata/payments-seed7.jsonl.gz", true) {
		var p payment.Payment
		if err := json.Unmarshal(line, &p); err != nil {
			t.Fatal(err)
		}
		records = append(records, &kgo.Record{Key: []byte(p.ClientID.String()), Value: line})
	}
	for start := 0; start < len(records); start += 500 {
		batch := records[start:min(start+500, len(records))]
		stats, err := svc.Process(context.Background(), batch)
		if err != nil || stats.Skipped != 0 {
			t.Fatalf("batch at %d: %+v, %v", start, stats, err)
		}
	}

	key := func(a scoring.Alert) string {
		return a.AlertID.String() + " " + a.PaymentID.String() + " " + string(a.Rule) + " " + a.TS.UTC().String()
	}
	want := map[string]bool{}
	for _, line := range readLines(t, "testdata/alerts-seed7.jsonl", false) {
		var a scoring.Alert
		if err := json.Unmarshal(line, &a); err != nil {
			t.Fatal(err)
		}
		want[key(a)] = true
	}
	got := map[string]bool{}
	for _, a := range pub.alerts {
		got[key(a)] = true
	}
	if len(want) != 248 {
		t.Fatalf("fixture has %d alerts, expected 248", len(want))
	}
	for k := range want {
		if !got[k] {
			t.Errorf("missing %s", k)
		}
	}
	for k := range got {
		if !want[k] {
			t.Errorf("extra %s", k)
		}
	}
	if len(pub.alerts) != len(got) {
		t.Errorf("%d alerts published, %d distinct", len(pub.alerts), len(got))
	}
}
