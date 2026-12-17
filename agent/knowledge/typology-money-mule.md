# Typology: money mule

## Pattern

Stolen money has to be moved away from the victim's bank quickly and turned into something hard to trace. Criminals use accounts of other people, money mules, as transit: the mule receives transfers and immediately sends the money on, usually as cash from ATMs (MCC 6011) or through crypto exchanges (6051), part of it to exchanges abroad. Mules are recruited with offers of "easy income" or are victims whose accounts are rented or taken over.

## Signals in payment data

- Incoming transfers (transfer_in) from senders the client has no history with.
- Within hours of each incoming transfer, outgoing payments adding up to most of it, typically 80% or more.
- The outflow split into several payments, mixing ATM withdrawals at home with crypto purchases, the last ones often abroad.
- A country change between consecutive outgoing payments that is too fast for real travel, because crypto merchants abroad are paid online.
- The account was quiet or showed only small everyday spending before.

## Typical sequence

1. One or several incoming transfers, often round amounts.
2. Within minutes to a few hours, ATM withdrawals and crypto purchases at home.
3. The remainder sent to a crypto exchange abroad.

## How it differs from normal behaviour

A salary, a refund or a transfer from family is followed by spending over days at the client's usual merchants. The mule pattern is speed, destination (cash-out merchants) and proportion: almost all of the incoming money leaves almost at once.

## Which checks help

The in-then-out query over a few days (incoming transfers followed within hours by outgoing payments of at least 80% of the amount), geo jumps between consecutive payments, and the history around the incoming transfer. Remember that incoming transfers are not the client's own actions: judge the client by what they did with the money.
