# ReceiptFlow

> Event-driven ETL that turns invoices and receipts shared in Telegram into draft vendor bills in Odoo — QR/OCR/LLM extraction cascade on Azure's free tier.

<!-- badges: CI, coverage, license — added when the repo is on GitHub -->

## Problem and context
An international home builder operating in Portugal, Brazil and across Europe collects proof of purchase from its Portuguese operation in a Telegram group: invoice PDFs, receipt photos and free-text messages. ("Fatura" is Portuguese for invoice.) ReceiptFlow turns them into validated **draft** vendor bills in Odoo and reports anything it cannot handle.

## Architecture
```mermaid
flowchart LR
    TG[Telegram group] -->|webhook| WH[Function: HTTP trigger]
    WH --> BR[(Bronze: Cosmos + Blob raw)]
    TM[Function: daily timer] --> BR
    TM --> EX[Extract: QR → DocIntel → Gemini]
    EX --> VA[Normalize + validate]
    VA --> OD[Odoo draft bills]
    VA --> ER[Errors: bot replies + XLSX]
    OD --> GO[(Silver/Gold: Cosmos)]
    ER --> GO
    GO --> SWA[Static Web App dashboard]
```

## Data flow (bronze / silver / gold)
_TODO (Phase 1–2)._

## Extraction cascade
_TODO._

## Data quality rules
_TODO._

## Data model
_TODO._

## Error lifecycle
_TODO._

## Free-tier engineering
_TODO (Phase 4)._

## Security and privacy
_TODO._

## Running locally
```bash
uv sync
uv run receipt-flow --help
```

## Testing
```bash
uv run ruff check && uv run ruff format --check && uv run ty check && uv run pytest --cov
```

## CI/CD
_TODO._

## Roadmap
See the phases in the project brief.

## Decisions
See [`docs/adr/`](docs/adr/).

## License
MIT
