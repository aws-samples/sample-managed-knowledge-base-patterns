# Security and Data

_Northstar Fleet Services is a fictional company. This document is synthetic sample data (corpus version 1.0.0)._

This document describes where Northstar Fleet Services stores fleet telemetry, how long it is kept,
how customers export it, and how it is deleted.

## Data residency

Telemetry is stored in the region where the fleet is registered and is not moved
between regions.

| Fleet region | Storage location |
|---|---|
| EU | Frankfurt, Germany |
| North America | Virginia, United States |
| APAC | Singapore |

## Retention

| Data | Retention |
|---|---|
| Raw telemetry (per-bike sensor readings) | 13 months |
| Rider location trails | 90 days |
| Aggregated fleet reports | 5 years |

Data is deleted automatically at the end of its retention period.

## Export

- All plans can download monthly summary reports as CSV from the fleet console.
- Raw telemetry export is available only on the Fleet Pro plan, as daily Parquet files.
  Only telemetry still within the 13 months retention period can be exported.

## Deletion

- When a contract ends, all fleet data is deleted within
  30 days.
- A customer can request deletion of an individual rider's data. Deletion completes
  within 14 days.

## Security

Telemetry is encrypted at rest with AES-256 and in transit with TLS 1.2 or later.

## Example

Fleet FLT-NA-9940 is registered in North America, so its telemetry is stored in
Virginia, United States, and its raw telemetry is kept for 13 months.
