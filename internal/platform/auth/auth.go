package auth

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/MicahParks/keyfunc/v3"
	"github.com/golang-jwt/jwt/v5"
	"golang.org/x/time/rate"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
)

const (
	RoleAnalyst = "analyst"
	RoleAuditor = "auditor"
	RoleAgent   = "agent"

	leeway = 30 * time.Second
)

var (
	ErrNoToken  = errors.New("no bearer token")
	ErrBadToken = errors.New("invalid token")
)

type Config struct {
	Issuer   string
	JWKSURL  string
	Audience string
}

func LoadConfig(r *envconfig.Reader) Config {
	issuer := strings.TrimRight(r.String("OIDC_ISSUER", "http://localhost:8180/realms/antifraud"), "/")
	return Config{
		Issuer:   issuer,
		JWKSURL:  r.String("OIDC_JWKS_URL", issuer+"/protocol/openid-connect/certs"),
		Audience: r.String("OIDC_AUDIENCE", "antifraud-api"),
	}
}

type Principal struct {
	Subject  string
	Username string
	Roles    []string
}

func (p Principal) Has(roles ...string) bool {
	for _, role := range roles {
		if slices.Contains(p.Roles, role) {
			return true
		}
	}
	return false
}

func (p Principal) Name() string {
	if p.Username != "" {
		return p.Username
	}
	return p.Subject
}

type claims struct {
	jwt.RegisteredClaims
	PreferredUsername string `json:"preferred_username"`
	RealmAccess       struct {
		Roles []string `json:"roles"`
	} `json:"realm_access"`
}

type Verifier struct {
	keys   jwt.Keyfunc
	parser *jwt.Parser
}

func NewVerifier(ctx context.Context, cfg Config, log *slog.Logger) (*Verifier, error) {
	k, err := keyfunc.NewDefaultOverrideCtx(ctx, []string{cfg.JWKSURL}, keyfunc.Override{
		HTTPTimeout:       5 * time.Second,
		RefreshInterval:   10 * time.Minute,
		RefreshUnknownKID: rate.NewLimiter(rate.Every(30*time.Second), 1),
		RefreshErrorHandlerFunc: func(u string) func(context.Context, error) {
			return func(_ context.Context, err error) {
				log.Warn("JWKS refresh failed", "url", u, "error", err)
			}
		},
	})
	if err != nil {
		return nil, fmt.Errorf("jwks %s: %w", cfg.JWKSURL, err)
	}
	return NewVerifierWithKeys(cfg, k.Keyfunc), nil
}

func NewVerifierWithKeys(cfg Config, keys jwt.Keyfunc) *Verifier {
	return &Verifier{
		keys: keys,
		parser: jwt.NewParser(
			jwt.WithValidMethods([]string{"RS256"}),
			jwt.WithIssuer(cfg.Issuer),
			jwt.WithAudience(cfg.Audience),
			jwt.WithExpirationRequired(),
			jwt.WithIssuedAt(),
			jwt.WithLeeway(leeway),
		),
	}
}

func (v *Verifier) Verify(raw string) (Principal, error) {
	var c claims
	if _, err := v.parser.ParseWithClaims(raw, &c, v.keys); err != nil {
		return Principal{}, fmt.Errorf("%w: %w", ErrBadToken, err)
	}
	if c.Subject == "" {
		return Principal{}, fmt.Errorf("%w: no subject", ErrBadToken)
	}
	return Principal{Subject: c.Subject, Username: c.PreferredUsername, Roles: c.RealmAccess.Roles}, nil
}

func BearerToken(r *http.Request) (string, error) {
	header := r.Header.Get("Authorization")
	scheme, token, ok := strings.Cut(header, " ")
	if !ok || !strings.EqualFold(scheme, "Bearer") || strings.TrimSpace(token) == "" {
		return "", ErrNoToken
	}
	return strings.TrimSpace(token), nil
}

type principalKey struct{}

func WithPrincipal(ctx context.Context, p Principal) context.Context {
	return context.WithValue(ctx, principalKey{}, p)
}

func FromContext(ctx context.Context) (Principal, bool) {
	p, ok := ctx.Value(principalKey{}).(Principal)
	return p, ok
}

func (v *Verifier) Middleware(log *slog.Logger, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		token, err := BearerToken(r)
		if err == nil {
			var p Principal
			if p, err = v.Verify(token); err == nil {
				next.ServeHTTP(w, r.WithContext(WithPrincipal(r.Context(), p)))
				return
			}
		}
		log.Info("request rejected", "method", r.Method, "path", r.URL.Path, "error", err)
		w.Header().Set("WWW-Authenticate", `Bearer realm="antifraud"`)
		WriteError(w, http.StatusUnauthorized, "unauthorized", "a valid bearer token is required")
	})
}

func Require(next http.Handler, roles ...string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p, ok := FromContext(r.Context())
		if !ok || !p.Has(roles...) {
			WriteError(w, http.StatusForbidden, "forbidden", "needs one of the roles: "+strings.Join(roles, ", "))
			return
		}
		next.ServeHTTP(w, r)
	})
}

func Forbid(next http.Handler, roles ...string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if p, ok := FromContext(r.Context()); ok && p.Has(roles...) {
			WriteError(w, http.StatusForbidden, "forbidden", "not allowed for the roles: "+strings.Join(roles, ", "))
			return
		}
		next.ServeHTTP(w, r)
	})
}

type errorBody struct {
	Error   string `json:"error"`
	Message string `json:"message"`
}

func WriteError(w http.ResponseWriter, status int, code, message string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(errorBody{Error: code, Message: message})
}
