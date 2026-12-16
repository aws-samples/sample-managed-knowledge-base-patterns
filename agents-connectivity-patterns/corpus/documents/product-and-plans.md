# Product and Plans

_Northstar Fleet Services is a fictional company. This document is synthetic sample data (corpus version 1.0.0)._

Northstar Fleet Services operates connected electric delivery bicycles for business customers. Every
plan includes the bikes, swappable batteries, the rider app, and the fleet console.

## Plan comparison

| Capability | Starter | Dispatch | Fleet Pro |
|---|---|---|---|
| Maximum fleet size | 25 bikes | 150 bikes | No limit |
| Live fleet map | Yes | Yes | Yes |
| Battery health dashboard | Yes | Yes | Yes |
| Dashboard telemetry history | 30 days | 90 days | 365 days |
| Route planning and geofencing | No | Yes | Yes |
| Fleet API | No | Read-only | Read and write |
| Raw telemetry export | No | No | Yes, daily Parquet files |
| Single sign-on (SAML) | No | No | Yes |
| Support level | Standard Support | Standard Support | Priority Support |
| Named technical account manager | No | No | Yes |

## Starter

Starter is for pilots and small teams of up to 25 bikes. It includes the
live fleet map, battery health dashboard, and monthly summary reports. It does not
include API access or raw telemetry export.

## Dispatch

Dispatch supports up to 150 bikes and adds route planning, geofencing, and a
read-only Fleet API for integrating bike status into dispatch systems.

## Fleet Pro

Fleet Pro has no fleet size limit. It is the only plan that can export raw telemetry:
a daily Parquet export of per-bike sensor readings delivered to a customer-owned
storage location. Fleet Pro also includes Priority Support, SAML single sign-on, a
read-write Fleet API, and a named technical account manager.

## Example

Fleet FLT-EU-5535 runs 180 bikes in Amsterdam. Because it exceeds
150 bikes it must be on Fleet Pro, so it receives Priority Support and
daily raw telemetry exports.

## Changing plans

Upgrades take effect immediately. Downgrades take effect at the start of the next
billing month and require the fleet to be within the target plan's bike limit.
