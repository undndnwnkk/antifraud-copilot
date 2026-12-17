package gateway_test

import (
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/gateway"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth/authtest"
)

var quiet = slog.New(slog.DiscardHandler)

type seen struct {
	method, path, query, authorization, forwardedFor string
}

func setup(t *testing.T, upstreamURL string) (http.Handler, *authtest.Issuer) {
	t.Helper()
	issuer := authtest.NewIssuer(t)
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	verifier, err := auth.NewVerifier(ctx, issuer.Config(), quiet)
	if err != nil {
		t.Fatal(err)
	}
	target, err := url.Parse(upstreamURL)
	if err != nil {
		t.Fatal(err)
	}
	cfg := gateway.Config{CaseAPIURL: target, AllowedOrigins: []string{"http://localhost:5173"}, UpstreamWait: time.Second}
	return gateway.NewHandler(cfg, verifier, quiet), issuer
}

func upstream(t *testing.T) (*httptest.Server, *[]seen) {
	t.Helper()
	var calls []seen
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls = append(calls, seen{r.Method, r.URL.Path, r.URL.RawQuery, r.Header.Get("Authorization"), r.Header.Get("X-Forwarded-For")})
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	}))
	t.Cleanup(srv.Close)
	return srv, &calls
}

func do(t *testing.T, h http.Handler, method, path, token string, headers map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(context.Background(), method, path, strings.NewReader(`{"action":"approve"}`))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestRoutesAndRoles(t *testing.T) {
	srv, calls := upstream(t)
	h, issuer := setup(t, srv.URL)
	analyst := issuer.Token("anna", auth.RoleAnalyst)
	auditor := issuer.Token("oleg", auth.RoleAuditor)
	agent := issuer.Token("bot", auth.RoleAgent)
	mixed := issuer.Token("bot", auth.RoleAgent, auth.RoleAnalyst)
	id := uuid.NewString()

	tests := []struct {
		name, method, path, token string
		want                      int
		upstreamPath              string
	}{
		{"health", http.MethodGet, "/healthz", "", http.StatusOK, ""},
		{"no token", http.MethodGet, "/api/cases", "", http.StatusUnauthorized, ""},
		{"auditor lists", http.MethodGet, "/api/cases?status=in_review&limit=10", auditor, http.StatusOK, "/cases"},
		{"auditor reads", http.MethodGet, "/api/cases/" + id, auditor, http.StatusOK, "/cases/" + id},
		{"auditor may not decide", http.MethodPost, "/api/cases/" + id + "/decision", auditor, http.StatusForbidden, ""},
		{"analyst decides", http.MethodPost, "/api/cases/" + id + "/decision", analyst, http.StatusOK, "/cases/" + id + "/decision"},
		{"analyst asks for an investigation", http.MethodPost, "/api/cases/" + id + "/investigate", analyst, http.StatusOK, "/cases/" + id + "/investigate"},
		{"the agent does not come through the gateway", http.MethodGet, "/api/cases", agent, http.StatusForbidden, ""},
		{"not even with an analyst role added", http.MethodPost, "/api/cases/" + id + "/decision", mixed, http.StatusForbidden, ""},
		{"dossiers are not written through the gateway", http.MethodPut, "/api/cases/" + id + "/investigation", agent, http.StatusForbidden, ""},
		{"case id must be a UUID", http.MethodGet, "/api/cases/abc%2Finvestigate", analyst, http.StatusBadRequest, ""},
		{"unknown route", http.MethodGet, "/api/admin", analyst, http.StatusNotFound, ""},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			before := len(*calls)
			rec := do(t, h, tt.method, tt.path, tt.token, nil)
			if rec.Code != tt.want {
				t.Fatalf("status = %d, want %d: %s", rec.Code, tt.want, rec.Body)
			}
			if tt.upstreamPath == "" {
				if len(*calls) != before {
					t.Fatalf("request reached case-api: %+v", (*calls)[before:])
				}
				return
			}
			got := (*calls)[len(*calls)-1]
			if got.path != tt.upstreamPath || got.authorization != "Bearer "+tt.token {
				t.Errorf("upstream saw %+v", got)
			}
		})
	}
	if q := (*calls)[0].query; q != "status=in_review&limit=10" {
		t.Errorf("query = %q", q)
	}
}

func TestForwardedForIsNotTakenFromTheClient(t *testing.T) {
	srv, calls := upstream(t)
	h, issuer := setup(t, srv.URL)
	do(t, h, http.MethodGet, "/api/cases", issuer.Token("anna", auth.RoleAnalyst), map[string]string{"X-Forwarded-For": "10.6.6.6"})
	if len(*calls) != 1 || strings.Contains((*calls)[0].forwardedFor, "10.6.6.6") {
		t.Errorf("upstream saw %+v", *calls)
	}
}

func TestMe(t *testing.T) {
	srv, _ := upstream(t)
	h, issuer := setup(t, srv.URL)
	rec := do(t, h, http.MethodGet, "/api/me", issuer.Token("anna", auth.RoleAnalyst, "offline_access"), nil)
	var body struct {
		Username string   `json:"username"`
		Roles    []string `json:"roles"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body.Username != "anna" || len(body.Roles) != 1 || body.Roles[0] != auth.RoleAnalyst {
		t.Errorf("me = %+v", body)
	}
}

func TestCORS(t *testing.T) {
	srv, _ := upstream(t)
	h, _ := setup(t, srv.URL)
	preflight := map[string]string{"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"}
	rec := do(t, h, http.MethodOptions, "/api/cases", "", preflight)
	if rec.Code != http.StatusNoContent || rec.Header().Get("Access-Control-Allow-Origin") != "http://localhost:5173" {
		t.Errorf("preflight = %d %v", rec.Code, rec.Header())
	}
	preflight["Origin"] = "http://evil.test"
	rec = do(t, h, http.MethodOptions, "/api/cases", "", preflight)
	if rec.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Errorf("foreign origin allowed: %v", rec.Header())
	}
	if rec.Header().Get("X-Content-Type-Options") != "nosniff" {
		t.Errorf("security headers missing: %v", rec.Header())
	}
}

func TestCaseAPIDown(t *testing.T) {
	srv, _ := upstream(t)
	h, issuer := setup(t, srv.URL)
	srv.Close()
	if rec := do(t, h, http.MethodGet, "/api/cases", issuer.Token("anna", auth.RoleAnalyst), nil); rec.Code != http.StatusBadGateway {
		t.Errorf("status = %d: %s", rec.Code, rec.Body)
	}
}
