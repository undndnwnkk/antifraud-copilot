//go:build integration

package e2e_test

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/undndnwnkk/antifraud-copilot/internal/caseapi"
	"github.com/undndnwnkk/antifraud-copilot/internal/gateway"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/testenv"
)

var quiet = slog.New(slog.DiscardHandler)

func pg(t *testing.T, db, user, password string) string {
	t.Helper()
	u := url.URL{Scheme: "postgres", User: url.UserPassword(user, password),
		Host: "localhost:" + testenv.Get(t, "POSTGRES_PORT", "5432"), Path: "/" + db, RawQuery: "sslmode=disable"}
	return u.String()
}

func scratchStore(t *testing.T) *caseapi.Store {
	t.Helper()
	ctx := context.Background()
	owner, password := testenv.Get(t, "POSTGRES_USER", "antifraud"), testenv.Get(t, "POSTGRES_PASSWORD", "")
	main := testenv.Get(t, "POSTGRES_DB", "cases")
	db := "e2e_" + strings.ReplaceAll(uuid.NewString()[:8], "-", "")
	admin, err := pgx.Connect(ctx, pg(t, main, owner, password))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+db); err != nil {
		t.Fatal(err)
	}
	_ = admin.Close(ctx)
	t.Cleanup(func() {
		if c, err := pgx.Connect(context.Background(), pg(t, main, owner, password)); err == nil {
			_, _ = c.Exec(context.Background(), "DROP DATABASE IF EXISTS "+db+" WITH (FORCE)")
			_ = c.Close(context.Background())
		}
	})
	files, err := filepath.Glob("../../migrations/cases/*.sql")
	if err != nil || len(files) == 0 {
		t.Fatalf("migrations: %v", err)
	}
	sort.Strings(files)
	role := testenv.Get(t, "CASE_API_DB_USER", "case_api")
	var up strings.Builder
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		section := string(raw)
		section = section[strings.Index(section, "-- +goose Up"):strings.Index(section, "-- +goose Down")]
		up.WriteString(regexp.MustCompile(`\$\{CASE_API_DB_USER\?[^}]*\}`).ReplaceAllString(section, role) + "\n")
	}
	conn, err := pgx.Connect(ctx, pg(t, db, owner, password))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close(ctx)
	if _, err := conn.Exec(ctx, up.String()); err != nil {
		t.Fatal(err)
	}
	pool, err := pgxpool.New(ctx, pg(t, db, role, testenv.Get(t, "CASE_API_DB_PASSWORD", "")))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return caseapi.NewStore(pool)
}

