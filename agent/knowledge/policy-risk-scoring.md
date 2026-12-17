# Risk scoring and recommendations

## Score bands

The risk score is a number from 0 to 100 that says how strongly the evidence points to fraud. It is a judgement over the evidence, not a probability from a model.

| score | meaning | usual recommendation |
|---|---|---|
| 0–19 | behaviour matches the client's norm, alert explained | likely_legit |
| 20–49 | some unusual signals, a benign explanation fits better | likely_legit or needs_review |
| 50–74 | several independent signals of one fraud pattern | needs_review or likely_fraud |
| 75–100 | a known fraud pattern is clearly present in the data | likely_fraud |

A recommendation of likely_fraud requires a score of 50 or more and a named scenario. A recommendation of likely_legit requires a score below 50.

## Independent signals

Count signals that are independent of each other. A new device, a new country and a payment at night are three signals only if they did not all come from the same event; one trip abroad with a new phone explains all three. Signals that raise the score:

- a burst of payments with declines (card testing);
- a device or country never seen before, combined with amounts far above the usual check (account takeover);
- incoming transfers sent out again within hours, especially to crypto or abroad (money mule);
- spending at high-risk merchant categories the client never used before.

## Signals that lower the score

- the merchant, device and country have been used by the client for weeks;
- the amount is within the client's usual maximum check;
- a regular pattern repeats (monthly rent, salary followed by usual spending);
- declines are explained by insufficient funds on a single attempt, not by a series.

## When to choose needs_review

Choose needs_review when the evidence is mixed, when the baseline is too short to judge, or when the deciding fact is outside the data (for example whether the client really travelled). Say in next steps what would settle it.
