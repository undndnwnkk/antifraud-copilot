package scoring

import (
	"encoding/json"
	"fmt"
	"math/bits"
	"strconv"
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
	Amount    uint64
	DeviceID  string
	Night     bool
}

func NewInput(p payment.Payment) (Input, error) {
	loc, err := payment.Location(p.ClientTimezone)
	if err != nil {
		return Input{}, err
	}
	if p.AmountKopecks <= 0 {
		return Input{}, fmt.Errorf("amount_kopecks must be positive, got %d", p.AmountKopecks)
	}
	in := Input{
		PaymentID: p.ID.String(),
		ClientID:  p.ClientID.String(),
		TSMillis:  p.TS.UnixMilli(),
		Outgoing:  p.Operation != "transfer_in",
		Amount:    uint64(p.AmountKopecks),
		Night:     p.TS.In(loc).Hour() < NightEndsAt,
	}
	if p.DeviceID != nil {
		in.DeviceID = p.DeviceID.String()
	}
	return in, nil
}

func Decide(in Input, state string) ([]Rule, error) {
	parts := strings.SplitN(state, "|", 3)
	if len(parts) != 3 {
		return nil, fmt.Errorf("scoring state %q is not total|count|rules", state)
	}
	total, err := strconv.ParseUint(parts[0], 10, 64)
	if err != nil {
		return nil, fmt.Errorf("scoring state total %q: %w", parts[0], err)
	}
	count, err := strconv.ParseUint(parts[1], 10, 64)
	if err != nil {
		return nil, fmt.Errorf("scoring state count %q: %w", parts[1], err)
	}
	rules, err := parseRules(parts[2])
	if err != nil {
		return nil, err
	}
	if in.Outgoing && count >= SpikeMinHistory && Spike(in.Amount, count, total) {
		rules = append([]Rule{RuleAmountSpike}, rules...)
	}
	return rules, nil
}

func Spike(amount, count, total uint64) bool {
	hiA, loA := bits.Mul64(amount, count)
	hiB, loB := bits.Mul64(SpikeFactor, total)
	return hiA > hiB || (hiA == hiB && loA > loB)
}

func parseRules(raw string) ([]Rule, error) {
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
