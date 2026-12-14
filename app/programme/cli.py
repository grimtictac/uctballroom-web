"""A command for trying the medal tests locally: seed fake members and entries through the same commands the screen uses, so the audit looks
real. Pairs who name each other at the same level get their events from the app, as they would for real."""
import os
import re
import unicodedata
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext

from ..db import get_db
from ..members import LEVELS, ROLES
from . import commands as cmd
from . import matching, queries

NAMES = ["Ayesha Khan", "Liam O'Connor", "Thandiwe Nkosi", "Pieter van der Merwe", "Zoë Fourie", "Sipho Mokoena", "Naledi Dlamini", "Jason Pillay",
         "Megan Botha", "Kagiso Molefe", "Anele Zulu", "Ruben Adams", "Chloe Naidoo", "Tshepo Mahlangu", "Hannah Cohen", "Mpho Sithole",
         "Isabella Rossi", "Lwazi Ndlovu", "Fatima Patel", "Daniel Smit", "Zandile Mthembu", "Thabo Khumalo", "Sipho Mokonea", "Grace Williams"]
# Levels by position; leads are at even positions and followers at odd ones, and it is the leads who dance with several followers. Position 20
# (a gold lead) is left unentered to show the "Enter a member" list.
LEVELS_BY_POSITION = ["beginner", "beginner", "intermediate", "intermediate", "bronze", "bronze", "silver", "silver", "gold", "gold", "intermediate",
                      "beginner", "beginner", "beginner", "intermediate", "beginner", "bronze", "intermediate", "silver", "silver", "gold", "novice",
                      "novice", "beginner"]


def seed_users(conn, count):
    """Fake members (emails end in @seed.invalid) with phones and student numbers, alternating lead and follow. Returns their ids in order."""
    ids = []
    for i in range(count):
        student = f"SEED{chr(65 + i % 26)}{chr(65 + i // 26)}{i:03d}" if i % 3 else None
        ids.append(conn.execute(
            "INSERT INTO users (email, full_name, phone, student_number, level, role) VALUES (?, ?, ?, ?, ?, ?)",
            (f"seed{i}@seed.invalid", NAMES[i % len(NAMES)], f"082 555 {1000 + i:04d}", student, LEVELS_BY_POSITION[i % len(LEVELS_BY_POSITION)],
             "lead" if i % 2 == 0 else "follow")).lastrowid)
    return ids




DEV_ADMIN_EMAIL = "admin@example.com"


def make_dev_admin(conn):
    """The local super admin: the member admin@example.com, made if they are not there. Refused on a production server."""
    if os.environ.get("APP_ENV") == "production":
        raise click.ClickException("--admin makes a known login for local testing, so it is refused when APP_ENV=production.")
    row = conn.execute("SELECT id FROM users WHERE email = ?", (DEV_ADMIN_EMAIL,)).fetchone()
    uid = row["id"] if row else conn.execute(
        "INSERT INTO users (email, full_name, level, role, email_verified_at) VALUES (?, 'Admin', 'bronze', 'lead', datetime('now'))",
        (DEV_ADMIN_EMAIL,)).lastrowid
    conn.execute("UPDATE users SET admin = CASE WHEN id = ? THEN 'super' WHEN admin = 'super' THEN NULL ELSE admin END WHERE id = ? OR admin = 'super'",
                 (uid, uid))
    return uid


def default_people_file():
    return Path(current_app.config.get("SEED_PEOPLE_FILE") or Path(current_app.root_path).parent / "data" / "seed-people.txt")


