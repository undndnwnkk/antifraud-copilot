# Handling false positives

## Why most alerts are false

Scoring rules are tuned to miss as little fraud as possible, so most alerts turn out to be normal behaviour. In our data the amount spike rule raises far more alerts on honest clients than on fraud. Recognising a false positive quickly is as valuable as catching fraud: it releases the client's payment and keeps the queue short.

## Common benign explanations

- **Planned large purchase.** Electronics, furniture, airline tickets or a hotel booking well above the usual check, at a reputable merchant, from the usual device and country. Often preceded by smaller payments at similar merchants.
- **Short history.** A new client with few payments has an average check that any normal purchase can exceed five times. Check how many active days the baseline has.
- **New phone.** A new device with the usual country, usual merchants and usual amounts is most often a replaced phone. It is suspicious only together with other signals: new country, unusual merchants, amounts far above the norm, quick cash-out.
- **Travel.** A new country with plausible travel spending (airlines, hotels, restaurants, transport) and no impossible travel between countries.
- **Salary and transfers between own accounts.** Incoming money followed by ordinary spending over days is normal; the money mule pattern is fast and goes to cash-out merchants.
- **Single decline.** One declined payment for insufficient funds, followed by a smaller approved one, is not card testing.

## How to write a likely_legit dossier

State the alert, then the facts that explain it: the baseline, the familiar merchant, device and country. Keep the risk score low and say what would change the conclusion, for example further large payments from the new device. A short, well-referenced likely_legit dossier is a complete result.
