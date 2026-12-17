package gateway

import (
	"encoding/json"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/envconfig"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/health"
	"github.com/undndnwnkk/antifraud-copilot/internal/platform/httpserver"
)

const apiPrefix = "/api"

type Config struct {
	CaseAPIURL     *url.URL
	AllowedOrigins []string
	UpstreamWait   time.Duration
}

func LoadConfig(r *envconfig.Reader) (Config, error) {
	raw := r.String("CASE_API_URL", "http://localhost:8083")
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return Config{}, fmt.Errorf("CASE_API_URL must be an http(s) URL, got %q", raw)
	}
	return Config{
		CaseAPIURL:     u,
		AllowedOrigins: r.List("GATEWAY_CORS_ORIGINS", "http://localhost:5173"),
		UpstreamWait:   r.Duration("GATEWAY_UPSTREAM_TIMEOUT", 15*time.Second),
	}, nil
}

func NewHandler(cfg Config, verifier *auth.Verifier, log *slog.Logger) http.Handler {
	proxy := &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(cfg.CaseAPIURL)
			pr.Out.URL.Path = strings.TrimPrefix(pr.In.URL.Path, apiPrefix)
			pr.Out.URL.RawPath = ""
			pr.SetXForwarded()
		},
		Transport: &http.Transport{
			Proxy:                 nil,
			DialContext:           (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
			TLSHandshakeTimeout:   5 * time.Second,
			ResponseHeaderTimeout: cfg.UpstreamWait,
			IdleConnTimeout:       90 * time.Second,
			MaxIdleConnsPerHost:   32,
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			log.Error("case-api unreachable", "method", r.Method, "path", r.URL.Path, "error", err)
			auth.WriteError(w, http.StatusBadGateway, "bad_gateway", "case-api is unavailable")
		},
	}

	api := http.NewServeMux()
	people := []string{auth.RoleAnalyst, auth.RoleAuditor}
	api.Handle("GET /api/me", auth.Require(http.HandlerFunc(me), people...))
	api.Handle("GET /api/cases", auth.Require(proxy, people...))
	api.Handle("GET /api/cases/{id}", auth.Require(caseID(proxy), people...))
	api.Handle("POST /api/cases/{id}/investigate", auth.Require(caseID(proxy), auth.RoleAnalyst))
	api.Handle("POST /api/cases/{id}/decision", auth.Require(caseID(proxy), auth.RoleAnalyst))

	mux := http.NewServeMux()
	health.Register(mux)
	mux.Handle(apiPrefix+"/", verifier.Middleware(log, auth.Forbid(api, auth.RoleAgent)))
	return httpserver.AccessLog(log, securityHeaders(cors(cfg.AllowedOrigins, mux)))
}

func caseID(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, err := uuid.Parse(r.PathValue("id")); err != nil {
			auth.WriteError(w, http.StatusBadRequest, "invalid", "case id must be a UUID")
			return
		}
		next.ServeHTTP(w, r)
	})
}

type meResponse struct {
	Username string   `json:"username"`
	Roles    []string `json:"roles"`
}

func me(w http.ResponseWriter, r *http.Request) {
	p, _ := auth.FromContext(r.Context())
	roles := slices.DeleteFunc(slices.Clone(p.Roles), func(role string) bool {
		return role != auth.RoleAnalyst && role != auth.RoleAuditor
	})
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(meResponse{Username: p.Name(), Roles: roles})
}

func cors(origins []string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if origin != "" && slices.Contains(origins, origin) {
			h := w.Header()
			h.Set("Access-Control-Allow-Origin", origin)
			h.Add("Vary", "Origin")
			if r.Method == http.MethodOptions && r.Header.Get("Access-Control-Request-Method") != "" {
				h.Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
				h.Set("Access-Control-Allow-Headers", "Authorization, Content-Type")
				h.Set("Access-Control-Max-Age", "600")
				w.WriteHeader(http.StatusNoContent)
				return
			}
		}
		next.ServeHTTP(w, r)
	})
}

func securityHeaders(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("X-Frame-Options", "DENY")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("Cache-Control", "no-store")
		next.ServeHTTP(w, r)
	})
}
