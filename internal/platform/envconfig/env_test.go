package envconfig_test

import (
	"strings"
	"testing"
	"time"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
)

func TestReaderDefaultsAndValues(t *testing.T) {
	t.Setenv("ENV_TEST_STR", " value ")
	t.Setenv("ENV_TEST_LIST", "a, b,,c")
	t.Setenv("ENV_TEST_INT", "7")
	t.Setenv("ENV_TEST_DUR", "250ms")
	t.Setenv("ENV_TEST_BOOL", "true")

	var r envconfig.Reader
	if got := r.String("ENV_TEST_STR", "x"); got != "value" {
		t.Errorf("String = %q", got)
	}
	if got := r.String("ENV_TEST_MISSING", "x"); got != "x" {
		t.Errorf("String default = %q", got)
	}
	if got := r.List("ENV_TEST_LIST", ""); len(got) != 3 || got[2] != "c" {
		t.Errorf("List = %v", got)
	}
	if got := r.Int("ENV_TEST_INT", 1, 1, 10); got != 7 {
		t.Errorf("Int = %d", got)
	}
	if got := r.Duration("ENV_TEST_DUR", time.Second); got != 250*time.Millisecond {
		t.Errorf("Duration = %v", got)
	}
	if !r.Bool("ENV_TEST_BOOL", false) {
		t.Error("Bool = false")
	}
	if err := r.Err(); err != nil {
		t.Fatalf("Err = %v", err)
	}
}

func TestReaderCollectsErrors(t *testing.T) {
	t.Setenv("ENV_TEST_INT", "100")
	t.Setenv("ENV_TEST_DUR", "-1s")
	t.Setenv("ENV_TEST_BOOL", "maybe")
	t.Setenv("ENV_TEST_REQUIRED", "")

	var r envconfig.Reader
	r.Int("ENV_TEST_INT", 1, 1, 10)
	r.Duration("ENV_TEST_DUR", time.Second)
	r.Bool("ENV_TEST_BOOL", false)
	r.Required("ENV_TEST_REQUIRED")
	r.List("ENV_TEST_EMPTY_LIST", " , ")

	err := r.Err()
	if err == nil {
		t.Fatal("expected errors")
	}
	for _, name := range []string{"ENV_TEST_INT", "ENV_TEST_DUR", "ENV_TEST_BOOL", "ENV_TEST_REQUIRED", "ENV_TEST_EMPTY_LIST"} {
		if !strings.Contains(err.Error(), name) {
			t.Errorf("error does not mention %s: %v", name, err)
		}
	}
}