def read_people(path):
    """The people in a local list (not in the repository): one per line, `name`, `level`, `role` and optionally the `partner` as that person typed it,
    separated by a tab or two or more spaces. The partner may be several, separated by commas (see `parse_partners`). Returns [(name, level slug, role slug, partner text)]."""
    levels = {label.lower(): slug for slug, label in LEVELS} | {slug: slug for slug, _ in LEVELS}
    roles = {label.lower(): slug for slug, label in ROLES}
    people = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        fields = [f.strip() for f in re.split(r"\t+| {2,}", line.strip())]
        if len(fields) < 3 or fields[1].lower() not in levels or fields[2].lower() not in roles:
            raise click.ClickException(f"{path}, line {number}: expected name, level, role and optionally a partner, got {line.strip()!r}.")
        people.append((fields[0], levels[fields[1].lower()], roles[fields[2].lower()], fields[3] if len(fields) > 3 else ""))
    return people


def example_email(name, taken):
    """firstname.initial@example.com ('Sarah D' gives sarah.d@example.com), without accents; a number is added if it is already taken."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9.-]+", ".", plain).strip(".") or "member"
    email, n = f"{base}@example.com", 2
    while email in taken:
        email, n = f"{base}{n}@example.com", n + 1
    taken.add(email)
    return email


def parse_partners(raw):
    """The partners in a list's last column: names separated by commas, each with an optional mark. Returns [(name, mark)].
      Name    typed as that person's partner, left for the app to match (an event if they name each other at one level)
      Name*   the couple that was tested: both name each other first, so it is the event even if others also named them
      Name!   approved afterwards by an organiser with only Name evaluated (the other supports), whatever the levels"""
    out = []
    for item in (x.strip() for x in raw.split(",")):
        if item:
            out.append((item.rstrip("*!").strip(), item[-1] if item[-1] in "*!" else ""))
    return out


def seed_people(conn, cid, people):
    """Make a member for each person, enter them at their level, and record each partner as typed. This is test data, so a typed name that
    fits exactly one entered person is linked straight away (linked_by 'seed'); one that fits several (two Sarahs) waits in the queue for
    someone to decide. Marked partners (`*`, `!`: see parse_partners) are made through the same commands, in this order: the `*` couples
    first, then everyone's typed partners, then the `!` approvals. Returns the member emails."""
    taken, emails, entry_ids = set(), [], []
    for i, (name, level, role, partner) in enumerate(people):
        email = example_email(name, taken)
        emails.append(email)
        uid = conn.execute("INSERT INTO users (email, full_name, phone, student_number, level, role) VALUES (?, ?, ?, ?, ?, ?)",
                           (email, name, f"082 555 {1000 + i:04d}", f"SEED{chr(65 + i % 26)}{chr(65 + i // 26)}{i:03d}", level, role)).lastrowid
        entry_ids.append(cmd.create_entry(conn, None, cid, uid, level))
    parsed = [parse_partners(p[3]) for p in people]
    by_name = {}
    for p, eid in zip(people, entry_ids):
        by_name.setdefault(p[0].casefold(), []).append(eid)

    def marked(text):  # a marked partner is found by their exact name, and must be one person
        ids = by_name.get(text.casefold(), [])
        if len(ids) != 1:
            raise click.ClickException(f"A marked partner must be the exact name of one person in the list, got {text!r}.")
        return ids[0]

    def name_both(a, b):
        for x, y in ((a, b), (b, a)):
            if not conn.execute("SELECT 1 FROM programme_namings WHERE entry_id = ? AND target_entry_id = ?", (x, y)).fetchone():
                cmd.name_partner(conn, None, x, target=y)

    for eid, items in zip(entry_ids, parsed):  # the tested couples first, so they are the events
        for text, mark in items:
            if mark == "*":
                name_both(eid, marked(text))
    for eid, items in zip(entry_ids, parsed):
        for text, mark in items:
            if not mark:
                cmd.name_partner(conn, None, eid, text=text)
    users, live = queries.users_by_id(conn), queries.entries(conn, cid, live_only=True)
    by_id, dismissed = {e["id"]: e for e in live}, queries.dismissed(conn, cid)
    for naming in queries.unresolved_namings(conn, cid):
        fits = matching.candidates(naming, by_id.get(naming["entry_id"]), live, users, dismissed)
        if len(fits) == 1:
            cmd.link_partner(conn, None, naming["id"], fits[0].entry_id, by="seed", evidence="test data")
    for eid, items in zip(entry_ids, parsed):  # then the approvals: only the marked partner is evaluated
        for text, mark in items:
            if mark == "!":
                other = marked(text)
                name_both(eid, other)
                pid = cmd.ensure_partnership(conn, cid, eid, other)
                if not conn.execute("SELECT 1 FROM programme_event_entries WHERE partnership_id = ?", (pid,)).fetchone():
                    cmd.enter_couple(conn, None, pid, "a" if other < eid else "b")
    return emails


