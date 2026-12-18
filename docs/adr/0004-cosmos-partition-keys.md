# ADR-0004: Cosmos DB containers and partition keys

- Status: proposed
- Date: 2026-12-18

## Context
One free-tier Cosmos DB account, one database with 1000 RU/s shared throughput, containers
prefixed by environment (brief §9). Each environment serves a single Telegram group, with a
volume of hundreds of documents per month. Queries are: pending messages, an error by
message/notification id, open errors, duplicate checks on posted bills, and run listings for
the dashboard.

## Decision
| Container | Partition key | Why |
|---|---|---|
| `{env}-messages` | `/chat_id` | All messages of a group live together; point reads by `chat:message` id. |
| `{env}-errors` | `/chat_id` | Lookups by message or notification id stay single-partition. |
| `{env}-posted` | `/chat_id` | Duplicate checks (file hash, ATCUD, NIF + number) stay single-partition. |
| `{env}-runs` | `/month` (`YYYY-MM`) | The dashboard lists runs by period. |

Document ids are `chat_id:message_id` (messages, errors), `bill-<id>` (posted) and the run id.
Every document carries `schema_version` (currently 1).

## Consequences
- With one group per environment, each chat container is effectively one logical partition.
  The 20 GB logical-partition limit is far above the expected volume (years of metadata).
- Adding more groups needs no migration: each gets its own partition.
- Status queries (`pending`, `unresolved`) fan out across partitions; this is cheap at this
  volume and is revisited if the dashboard shows high RU usage.
