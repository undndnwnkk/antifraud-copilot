package httpserver

import (
	"fmt"
	"os"
	"strconv"
	"strings"
)

// Config holds the HTTP server settings read from the environment.
type Config struct {
	// Port is a plain TCP port number, e.g. 8080.
	Port int
}

// LoadConfig reads PORT from the environment. PORT must be a plain number
// (as Docker and Kubernetes manifests set it); when unset or empty,
// defaultPort is used.
func LoadConfig(defaultPort int) (Config, error) {
	raw := strings.TrimSpace(os.Getenv("PORT"))
	if raw == "" {
		return Config{Port: defaultPort}, nil
	}

	port, err := strconv.Atoi(raw)
	if err != nil || port < 1 || port > 65535 {
		return Config{}, fmt.Errorf("PORT must be a number between 1 and 65535, got %q", raw)
	}

	return Config{Port: port}, nil
}

// Addr returns the listen address for the configured port.
func (c Config) Addr() string {
	return ":" + strconv.Itoa(c.Port)
}