def seed_requests(conn, cid):
    """Make a few requests, so the Requests list has something in it. People are chosen by what they are (nobody is named here), and it is leads
    who dance more than once: a lead already in an event is opened to requests and asked for by two followers who were looking; a looking lead
    and a looking follower at different levels name each other; and one more looking follower names another lead who is already in an event, who
    names her back. Returns how many requests there are."""
    parts = queries.partnerships(conn, cid)
    users = queries.users_by_id(conn)
    role = lambda e: users[e["user_id"]]["role"] if e["user_id"] in users else ""
    by_id = {e["id"]: e for e in queries.entries(conn, cid, live_only=True)}
    in_event = [by_id[e] for p in parts if p["couples"] for e in (p["a"], p["b"]) if e in by_id]
    leads_in_event = [e for e in in_event if role(e) == "lead"]
    involved = {p["a"] for p in parts} | {p["b"] for p in parts}
    asking = {r[0] for r in conn.execute("SELECT entry_id FROM programme_namings")}
    looking = [e for e in by_id.values() if e["id"] not in involved and e["id"] not in asking and e not in in_event]
    follows = [e for e in looking if role(e) == "follow"]
    leads = [e for e in looking if role(e) == "lead"]
    if leads_in_event:
        opener = leads_in_event[0]
        cmd.set_available(conn, None, opener["id"], True)
        for asker in follows[:2]:  # two followers asking for the same lead: one-way requests, the asker is evaluated
            cmd.name_partner(conn, None, asker["id"], target=opener["id"])
        follows = follows[2:]
    pair = next(((lead, f) for lead in leads for f in follows if lead["level"] != f["level"]), None)
    if pair:  # different levels, named each other
        for x, y in (pair, pair[::-1]):
            cmd.name_partner(conn, None, x["id"], target=y["id"])
        follows = [f for f in follows if f["id"] != pair[1]["id"]]
    if follows and len(leads_in_event) > 1:  # one is already in an event
        other = leads_in_event[1]
        cmd.name_partner(conn, None, follows[0]["id"], target=other["id"])
        cmd.name_partner(conn, None, other["id"], target=follows[0]["id"])
    return len(queries.requests(conn, cid))


