// Package logging builds the structured JSON logger shared by all services.
package logging

import (
	"log/slog"
	"os"
)

// New returns a JSON logger writing to stdout with a "service" attribute on
// every record, so log aggregators (Loki, etc.) can parse and filter it.
func New(service string) *slog.Logger {
	return slog.New(slog.NewJSONHandler(os.Stdout, nil)).With("service", service)
}
