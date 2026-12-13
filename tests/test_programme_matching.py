"""Tidying identifiers and names, and finding who a typed partner probably is (app/medal/matching.py, rules.py)."""
import pytest

from app.programme import matching as m
from app.programme import rules


@pytest.mark.parametrize("typed, expected", [
    ("abcdef123", ("student", "ABCDEF123")), (" ABCDEF123 ", ("student", "ABCDEF123")),
    ("Jon.Smith@Mail.Example", ("email", "jon.smith@mail.example")),
    ("082 123 4567", ("phone", "0821234567")), ("082-123-4567", ("phone", "0821234567")), ("+27 82 123 4567", ("phone", "0821234567")),
    ("0027821234567", ("phone", "0821234567")), ("27821234567", ("phone", "0821234567")),
    ("", None), ("   ", None), (None, None), ("Jon", None), ("12345", None), ("ABCDE123", None), ("jon@", None), ("+1 555 123 4567", None),
])
def test_an_identifier_is_recognised_and_tidied_or_refused(typed, expected):
    assert m.normalise_identifier(typed) == expected


@pytest.mark.parametrize("a, b", [("Jon Smith", "jon  smith"), ("Smith, Jon", "Jon Smith"), ("José Ñandú", "Jose Nandu"), ("O'Brien Zoë", "zoe obrien")])
def test_the_same_name_written_differently_is_the_same(a, b):
    assert m.name_similarity(a, b) == 1.0


def test_a_close_name_scores_high_and_a_different_one_low_and_nothing_scores_zero():
    assert m.name_similarity("Jon Smith", "Jon Smyth") > m.FUZZY_MIN
    assert m.name_similarity("Jon Smith", "Ann Jones") < 0.5
    assert m.name_similarity("", "Jon") == 0.0 and m.name_similarity("Jon", None) == 0.0


def user(name, role="lead", phone="", email="", student=None):
    return {"full_name": name, "role": role, "phone": phone, "email": email or f"{name.replace(' ', '').lower()}@x.invalid", "student_number": student}


def world(*people):
    """Users and entries for people given as (user dict, level): entries 1, 2, 3 ... for users 101, 102, ..."""
    users, entries = {}, []
    for i, (u, level) in enumerate(people, 1):
        users[100 + i] = u
        entries.append({"id": i, "user_id": 100 + i, "level": level})
    return entries, users


def find(entries, users, text="", identifier="", namer=1, dismissed=frozenset()):
    naming = {"id": 50, "entry_id": namer, "text": text, "identifier": identifier}
    return m.candidates(naming, next(e for e in entries if e["id"] == namer), entries, users, dismissed)


def test_an_identifier_match_is_the_strongest_evidence_whatever_name_was_typed():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Jonathan Smith", phone="082 123 4567", student="SMTJON001"), "bronze"))
    for typed in ("0821234567", "+27 82 123 4567", "smtjon001", "JONATHANSMITH@X.INVALID"):
        assert [(c.entry_id, c.evidence) for c in find(entries, users, "Jon", typed)] == [(2, "identifier")], typed


def test_an_exact_name_at_the_namers_level_is_a_medium_match_and_at_another_level_a_weak_one():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Jon Smith"), "bronze"), (user("Jon Smith", email="other@x.invalid"), "gold"))
    assert [(c.entry_id, c.evidence) for c in find(entries, users, "jon smith")] == [(2, "name+level"), (3, "name")]


def test_a_near_name_is_a_weak_match_and_a_different_name_no_match_at_all():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Jon Smyth"), "bronze"), (user("Bob Brown"), "bronze"))
    assert [(c.entry_id, c.evidence) for c in find(entries, users, "Jon Smith")] == [(2, "name")]


def test_a_name_typed_in_part_is_offered_to_everyone_whose_name_contains_it_and_to_nobody_else():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Sarah D", "follow"), "silver"), (user("Sarah K", "follow"), "intermediate"),
                           (user("Sara Z", "follow"), "bronze"), (user("Sarah Dolly Q", "follow"), "bronze"))
    got = find(entries, users, "Sarah")
    assert sorted((c.entry_id, c.evidence) for c in got) == [(2, "part of name"), (3, "part of name"), (5, "part of name")]  # not 'Sara'
    assert [c.entry_id for c in got][:2] == [2, 3]  # the one that is more of the name they typed comes first
    assert find(entries, users, "S") == [] and find(entries, users, "Sa") == []  # an initial or two letters is not a name
    assert find(entries, users, "Sarah D")[0].entry_id == 2 and find(entries, users, "Sarah D")[0].evidence == "name"  # the whole name is stronger
    assert m.strong_match(got) is None  # never linked on its own


def test_you_cannot_be_matched_to_yourself_and_a_dismissed_suggestion_does_not_come_back():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Jon Smith"), "bronze"))
    assert find(entries, users, "Ann Lee") == []
    assert find(entries, users, "Jon Smith", dismissed={(50, 2)}) == []


def test_candidates_come_strongest_first_and_carry_warnings_for_two_leads():
    entries, users = world((user("Ann Lee", role="lead"), "bronze"), (user("Jon Smith", role="lead", phone="0821234567"), "gold"),
                           (user("Jon Smith", role="follow", email="j2@x.invalid"), "bronze"))
    cands = find(entries, users, "Jon Smith", "0821234567")
    assert [(c.entry_id, c.evidence) for c in cands] == [(2, "identifier"), (3, "name+level")]
    assert cands[0].warnings == ["both are leads"] and cands[1].warnings == []


def test_only_exactly_one_identifier_match_is_strong_enough_to_link_alone():
    entries, users = world((user("Ann Lee"), "bronze"), (user("Jon Smith", phone="0821234567"), "bronze"),
                           (user("Jon Smith Jr", phone="082 123 4567", email="b@x.invalid"), "bronze"))
    cands = find(entries, users, "Jon", "0821234567")
    assert len([c for c in cands if c.evidence == "identifier"]) == 2 and m.strong_match(cands) is None  # two people share a number: ask
    assert m.strong_match(find(entries[:2], {k: v for k, v in users.items() if k <= 102}, "Jon", "0821234567")).entry_id == 2
    assert m.strong_match([]) is None


def test_the_rules_hook_allows_everything_for_now_and_warns_about_same_roles():
    assert rules.check_pair("bronze", "lead", "gold", "follow").ok and rules.check_pair("bronze", "lead", "gold", "follow").warnings == []
    assert rules.check_pair("bronze", "follow", "bronze", "follow").warnings == ["both are follows"]
    assert rules.check_pair("bronze", "both", "bronze", "both").warnings == [] and rules.check_pair(None, None, None, None).ok


def test_who_is_tested_by_default_is_both_at_one_level_otherwise_the_lower_level_one():
    assert rules.default_evaluated("bronze", "bronze") == "both"
    assert rules.default_evaluated("beginner", "gold") == "a" and rules.default_evaluated("gold", "beginner") == "b"
