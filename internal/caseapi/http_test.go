package caseapi_test

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/caseapi"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth/authtest"
)

var (
	quiet  = slog.New(slog.DiscardHandler)
	known  = uuid.MustParse("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
	closed = uuid.MustParse("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
)

type fakeService struct {
	analyst  string
	decided  caseapi.DecisionInput
	saved    *caseapi.Investigation
	statusIn caseapi.Status
}

func (f *fakeService) List(_ context.Context, status caseapi.Status, _, _ int) ([]caseapi.Summary, error) {
	f.statusIn = status
	return []caseapi.Summary{{ID: known, Status: caseapi.StatusNew}}, nil
}

func (f *fakeService) Get(_ context.Context, id uuid.UUID) (caseapi.Detail, error) {
	if id != known {
		return caseapi.Detail{}, caseapi.ErrNotFound
	}
	return caseapi.Detail{Summary: caseapi.Summary{ID: id}}, nil
}

func (f *fakeService) RequestInvestigation(_ context.Context, id uuid.UUID, by string) (caseapi.Summary, error) {
	if id == closed {
		return caseapi.Summary{}, caseapi.ErrDecided
	}
	f.analyst = by
	return caseapi.Summary{ID: id, Status: caseapi.StatusQueued}, nil
}

func (f *fakeService) SaveInvestigation(_ context.Context, id uuid.UUID, inv caseapi.Investigation) (caseapi.Summary, error) {
	f.saved = &inv
	return caseapi.Summary{ID: id, Status: caseapi.StatusInReview}, nil
}

func (f *fakeService) Decide(_ context.Context, id uuid.UUID, analyst string, in caseapi.DecisionInput) (caseapi.Detail, error) {
	if id == closed {
		return caseapi.Detail{}, caseapi.ErrDecided
	}
	f.analyst, f.decided = analyst, in
	return caseapi.Detail{Summary: caseapi.Summary{ID: id, Status: caseapi.StatusApproved}}, nil
}

func server(t *testing.T) (http.Handler, *fakeService, *authtest.Issuer) {
	t.Helper()
	issuer := authtest.NewIssuer(t)
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	verifier, err := auth.NewVerifier(ctx, issuer.Config(), quiet)
	if err != nil {
		t.Fatal(err)
	}
	svc := &fakeService{}
	return caseapi.NewHandler(svc, verifier, quiet), svc, issuer
}

func call(t *testing.T, h http.Handler, method, path, token, body string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(context.Background(), method, path, strings.NewReader(body))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func investigationBody(id uuid.UUID) string {
	return `{"case_id":"` + id.String() + `","status":"completed","model":"claude-opus-5-5","failure":null,` +
		`"dossier":{"recommendation":"likely_fraud","scenario":"ato","risk_score":85,"summary":"New device, then a drain."}}`
}

func TestRolesDecideWhoMayDoWhat(t *testing.T) {
	h, _, issuer := server(t)
	analyst := issuer.Token("anna", auth.RoleAnalyst)
	auditor := issuer.Token("olga", auth.RoleAuditor)
	agent := issuer.Token("service-account-agent", auth.RoleAgent)
	mixed := issuer.Token("service-account-agent", auth.RoleAgent, auth.RoleAnalyst)
	base := "/cases/" + known.String()
	decision := `{"action":"approve","comment":"called the client"}`

	tests := []struct {
		name, method, path, token, body string
		want                            int
	}{
		{"health is public", http.MethodGet, "/healthz", "", "", http.StatusOK},
		{"list needs a token", http.MethodGet, "/cases", "", "", http.StatusUnauthorized},
		{"auditor lists", http.MethodGet, "/cases?status=new", auditor, "", http.StatusOK},
		{"agent reads a case", http.MethodGet, base, agent, "", http.StatusOK},
		{"auditor may not request an investigation", http.MethodPost, base + "/investigate", auditor, "", http.StatusForbidden},
		{"analyst requests an investigation", http.MethodPost, base + "/investigate", analyst, "", http.StatusAccepted},
		{"analyst may not write a dossier", http.MethodPut, base + "/investigation", analyst, investigationBody(known), http.StatusForbidden},
		{"agent writes a dossier", http.MethodPut, base + "/investigation", agent, investigationBody(known), http.StatusOK},
		{"agent may not decide", http.MethodPost, base + "/decision", agent, decision, http.StatusForbidden},
		{"auditor may not decide", http.MethodPost, base + "/decision", auditor, decision, http.StatusForbidden},
		{"analyst decides", http.MethodPost, base + "/decision", analyst, decision, http.StatusOK},
		{"an agent that also got analyst may not decide", http.MethodPost, base + "/decision", mixed, decision, http.StatusForbidden},
		{"an agent that also got analyst may not queue", http.MethodPost, base + "/investigate", mixed, "", http.StatusForbidden},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if rec := call(t, h, tt.method, tt.path, tt.token, tt.body); rec.Code != tt.want {
				t.Errorf("status = %d, want %d: %s", rec.Code, tt.want, rec.Body)
			}
		})
	}
}

func TestDecisionTakesTheAnalystFromTheToken(t *testing.T) {
	h, svc, issuer := server(t)
	rec := call(t, h, http.MethodPost, "/cases/"+known.String()+"/decision", issuer.Token("anna", auth.RoleAnalyst),
		`{"action":"reject","comment":"confirmed with the client"}`)
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if svc.analyst != "anna" || svc.decided.Action != "reject" {
		t.Errorf("analyst = %q, decision = %+v", svc.analyst, svc.decided)
	}
}

func TestErrorsMapToStatusCodes(t *testing.T) {
	h, svc, issuer := server(t)
	analyst := issuer.Token("anna", auth.RoleAnalyst)
	agent := issuer.Token("bot", auth.RoleAgent)
	tests := []struct {
		name, method, path, token, body string
		want                            int
	}{
		{"bad id", http.MethodGet, "/cases/42", analyst, "", http.StatusBadRequest},
		{"unknown case", http.MethodGet, "/cases/" + uuid.NewString(), analyst, "", http.StatusNotFound},
		{"bad status filter", http.MethodGet, "/cases?status=done", analyst, "", http.StatusBadRequest},
		{"limit too big", http.MethodGet, "/cases?limit=500", analyst, "", http.StatusBadRequest},
		{"decided case", http.MethodPost, "/cases/" + closed.String() + "/decision", analyst, `{"action":"approve"}`, http.StatusConflict},
		{"unknown action", http.MethodPost, "/cases/" + known.String() + "/decision", analyst, `{"action":"block"}`, http.StatusBadRequest},
		{"extra field", http.MethodPost, "/cases/" + known.String() + "/decision", analyst, `{"action":"approve","analyst":"mallory"}`, http.StatusBadRequest},
		{"dossier of another case", http.MethodPut, "/cases/" + known.String() + "/investigation", agent, investigationBody(closed), http.StatusBadRequest},
		{"huge dossier", http.MethodPut, "/cases/" + known.String() + "/investigation", agent, strings.Repeat("x", 9<<20), http.StatusRequestEntityTooLarge},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if rec := call(t, h, tt.method, tt.path, tt.token, tt.body); rec.Code != tt.want {
				t.Errorf("status = %d, want %d: %s", rec.Code, tt.want, rec.Body)
			}
		})
	}
	if svc.saved != nil {
		t.Errorf("an invalid dossier was saved: %+v", svc.saved)
	}
}

