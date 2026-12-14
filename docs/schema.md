# The database, by family

SQLite has no schemas, so the tables are grouped here and, for the programme tables, by a `programme_` prefix. Migrations in `migrations/`
are the record of how each table came to be; this is the map.

## Members
- `users`: a member (email, name, level, role, admin flag, privacy choices).
- `memberships`: a member's membership of a year, and whether it is approved.
- `proofs`: proof-of-payment uploads (off for now).
- `sessions`: a logged-in device.
- `login_tokens`: emailed login links and codes.

## Photos
- `albums`, `photos`: the albums and what is in them.
- `album_featured`: the photos chosen for the front page, and how they are framed.
- `photo_groups`, `group_people`, `tags`: the dancers named in a group photo (a person is a `tags` row of kind 'person').
- `removed_photos`: photos taken down, so an import does not bring them back.
- `likes`: the photos a member liked.

## Left over from the first migration (nothing in the app reads or writes them now)
- `favourites`, `ratings`, `collections`, `collection_photos`, `photo_tags`. Candidates to drop in a migration of their own.

## Records of use
- `actions`: the audit trail: who did what, when. Nothing is ever deleted from it.
- `clicks`: the click log. `photo_opens`, `album_depth`, `album_visitors`, `daily_visitors`: anonymous counts of what was looked at.
- `seen`: hashes used to count unique visitors; dropped daily.
- `settings`: site settings changed in the admin Panel.

## Programmes (a day of medal tests now; competitions and intervarsity later)
The tables and how they join are drawn in [programme-tables.puml](programme-tables.puml), and how an entry becomes a confirmed couple (and what undoes it) in [programme-flow.puml](programme-flow.puml). Both are PlantUML.

- `programmes`: one per programme ("medal-test"); `kind` says what sort.
- `programme_events`: what happens on the day ("Beginner Ballroom", "Beginner Medal Test 3"), with an optional time. `auto` marks one the app made.
- `programme_entries`: a member signed up to a programme, at a level.
- `programme_namings`: one entry saying who it wants to dance with: a typed name (with an optional identifier) or another entry.
- `programme_link_dismissals`: a suggested match someone turned down.
- `programme_partnerships`: a pair of entries where one named the other. Not a couple.
- `programme_event_entries`: a couple: a partnership entered in an event, with who is evaluated.
- `programme_event_dancers`: one row per dancer per event; the primary key stops a dancer being in one event with two partners.
