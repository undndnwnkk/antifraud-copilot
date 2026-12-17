# Evidence standards

## What counts as evidence

Evidence is a fact taken from the client's data: a payment, an aggregate over a time window, a first appearance of a device, merchant or country. Every claim in a dossier must point to the query result it comes from, and claims about specific payments must name their payment ids. An opinion ("looks suspicious") is not evidence; the numbers behind it are.

## Precision

- Quote amounts exactly, in kopecks or in rubles with kopecks (1 ruble = 100 kopecks). Do not round 1,616,705 kopecks to "about 16 thousand".
- Quote counts and time windows exactly: "7 payments in 30 minutes, 5 declined", not "many payments".
- Quote times in UTC with the date. Night-time rules are evaluated in the client's own timezone, so say which one you mean.

## Comparison with the norm

An amount is unusual only against the client's own baseline. State the baseline you compared with: the window (for example 30 days before the alert day), the average and maximum approved check, the number of active days. A client with 3 active days has a weak baseline; say so.

## What the data cannot show

Payment data shows what happened, not why. It does not show who held the device, whether the client was coached by a scammer, or whether a purchase was planned. Write these as open questions for the analyst instead of filling the gap with guesses.

## Truncated and missing data

If a query result is truncated, the conclusion may miss rows: narrow the window and query again before relying on absence ("no other declines"). An empty result over a window is evidence of absence only for that window.

## Contradicting evidence

Report evidence against fraud as carefully as evidence for it. A large payment at a merchant the client has used for months, from the usual device and country, weakens an amount spike alert; leaving it out makes the dossier misleading.
