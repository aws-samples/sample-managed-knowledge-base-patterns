# Maintenance Windows

_Northstar Fleet Services is a fictional company. This document is synthetic sample data (corpus version 1.0.0)._

Northstar Fleet Services performs planned platform maintenance in a weekly standard window for each
region. Bikes keep riding during maintenance, but the fleet console and Fleet API may
be read-only for part of the window.

## Standard maintenance windows

All times are in UTC and do not change with daylight saving time.

| Region | Day | Window |
|---|---|---|
| EU | Tuesday | 01:00–03:00 UTC |
| North America | Wednesday | 07:00–09:00 UTC |
| APAC | Sunday | 16:00–18:00 UTC |

## Notice

- Customers receive at least 7 days' notice before planned work that
  uses a standard window.
- Emergency maintenance outside a standard window is announced at least
  4 hours in advance unless a safety issue requires
  immediate action.
- Fleet Pro customers may defer 1 standard window
  per quarter by contacting their technical account manager.

## Incidents during maintenance

Support response targets are not paused during maintenance windows. A Severity 1
incident raised during a window is handled by the on-call maintenance lead, who can
halt or roll back the maintenance.

## Example

Fleet FLT-EU-5535 is an EU fleet, so its standard window is every Tuesday
from 01:00 to 03:00 UTC.
