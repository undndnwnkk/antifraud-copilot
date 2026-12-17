# Typology: card testing

## Pattern

A fraudster who bought or skimmed card details does not know which cards still work. They test them with small payments, usually at merchants with weak checks for card-not-present payments: digital goods and games (MCC 5816), subscriptions (5815), small online shops. Most attempts are declined (wrong expiry, blocked card, limits, failed checks); once one goes through, the card is spent or resold.

## Signals in payment data

- A burst: several payments within minutes, far above the client's usual pace. Six or more payments in 10 minutes is a strong signal for a client who makes two or three a day.
- Many declines in the burst, often more declines than approvals.
- Small amounts, typically from tens to a few hundred rubles, below the client's usual check.
- Several merchants in the burst, all new for the client, often of one category.
- A single card, frequently from a device or channel the client does not use.
- Often at night in the client's timezone.
- After the burst, the first approved payments may be followed by larger ones on the same card.

## Typical sequence

1. One or two small payments at a new digital merchant.
2. Within minutes, a series of attempts with varying amounts at several merchants, most declined.
3. One or two approvals.
4. Optionally, larger payments once the card is confirmed working.

## How it differs from normal behaviour

A client buying several in-game items in a row does so at one familiar merchant, from the usual device, with no or rare declines. A failed payment for insufficient funds followed by a retry is one decline, not a series.

## Which checks help

Velocity over 10–60 minutes before the alert (payments, declines, merchants, cards), new merchants and devices over the last day, and the client's history to see whether the merchants and device are familiar. An alert on the first payment of a burst may show almost nothing yet: later payments are outside the window the investigation can see.
