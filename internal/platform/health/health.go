// Package health provides the liveness endpoint shared by all services.
package health

import (
	"encoding/json"
	"log/slog"
	"net/http"
)

// Path is the route the liveness probe is served on.
const Path = "/healthz"

type response struct {
	Status string `json:"status"`
}

// Register mounts the liveness handler on mux at GET /healthz.
func Register(mux *http.ServeMux) {
	mux.HandleFunc(http.MethodGet+" "+Path, Handler)
}

// Handler reports that the process is up and able to serve HTTP.
func Handler(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(response{Status: "ok"}); err != nil {
		slog.Error("error encoding health response", "error", err)
	}
}
