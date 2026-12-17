# Reference: device, location and time signals

## Devices

Each payment made in the app or online carries a device id; card-present payments may have none. A client usually has one or two devices for months.

- **New device alone:** most often a replaced or additional phone. Weak signal.
- **New device plus new merchants, amounts far above the norm or night-time activity:** strong account takeover signal.
- **New device used only for a burst of small payments:** card testing through a fraudster's device.

When a device is new, check when it first appeared and whether later payments from it look like the client's usual spending.

## Countries

The client's home country is where most payments happen. A new country is normal with travel spending (airlines, hotels, transport, restaurants) and a plausible gap between countries.

- **Impossible travel:** two consecutive payments in different countries with a gap shorter than any flight could explain. For card-present payments it suggests a cloned card; for online merchants abroad (crypto exchanges) it is common in money mule cash-out and does not mean the client moved.
- **New country with cash-out merchants only:** money mule or ATO signal.

## Time of day

Rules evaluate night-time (00:00–06:00) in the client's own timezone, not UTC. A payment at 03:00 UTC is evening for a client in Vladivostok and night for a client in Kaliningrad. Night-time matters when it is unusual for the client: compare with the hours of their history.

## Combining signals

These signals often come from one event: a trip abroad brings a new country, maybe a new SIM and unusual hours at once. Count them as one explanation, not three independent signals, unless the merchants and amounts also change.
