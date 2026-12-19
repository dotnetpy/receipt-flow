# ADR-0008: Notifications go to the errors group; corrections are new submissions

- Status: accepted
- Date: 2026-12-18

## Context
The brief (§8.6) has the bot reply under each failed document in the invoices group, and
corrections are replies to that message. The owner wants the invoices group to be only for
sending invoices. Everyone who sends invoices is also in the errors group.

## Decision
- By default the bot **never writes in the invoices group** (`INVOICES_GROUP_REPLIES=false`).
- **Each error** is posted to the errors group as soon as it is found. The post has:
  - the reason;
  - who sent the invoice and when (Lisbon time);
  - the document number, masked supplier NIF and total;
  - a link to the original message (supergroups only; basic groups show the message
    number);
  - **the next step**, for example: resend in the invoices group; resend with
    «pago 45,90€» in the caption for a foreign currency; ask the supplier for an invoice
    with the company NIF; or book it by hand.
- **Duplicates** get an informational notice in the errors group and do not count as errors.
- **Corrections are new submissions** in the invoices group. A new bill from the same sender
  that matches an open error is linked to it, and the errors group is told
  "✅ provavelmente resolvido". A match means the same supplier and document number, or the
  same total (within 1%) with no conflicting supplier. "Provavelmente" is confirmed in the
  dashboard (brief §10).
- The daily report and XLSX are unchanged.
- The reply-based flow is still available (`INVOICES_GROUP_REPLIES=true`): replies are
  linked to the error and resolve it for certain.

## Consequences
- Errors whose document gave no supplier and no total (for example an unreadable photo)
  cannot be matched automatically. They stay open until they are resolved in the dashboard.
- Converting both groups to supergroups is recommended, so the alert links work.

## Amendment (2026-12-19)

The owner found it hard to tell which invoice failed after following the alert's link:
Telegram only flashes the linked message, and not a single file of an album. Two changes:

- Error alerts are a `copyMessage` of the original document with the alert as caption, so
  the failed invoice is visible in the errors group itself.
- `INVOICES_GROUP_REPLIES=true` (test, and planned for production): on an open error or a
  duplicate the bot replies to the original in the invoices group, and the alert's link
  opens that reply, which quotes the failed invoice. Posted invoices still get no reply.
