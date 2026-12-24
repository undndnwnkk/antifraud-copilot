package caseapi

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/google/uuid"
)

type Status string

const (
	StatusNew      Status = "new"
	StatusQueued   Status = "queued"
	StatusInReview Status = "in_review"
	StatusApproved Status = "approved"
	StatusRejected Status = "rejected"

	EventCreated                = "case.created"
	EventInvestigationRequested = "case.investigation_requested"
	EventInvestigated           = "case.investigated"
	EventDecided                = "case.decided"

	RequestedByAuto = "auto"
)

var (
	ErrNotFound  = errors.New("case not found")
	ErrDecided   = errors.New("case already decided")
	ErrChanged   = errors.New("the case changed since you opened it, read it again before deciding")
	ErrNotQueued = errors.New("nobody asked for an investigation of this case")
	ErrInvalid   = errors.New("invalid input")

	rules           = map[string]bool{"amount_spike": true, "new_device_at_night": true, "burst": true}
	recommendations = map[string]bool{"likely_fraud": true, "needs_review": true, "likely_legit": true}
	scenarios       = map[string]bool{"card_testing": true, "ato": true, "money_mule": true, "other": true, "none": true}
	statuses        = map[Status]bool{StatusNew: true, StatusQueued: true, StatusInReview: true, StatusApproved: true, StatusRejected: true}
)

func ParseStatus(raw string) (Status, error) {
	if raw == "" {
		return "", nil
	}
	if s := Status(raw); statuses[s] {
		return s, nil
	}
	return "", fmt.Errorf("%w: unknown status %q", ErrInvalid, raw)
}

type Alert struct {
	AlertID   uuid.UUID `json:"alert_id"`
	PaymentID uuid.UUID `json:"payment_id"`
	ClientID  uuid.UUID `json:"client_id"`
	TS        time.Time `json:"ts"`
	Rule      string    `json:"rule"`
}

func DecodeAlert(value []byte) (Alert, error) {
	var a Alert
	if err := json.Unmarshal(value, &a); err != nil {
		return Alert{}, fmt.Errorf("%w: %w", ErrInvalid, err)
	}
	switch {
	case a.AlertID == uuid.Nil || a.PaymentID == uuid.Nil || a.ClientID == uuid.Nil:
		return Alert{}, fmt.Errorf("%w: alert_id, payment_id and client_id are required", ErrInvalid)
	case a.TS.IsZero():
		return Alert{}, fmt.Errorf("%w: ts is required", ErrInvalid)
	case !rules[a.Rule]:
		return Alert{}, fmt.Errorf("%w: unknown rule %q", ErrInvalid, a.Rule)
	}
	return a, nil
}

type Summary struct {
	ID                  uuid.UUID `json:"id"`
	PaymentID           uuid.UUID `json:"payment_id"`
	ClientID            uuid.UUID `json:"client_id"`
	Rule                string    `json:"rule"`
	AlertTS             time.Time `json:"alert_ts"`
	Status              Status    `json:"status"`
	CreatedAt           time.Time `json:"created_at"`
	UpdatedAt           time.Time `json:"updated_at"`
	InvestigationStatus *string   `json:"investigation_status"`
	Recommendation      *string   `json:"recommendation"`
	Scenario            *string   `json:"scenario"`
	RiskScore           *int      `json:"risk_score"`
	Decision            *string   `json:"decision"`
}

type Decision struct {
	Action    string    `json:"action"`
	Analyst   string    `json:"analyst"`
	Comment   string    `json:"comment"`
	DecidedAt time.Time `json:"decided_at"`
}

type Detail struct {
	Summary
	Investigation json.RawMessage `json:"investigation"`
	DecisionInfo  *Decision       `json:"decision_details"`
}

type DecisionInput struct {
	Action        string     `json:"action"`
	Comment       string     `json:"comment"`
	SeenUpdatedAt *time.Time `json:"seen_updated_at"`
}

func (d DecisionInput) Validate() error {
	if d.Action != "approve" && d.Action != "reject" {
		return fmt.Errorf("%w: action must be approve (the payment is legitimate) or reject (fraud), got %q", ErrInvalid, d.Action)
	}
	if utf8.RuneCountInString(d.Comment) > 1000 {
		return fmt.Errorf("%w: comment is longer than 1000 characters", ErrInvalid)
	}
	if strings.ContainsRune(d.Comment, 0) {
		return fmt.Errorf("%w: comment contains a NUL character", ErrInvalid)
	}
	return nil
}

type Investigation struct {
	Status         string
	Recommendation *string
	Scenario       *string
	RiskScore      *int
	Model          string
	Body           json.RawMessage
}

type investigationDoc struct {
	CaseID  uuid.UUID `json:"case_id"`
	Status  string    `json:"status"`
	Model   string    `json:"model"`
	Failure *string   `json:"failure"`
	Dossier *struct {
		Recommendation string `json:"recommendation"`
		Scenario       string `json:"scenario"`
		RiskScore      *int   `json:"risk_score"`
		Summary        string `json:"summary"`
	} `json:"dossier"`
}

func ParseInvestigation(caseID uuid.UUID, body []byte) (Investigation, error) {
	var doc investigationDoc
	if err := json.Unmarshal(body, &doc); err != nil {
		return Investigation{}, fmt.Errorf("%w: %w", ErrInvalid, err)
	}
	if doc.CaseID != caseID {
		return Investigation{}, fmt.Errorf("%w: investigation is for case %s, not %s", ErrInvalid, doc.CaseID, caseID)
	}
	if strings.TrimSpace(doc.Model) == "" {
		return Investigation{}, fmt.Errorf("%w: model is required", ErrInvalid)
	}
	var compact bytes.Buffer
	if err := json.Compact(&compact, body); err != nil {
		return Investigation{}, fmt.Errorf("%w: %w", ErrInvalid, err)
	}
	inv := Investigation{Status: doc.Status, Model: doc.Model, Body: compact.Bytes()}
	switch doc.Status {
	case "failed":
		return inv, nil
	case "completed":
	default:
		return Investigation{}, fmt.Errorf("%w: status must be completed or failed, got %q", ErrInvalid, doc.Status)
	}
	d := doc.Dossier
	switch {
	case d == nil:
		return Investigation{}, fmt.Errorf("%w: a completed investigation needs a dossier", ErrInvalid)
	case !recommendations[d.Recommendation]:
		return Investigation{}, fmt.Errorf("%w: unknown recommendation %q", ErrInvalid, d.Recommendation)
	case !scenarios[d.Scenario]:
		return Investigation{}, fmt.Errorf("%w: unknown scenario %q", ErrInvalid, d.Scenario)
	case d.RiskScore == nil || *d.RiskScore < 0 || *d.RiskScore > 100:
		return Investigation{}, fmt.Errorf("%w: risk_score must be 0-100", ErrInvalid)
	case strings.TrimSpace(d.Summary) == "":
		return Investigation{}, fmt.Errorf("%w: dossier summary is required", ErrInvalid)
	}
	inv.Recommendation, inv.Scenario, inv.RiskScore = &d.Recommendation, &d.Scenario, d.RiskScore
	return inv, nil
}

type Event struct {
	Type           string    `json:"type"`
	CaseID         uuid.UUID `json:"case_id"`
	OccurredAt     time.Time `json:"occurred_at"`
	Case           *Summary  `json:"case,omitempty"`
	RequestedBy    string    `json:"requested_by,omitempty"`
	Recommendation *string   `json:"recommendation,omitempty"`
	Decision       *Decision `json:"decision,omitempty"`
}
