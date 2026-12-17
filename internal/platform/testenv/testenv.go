package testenv

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/joho/godotenv"
)

func Load(t *testing.T) {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for {
		path := filepath.Join(dir, ".env")
		if _, err := os.Stat(path); err == nil {
			if err := godotenv.Load(path); err != nil {
				t.Fatalf("load %s: %v", path, err)
			}
			return
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatal(".env not found above the test directory; cp .env.example .env")
		}
		dir = parent
	}
}

func Get(t *testing.T, name, def string) string {
	t.Helper()
	if v := os.Getenv(name); v != "" {
		return v
	}
	if def == "" {
		t.Fatalf("%s is not set", name)
	}
	return def
}