func token(t *testing.T, form url.Values) string {
	t.Helper()
	issuer := testenv.Get(t, "OIDC_ISSUER", "http://localhost:8180/realms/antifraud")
	req, err := http.NewRequestWithContext(context.Background(), http.MethodPost,
		issuer+"/protocol/openid-connect/token", strings.NewReader(form.Encode()))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("keycloak: %v", err)
	}
	defer resp.Body.Close()
	var body struct {
		AccessToken string `json:"access_token"`
		Error       string `json:"error_description"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil || body.AccessToken == "" {
		t.Fatalf("token for %s: %v %s", form.Get("client_id"), err, body.Error)
	}
	return body.AccessToken
}

func userToken(t *testing.T, user, passwordVar string) string {
	return token(t, url.Values{"grant_type": {"password"}, "client_id": {"antifraud-dev"},
		"username": {user}, "password": {testenv.Get(t, passwordVar, "")}})
}

func send(t *testing.T, method, target, tok, body string) (int, map[string]any) {
	t.Helper()
	req, err := http.NewRequestWithContext(context.Background(), method, target, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+tok)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&out)
	return resp.StatusCode, out
}

func TestKeycloakTokensThroughGatewayAndCaseAPI(t *testing.T) {
	testenv.Load(t)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	var r envconfig.Reader
	authCfg := auth.LoadConfig(&r)
	if err := r.Err(); err != nil {
		t.Fatal(err)
	}
	verifier, err := auth.NewVerifier(ctx, authCfg, quiet)
	if err != nil {
		t.Fatal(err)
	}
	store := scratchStore(t)
	caseAPI := httptest.NewServer(caseapi.NewHandler(store, verifier, quiet))
	defer caseAPI.Close()
	target, _ := url.Parse(caseAPI.URL)
	gw := httptest.NewServer(gateway.NewHandler(gateway.Config{CaseAPIURL: target, AllowedOrigins: []string{"http://localhost:5173"},
		UpstreamWait: 5 * time.Second}, verifier, quiet))
	defer gw.Close()

	alert := caseapi.Alert{AlertID: uuid.New(), PaymentID: uuid.New(), ClientID: uuid.New(),
		TS: time.Date(2026, 11, 2, 5, 39, 0, 0, time.UTC), Rule: "amount_spike"}
	if _, err := store.CreateFromAlerts(ctx, []caseapi.Alert{alert}, false); err != nil {
		t.Fatal(err)
	}
	id := alert.AlertID.String()

	analyst := userToken(t, "analyst", "KEYCLOAK_ANALYST_PASSWORD")
	auditor := userToken(t, "auditor", "KEYCLOAK_AUDITOR_PASSWORD")
	agent := token(t, url.Values{"grant_type": {"client_credentials"}, "client_id": {"antifraud-agent"},
		"client_secret": {testenv.Get(t, "AGENT_CLIENT_SECRET", "")}})

	steps := []struct {
		name, method, url, token, body string
		want                           int
	}{
		{"auditor sees the queue", http.MethodGet, gw.URL + "/api/cases?status=new", auditor, "", http.StatusOK},
		{"auditor cannot ask for an investigation", http.MethodPost, gw.URL + "/api/cases/" + id + "/investigate", auditor, "", http.StatusForbidden},
		{"analyst asks for an investigation", http.MethodPost, gw.URL + "/api/cases/" + id + "/investigate", analyst, "", http.StatusAccepted},
		{"agent cannot use the gateway", http.MethodGet, gw.URL + "/api/cases", agent, "", http.StatusForbidden},
		{"agent reads the case from case-api", http.MethodGet, caseAPI.URL + "/cases/" + id, agent, "", http.StatusOK},
		{"agent attaches the dossier", http.MethodPut, caseAPI.URL + "/cases/" + id + "/investigation", agent,
			fmt.Sprintf(`{"case_id":%q,"status":"completed","model":"claude-opus-5-5","dossier":{"recommendation":"likely_fraud","scenario":"ato","risk_score":90,"summary":"drained after a new device"}}`, id),
			http.StatusOK},
		{"agent cannot decide even on case-api", http.MethodPost, caseAPI.URL + "/cases/" + id + "/decision", agent, `{"action":"reject"}`, http.StatusForbidden},
		{"analyst rejects through the gateway", http.MethodPost, gw.URL + "/api/cases/" + id + "/decision", analyst, `{"action":"reject","comment":"client confirmed"}`, http.StatusOK},
		{"second decision conflicts", http.MethodPost, gw.URL + "/api/cases/" + id + "/decision", analyst, `{"action":"approve"}`, http.StatusConflict},
	}
	for _, s := range steps {
		code, body := send(t, s.method, s.url, s.token, s.body)
		if code != s.want {
			t.Fatalf("%s: status %d, want %d: %v", s.name, code, s.want, body)
		}
	}

	code, body := send(t, http.MethodGet, gw.URL+"/api/cases/"+id, auditor, "")
	details, _ := body["decision_details"].(map[string]any)
	if code != http.StatusOK || body["status"] != "rejected" || details["analyst"] != "analyst" {
		t.Errorf("final case: %d %v", code, body)
	}
	code, body = send(t, http.MethodGet, gw.URL+"/api/me", analyst, "")
	if code != http.StatusOK || body["username"] != "analyst" {
		t.Errorf("me: %d %v", code, body)
	}
}
