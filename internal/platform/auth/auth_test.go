package auth_test

import (
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth/authtest"
)

var quiet = slog.New(slog.DiscardHandler)

func verifier(t *testing.T) (*auth.Verifier, *authtest.Issuer) {
	t.Helper()
	issuer := authtest.NewIssuer(t)
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	v, err := auth.NewVerifier(ctx, issuer.Config(), quiet)
	if err != nil {
		t.Fatal(err)
	}
	return v, issuer
}

func TestVerifyAcceptsAValidToken(t *testing.T) {
	v, issuer := verifier(t)
	p, err := v.Verify(issuer.Token("anna", auth.RoleAnalyst))
	if err != nil {
		t.Fatalf("Verify: %v", err)
	}
	if p.Name() != "anna" || !p.Has(auth.RoleAnalyst) || p.Has(auth.RoleAgent) {
		t.Errorf("principal = %+v", p)
	}
}

func TestVerifyRejectsBadTokens(t *testing.T) {
	v, issuer := verifier(t)
	now := time.Now()
	base := func() jwt.MapClaims {
		return jwt.MapClaims{
			"iss": authtest.IssuerURL, "aud": authtest.Audience, "sub": "s",
			"iat": now.Unix(), "exp": now.Add(time.Minute).Unix(),
		}
	}
	with := func(key string, value any) string {
		c := base()
		if value == nil {
			delete(c, key)
		} else {
			c[key] = value
		}
		return issuer.Sign(c)
	}
	hs := jwt.NewWithClaims(jwt.SigningMethodHS256, base())
	hs.Header["kid"] = authtest.KeyID
	hsToken, err := hs.SignedString([]byte("secret"))
	if err != nil {
		t.Fatal(err)
	}
	tests := map[string]string{
		"other issuer":     with("iss", "http://evil.test/realms/antifraud"),
		"other audience":   with("aud", "account"),
		"expired":          with("exp", now.Add(-time.Hour).Unix()),
		"no expiry":        with("exp", nil),
		"no subject":       with("sub", nil),
		"HS256 confusion":  hsToken,
		"garbage":          "not.a.token",
		"tampered payload": issuer.Token("anna", auth.RoleAnalyst) + "x",
	}
	for name, token := range tests {
		t.Run(name, func(t *testing.T) {
			if _, err := v.Verify(token); err == nil {
				t.Errorf("accepted")
			}
		})
	}
}

func TestMiddlewareAndRoles(t *testing.T) {
	v, issuer := verifier(t)
	ok := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p, _ := auth.FromContext(r.Context())
		_, _ = w.Write([]byte(p.Name()))
	})
	h := v.Middleware(quiet, auth.Require(ok, auth.RoleAnalyst))

	tests := []struct {
		name   string
		header string
		want   int
	}{
		{name: "no header", want: http.StatusUnauthorized},
		{name: "basic auth", header: "Basic dXNlcjpwYXNz", want: http.StatusUnauthorized},
		{name: "wrong role", header: "Bearer " + issuer.Token("bot", auth.RoleAgent), want: http.StatusForbidden},
		{name: "analyst", header: "bearer " + issuer.Token("anna", auth.RoleAnalyst), want: http.StatusOK},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			req := httptest.NewRequestWithContext(context.Background(), http.MethodGet, "/cases", http.NoBody)
			if tt.header != "" {
				req.Header.Set("Authorization", tt.header)
			}
			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, req)
			if rec.Code != tt.want {
				t.Errorf("status = %d, want %d: %s", rec.Code, tt.want, rec.Body)
			}
		})
	}
}
