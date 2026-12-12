package health

import (
	"encoding/json"
	"log/slog"
	"net/http"
)

const Path = "/healthz"

type response struct {
	Status string `json:"status"`
}

func Register(mux *http.ServeMux) {
	mux.HandleFunc(http.MethodGet+" "+Path, Handler)
}

func Handler(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(response{Status: "ok"}); err != nil {
		slog.Error("error encoding health response", "error", err)
	}
}
