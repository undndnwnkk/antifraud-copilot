package authtest

import (
	"crypto/rand"
	"crypto/rsa"
	"encoding/base64"
	"encoding/json"
	"math/big"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"github.com/undndnwnkk/antifraud-copilot/internal/platform/auth"
)

const (
	IssuerURL = "http://keycloak.test/realms/antifraud"
	Audience  = "antifraud-api"
	KeyID     = "test-key"
)

type Issuer struct {
	t   *testing.T
	key *rsa.PrivateKey
	srv *httptest.Server
}

func NewIssuer(t *testing.T) *Issuer {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	i := &Issuer{t: t, key: key}
	i.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"keys": []map[string]string{{
			"kty": "RSA", "kid": KeyID, "use": "sig", "alg": "RS256",
			"n": base64.RawURLEncoding.EncodeToString(key.N.Bytes()),
			"e": base64.RawURLEncoding.EncodeToString(big.NewInt(int64(key.E)).Bytes()),
		}}})
	}))
	t.Cleanup(i.srv.Close)
	return i
}

func (i *Issuer) Config() auth.Config {
	return auth.Config{Issuer: IssuerURL, JWKSURL: i.srv.URL, Audience: Audience}
}

func (i *Issuer) Token(username string, roles ...string) string {
	return i.Sign(jwt.MapClaims{
		"iss": IssuerURL, "aud": Audience, "sub": "sub-" + username, "preferred_username": username,
		"iat": time.Now().Unix(), "exp": time.Now().Add(5 * time.Minute).Unix(),
		"realm_access": map[string]any{"roles": roles},
	})
}

func (i *Issuer) Sign(claims jwt.MapClaims) string {
	i.t.Helper()
	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	token.Header["kid"] = KeyID
	signed, err := token.SignedString(i.key)
	if err != nil {
		i.t.Fatal(err)
	}
	return signed
}
