# Decision log

Short records of design decisions and why they were made, newest last. When revisiting one, add a
new entry that supersedes it rather than editing history.

---

## 2026-11-25 · Member data lives in SQLite, not a spreadsheet

**Context.** The committee is used to Google Forms and Sheets. A spreadsheet-first design would be
an easier sell and would degrade gracefully if the website stopped being maintained.

**Decision.** The site's SQLite database is the source of truth for members. The Google Form is
dropped. A one-way copy to a Google Sheet for the committee is deferred, not ruled out.

**Why.** We need one account per person and de-duplication by email and student number, which a
form can't do. More importantly, upcoming features are inherently relational: partner matching for
medal tests and intervarsity competitions would be painful to drive from a spreadsheet. If the
spreadsheet route is ever revisited, the friction to expect is: edits made in a Sheet don't flow
back, lookups at the front of class depend on Google being reachable, and matching logic would
live in formulas or scripts outside the repo.

## 2026-11-25 · Magic links and codes, no passwords, no OAuth (for now)

**Decision.** Members log in by email. They get a one-time link and a 6-digit code in the same
email. There are no passwords.

**Why.** Passwords get reused and forgotten, and a "forgot password" email is the real security
boundary anyway. The code exists because a magic link often opens in the email app's built-in
browser rather than the one the member started in, and typing a code works on any device.

Google sign-in was considered and left out. It adds app registration and consent screens, and it
fails inside WhatsApp's and Instagram's built-in browsers, where our links are likely to be opened.
Accounts are keyed by email, so it can be added later as a second way into the same account.

## 2026-11-25 · Flask-Login plus our own glue, not an auth framework or hosted service

**Decision.** Flask-Login keeps devices logged in, `itsdangerous` (bundled with Flask) signs the
cookies, and Resend's HTTP API sends the emails. The magic-link and code logic is ours, in
`app/accounts.py`.

**Why.** Flask-Security-Too has passwordless login but needs an ORM and brings far more than we
use, and we write SQL by hand. Hosted auth (Clerk, Stytch, Supabase Auth) means another third-party
account, their scripts on our pages, and free tiers that change. The custom part is small: create
or find the member, email a link and code, check them.

## 2026-11-25 · Register first, confirm the email later

**Decision.** Submitting the join form logs that device in immediately, with a cookie that lasts a
year and renews while the device is used. Confirming the email happens afterwards.

**Why.** New members sign up at the front of class. Waiting for an email in that queue is the
step most likely to make people give up. Email only matters for logging in on another device.

**Rule that makes this safe.** An email we already know never logs a *new* device in by itself.
The site emails a link and code instead, so whoever controls the inbox gets the account. Committee
members can correct a mistyped email and log an account out on every device.

## 2026-11-25 · Membership is per year

**Decision.** An account (`users`) is the person. A membership (`memberships`) is one paid year,
approved in person. Next year's registration is a new membership on the same account.

**Why.** Fees are paid every year, and the account carries over to members-only features (photos,
feedback) that shouldn't vanish when a year ends.

## 2026-11-25 · Proof of payment is stored in the database and kept

**Decision.** PeopleSoft screenshots (students) and EFT proofs (non-students) are stored as BLOBs in
the `proofs` table. Images are re-encoded on upload, which shrinks them and drops hidden metadata
such as location. PDFs are stored as uploaded, up to 5 MB. Proofs are kept after approval.

**Why.** The database is already backed up continuously (Litestream). Storing proofs there means
no separate private bucket. A proof is saved in the same transaction as its registration and can
never become a public URL. Proofs are kept so approvals can be checked later. A retention period is
still open (see `membership.md`).

## 2026-11-25 · Members-only photo features will need private originals

**Context.** Accounts are also the foundation for members-only photo features: finding yourself,
rating, curating, downloading. Featured photos stay public and read-only.

**Note for later.** Photo files are currently public on the CDN. Restricting downloads will mean
making originals private and handing out short-lived signed URLs.

## 2026-11-28 · No email confirmation step; ask for the proof straight after joining

**Supersedes** the "confirm the email later" part of *Register first* (2026-11-25). Registering
first stays.

**Decision.** Joining sends a welcome email that explains how to log in on another device, with no
link or code in it. There is no "Check your inbox" page and no reminder to confirm. The step after
joining asks whether the member has paid and takes the proof, now or later. An email counts as
confirmed the first time it is used to log in.

**Why.** Nothing needs a confirmed email: logging in on another device proves the address works
anyway, and the society doesn't email members. "Check your inbox" straight after joining read as if
the member wasn't in yet. The proof of payment is what the committee needs in class. Typos are
caught by showing the address on the welcome step, and committee members can correct them.

## 2026-11-29 · Admins are members; no shared admin password

**Supersedes** the temporary single admin password.

**Decision.** A member is an admin when `users.admin` is `'admin'`. One member is the super admin
(`'super'`), set only by `flask set-super-admin` on the server and enforced as unique by the
database. The super admin appoints admins (page to follow) and is otherwise a normal admin. The
`/admin` password page, `ADMIN_PASSWORD_HASH` and `deploy/set-admin-password.sh` are gone.

**Why.** Members have accounts now, so a shared password is redundant, can't say who did what, and
can't be withdrawn from one person. A column on `users` is enough: there is one kind of admin and
one appointer, and the log records when each change happened. A separate table would only add
history we don't need.

## 2026-11-30 · Likes, highlights and featured photos

**Context.** The first idea was for members to bookmark photos and submit them for printing. It carried too
much (submit, withdraw, a print queue, a printed status) for what is one job. The real aim is to find the
best photos to feature on the front page and at the Oweek stand, and to contribute to a collage, without
creating profiles for dancers. Photos carry no names, and the site is deliberately discreet.

**Decision.**
- **Likes (♥)** are what members give. A member likes any photos they love, of themselves or of others. Likes
  are private: a member sees only their own list, never counts and never anyone else's.
- **Highlights** are a members-only feed of every photo at least one member has liked, newest-liked first,
  each shown once. No counts, no names, no threshold. Visitors never see it.
- **Featured photos (★)** are what the admin gives: a hand-picked set that drives the album cards, the
  front-page strip and each album's "Find a photo" index. They are independent of likes, so the site has
  content before anyone has liked anything, and an admin pick can never skew the highlights feed. Liked photos
  do not become featured automatically.
