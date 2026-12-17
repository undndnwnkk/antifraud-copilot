# Typology: social engineering and authorised push payments

## Pattern

The client is manipulated into making payments themselves. Common scripts: a caller posing as the bank's security service or the police asks the client to move money to a "safe account"; a fake investment platform asks for deposits; a romance contact asks for help; a fake buyer or seller on a marketplace sends a payment link. Because the real client makes the payments from their own device, device and location signals look normal.

## Signals in payment data

- Large transfers or crypto purchases from the usual device and country, far above the usual check.
- New counterparties or new merchant categories (p2p transfers, crypto), often several payments in a row as the scammer asks for "one more" transfer.
- Payments made during a long session, sometimes after the client called the bank or tried to raise a limit.
- Cash withdrawals of large round amounts, sometimes followed by deposits to crypto ATMs.

## How it differs from account takeover

In account takeover the device is new and the client is unaware. In social engineering the device is familiar and the client confirms the payments when called. A confirmation from the client does not end the case: ask whether anyone instructed them.

## How it differs from a planned purchase

A planned purchase goes to a reputable merchant and happens once. Scam payments go to new counterparties, repeat with growing amounts, and often drain savings or use the whole limit.

## What payment data cannot show

The pressure itself is invisible in payments. When the pattern fits, recommend needs_review and put a call with the client in next steps, following the customer contact policy.
