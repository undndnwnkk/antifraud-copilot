package envconfig

import (
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

type Reader struct {
	errs []error
}

func (r *Reader) String(name, def string) string {
	if v := strings.TrimSpace(os.Getenv(name)); v != "" {
		return v
	}
	return def
}

func (r *Reader) Required(name string) string {
	v := strings.TrimSpace(os.Getenv(name))
	if v == "" {
		r.errs = append(r.errs, fmt.Errorf("%s is required", name))
	}
	return v
}

func (r *Reader) List(name, def string) []string {
	var out []string
	for part := range strings.SplitSeq(r.String(name, def), ",") {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	if len(out) == 0 {
		r.errs = append(r.errs, fmt.Errorf("%s must list at least one value", name))
	}
	return out
}

func (r *Reader) Int(name string, def, minimum, maximum int) int {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" {
		return def
	}
	v, err := strconv.Atoi(raw)
	if err != nil || v < minimum || v > maximum {
		r.errs = append(r.errs, fmt.Errorf("%s must be a number between %d and %d, got %q", name, minimum, maximum, raw))
		return def
	}
	return v
}

func (r *Reader) Duration(name string, def time.Duration) time.Duration {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" {
		return def
	}
	v, err := time.ParseDuration(raw)
	if err != nil || v <= 0 {
		r.errs = append(r.errs, fmt.Errorf("%s must be a positive duration like 500ms or 5s, got %q", name, raw))
		return def
	}
	return v
}

func (r *Reader) Bool(name string, def bool) bool {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" {
		return def
	}
	v, err := strconv.ParseBool(raw)
	if err != nil {
		r.errs = append(r.errs, fmt.Errorf("%s must be true or false, got %q", name, raw))
		return def
	}
	return v
}

func (r *Reader) Err() error {
	return errors.Join(r.errs...)
}
