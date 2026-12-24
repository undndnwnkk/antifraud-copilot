package caseapi_test

import (
	"errors"
	"strings"
	"testing"

	"github.com/undndnwnkk/antifraud-copilot/internal/caseapi"
)

func TestCommentLimitCountsCharacters(t *testing.T) {
	tests := []struct {
		name, comment string
		ok            bool
	}{
		{"empty", "", true},
		{"1000 Latin letters", strings.Repeat("x", 1000), true},
		{"1000 Cyrillic letters", strings.Repeat("я", 1000), true},
		{"1001 Cyrillic letters", strings.Repeat("я", 1001), false},
		{"1001 Latin letters", strings.Repeat("x", 1001), false},
		{"NUL, which Postgres cannot store", "called\x00back", false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			err := caseapi.DecisionInput{Action: "reject", Comment: tt.comment}.Validate()
			if tt.ok && err != nil {
				t.Errorf("refused: %v", err)
			}
			if !tt.ok && !errors.Is(err, caseapi.ErrInvalid) {
				t.Errorf("error = %v, want ErrInvalid", err)
			}
		})
	}
}
