-- +goose Up
ALTER TABLE investigations DROP CONSTRAINT IF EXISTS investigations_scenario_check;
ALTER TABLE investigations ADD CONSTRAINT investigations_scenario_check
    CHECK (scenario IN ('card_testing', 'ato', 'money_mule', 'other', 'none'));

-- +goose Down
ALTER TABLE investigations DROP CONSTRAINT IF EXISTS investigations_scenario_check;
