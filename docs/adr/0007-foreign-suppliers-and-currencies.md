# ADR-0007: Foreign suppliers, currencies and purchase-tax mapping

- Status: accepted
- Date: 2026-12-18

## Context
A read-only check of the production Odoo found:
- 30 purchase taxes, with several taxes per rate: domestic, intra-EU goods ("EU G") and
  intra-EU services ("EU S") for mainland, Madeira and Azores, plus "0% EX";
- suppliers with foreign VAT ids (IE, GB, NL…).

The brief (§8.4) only covers Portuguese NIFs and reads VAT rates from Odoo. The owner asked
that invoices from other countries be handled, and set the currency rule below.

## Decision
- **VAT ids**: a supplier is valid with a Portuguese NIF (check digit) or a foreign VAT id.
  EU formats follow VIES; GB, CH and NO have their own formats; other countries are checked
  on shape only. Portuguese NIFs are stored bare, foreign ids keep their country prefix, and
  Odoo stores both with the prefix.
- **Regime** comes from the supplier's country: domestic, intra-EU or non-EU.
- **Currency**: bills are booked in EUR only. An invoice in another currency is reported
  (`FOREIGN_CURRENCY`) and the bot asks for **the amount actually paid in euros**. A reply,
  or a caption such as "pago 45,90€", is then booked as the total, with no exchange-rate
  conversion. The bill note records the original currency.
- **Taxes are mapped explicitly** per environment (`PURCHASE_TAX_MAP`, `INTRA_EU_*_TAX_ID`,
  `NON_EU_TAX_ID`):
  - domestic lines map their rate to a tax (the mainland, Madeira and Azores rates are all
    distinct);
  - intra-EU invoices get one reverse-charge line (goods or services);
  - non-EU invoices get "0% EX".
  Without a map, only rates held by exactly one Odoo tax are used. Ambiguous rates fail
  with `UNKNOWN_VAT_RATE` and are never guessed. Configured ids are checked against Odoo at
  the start of each run.
- **Goods or services**: Gemini classifies when it runs. Otherwise `INTRA_EU_DEFAULT_SUPPLY`
  (goods by default) is used and the bill is tagged for review.
- **Foreign VAT charged** on the invoice is not deductible in Portugal, so the bill is
  reported as `FOREIGN_VAT_CHARGED` for manual booking.

## Consequences
- The tax ids for test and prod come from discovery. The production mapping observed is
  `23:5,13:6,6:7,22:22,12:23,5:24,16:34,9:35,4:36,0:8`, with EU G/S 13/14 (mainland) and
  0% EX 12. This must be confirmed by the accountant before go-live.
- Still open for the accountant:
  - the default for goods or services;
  - intra-EU purchases by the Madeira or Azores branches, if any (the map assumes the
    mainland);
  - whether foreign VAT charged should ever be booked as a non-deductible cost.
- VIES online validation (and supplier name lookup) can be added later without changing
  the model.
