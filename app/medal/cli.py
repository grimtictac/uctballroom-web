"""A command for trying the medal tests locally: seed fake members, entries, partnerships and events through the same commands the screen
uses, so the audit looks real."""
import click
from flask.cli import with_appcontext

from ..db import get_db
from . import commands as cmd
from . import queries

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


@click.command("seed-medal-test")
@click.option("--reset", is_flag=True, help="First remove the competition's events and entries and the fake members (emails ending @seed.invalid); real members stay.")
@with_appcontext
def seed_medal_test_cmd(reset):
    """Make 24 fake members, enter 23 of them with partners, and put the couples in events. Leads dance with several followers: a beginner
    lead with three (three beginner events), an intermediate lead with three (two intermediate events and a beginner follower he supports in a
    beginner event), a bronze lead with two; a follower named by two leads; names typed before the person was entered (two are linked by
    identifier when they are, one is only a near name for someone to decide); and people still looking. Refuses if the competition already has
    entries (use --reset)."""
    conn = get_db()
    comp = queries.competition(conn)
    if reset:
        conn.execute("DELETE FROM competitions WHERE id = ?", (comp["id"],))
        conn.execute("DELETE FROM users WHERE email LIKE '%@seed.invalid'")
        conn.commit()
        comp = queries.competition(conn)
        click.echo("Removed the competition's events and entries and the fake members. (The audit keeps its record.)")
    if conn.execute("SELECT 1 FROM entries WHERE competition_id = ?", (comp["id"],)).fetchone():
        raise click.ClickException(f"The competition '{comp['slug']}' already has entries: refusing to seed it twice (--reset starts again).")
    cid = comp["id"]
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
