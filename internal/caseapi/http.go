package caseapi

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strconv"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
)

const (
	maxInvestigationBytes = 8 << 20
	maxDecisionBytes      = 16 << 10
	defaultLimit          = 50
	maxLimit              = 200
)

type Service interface {
	List(ctx context.Context, status Status, limit, offset int) ([]Summary, error)
	Get(ctx context.Context, id uuid.UUID) (Detail, error)
	RequestInvestigation(ctx context.Context, id uuid.UUID, by string) (Summary, error)
	SaveInvestigation(ctx context.Context, id uuid.UUID, inv Investigation) (Summary, error)
	Decide(ctx context.Context, id uuid.UUID, analyst string, in DecisionInput) (Detail, error)
}

type handler struct {
	svc Service
	log *slog.Logger
}

func NewHandler(svc Service, verifier *auth.Verifier, log *slog.Logger) http.Handler {
	h := handler{svc: svc, log: log}
	api := http.NewServeMux()
	readers := []string{auth.RoleAnalyst, auth.RoleAuditor, auth.RoleAgent}
	api.Handle("GET /cases", auth.Require(http.HandlerFunc(h.list), readers...))
	api.Handle("GET /cases/{id}", auth.Require(http.HandlerFunc(h.get), readers...))
	api.Handle("POST /cases/{id}/investigate", auth.Require(auth.Forbid(http.HandlerFunc(h.investigate), auth.RoleAgent), auth.RoleAnalyst))
	api.Handle("PUT /cases/{id}/investigation", auth.Require(http.HandlerFunc(h.saveInvestigation), auth.RoleAgent))
	api.Handle("POST /cases/{id}/decision", auth.Require(auth.Forbid(http.HandlerFunc(h.decide), auth.RoleAgent), auth.RoleAnalyst))

	mux := http.NewServeMux()
	health.Register(mux)
	mux.Handle("/", verifier.Middleware(log, api))
	return httpserver.AccessLog(log, mux)
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func (h handler) fail(w http.ResponseWriter, r *http.Request, err error) {
	var tooBig *http.MaxBytesError
	switch {
	case errors.Is(err, ErrNotFound):
		auth.WriteError(w, http.StatusNotFound, "not_found", err.Error())
	case errors.Is(err, ErrDecided):
		auth.WriteError(w, http.StatusConflict, "decided", err.Error())
	case errors.Is(err, ErrChanged):
		auth.WriteError(w, http.StatusConflict, "changed", err.Error())
	case errors.Is(err, ErrNotQueued):
		auth.WriteError(w, http.StatusConflict, "not_queued", err.Error())
	case errors.As(err, &tooBig):
		auth.WriteError(w, http.StatusRequestEntityTooLarge, "too_large", err.Error())
	case errors.Is(err, ErrInvalid):
		auth.WriteError(w, http.StatusBadRequest, "invalid", err.Error())
	default:
		h.log.Error("request failed", "method", r.Method, "path", r.URL.Path, "error", err)
		auth.WriteError(w, http.StatusInternalServerError, "internal", "internal error")
	}
}

func caseID(r *http.Request) (uuid.UUID, error) {
	id, err := uuid.Parse(r.PathValue("id"))
	if err != nil {
		return uuid.Nil, errors.Join(ErrInvalid, errors.New("case id must be a UUID"))
	}
	return id, nil
}

func intParam(r *http.Request, name string, def, minimum, maximum int) (int, error) {
	raw := r.URL.Query().Get(name)
	if raw == "" {
		return def, nil
	}
	v, err := strconv.Atoi(raw)
	if err != nil || v < minimum || v > maximum {
		return 0, errors.Join(ErrInvalid, errors.New(name+" must be a number from "+strconv.Itoa(minimum)+" to "+strconv.Itoa(maximum)))
	}
	return v, nil
}

type listResponse struct {
	Cases  []Summary `json:"cases"`
	Limit  int       `json:"limit"`
	Offset int       `json:"offset"`
}

func (h handler) list(w http.ResponseWriter, r *http.Request) {
	status, err := ParseStatus(r.URL.Query().Get("status"))
	if err != nil {
		h.fail(w, r, err)
		return
	}
	limit, err := intParam(r, "limit", defaultLimit, 1, maxLimit)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	offset, err := intParam(r, "offset", 0, 0, 1_000_000)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	cases, err := h.svc.List(r.Context(), status, limit, offset)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, listResponse{Cases: cases, Limit: limit, Offset: offset})
}

func (h handler) get(w http.ResponseWriter, r *http.Request) {
	id, err := caseID(r)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	d, err := h.svc.Get(r.Context(), id)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, d)
}

func principal(r *http.Request) auth.Principal {
	p, _ := auth.FromContext(r.Context())
	return p
}

func (h handler) investigate(w http.ResponseWriter, r *http.Request) {
	id, err := caseID(r)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	c, err := h.svc.RequestInvestigation(r.Context(), id, principal(r).Name())
	if err != nil {
		h.fail(w, r, err)
		return
	}
	writeJSON(w, http.StatusAccepted, c)
}

func (h handler) saveInvestigation(w http.ResponseWriter, r *http.Request) {
	id, err := caseID(r)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxInvestigationBytes))
	if err != nil {
		h.fail(w, r, err)
		return
	}
	inv, err := ParseInvestigation(id, body)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	c, err := h.svc.SaveInvestigation(r.Context(), id, inv)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, c)
}

func (h handler) decide(w http.ResponseWriter, r *http.Request) {
	id, err := caseID(r)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	var in DecisionInput
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxDecisionBytes))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&in); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			h.fail(w, r, err)
			return
		}
		h.fail(w, r, errors.Join(ErrInvalid, err))
		return
	}
	if err := in.Validate(); err != nil {
		h.fail(w, r, err)
		return
	}
	d, err := h.svc.Decide(r.Context(), id, principal(r).Name(), in)
	if err != nil {
		h.fail(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, d)
}
