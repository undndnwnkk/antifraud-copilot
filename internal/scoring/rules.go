package scoring

import (
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/undndnwnkk/antifraud-copilot/internal/payment"
)

type Rule string

const (
	RuleAmountSpike      Rule = "amount_spike"
	RuleNewDeviceAtNight Rule = "new_device_at_night"
	RuleBurst            Rule = "burst"

	SpikeFactor     = 5
	SpikeMinHistory = 5
	NightEndsAt     = 6
	BurstSize       = 5
	BurstWindow     = 10 * time.Minute
)

type Alert struct {
	AlertID   uuid.UUID `json:"alert_id"`
	PaymentID uuid.UUID `json:"payment_id"`
	ClientID  uuid.UUID `json:"client_id"`
	TS        time.Time `json:"ts"`
	Rule      Rule      `json:"rule"`
}

func NewAlert(p payment.Payment, rule Rule) Alert {
	return Alert{
		AlertID:   uuid.NewSHA1(p.ID, []byte(rule)),
		PaymentID: p.ID,
		ClientID:  p.ClientID,
		TS:        p.TS,
		Rule:      rule,
	}
}

func (a Alert) MarshalJSON() ([]byte, error) {
	type plain Alert
	out := plain(a)
	out.TS = a.TS.UTC()
	data, err := json.Marshal(out)
	if err != nil {
		return nil, fmt.Errorf("encode alert %s: %w", a.AlertID, err)
	}
	return data, nil
}

type Input struct {
	PaymentID string
	ClientID  string
	TSMillis  int64
	Outgoing  bool
	Amount    int64
	DeviceID  string
	Night     bool
}

func NewInput(p payment.Payment) (Input, error) {
	loc, err := payment.Location(p.ClientTimezone)
	if err != nil {
		return Input{}, err
	}
	in := Input{
		PaymentID: p.ID.String(),
		ClientID:  p.ClientID.String(),
		TSMillis:  p.TS.UnixMilli(),
		Outgoing:  p.Operation != "transfer_in",
		Amount:    p.AmountKopecks,
		Night:     p.TS.In(loc).Hour() < NightEndsAt,
	}
	if p.DeviceID != nil {
		in.DeviceID = p.DeviceID.String()
	}
	return in, nil
}

func ParseRules(raw string) ([]Rule, error) {
	if raw == "" {
		return nil, nil
	}
	var rules []Rule
	for part := range strings.SplitSeq(raw, ",") {
		switch rule := Rule(part); rule {
		case RuleAmountSpike, RuleNewDeviceAtNight, RuleBurst:
			rules = append(rules, rule)
		default:
			return nil, fmt.Errorf("unknown rule %q from the scoring state", part)
		}
	}
	return rules, nil
}
