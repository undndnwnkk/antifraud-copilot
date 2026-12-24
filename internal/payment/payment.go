package payment

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"sync"
	"time"

	"github.com/google/uuid"
)

const MaxAmountKopecks = 10_000_000_000_000

var (
	ErrInvalid = errors.New("invalid payment")

	minTS = time.Date(2000, 1, 1, 0, 0, 0, 0, time.UTC)
	maxTS = time.Date(2100, 1, 1, 0, 0, 0, 0, time.UTC)

	operations = map[string]bool{"purchase": true, "transfer_in": true, "transfer_out": true, "cash_withdrawal": true}
	statuses   = map[string]bool{"approved": true, "declined": true}
	currency   = regexp.MustCompile(`^[A-Z]{3}$`)
	country    = regexp.MustCompile(`^[A-Z]{2}$`)
	mcc        = regexp.MustCompile(`^\d{4}$`)
	zones      sync.Map
)

type Payment struct {
	ID             uuid.UUID  `json:"id"`
	TS             time.Time  `json:"ts"`
	ClientID       uuid.UUID  `json:"client_id"`
	CardID         uuid.UUID  `json:"card_id"`
	MerchantID     uuid.UUID  `json:"merchant_id"`
	DeviceID       *uuid.UUID `json:"device_id"`
	Operation      string     `json:"operation"`
	Status         string     `json:"status"`
	CounterpartyID *uuid.UUID `json:"counterparty_id"`
	AmountKopecks  int64      `json:"amount_kopecks"`
	Currency       string     `json:"currency"`
	Country        string     `json:"country"`
	MCC            string     `json:"mcc"`
	ClientTimezone string     `json:"client_timezone"`
}

func Decode(key, value []byte) (Payment, error) {
	var p Payment
	dec := json.NewDecoder(bytes.NewReader(value))
	if err := dec.Decode(&p); err != nil {
		return Payment{}, fmt.Errorf("%w: %w", ErrInvalid, err)
	}
	if dec.More() {
		return Payment{}, fmt.Errorf("%w: trailing data after the JSON object", ErrInvalid)
	}
	if err := p.validate(); err != nil {
		return Payment{}, fmt.Errorf("%w: %w", ErrInvalid, err)
	}
	if string(key) != p.ClientID.String() {
		return Payment{}, fmt.Errorf("%w: record key %q is not client_id %s", ErrInvalid, key, p.ClientID)
	}
	return p, nil
}

func (p Payment) validate() error {
	switch {
	case p.ID == uuid.Nil:
		return errors.New("id is missing")
	case p.ClientID == uuid.Nil:
		return errors.New("client_id is missing")
	case p.CardID == uuid.Nil:
		return errors.New("card_id is missing")
	case p.MerchantID == uuid.Nil:
		return errors.New("merchant_id is missing")
	case p.TS.IsZero():
		return errors.New("ts is missing")
	case p.TS.Before(minTS) || !p.TS.Before(maxTS):
		return fmt.Errorf("ts must be from %s to %s, got %s", minTS.Format(time.DateOnly), maxTS.Format(time.DateOnly), p.TS.Format(time.RFC3339))
	case !operations[p.Operation]:
		return fmt.Errorf("unknown operation %q", p.Operation)
	case !statuses[p.Status]:
		return fmt.Errorf("unknown status %q", p.Status)
	case p.AmountKopecks <= 0 || p.AmountKopecks > MaxAmountKopecks:
		return fmt.Errorf("amount_kopecks must be from 1 to %d, got %d", int64(MaxAmountKopecks), p.AmountKopecks)
	case !currency.MatchString(p.Currency):
		return fmt.Errorf("currency %q is not an ISO 4217 code", p.Currency)
	case !country.MatchString(p.Country):
		return fmt.Errorf("country %q is not an ISO 3166 alpha-2 code", p.Country)
	case !mcc.MatchString(p.MCC):
		return fmt.Errorf("mcc %q is not four digits", p.MCC)
	}
	if _, err := Location(p.ClientTimezone); err != nil {
		return err
	}
	return nil
}

func Location(name string) (*time.Location, error) {
	if name == "" {
		return nil, errors.New("client_timezone is missing")
	}
	if cached, ok := zones.Load(name); ok {
		if loc, ok := cached.(*time.Location); ok {
			return loc, nil
		}
	}
	loc, err := time.LoadLocation(name)
	if err != nil {
		return nil, fmt.Errorf("client_timezone %q is not an IANA time zone", name)
	}
	zones.Store(name, loc)
	return loc, nil
}