- **Opting out.** Photos have no names, so a person who would rather not be featured is handled by an admin
  marking photos "kept out of highlights" on the album's edit page. A marked photo leaves the highlights feed
  and the featured set and cannot be featured, until the admin allows it again. It stays in its album, and
  members can still like it. The collage and any print job must respect the mark too (#48).

**Why.** One signal for members keeps the interface simple. Keeping likes private and the pool anonymous
matches the site's discretion. The admin, not an algorithm, decides what is shown publicly, and the opt-out
is a single switch an admin can flip when someone asks.

**Supersedes** the wording in the 2026-11-25 entry on members-only photo features, "Highlights stay public and
read-only": that meant the admin's picks, now called featured photos (that line was reworded when they were
renamed).

## 2026-11-30 · Highlights leave out the home page's own album

**Context.** Photos in the front page's own album (the "home" album) can be liked but never appear on the
Highlights page, because the query deliberately excludes that album (#55).

**Decision.** Keep the exclusion, and say so: the Highlights page carries a short line telling members that
photos from the home page's own selection do not appear there. The front page is curated separately from the
likes pool, so mixing them would blur the two.

**Revisit.** The home-page album is expected to be removed later and replaced with something different. When
that happens, revisit the exclusion (a comment marks it in `highlight_photos()`) and the note on the page.

## 2026-11-30 · Admins can see who liked a photo

**Context.** Likes are anonymous to members, but the admin picks featured photos and handles opt-out requests,
and wants to know how popular a photo is and who liked it (#56).

**Decision.** On an album's edit page an admin sees a heart count on each liked photo, and clicking it lists the
members (name and email) who liked it. This lives only on the admin pages, which look missing (404) to everyone
else. Members still never see counts or names, on any page or JSON response.

**Why.** The admin already holds every member's details, and seeing likers helps with featuring and with
questions from members. Keeping it on the admin-only page means members' anonymity is untouched.

## 2026-11-30 · An admin version of the highlights page

**Context.** Photos worth curating are scattered across albums, and finding the liked ones meant opening each album's edit
page (#54). The admin also wants to see how popular a photo is and who liked it.

**Decision.** `/admin/highlights` lists every photo any member has liked, from every album, most-liked first. Each tile
shows its album, its like count, and (on click) who liked it, and the selection bar offers *Keep out of highlights* and
*Allow in highlights*. It keeps photos that are opted out (marked) and the home page's own album, which the members' feed
leaves out. The members' page and the album edit page are unchanged; the two highlights pages link to each other
("Admin view" / "User view") and the admin menu gets a Highlights entry.

**Not in this version.** Featuring a photo from here (the featured set belongs to one album, with its own order and
framing, so that stays on the album edit page), browsing photos nobody has liked, and paging (the whole pool is on one
page, with lazy images, which is fine at this size).

**Why.** Explicit, separate member and admin pages are clearer than one page that changes with who looks. A background
colour for admin pages and Admin / User view buttons everywhere are tracked in #70.

## 2026-11-30 · Admin photo pages: whole photos, and likers at a glance

**Context.** On the first admin highlights page the admin had to click each photo to see who liked it, the page used a
narrow column, and every photo was forced into a 3:4 tile that cut people off at the sides.

**Decision.** The admin highlights page uses the full width of the screen. Its default *List* view writes the likers'
names under each photo (the email shows on hover), with the like count and album; the *Grid* view is the compact tile
view with the count on the tile. Both admin photo pages (highlights and an album's edit page) have a *Whole photos /
Cropped* toggle. *Whole photos* is the default: rows of equal height where each photo keeps its own proportions, so
nobody is cut off. *Cropped* is the uniform tile. Choices live on the page, are remembered in the browser, and are not
site-wide settings: these are admin-only pages. On an album's edit page, where group headings break the rows, whole
photos share one height and the rows are not stretched to the full width.

**Why.** An admin needs to see things at a glance, and an admin tool should not hide the information behind a click or
crop out the people in the photo. Member-facing pages are unchanged.

## 2026-11-30 · Double-tap to like

**Context.** Members asked for double-tap to like, as on Instagram (#60). PhotoSwipe already used double-tap to zoom.

**Decision.** In the photo viewer (lightbox), a double-tap on a touch screen likes the photo and shows a brief heart where
you tapped. It only likes: a double-tap on a photo you already like leaves the like alone, so a stray double-tap never
removes one (the heart button, the menu and *Unlike* still do). It uses PhotoSwipe's own `doubleTapAction` option, not a
workaround. Double-tap zoom goes away for members; pinch-to-zoom and the zoom button remain. Visitors, who cannot like,
keep double-tap zoom.

**Not changed.** The photo grid (one tap already opens a photo at once; waiting to tell a double-tap apart would slow
every open), and the desktop. PhotoSwipe treats a mouse click as a click, not a tap, so click-to-zoom is untouched; the
desktop route to liking is the heart button and, later, a Like button on hover (#59).

**Why.** It feels like the apps people already use, without fighting the viewer or slowing the gallery down.

## 2026-11-30 · Double-tap to like in the photo grid

**Context.** The first version of double-tap to like only worked inside the photo viewer (#77). Members double-tap
photos while scrolling the album, so the first tap had already opened the viewer by the time the second arrived.

**Decision.** On a touch screen, a member's single tap on a photo in the grid now waits 250 ms for a second tap. A second
tap on the same photo (within 25 px) likes it in place, with a heart on the tile, and the viewer never opens. If no second
tap comes, the viewer opens as before. Like in the viewer, it only likes: a double-tap on a photo already liked leaves the
like alone. A second tap on a different photo opens the first and is ignored. Tiles also get `touch-action: manipulation`
so no phone browser reads a double-tap as a page zoom.

**Not changed.** A mouse click or keyboard Enter opens at once; so does a visitor's tap (visitors cannot like, and the grid
has none of this code for them). Long-press and selection mode work as before: a tap in selection mode chooses the photo
at once. The home page's grid has no member tools and is unchanged.

**Cost.** On a phone, a member's photo opens a quarter of a second later than before. That is the price of telling a
double-tap from a tap. `DOUBLE_TAP_MS` in `likes.js` is the one number to tune.

**Supersedes** the "Not changed: the photo grid" paragraph of the double-tap decision above.

**Checking it.** `scripts/touch_check.py` drives a throwaway copy of the site in Chromium's phone mode and checks every
case above. It is a manual check, not part of CI.

## 2026-12-01 · Tap outside the photo to close the viewer

**Context.** On a touch screen the viewer could only be closed with its close button: PhotoSwipe's tap action showed or
hid the buttons wherever you tapped, and only a mouse click on the background closed it.

**Decision.** A tap on the dark area around the photo closes the viewer; a tap on the photo itself still shows or hides
the buttons. It uses PhotoSwipe's `tapAction` option with a small function. The close button, the Back button and
swiping down still work.

## 2026-12-01 · An album loads in two requests: the top first, then the rest

**Context.** An album's tiles were paged by scrolling (60 at a time), so the native scrollbar was a moving target and the
photo viewer only knew the photos already scrolled to (#58). Albums top out around 200 to 300 photos.

**Decision.** The first request is unchanged: the first page of 60 tiles. The first 12 photos on it load eagerly (the first 4
at high priority); everything lower is lazy. When the page has finished loading (its own load event, which waits for those
eager photos), the page asks for the rest of the album in one request, without any scrolling, and the scroll marker stays as
a fallback. An album bigger than `GALLERY_ALL_MAX` (500) keeps paging 60 at a time as you scroll. The photo viewer now knows
every photo in a small album, and the scrollbar is honest within a moment of opening.

**Measured.** A 200-photo album's tiles are about 350 KB of HTML, about 52 KB compressed (Caddy compresses), against about
16 KB for the first 60: so about 35 KB is added, and it travels after the top has loaded. The blur previews are most of that
(about 39 KB compressed) and stay: they cost nothing on the critical path now. Checked in a phone-sized Chromium with a
slowed image server: the 12 top photos are requested immediately, the rest of the tiles follow only after they arrive, and
no other photo is downloaded until you scroll.

**Not changed.** The front page and the Highlights feed still page on scroll. A shared link to a photo beyond the first page
still opens that photo's own page, because the rest has not arrived when the link is read.

**Why.** The top of the page is what people judge speed by, so nothing else competes with it; the cost of the rest lands
afterwards, off the critical path.

## 2026-12-01 · A position rail and an end-of-album footer

**Context.** After albums became their real length (the two-request load), the native scrollbar was accurate but thin, and
on a phone it is a system overlay that a site cannot restyle (#58).

**Decision.** Each album page has its own rail: a thin bar down the right edge, faintly visible all the time and bright while
you scroll, showing where you are in the page. Beside it, while you scroll and for a moment after, a counter shows the photo
at the top of the screen ("47 / 212"), measured against the album's real size even before the rest of it has arrived. A mouse
can drag the rail or click it to jump; a finger only watches it, because the screen edge is where Android's Back gesture
lives. Dragging jumps instantly, because the site scrolls smoothly and a smooth scroll would trail the mouse. After the last
photo a footer says "That's all 212 photos" (or "That's the only photo"), so the end is plain. The rail hides on a page that
barely scrolls.

**Not changed.** The front page and the Highlights feed have no rail or footer: they page on scroll and have no fixed size.
The native scrollbar is untouched.

**Why.** The aim is that an album feels like a certain number of photos, not an endless feed.

## 2026-12-01 · Photo size levels, and no highlights index on albums

**Context.** Even at its true length, a phone album is a long wall of large photos (#58). Separately, the strip of featured
photos at the top of some albums was being clicked by accident (#83).

**Decision: photo size.** The photo grid (albums and Highlights) has three sizes, chosen with a pill of three box icons at the
bottom centre of the screen: *large* (today's 240 px rows), *medium* (100 px) and *small* (66 px). Rows fit as many photos
as their widths allow and stretch to fill the screen, so on a phone the levels give about 1, 2 and 3 photos across (checked
on 360 and 412 px wide screens) and an album of 200 photos goes from about 50,000 px tall to about 12,000 and 5,500; on a
desktop, about 3 to 4, 7 and 11 across. The change is instant, keeps the photo at the top of the screen where it was, and is
remembered in a cookie that the server reads, so the page is drawn at the right size from the first byte. With no cookie a
phone (a "Mobi" user agent) starts on medium and everything else on large. The levels are one table in `routes.py`
(`ZOOM_LEVELS`), and the image `sizes` hint follows the level so the browser downloads fitting images. The pill hides while
photos are being selected, because the selection bar takes the bottom of the screen. Hearts and check marks on tiles shrink at
the smaller levels. The front page grid does not zoom.

**Known cost.** At small, tiles are about 120 px wide but the smallest image we make is 400 px, so each screenful costs more
mobile data than it needs to. A smaller variant is #82, to be done with the re-upload in #8.

**Decision: highlights index.** The cards at the top of an album that jumped to a featured photo were removed (#83), with
their code and styles. Featured photos still make up the album's card, and `?at=` jumps still work. Showing only liked
photos is captured as an idea in #84.

**Why.** Photo size is the cheapest way to make a long album short, and the pill puts it where a thumb can reach.

## 2026-12-01 · The double-tap wait is a Panel setting, 200 ms by default

**Context.** A single tap on a photo waits for a possible second tap before it opens the viewer (#60). The wait was a constant of
250 ms in the code. Shorter opens photos sooner, but a slower double-tap then counts as two taps and opens the viewer, which is
the very thing the feature is meant to prevent.

**Decision.** The wait is a setting: *Double-tap wait* in a *Photo grid* section of the admin Panel, saved with the other panel
settings, from 150 to 400 ms, 200 by default. The album and Highlights pages put it on the grid (`data-double-tap`) and the
grid script reads it on each tap, so a change takes effect without a deploy. A value outside the range, or not a whole number,
is refused. The constant in the script stays only as a fallback. It is site-wide, not per phone.

**Supersedes** the 250 ms in the grid double-tap decision above.

**Why.** The right number depends on real thumbs, so it should be tunable with testers, not guessed and deployed.

## 2026-12-02 · No proof of payment while testing

**Context.** The proof of payment is not needed while the site is being tested, so members should not be asked for it (#87).

**Decision.** One switch, `PROOF_UPLOAD_ENABLED`, off unless the environment sets it to `1`. With it off: joining goes straight to
the front page (the welcome step only asked about payment), the upload is gone from *Your details*, the reminder to add a proof is
gone, and a proof posted anyway is ignored. Nothing is deleted: the `proofs` table, every proof already uploaded and the admin
views of them are unchanged, so the admin's *No proof yet* list now holds everyone for the time being. To bring it back, set
`PROOF_UPLOAD_ENABLED=1`; no code needs reverting.

**Not decided yet.** How members are approved without a proof to check, and what the admin list should show instead (#87, #15).

**Why.** One switch is easier to flip back than a revert across several files, and keeping the data keeps the option open
(retention is #17).

## 2026-12-02 · Audit events and the audit screen

**Context.** Before user testing the owner needs to see what members and admins do: who signed up, who changed what, what was
liked, every admin action (#23, #64). Nothing recorded before release can be recovered.

**Decision.** Every action is an *event*: a row in the `events` table (when, which member, an action code, what it was about, and a
JSON `detail`) and also one JSON line in the journal (logger `app.audit.event`: `journalctl -u uctballroom | grep '"action"'`).
The table is the record the screen reads (queryable, joined to members, backed up, deleted by one statement); the journal line is
the second copy, with the journal's own retention (#24). A JSONL file as the main store was rejected: the screen would have to parse
files to filter and page, and it could not join to members. Events are tied to the member who did them and kept 90 days: the first
event of each day deletes older ones, and `flask prune-events` does it by hand.

`action` is a code from `ACTIONS` in `app/audit.py`; the one flexible column, `detail`, may only carry the keys listed for that action,
and must be valid JSON. A wrong code or key raises in tests and is logged, never shown to a member, in production; a database failure
never stops what a member was doing. An event is written in the transaction of the action it records.

**Recorded.** Members: joining, logins by link or code (with the method), refused codes, email confirmed, logging out, saving their
details (which fields, not the values), the reminders banner, proofs of payment, and every like and unlike (one row per photo, real
changes only, with its album). Admins: every admin action (appointing and removing admins, approving or undoing a membership,
marking competitive, changing an email without storing the address, logging a member out, viewing a proof, reordering albums,
opting photos out of or back into the highlights, featured photos and their framing, Panel settings, groups, deleting photos).
No IP address or user agent is stored. Journal only (no member to tie them to): failed or bot joins and logins for unknown emails.
Not recorded here: page views, scroll depth and device, which belong to #89.

**The screen.** `/admin/audit`, admin only (everyone else gets a 404): newest first, 100 a page, filter by member (as the actor, or
what an admin did to them), by action or group of actions, and by date, in South African time (UTC+2, no daylight saving).

**Known gap.** If a member is deleted (#19), their events keep their text but the screen shows them as "not logged in".

**Why.** One store that can be filtered and paged, with a copy in the journal, and strict action codes so the data stays tidy.

## 2026-12-02 · What members look at (journeys), and the privacy notice

**Context.** Before user testing the owner wants to know which albums people open, how far down an album they scroll and how long
photos are on screen, above all whether the photos at the top of an album get more attention than those further down (#89). It
should be self-hosted, tied to the member, cheap for the page, and the members should be told.

**Decision: record it ourselves, on the events table.** Off-the-shelf analytics were rejected: the privacy-first ones are anonymous
by design (no per-member trail) and the ones that can do photo-level attention need several gigabytes of RAM and several services
(the droplet was set up with 512 MB). The audit's `events` table (app/audit.py) already ties events to members and has retention.

**What is recorded**, only while `JOURNEYS_ENABLED=1`: the server notes each member's `view.*` (albums list, album, photo page,
Highlights) with where they came from; the page (`journey.js`) sends one `visit.page` summary per visit when the member leaves or
switches away: how far they got, how long each photo was on screen (a photo counts once it has been at least half visible for a
third of a second, and the clock stops when the tab is hidden or the viewer covers the grid), how long they paused scrolling, time in
the photo viewer, total time, zoom level and screen width. The server works out the album's true size and how far "furthest photo"
is, and validates and caps everything the page sends. Admin pages are never recorded; an admin browsing member pages is recorded
but marked, and the screens leave admins out unless asked. No IP address or user agent is stored.

**Cost to the page.** Nothing is sent while scrolling: the browser's IntersectionObserver reports photos entering and leaving the
screen, the scroll handler only writes a timestamp, and one `sendBeacon` goes out on leaving. Measured in a phone-sized Chromium on a
150-photo album: no extra long tasks with it on compared with off.

**Retention.** Browsing events 180 days, the audit 90 days (`flask prune-events --days --usage-days`, and the daily self-prune).

**The screens.** `/admin/journeys`: per album, how often it was opened, by how many members, and how far and how long members
typically looked through it. `/admin/journeys/albums/<slug>`: by block of ten photos, the share of visits that got that far and the
average seconds each photo was on screen, filterable by photo size and phone or desktop, plus where visits came from and the most
looked-at photos. `/admin/journeys/members/<id>`: one member's trail. All admin only.

**Reading it.** Dozens of visits show a pattern, not proof. At the small photo size many photos are on screen at once, so time on
screen is not attention: filter by size. Photos are in album order, so position and quality go together.

**The privacy notice.** A `How we use your data` page (`/privacy`, linked from the footer) says what is recorded, why, who can see it
and how long it is kept. The join form has a required tick box; the version and date a member accepted it are kept on the member
(`PRIVACY_VERSION` in app/members.py); members who joined before it get a reminder in the banner until they read it. The text is a
draft for the owner to edit, and `PRIVACY_CONTACT` sets the address for data requests. Recording should only be switched on once the
notice is live. The audit (#23, #64) already records member actions, so the notice covers that too.

## 2026-12-02 · A two-sentence privacy notice, and a photos-on-the-home-page choice

**Context.** The first privacy notice (journeys, #89) was longer than the owner wanted and came with a reminder banner and an email address.
The owner also needs to know whether members are happy for photos of them to be used in the featured photos on the home page.

**Decision: the notice.** `/privacy` says one thing in two sentences: we track how albums and photos are viewed, to see what is most popular,
and to see or delete your data, ask a committee member. The wording describes the tracking as how albums and photos are *viewed*, which covers
scroll depth and time on screen without listing each measure. It does not list retention periods or who can see the data, and it carries no
email address (an address on a public page attracts spam; `PRIVACY_CONTACT` still shows one if it is ever set). The reminder banner and its
"OK, I've read it" step are gone; the footer link and the required tick box on the join form stay, and the version and date a member accepted
are still kept on the member. Members who joined before the notice have no accepted-notice date: they are told by hand.

**Decision: the photos choice.** A required drop-down on the join form, *Photos of me on the home page*, with a placeholder that cannot be
submitted and two answers: *Yes, you can use photos of me* and *No, please don't use photos of me. (Group photos may still be used.)*. A drop-down,
not a tick box, because an empty box cannot tell "no" from "did not see it". Either answer is fine; joining needs one. The answer and its date are
kept on the member (`featured_ok`: 1 yes, 0 no, NULL not asked, which counts as unknown and never as yes), recorded in the audit, shown on the
member's admin page, and can be changed on *Your details*, where existing members are asked and may leave it for later.

**What a "no" means in practice.** The featured photos are curated by hand, and the site can only keep out whole photos (the opt-out mark), never one
person from within a photo. A "no" therefore means: do not feature photos of that person, but group photos with everybody may still be used, as the
wording says. The site cannot yet tell which photos a member appears in: only couples' names are typed against groups. Tagging people in photos
(photo_tags exists, with no screen) would let it warn when a photo includes someone who said no.

**Not built yet.** A request form for "remove my account and data" and "remove photos of me" (with a per-photo button), and the member-deletion tool (#19).

## 2026-12-06 · A viewer JPEG for every photo, a 320 px size, and re-processing without re-uploading

**Context.** Sign-up is parked: albums are public, members post their favourite photos to a WhatsApp group, so people must be able to
download or save photos easily (#41). The viewer showed a `1600.webp`, so a long-press "save image" gave an oddly named WebP that
some phones and WhatsApp may not treat as a normal photo, and the web-size files had no useful names. The zoomed-out grid (#82) also
wanted a smaller image.

**Decision.** Each photo gets one more file: a **viewer JPEG**, 1600 px wide (never upscaled), quality 85, progressive, made from the
**original** (not from the WebP), orientation applied, with EXIF and GPS removed (only the colour profile is kept). It is stored in the
photo's own folder as `<album-slug>_<photo-name>.jpg` (the album first, so a name is unique wherever it ends up) with an `attachment`
download header, so the download button saves it under that name while the viewer shows it as an ordinary image. The viewer, the
download button, the photo page and the long-press menu all use it, so one file does all four jobs; the album zips (#41) will contain it
too. A photo without one yet falls back to its largest WebP. No page links an original any more. The grid keeps WebP (smaller, and every
visitor loads dozens): the existing 400, 800 and 1600 px files are untouched and a **320 px WebP** is added for the zoomed-out view. The
blurry preview stays a WebP.

**What it costs.** Measured on 16 real photos from the live originals: the JPEG averages about 437 KB against 304 KB for the largest
WebP (about 44% more), the 320 px file about 25 KB, against originals averaging 11 MB in that sample (5.3 MB across all albums). That
is paid only when a photo is opened in the viewer or downloaded, never for the grid. Storage grows by about 2.8 GB across the 6,034
photos in `albums/all-albums.tsv`.

**How existing photos are done without re-uploading anything big.** `deploy/reprocess_batch.py` reads each photo from the originals on
disk, matches it to the site's row by content (so renamed files are fine), makes only the 320 px WebP and the JPEG (about 0.4 s a photo
on one core, against 1.0 s for the full old pipeline), uploads just those, and updates the row (`variants`, `viewer_name`). The originals
are not read from or written to the Space and the old files are not overwritten, because the new files have new names; an album switches
over when its row is updated, so the live site works throughout. It is safe to re-run (photos with a JPEG are skipped, `--force` redoes
them) and has `--dry-run`. Albums not on the site yet are imported normally with `deploy/import_batch.py`, which now makes the new files
too. Two server commands support it: `flask album-photos` and `flask update-photos`.

**Not decided yet.** Making the originals private (nothing links them now, but their addresses can still be guessed from a thumbnail's);
the whole-album and multi-select zips, the download rate limits, and parking sign-up and hiding likes are separate pieces.

## 2026-12-06 · The re-process script shows what it is doing

**Context.** The first full run of `deploy/reprocess_batch.py` (5,735 photos) had no overall progress or time estimate, sat silently while
it asked the server about each album one at a time, hung for about an hour and a half when the computer went to sleep, and reported 32
failed photos as "on the site but not in the folder".

**Decision.** The script now asks the server about up to four albums at once, with a progress line and an estimate, and prints a table of
what each album has (photos here, on the site, with the JPEG, still to do) before it asks to continue. On a terminal it keeps a live
four-line meter: the current album, all files read with a bar and percent, the speed now and on average, time elapsed and left, bytes
uploaded, and how many files were updated, already done, not on the site, or failed; messages scroll above it. In a log or pipe it prints
one status line every 30 seconds and per album. If no photo finishes for four minutes it stops with a clear message (the network or the
computer sleeping is the usual cause), records the photos that did finish, and says to run the command again; at the end it prints the exact
command to re-run any album that had failures. A dry run now says what it *would* update and counts photos that already have their
JPEG as done. Failed photos are counted as failed, not as missing from the folder.

## 2026-12-07 · Sign-up is parked: public albums, no logins for members, no likes

**Context.** The owner is unsure a sign-up system is wanted at all. Instead, people will post their favourite photos in a WhatsApp group,
for which they must be able to download photos without an account (#41). The albums were already public; the sign-up and login buttons,
the like interface and the Highlights feed were still showing.

**Decision.** Two switches, both **off unless the environment sets them to `1`**, so production needs no setting:
- `MEMBERS_ENABLED` off: there is no `/join`, `/welcome` or `/privacy` (the same plain "not found" as any unknown address, with no "closed"
  message, because the site has not launched); the Log in and Sign Up buttons and the footer privacy link are gone; and only admins can
  log in. A non-admin session is treated as logged out (the user loader refuses it), so members' year-long cookies stop working without
  any clean-up command, and switching the setting back on restores them. `/login` still exists but only sends a code to an admin (anyone
  else gets the usual neutral answer and nothing is sent), and a code or link emailed earlier cannot log a member in. Admins reach `/login`
  by its address.
- `LIKES_ENABLED` off: the hearts, like counts, selection mode, the tile menu, the likes sheet, double-tap to like, and the Highlights and
  Likes menu items are gone for everyone, admins included, and the routes (`/likes`, `/likes/strip`, `/likes/<id>`, `/highlights`,
  `/highlights/photos`) do not exist: no redirects. The admin screens that read the existing likes stay, and no like is deleted.

Downloads need no account: the viewer's download button and the photo page give the viewer JPEG to anyone. The sign-up work (the privacy
notice and tick box, the photos-on-the-home-page choice, journeys, data requests, the member-deletion tool) is paused, not removed.

## 2026-12-08 · Anonymous counts: photo opens and how far down albums people get (#102)

**Context.** Logins are parked, so the journeys tracking (#89, logged-in members only, switched off) sees nobody. The owner wants to know,
anonymously, which photos are opened and how far down an album visitors scroll. No dwell time. Caddy cannot answer this: photo files come
from the Space's CDN and the viewer opens photos without a page request to us.

**Decision.** Aggregate counters only, behind their own switch (`STATS_ENABLED=1`, off by default).
- Stored: `photo_opens(day, photo_id, opens)` and `album_depth(day, album_id, tenth, visits)` (migration 016). A day is a South African
  date. Depth is the furthest photo reached in tenths of the album (10 = the end). No account, address, cookie, visit id or timestamp
  finer than a day, so nothing can link one visit to another. Deleting a photo or album deletes its counts.
- Collected: an album page sends ONE beacon (`static/js/stats.js`) when the visitor leaves or switches away: the furthest photo reached and the
  photos that stayed in the viewer for 0.7 s (a flick past does not count; each photo counts at most once per visit). Depth is sent once per
  page load, so a visitor who switches tabs and scrolls further is under-counted rather than double-counted.
- Who: visitors only. A logged-in member or admin is not counted (and gets no script), or the admin's own browsing would drown the numbers.
- `POST /stats` is exempt from the CSRF check, because visitors have no session and so no token; it adds to totals and nothing else, so a forged
  request is no worse than the same request sent by hand. It is rate limited per address (120 per 10 minutes, in memory, never stored).
- Shown: admin **Counts** screen (7, 30, 90 days or everything): visits, typical depth and how many reached the end per album, and the most
  opened photos. The footer says the counts are kept, and that nothing identifies the visitor.

**Update (same day): unique visitors per day, still no cookie, and no footer notice.** The owner wanted unique counts. A cookie would give
return visits but means a privacy page and an opt-out, so the cookie-free daily hash was chosen: a visitor is a one-way hash of address + browser,
keyed with a secret made from the site's secret key and the date, so it differs every day and cannot be turned back into an address. The hashes
are kept in `seen` only to avoid double counting within the day; the first beacon of a new day deletes all earlier days' rows. So the server does
briefly hold a one-way hash derived from an address: this is the usual cookie-free analytics approach, not "nothing at all", and is described
that way on purpose. What is kept for good is only totals: visitors per day, per album and per photo (migration 017). Because the key changes
daily, the same person on another day counts again, and a phone and a laptop count twice: the screen says "visitor-days" and says so in words.
Return visits are not possible without a cookie. With no cookie and nothing identifying anyone kept, the footer notice was removed.

**Known limits.** Depth is a count of tiles that have been on screen, so a fast drag down the rail counts as reaching the bottom. A visit that
never leaves cleanly (a killed browser) is not counted. Counts cannot say how many different people there were. (Superseded on 2026-12-09:
depth was dropped, see below.)

## 2026-12-09 · Counts: depth dropped, beacons sent at the moment, and "reached the bottom" instead (#102)

**Context.** The first live numbers were wrong in two ways. Depth was a single beacon sent when the page was hidden, once per page load: a
visitor who switched apps early had their depth frozen there (a long scroll of Medals 2026 Intermediate Latin showed 0%), a phone that killed the
page sent nothing (a visit to an album did not show), and nothing arrived while a tab stayed open. Averages of tenths over a handful of visits
said nothing anyway, and the CDN logs are a more reliable source for anything depth-like (see the Space logs entry).

**Decision.**
- Depth in tenths is no longer recorded or shown. The page sends a small beacon at the moment each thing happens, not on leaving: the album
  page opened (`visit`), a photo held in the viewer for 0.7 s (`opened`, each photo once per page load; a photo closed sooner is not counted,
  via `viewer:closing`) and the "That's all N photos" notice coming on screen (`end`; the notice carries `data-album-end`). The notice appears
  only after the last photos have loaded, and counting it when it is on screen, not when it is merely in the page, means a jump to the middle
  does not count while a visitor who lands at the end does.
- No migration: `album_depth` keeps two kinds of row, tenth 0 (a visit) and tenth 10 (reached the bottom). Old rows for tenths 1-9 stay in the
  table and are ignored.
- The per-address limit rises from 120 to 600 beacons per 10 minutes, since opens now arrive one at a time.
- Counts are per page load, so a refresh counts as a new visit. Everything else (visitors only, the daily hash, no cookie) is as before.

## 2026-12-10 · A click log, so a timeline can be drawn (#102)

**Context.** The counter kept only daily totals, which cannot say who did what when. The owner wants a timeline: lanes per visitor, photos
at the moment they were opened, with filters. Nothing recorded before such a log exists can be recovered, so recording starts first and the
screens follow. The Caddy and CDN logs could give times too (Caddy sees album page loads, the CDN sees photo files), but the app's own
beacons are exact, now arrive at the moment of each click, and do not expire after 14 or 30 days.

**Decision.**
- A `clicks` table (migration 019; 018 stays reserved for the parked zips branch, because the migration runner skips any number at or below
  the database's version): one row per beacon event: time (UTC), album, photo (for opens), kind (`visit`, `open`, `end`), the day's visitor
  code and `phone` or `desktop` (from the screen width: under 768 px is a phone).
- The visitor code is the same one-way daily code the totals use (address + browser, keyed by a secret that changes daily), so rows from
  different days cannot be linked and no address or browser string is stored. Lanes are therefore per day.
- Kept 180 days, pruned by the beacon route. The daily totals are untouched and kept as before.
- No notice on the site: the owner decided against one. The trade is accepted knowingly: with rows kept for six months, anyone holding the
  site's secret key can recompute a code from a known address and browser and see what that visitor opened on a given day. The data is
  pseudonymous, not anonymous, and the screens are admin-only.
- Not stored: the flyer `?source=` (owner: not now), scroll position, thumbnails seen, time held open beyond the 0.7 s threshold.

## 2026-12-10 · The Activity screen: charts, top photos, a timeline and a date picker (#102)

**Context.** The Counts screen offered only 7, 30, 90 days or everything, and said "visitor-days", which nobody could be expected to
understand. The owner wanted charts of clicks per album and per photo, the most clicked photos with thumbnails, and a timeline of who
clicked what and when, built on the click log (see the entry above).

**Decision.** A separate admin page, `/admin/activity`, beside Counts (which stays). Four tabs: Albums (two bars per album: times it was
opened, photos opened in it), Photos (one album at a time, its 25 most opened photos or every photo in album order, numbered by place in
the album, because a bar per photo of a 300-photo album is unreadable), Top photos (across albums, thumbnail at the end of each bar) and
Timeline. The first three come from the daily totals and so cover any dates; the timeline comes from the click log and shows one South
African day at a time, one lane per visitor code, a thumbnail where a photo was opened, with clicks that overlap stacked in sub-rows,
filters for album, device and visitor, and a zoom of 1 to 30 px a minute. Visitor numbers ("Visitor 1" is whoever clicked first that day) are
made from the whole day, so filtering does not renumber anyone; a new day starts again, because the code changes daily.
- Both screens take their dates from one helper (`stats.period`): Today, Yesterday, 7, 30, 90 days, everything, or a from/to picker, in
  South African time. Data is stored per day, so a day is the smallest unit; hourly totals were left for later (they would need a new table).
- "Visitor-days" became "visitors", counted once per day, with a plain sentence saying the same person on two days counts twice.
- Drawn on the server with plain HTML and CSS: no chart library and no JavaScript.

**Update (same day, after first use): a window you can zoom, hover previews, and times to the minute.** At 30 px a minute a browsing session of
a few minutes was a few pixels wide.
- The timeline now shows a window, not a day: a start and an end time to the minute, ten minutes from the first matching click unless asked
  otherwise (at most six hours, never past midnight), with earlier/later links that move it by its own length. Only visitors who clicked in the
  window get a lane. The zoom is a slider from 50 to 1,000 px a minute in steps of 50 (the default, 150, makes ten minutes about a screen
  wide) and a Fit to screen button.
- The slider is live without any layout code in the browser: the form asks the server for the page again (htmx, already on every page) and
  swaps in the new timeline, so the server keeps being the only place the layout is worked out and tested. Moving the day is an ordinary
  page load, because the album and visitor choices depend on the day.
- A photo's thumbnail (timeline and the Top photos bars) shows the 800 px version in a floating preview while the pointer is over it
  (`static/js/activity.js`); touch screens are left alone. A colour key explains the photo, the blue dot (an album page loaded, so a refresh is a
  second dot) and the gold dot (the end reached).
- The charts take times too: a from/to date with optional times to the minute. With a time of day they read the click log (which only begins
  when it was deployed, and the screen says when); with dates alone they use the daily totals, which go back further.
- Not done: the timeline is still one day at a time, and the time boxes show 12 or 24 hour clock as the browser decides.

**Not done.** Hourly totals; building the timeline from the Caddy and CDN logs (the app's own click log replaced the need).

## 2026-12-10 · Link previews, and the way back to the albums stays in reach

**Context.** Pasting the site into WhatsApp showed only the bare domain: no title, no picture. Members will post album links in WhatsApp groups
and the owner will post the front page at O-Week. And on a long album the only way back to the albums list was to scroll to the top.

**Decision.**
- Every page's head now carries Open Graph and Twitter-card tags (`base.html`): the site name, a description ("Join us at O-Week!", the
  owner's wording) and the picture. The default picture is the hero as `app/static/img/og-home.jpg` (1148 x 600, 157 KB): a JPEG, because
  WhatsApp is unreliable with WebP, and under the size WhatsApp is said to skip. Addresses are absolute and follow Caddy's https (ProxyFix).
- An album passes its title and its cover photo (the chosen one, else the first) as the viewer JPEG; a photo page passes its caption and its own
  viewer JPEG, replacing the tags it carried itself. An album's description line ("Photos from the UCT Ballroom and Latin Dancing Society") is
  placeholder copy for the owner to change. Viewer JPEGs are about 1600 px wide and may be larger than WhatsApp likes; if a preview picture
  is missing in WhatsApp, the fix is a small purpose-made preview image, not a different tag.
- WhatsApp keeps a link's preview for a long time: to test a change, paste the address with a made-up ending such as `/?x=2`.
- The "Albums" pill on an album page now floats (a sticky position, just below the sticky site header, whose height `rail.js` measures), rather
  than a back-to-top button: it goes where people want to go in one tap. It only takes the width of the pill, so no photo is covered, and the
  viewer opens above it. Photo pages are short and keep their back link in place.

## 2026-12-11 · Google Sheets from the site, for a sign-up form (first step: the connection)

**Context.** The society takes sign-ups in a Google Form and a sheet. The owner wants a form on the site, so the partner field can search
the members' names (a Google Form cannot do that). The sheet stays what the committee works in. Sign-up on the site is otherwise parked.

**Decision (first step only).**
- `app/sheets.py` talks to the Sheets REST API (v4) through google-auth's authorised session (new dependencies: `google-auth`, `requests`),
  with a service-account key: list a sheet's tabs, read a range, append a row. Values are written RAW, so a name that starts with `=` or `+`
  stays text. Errors become one short message (status and Google's reason) that never holds the key.
- The key file is a secret and lives outside the repository (`GOOGLE_SHEETS_KEY_FILE`, mode 600, for example under
  `~/.config/uctballroom/`; on the server beside the `.env`); the sheet is `GOOGLE_SHEET_ID`. `.gitignore` has a second guard. The service
  account is shared on the sheet as an Editor and has no other access.
- Two commands try it: `flask sheets-check` only reads (the sheet's name, its tabs, the first row); `flask sheets-test-row` says what it
  would add and, with `--write`, appends one labelled test row. Neither prints anything from the key.
- Planned, not built: the form (name and level), saved to our database first and then appended to the sheet, so a Google outage loses nothing;
  a switch (`SIGNUP_FORM_ENABLED`) to turn it off; the honeypot, minimum fill time and rate limit the site already has, and no captcha at
  launch (add Altcha or Turnstile if spam appears); partner names offered by a search box, not a full list, so the membership is not
  published to anyone who opens the form.
- The key that was first downloaded passed through a chat session, so it is to be rotated (new key, delete the old) after the smoke test.

## 2026-12-11 · The medal sign-up form (a test version), writing straight to the Google Sheet

**Context.** The society's sign-ups are a Google Form and a sheet. The owner wants a form on the site (a later version will offer partners from
a search of the members' names, which a Google Form cannot do). This first version takes a name and a level. See the entry above for the
Sheets connection.

**Decision.**
- `app/signup.py`: `/test/medals/signup`, headed "Medal Test Signup Test". A name (tidied, 1 to 100 characters, no control characters) and a
  level (one of the site's eight, saved as the wording shown, such as "Pre-bronze"). Each sign-up is appended as `[name, level]` to the
  FIRST tab of the sheet as plain text (RAW), after writing the header `Name`, `Level` if the sheet is empty. The tab and the header check
  are looked up once and remembered; a failed write forgets them, so a renamed tab recovers on the next try.
- The sheet is the only record. The owner chose this over saving to our database first, to avoid keeping the same data twice, and will
  revisit it. The consequence is accepted: a sign-up that cannot be written is lost unless the person tries again, so it is NOT thanked:
  they see "Sorry, we couldn't save that. Please try again in a minute", with what they typed kept, and the failure is logged without their
  name or level. Two sign-ups racing on an empty sheet could both write the header; it is not worth a lock at this size.
- Switched off unless `SIGNUP_FORM_ENABLED=1`; while off, the address (and its thank-you page) answer "not found" like any unknown address.
- Against bots, no outside service and no captcha at launch (add Altcha or Turnstile if spam appears): a hidden field only a bot fills, a signed
  timestamp (too fast or too old is turned away; the join form's settings), and 60 sign-ups an hour per address (a society room shares one).
- Outside the CSRF check, like the anonymous counter: a visitor has no session, so none is made and no cookie is set; the signed form token
  ties a post to a form we served, and a forged post can only add a row from the visitor's own address.
- After a good post the form redirects to a thank-you page (`?thanks=1`), so a refresh does not submit twice.
- On the server (not done by deploys): the key file goes at `/srv/uctballroom/google-sheets-key.json`, owned by `uctballroom`, mode 600; the
  server's `.env` gets `GOOGLE_SHEETS_KEY_FILE`, `GOOGLE_SHEET_ID` and `SIGNUP_FORM_ENABLED=1`; then `systemctl restart uctballroom`.

## 2026-12-08 · Space CDN access logs, as a second, rough source (script only)

**Context.** The anonymous counter in the app (#102) is the main way to see which photos are opened and how far down albums people scroll.
DigitalOcean can also write the Space's CDN requests to a bucket, which shows the same things from the outside.

**Decision.** `deploy/space_logs.py` (`status`, `enable`, `disable`, `report`) switches the logs on and summarises them; nothing in the app
changes. It needs a full-access Spaces key, passed as `SPACES_ADMIN_KEY` / `SPACES_ADMIN_SECRET` for that one command and never put in `.env`.
The logs hold visitor addresses, so `enable --expire-days N` sets the log files to delete themselves, and `report` masks addresses to the first
three parts in memory and prints none. It reports opens per viewer JPEG (a little high: the viewer preloads neighbours, and the download button
fetches the same file) and, per album, the distinct thumbnails a visit loaded (a rough measure of how far down they scrolled, since thumbnails
load as they near the screen). Written from DigitalOcean's description of the CloudFront log format and tested on sample lines only: the first
real log files may need the parser adjusted.

## 2026-12-13 · Nothing is pruned

**Context.** Events (the audit and browsing records) were deleted after 90 and 180 days, and the click log after 180. The owner has very low
traffic and does not want any history lost.

**Decision.** `events` and `clicks` are never deleted: the daily self-prune, `flask prune-events`, the `events_pruned_on` setting and the
click-log delete are removed. This supersedes the retention periods in the entries above. Unchanged: the one-way visitor hashes in `seen` are
still dropped each day, and sessions end on logout; those are privacy, not retention. The trade is accepted: the click log's daily codes can be
recomputed from a known address and browser by anyone holding the site's secret key, and that now holds for all of its history. The privacy
wording, still a draft, must not promise a period.

## 2026-12-13 · The audit table is `actions`

**Context.** The audit table was called `events`, which the competition work needs for the events of a day ("Beginner Ballroom", "Beginner
Medal Test 5").

**Decision.** Table `events` is now `actions` (one row per thing someone did) and its `action` column is `type`, a code from
`ACTION_TYPES` (was `ACTIONS`). `record_event` is `record_action`. The audit screen's filter is `?type=`, and the journal line's key is
`"type"` (so `journalctl -u uctballroom | grep '"type"'`). Migration 020 renames in place and keeps every row. Unchanged: the screen is
still called Audit, and the logger name `app.audit.event`.

## 2026-12-13 · Programmes (medal tests now, competitions later): ordinary tables and an audit

**Context.** The medal test needs entries (members signed up at a level), partners named by the entrants (a name or an entry, several for a
lead), partnerships between entries that name each other, and a way to place couples in the events of the day. The same shape serves competitions and intervarsity later. An event-sourced version (an append-only log, state calculated by replaying it,
a Google Sheet written from it) was built and parked on the branch `parked-medal-event-sourcing`: most of its code served the sheet and hand
edits, and every question about the whole competition needed a read model.

**Decision.** The thing that holds a day's events is a **programme** (not "competition": the first use is medal tests, which are not one).
Ordinary tables (migration 021), all prefixed `programme_` except the first: `programmes`, `programme_events` (what happens on the day:
"Beginner Ballroom", "Beginner Medal Test 5"; an optional time), `programme_entries`, `programme_namings`, `programme_link_dismissals`,
`programme_partnerships` (a pair, entry_a < entry_b), `programme_event_entries` (a couple entered in an event, with who is evaluated: both, or
one while the other is unevaluated) and `programme_event_dancers` (one row per dancer per event, so the database refuses a
dancer in one event with two partners; a dancer can dance other events with other partners). A medal test event happens to have one couple on
the floor; nothing enforces that.
- Partnership status is derived, not stored: Mutual (both named each other), One-way (one did), Ended (nobody names the other, or one
  withdrew). A partnership is not a couple: a couple is only ever a pair entered in an event.
- Every command (app/programme/commands.py) changes the rows and records an audit action (`programme.*`, in `actions`, never deleted) in the same
  transaction, so the two cannot disagree; a refused command rolls back. Hand edits to the tables in a database browser are not audited.
- Matching is unchanged from the parked version: an identifier (student number, email, phone) that matches exactly one entry links alone;
  names and near names are only suggestions a person decides.
- Confirmed is a state and Approve the only action; nobody ever "confirms". A couple is **Confirmed** when it is in an event, which happens
  one of two ways. **Automatic**: two entries name each other at the same level and neither is in an event yet, so the app makes a medal-test
  event ("Beginner Medal Test 3", the next free number for the level) with both evaluated; it takes that event away again if they stop naming
  each other, change level or one withdraws. **Approved**: anything else a person has to decide is a **request**: a pair who named each other
  at different levels or when one is already in an event (both evaluated by default), or someone naming a person who is open to requests
  (`available`) and has not named back (the one who asked is evaluated). A coordinator approves it, choosing who is evaluated, or declines a
  one-way request, which takes the asker's name back. The app never undoes an approval. Level plays no part in who is evaluated: the person
  who enters and asks for a partner is evaluated, the other is unevaluated. The audit says which way a couple was made (`couple_confirmed` by
  the app, `couple_approved` by a person). Entry statuses: Looking (nobody named), Pending (named, nothing settled), Confirmed (in an event),
  Withdrawn. Competitions will have events made first and people signing up, and may need approval; medal tests may too, because of levels.
  The flow is drawn in docs/programme-flow.puml.
- The Google Sheet is not used for entries. The coordinator works at /admin/medals (the queue), /admin/medals/entries and /admin/medals/events
  (an Edit drawer for each) and can download CSV of entries and events.
  The earlier public test form (/test/medals/signup) still writes to its sheet and is unrelated.
- Not built (later): entrants entering themselves, role logins for the chair and the coordinator, level filtering and the intervarsity rules
  (the rules hook is `app/programme/rules.py`), and any scheduling logic on top of the optional time.
