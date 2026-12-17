# Typology: account takeover

## Pattern

A fraudster gains access to the client's online banking or app, through phishing, a stolen password, malware or a SIM swap, and moves money out as fast as possible before the client notices. Because the fraudster acts inside a legitimate session, payments pass card checks; the anomaly is in who, where and how much.

## Signals in payment data

- A device the client has never used before, appearing shortly before the large payments.
- Activity at night in the client's timezone, when the real client is usually asleep.
- Amounts far above the client's usual check, often close to the card limit (half to almost the whole limit).
- Transfers to new counterparties and payments at p2p transfer (MCC 4829) or crypto (6051) merchants the client never used.
- Several large payments in a short time, sometimes from more than one card of the client.
- Sometimes a new country, or a country change that is impossible to travel in the time between payments.

## Typical sequence

1. First payment or login from the new device, often a small check.
2. Within an hour, several transfers or purchases near the card limit.
3. Activity stops when the limit or balance runs out.

## How it differs from normal behaviour

A client with a new phone keeps their usual merchants, amounts and hours. A client abroad shows travel spending and plausible time between countries. In ATO the new device brings new merchants, new counterparties and amounts out of proportion to the baseline, all at once.

## Which checks help

New entities over the last 24 hours (device, merchants, countries) against 30 days of history, the baseline average and maximum check, geo jumps between consecutive payments, and the client's history around the alert to see the first payment from the new device.