func TestParseInvestigation(t *testing.T) {
	inv, err := caseapi.ParseInvestigation(known, []byte(investigationBody(known)))
	if err != nil {
		t.Fatal(err)
	}
	if *inv.Recommendation != "likely_fraud" || *inv.RiskScore != 85 || inv.Model != "claude-opus-5-5" {
		t.Errorf("parsed %+v", inv)
	}
	var compact bytes.Buffer
	if err := json.Compact(&compact, []byte(investigationBody(known))); err != nil || !bytes.Equal(inv.Body, compact.Bytes()) {
		t.Errorf("body not kept as compact JSON: %s", inv.Body)
	}

	failed := `{"case_id":"` + known.String() + `","status":"failed","model":"qwen3:8b","failure":"timed out","dossier":null}`
	if inv, err := caseapi.ParseInvestigation(known, []byte(failed)); err != nil || inv.Recommendation != nil {
		t.Errorf("failed investigation: %+v, %v", inv, err)
	}
	for name, body := range map[string]string{
		"completed without a dossier": strings.Replace(failed, `"failed"`, `"completed"`, 1),
		"risk out of range":           strings.Replace(investigationBody(known), "85", "150", 1),
		"unknown recommendation":      strings.Replace(investigationBody(known), "likely_fraud", "block", 1),
		"no model":                    strings.Replace(investigationBody(known), "claude-opus-5-5", " ", 1),
	} {
		if _, err := caseapi.ParseInvestigation(known, []byte(body)); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

func TestDecodeAlert(t *testing.T) {
	good := `{"alert_id":"` + uuid.NewString() + `","payment_id":"` + uuid.NewString() + `","client_id":"` +
		uuid.NewString() + `","ts":"2026-11-02T05:39:00Z","rule":"burst"}`
	a, err := caseapi.DecodeAlert([]byte(good))
	if err != nil || a.Rule != "burst" || !a.TS.Equal(time.Date(2026, 11, 2, 5, 39, 0, 0, time.UTC)) {
		t.Fatalf("alert = %+v, %v", a, err)
	}
	if _, err := caseapi.DecodeAlert([]byte(strings.Replace(good, "burst", "vibes", 1))); err == nil {
		t.Error("unknown rule accepted")
	}
}
