# Odoo discovery (TEST instance, anonymized)

- Date: 2026-12-18
- Major version: 20 → API: json-2
- Companies: 1
- Purchase journals: 1
- Draft vendor bills at discovery time: 0
- Expense accounts: 135
- Analytic accounts: 0
- Line field `analytic_distribution`: True

## Required fields on `account.move`

- `auto_post`
- `currency_id`
- `date`
- `journal_id`
- `move_type`
- `review_state`
- `state`

## Many2many fields on `account.move` (tag candidates)

- `activity_plans_ids` → `mail.activity.plan`
- `adjusting_entries_move_ids` → `account.move`
- `adjusting_entry_origin_move_ids` → `account.move`
- `authorized_transaction_ids` → `payment.transaction`
- `deferred_move_ids` → `account.move`
- `deferred_original_move_ids` → `account.move`
- `duplicated_ref_ids` → `account.move`
- `matched_payment_ids` → `account.payment`
- `message_partner_ids` → `res.partner`
- `reconciled_payment_ids` → `account.payment`
- `suitable_journal_ids` → `account.journal`
- `transaction_ids` → `payment.transaction`

## Active purchase taxes (rates only)

- 0% (percent, price_include=False): 3
- 12% (percent, price_include=False): 3
- 13% (percent, price_include=False): 3
- 16% (percent, price_include=False): 3
- 22% (percent, price_include=False): 3
- 23% (percent, price_include=False): 3
- 4% (percent, price_include=False): 3
- 5% (percent, price_include=False): 3
- 6% (percent, price_include=False): 3
- 9% (percent, price_include=False): 3

## Partner `vat` formats (sample of up to 500, digits masked)


## Partner tags

- Count: 0
- `Criado via Telegram` exists: False

Real values (names, ids, codes) are in the gitignored `odoo-discovery.local.json`.
