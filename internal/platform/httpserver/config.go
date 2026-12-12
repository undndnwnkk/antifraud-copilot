package httpserver

import (
	"fmt"
	"os"
	"strconv"
	"strings"
)

type Config struct {
	Port int
}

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

func (c Config) Addr() string {
	return ":" + strconv.Itoa(c.Port)
}
