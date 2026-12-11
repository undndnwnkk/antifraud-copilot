package httpserver_test

import (
	"testing"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
)

func TestLoadConfig(t *testing.T) {
	tests := []struct {
		name     string
		env      string
		wantPort int
		wantErr  bool
	}{
		{name: "unset uses default", env: "", wantPort: 8080},
		{name: "plain number", env: "8081", wantPort: 8081},
		{name: "surrounding spaces", env: " 9000 ", wantPort: 9000},
		{name: "colon prefix rejected", env: ":8081", wantErr: true},
		{name: "not a number", env: "http", wantErr: true},
		{name: "zero", env: "0", wantErr: true},
		{name: "too large", env: "65536", wantErr: true},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Setenv("PORT", tt.env)

			cfg, err := httpserver.LoadConfig(8080)
			if tt.wantErr {
				if err == nil {
					t.Fatalf("expected error, got config %+v", cfg)
				}
				return
			}
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if cfg.Port != tt.wantPort {
				t.Errorf("Port = %d, want %d", cfg.Port, tt.wantPort)
			}
		})
	}
}

func TestConfigAddr(t *testing.T) {
	if got := (httpserver.Config{Port: 8081}).Addr(); got != ":8081" {
		t.Errorf("Addr() = %q, want %q", got, ":8081")
	}
}
