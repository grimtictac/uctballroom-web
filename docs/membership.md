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

1. **Register at `/join`.** Fields: email, full name, phone, member type (student or
   non-student), student number (students only; 6 letters and 3 digits), level and role
   (lead, follow or both). Submitting logs that device in straight away and sends a welcome email
   that explains how to log in on another device. Nothing in it expires.
2. **Welcome step at `/welcome`.** "Welcome, Thandi", and the address the welcome email went to.
   It asks "Have you paid on PeopleSoft?" (students) or "Have
   you paid by EFT?" (non-students). Yes: upload the proof. Not yet: carry on. Both go to the home
   page. Until a proof is uploaded, a slim banner under the header links to it. It can be dismissed
   for the browser session.
3. **Approval at the stall.** An admin approves a member in person, after checking the proof or the
   member's phone. `/admin/members` lists this year's members in three groups: *Waiting for approval*
   (a proof is uploaded; oldest first), *No proof yet* (still approvable, e.g. after seeing PeopleSoft
   on a phone) and *Approved* (collapsed). It shows names only, with student or non-student and
   whether a proof is uploaded. Approving someone opens the next person waiting, or the list when
   no one is. Rejecting a proof is just leaving the member unapproved.
4. **The WhatsApp group is not designed yet** (see open questions). Members see nothing about
   approval.

Members can return to `/me` at any time to update their details or add or replace their proof. On
a new device they log in at `/login` with their email and the emailed code or link, and land on the
home page. Their email counts as confirmed once they have logged in that way.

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
| `WHATSAPP_INVITE_URL` | Not used at the moment (it was shown to approved members in the first version). |

Resend's free tier allows 100 emails a day. Registration never waits for email, so hitting the
limit only delays confirmations.

## Admins

Admins are ordinary members with `users.admin` set: `'admin'`, or `'super'` for the one super admin.
They log in by email like everyone else and the admin pages simply appear for them. Anyone else
gets "Not Found" on `/admin/...`. There is no admin password.

The super admin is set only from the server, never from the site, and the database allows just
one:

```
flask set-super-admin you@example.com   # that member must have joined the site first
flask logout-everywhere you@example.com # log one member out on every device; --all for everyone
```

The super admin appoints and removes admins at `/admin/admins` (linked in the admin bar, for the
super admin only). Plain admins get "Not Found" there. The page can't create or remove a super admin.

Admin actions are logged with the admin's user id, and an approval records who approved it.

## Open questions

- **Retention of proofs and member data.** How long to keep proofs and lapsed members' details,
  and stating that on the join page (POPIA).
- **Google Sheet mirror.** A one-way copy of members for the committee.
- **Lead and follow.** Some people dance both. Revisit as separate checkboxes when partner matching
  for medal tests is built.
- **Approval and the WhatsApp group.** How payment is checked, and how paid members get into the
  members group. There's no supported way to add people to a group automatically from a normal
  account.
- **Continuous feedback** from members, now that they have accounts.
