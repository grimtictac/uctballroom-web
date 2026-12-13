"""A command for trying the medal tests locally: seed fake members, entries, partnerships and events through the same commands the screen
uses, so the audit looks real."""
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




EVENTS = [("Beginner Medal Test 1", "beginner"), ("Beginner Medal Test 2", "beginner"), ("Beginner Medal Test 3", "beginner"),
          ("Intermediate Medal Test 1", "intermediate"), ("Intermediate Medal Test 2", "intermediate"), ("Bronze Medal Test 1", "bronze"),
          ("Bronze Medal Test 2", "bronze"), ("Silver Medal Test 1", "silver"), ("Gold Medal Test 1", "gold")]


def default_people_file():
    return Path(current_app.config.get("SEED_PEOPLE_FILE") or Path(current_app.root_path).parent / "data" / "seed-people.txt")


def read_people(path):
    """The people in a local list (not in the repository): one per line, `name`, `level`, `role` and optionally the `partner` as that person typed it,
    separated by a tab or two or more spaces. Returns [(name, level slug, role slug, partner text)]."""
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


def seed_people(conn, cid, people):
    """Make a member for each person, enter them at their level, and record each partner as typed. This is test data, so a typed name that
    fits exactly one entered person is linked straight away (linked_by 'seed'); one that fits several (two Sarahs) waits in the queue for
    someone to decide. Returns the member emails."""
    taken, emails = set(), []
    for i, (name, level, role, partner) in enumerate(people):
        email = example_email(name, taken)
        emails.append(email)
        uid = conn.execute("INSERT INTO users (email, full_name, phone, student_number, level, role) VALUES (?, ?, ?, ?, ?, ?)",
                           (email, name, f"082 555 {1000 + i:04d}", f"SEED{chr(65 + i % 26)}{chr(65 + i // 26)}{i:03d}", level, role)).lastrowid
        cmd.create_entry(conn, None, cid, uid, level)
    for (name, _, _, partner), email in zip(people, emails):
        if partner:
            entry = conn.execute("SELECT e.id FROM entries e JOIN users u ON u.id = e.user_id WHERE u.email = ?", (email,)).fetchone()["id"]
            cmd.name_partner(conn, None, entry, text=partner)
    users, live = queries.users_by_id(conn), queries.entries(conn, cid, live_only=True)
    by_id, dismissed = {e["id"]: e for e in live}, queries.dismissed(conn, cid)
    for naming in queries.unresolved_namings(conn, cid):
        fits = matching.candidates(naming, by_id.get(naming["entry_id"]), live, users, dismissed)
        if len(fits) == 1:
            cmd.link_partner(conn, None, naming["id"], fits[0].entry_id, by="seed", evidence="test data")
    return emails


@click.command("seed-medal-test")
@click.option("--people", "people_file", type=click.Path(dir_okay=False), help="A list of people to seed instead of the fake ones (default: data/seed-people.txt, if it exists).")
@click.option("--reset", is_flag=True, help="First remove the competition's events and entries and the fake members (emails ending @seed.invalid); real members stay.")
@with_appcontext
def seed_medal_test_cmd(reset, people_file):
    """Make 24 fake members, enter 23 of them with partners, and put the couples in events. Leads dance with several followers: a beginner
    lead with three (three beginner events), an intermediate lead with three (two intermediate events and a beginner follower he supports in a
    beginner event), a bronze lead with two; a follower named by two leads; names typed before the person was entered (two are linked by
    identifier when they are, one is only a near name for someone to decide); and people still looking. Refuses if the competition already has
    entries (use --reset).

    With a people list (data/seed-people.txt, or --people FILE) it instead enters those people at their levels with the partner each one typed
    (linked when the name fits one person), and makes no events or couples."""
    conn = get_db()
    comp = queries.competition(conn)
    path = Path(people_file) if people_file else default_people_file()
    people = read_people(path) if people_file or path.exists() else None
    if reset:
        conn.execute("DELETE FROM competitions WHERE id = ?", (comp["id"],))
        conn.execute("DELETE FROM users WHERE email LIKE '%@seed.invalid'")
        if people:
            taken = set()
            for name, *_ in people:
                conn.execute("DELETE FROM users WHERE email = ?", (example_email(name, taken),))
        conn.commit()
        comp = queries.competition(conn)
        click.echo("Removed the competition's events and entries and the fake members. (The audit keeps its record.)")
    if conn.execute("SELECT 1 FROM entries WHERE competition_id = ?", (comp["id"],)).fetchone():
        raise click.ClickException(f"The competition '{comp['slug']}' already has entries: refusing to seed it twice (--reset starts again).")
    cid = comp["id"]
    if people:
        seed_people(conn, cid, people)
        conn.commit()
        typed = sum(1 for p in people if p[3])
        linked = conn.execute("SELECT COUNT(*) FROM namings WHERE target_entry_id IS NOT NULL").fetchone()[0]
        click.echo(f"Seeded {len(people)} members and entries from {path} ({typed} with a partner, {linked} linked, the rest waiting in the queue). Open /admin/medals/entries.")
        return
    users = seed_users(conn, 24)
    ident = {i: conn.execute("SELECT student_number, phone FROM users WHERE id = ?", (uid,)).fetchone() for i, uid in enumerate(users)}
    event = {name: cmd.create_event(conn, None, cid, name, level) for name, level in EVENTS}
    entry = {i: cmd.create_entry(conn, None, cid, users[i]) for i in range(20)}  # positions 20 to 23 are entered later (or never)

    def partnership(a, b):
        return next(p["id"] for p in queries.partnerships(conn, cid) if {p["a"], p["b"]} == {entry[a], entry[b]})

    def names(lead, follow, back=False, event_name=None):
        cmd.name_partner(conn, None, entry[lead], target=entry[follow])
        if back:  # the follower names the lead too: confirmed
            cmd.name_partner(conn, None, entry[follow], target=entry[lead])
        if event_name:
            cmd.enter_event(conn, None, event[event_name], partnership(lead, follow))

    names(0, 1, True, "Beginner Medal Test 1")    # a beginner lead with three beginner followers, one event each
    names(0, 11, True, "Beginner Medal Test 2")
    names(0, 13, event_name="Beginner Medal Test 3")  # 13 is also named by lead 12, who has not entered a couple anywhere
    names(2, 3, True, "Intermediate Medal Test 1")  # an intermediate lead: two intermediate events ...
    names(2, 17, True, "Intermediate Medal Test 2")
    names(2, 15, event_name="Beginner Medal Test 1")  # ... and a beginner follower, whom he supports (so she is the one tested)
    names(4, 5, True, "Bronze Medal Test 1")  # a bronze lead with a bronze follower and a silver follower (he is the one tested)
    names(4, 19, event_name="Bronze Medal Test 2")
    names(6, 7, True, "Silver Medal Test 1")
    names(8, 9, True, "Gold Medal Test 1")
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
    click.echo(f"Seeded 24 members, {len(entry)} entries and {len(event)} events. Open /admin/medals.")