@click.command("seed-medal-test")
@click.option("--people", "people_file", type=click.Path(dir_okay=False), help="A list of people to seed instead of the fake ones (default: data/seed-people.txt, if it exists).")
@click.option("--admin", "dev_admin", is_flag=True, help="Also make admin@example.com the super admin (made if missing). Local testing only: refused when APP_ENV=production.")
@click.option("--reset", is_flag=True, help="First remove the programme's events and entries and the fake members (emails ending @seed.invalid); real members stay.")
@with_appcontext
def seed_medal_test_cmd(reset, people_file, dev_admin):
    """Make 24 fake members and enter 23 of them with partners; the pairs who name each other at one level get events by themselves. Leads dance with several followers: a beginner
    lead with three (three beginner events), an intermediate lead with three (two intermediate events and a beginner follower he supports in a
    beginner event), a bronze lead with two; a follower named by two leads; names typed before the person was entered (two are linked by
    identifier when they are, one is only a near name for someone to decide); and people still looking. Refuses if the programme already has
    entries (use --reset).

    With a people list (data/seed-people.txt, or --people FILE) it instead enters those people at their levels with the partner each one typed
    (linked when the name fits one person), and makes no events or couples."""
    conn = get_db()
    if dev_admin:
        make_dev_admin(conn)
        conn.commit()
        click.echo(f"{DEV_ADMIN_EMAIL} is the super admin.")
    comp = queries.programme(conn)
    path = Path(people_file) if people_file else default_people_file()
    people = read_people(path) if people_file or path.exists() else None
    if reset:
        conn.execute("DELETE FROM programmes WHERE id = ?", (comp["id"],))
        conn.execute("DELETE FROM users WHERE email LIKE '%@seed.invalid'")
        if people:
            taken = set()
            for name, *_ in people:
                conn.execute("DELETE FROM users WHERE email = ?", (example_email(name, taken),))
        conn.commit()
        comp = queries.programme(conn)
        click.echo("Removed the programme's events and entries and the fake members. (The audit keeps its record.)")
    if conn.execute("SELECT 1 FROM programme_entries WHERE programme_id = ?", (comp["id"],)).fetchone():
        raise click.ClickException(f"The programme '{comp['slug']}' already has entries: refusing to seed it twice (--reset starts again).")
    cid = comp["id"]
    if people:
        seed_people(conn, cid, people)
        requests = seed_requests(conn, cid)
        conn.commit()
        typed = sum(1 for p in people if p[3])
        linked = conn.execute("SELECT COUNT(*) FROM programme_namings WHERE target_entry_id IS NOT NULL AND linked_by = 'seed'").fetchone()[0]
        click.echo(f"Seeded {len(people)} members and entries from {path} ({typed} with a partner, {linked} linked, the rest waiting in the queue) and {requests} requests. Open /admin/medals/entries.")
        return
    users = seed_users(conn, 24)
    ident = {i: conn.execute("SELECT student_number, phone FROM users WHERE id = ?", (uid,)).fetchone() for i, uid in enumerate(users)}
    entry = {i: cmd.create_entry(conn, None, cid, users[i]) for i in range(20)}  # positions 20 to 23 are entered later (or never)

    def names(lead, follow, back=False):
        cmd.name_partner(conn, None, entry[lead], target=entry[follow])
        if back:  # the follower names the lead too: at the same level that makes their event
            cmd.name_partner(conn, None, entry[follow], target=entry[lead])

    names(0, 1, True)    # a beginner lead with three beginner followers: two name him back, so two events
    names(0, 11, True)
    names(0, 13)         # 13 is also named by lead 12
    names(2, 3, True)    # an intermediate lead: two intermediate pairs ...
    names(2, 17, True)
    names(2, 15)         # ... and a beginner follower who has not named him back
    names(4, 5, True)    # a bronze lead with a bronze follower, and a silver follower who has not named him back
    names(4, 19)
    names(6, 7, True)
    names(8, 9, True)
    names(12, 13)
    cmd.set_available(conn, None, entry[0], True)
    cmd.set_available(conn, None, entry[2], True)
    # Typed names for followers who are not entered yet: two have an identifier (linked when they are entered), one has only a name
    cmd.name_partner(conn, None, entry[10], text="Grace", identifier=ident[23]["student_number"] or ident[23]["phone"])
    cmd.name_partner(conn, None, entry[12], text="Thabo K", identifier=ident[21]["phone"])
    cmd.name_partner(conn, None, entry[14], text="Sipho Mokoena")  # two entered people are alike: a suggestion for a person to decide
    conn.commit()
    for i in (21, 23, 22):  # now they are entered: the identifiers match, so the first two typed names are linked
        entry[i] = cmd.create_entry(conn, None, cid, users[i])
    conn.commit()
    events = conn.execute("SELECT COUNT(*) FROM programme_events").fetchone()[0]
    click.echo(f"Seeded 24 members, {len(entry)} entries and {events} events (made by the app from the pairs). Open /admin/medals.")
