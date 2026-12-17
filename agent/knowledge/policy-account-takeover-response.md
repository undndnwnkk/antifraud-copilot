# Account takeover response

## When this applies

The analyst rejects a case as account takeover (ATO): a fraudster controls the client's online banking or app and spends or transfers the client's money, typically from a new device, often at night, with amounts close to the card limit and transfers to p2p or crypto.

## Actions after a reject decision

1. Revoke all sessions of the device that made the payments and block that device for the client.
2. Temporarily restrict outgoing payments and transfers from the account until the client's identity is re-verified in a branch or by a video call.
3. Block the cards used by the fraudster and order reissues.
4. Try to recall outgoing transfers that are not yet settled; send recall requests to the receiving banks for settled ones.
5. Contact the client through a channel the fraudster does not control: call the phone number on file, never one supplied in the session.
6. Reset credentials: password, PIN for the app, and check that the phone number and email on file were not changed during the session.

## What to put in the case comment

The device id, the first and last time of fraudulent activity, the payments and transfers made, the total amount at risk in kopecks, which transfers were recalled, and how the client was reached.

## Signs the case is wider

If the client's phone number or email was changed shortly before the payments, or if the same device appears on other clients, escalate to the senior analyst: this may be a SIM swap or an organised group.
