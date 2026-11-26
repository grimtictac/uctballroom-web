# Membership and accounts

How someone becomes a member, and how the site supports it. The reasons behind each choice are in
[decisions.md](decisions.md).

## Background

UCT societies take membership fees through the university's PeopleSoft system, which the society
cannot access. The university sends a member list weeks into the year, but the committee needs to
know who has paid *in class*, because only paid members are added to the members WhatsApp group.
Non-student members pay a different fee by EFT.

Before this site, joining took four steps: show PeopleSoft on your phone, fill in a Google Form,
scan a QR code for the WhatsApp group, and collect a sticker.

## The flow

1. **Register at `/join`** (linked from the home page). Fields: email, full name, member type
   (student or non-student), student number (students only; 6 letters and 3 digits), phone, level, lead/follow/both, and
   optionally a proof of payment. Submitting logs that device in straight away and emails a
   confirmation link and code.
2. **Come to the front of class.** A committee member searches the tablet list at
   `/admin/members`, which shows names only. They tap the name, check the student card against
   the details and proof, and tap **Approve**. The sticker is handed over.
3. **Join the WhatsApp group.** Once approved, the member's own `/me` page shows a
   "Join the members WhatsApp group" button.

Members can return to `/me` at any time to update their details, add or replace their proof, or
confirm their email. On a new device they log in at `/login` with their email and the emailed code
or link.

Levels, in the order shown: Beginner, Intermediate, Advanced, Pre-bronze, Bronze, Silver, Gold,
Novice. The whole society is social, so members aren't asked whether they compete. The committee
marks competitive dancers on the member's admin page.

## Data model

| Table | One row per | Notes |
| --- | --- | --- |
| `users` | person (account) | Email (unique), name, phone, student number (unique, students only), level, role, `competitive` flag, `email_verified_at`. The photo tables already reference it. |
| `memberships` | person per year | `kind` (student or non-student), `approved_at`, `approved_by`. Unique per user and year. |
| `proofs` | membership | Re-encoded image or PDF, as a BLOB. |
| `login_tokens` | emailed link-and-code | Only hashes are stored. Each lasts 15 minutes, works once, and stops after 5 wrong codes. At most 5 are sent per account per hour. |
| `sessions` | logged-in device | Only hashes are stored. Logging out removes one row, so one device can be logged out without the others. |

Code: `app/members.py` (join, `/me`), `app/auth.py` (login routes), `app/accounts.py` (sessions,
links and codes), and the member pages in `app/admin.py`.

## Configuration

| Variable | Purpose |
| --- | --- |
| `RESEND_API_KEY` | Sends login and confirmation emails. If unset (local development), emails are printed to the console. |
| `MAIL_FROM`, `MAIL_REPLY_TO` | Sender and reply address. The sending domain needs Resend's SPF and DKIM DNS records. |
| `BASE_URL` | Address used in emailed links. Defaults to the production site when `APP_ENV=production`. |
| `WHATSAPP_INVITE_URL` | The members group invite link, shown only to approved members. Turn on WhatsApp's "approve new members" setting as a backstop, since the link can be forwarded. |

Resend's free tier allows 100 emails a day. Registration never waits for email, so hitting the
limit only delays confirmations.

## Open questions

- **Retention of proofs and member data.** How long to keep proofs and lapsed members' details,
  and stating that on the join page (POPIA).
- **Committee logins.** The tablet sits behind the temporary shared admin password. It should move
  to per-person committee accounts, probably the same email login with an allow-list.
- **Google Sheet mirror.** A one-way copy of members for the committee.
- **Lead and follow.** Some people dance both. Revisit as separate checkboxes when partner matching
  for medal tests is built.
- **Automatic WhatsApp adding.** There's no supported way to add people to a group from a normal
  account. The button after approval is the current answer.
- **Continuous feedback** from members, now that they have accounts.
