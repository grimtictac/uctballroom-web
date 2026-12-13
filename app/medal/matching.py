"""Who did they mean? Finds the entries a typed partner (a name, perhaps with an identifier) probably refers to.

Three kinds of evidence, strongest first:
  identifier   a student number, email or phone that is the same after tidying: almost certainly the person (the only kind that is linked
               without asking)
  name+level   the name is the same after tidying and the candidate is at the namer's level: suggested
  name         the name is the same but the level is not, or it is close (a typo, a nickname spelt nearly alike): suggested, never linked alone
Every candidate also carries warnings (two leads, a very different level) for whoever confirms it. Nothing here touches the database.
"""
import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from ..accounts import normalise_email
from . import rules

STUDENT_RE = re.compile(r"^[A-Za-z]{6}[0-9]{3}$")  # UCT: 6 letters, 3 digits (the same as the join form)
STRENGTH = {"identifier": 3, "name+level": 2, "name": 1}
FUZZY_MIN = 0.85  # how alike two names must be to be suggested at all


@dataclass
class Candidate:
    entry_id: int
    evidence: str
    score: float
    warnings: list = field(default_factory=list)


def normalise_identifier(text):
    """What kind of identifier was typed, tidied: ('student', 'ABCDEF123'), ('email', 'a@b.co'), ('phone', '0821234567') or None."""
    text = (text or "").strip()
    if not text:
        return None
    if STUDENT_RE.match(text):
        return "student", text.upper()
    email = normalise_email(text)
    if email:
        return "email", email
    digits = re.sub(r"\D", "", text)
    digits = digits.removeprefix("00")
    if digits.startswith("27") and len(digits) == 11:  # +27 82 123 4567 is 082 123 4567
        digits = "0" + digits[2:]
    if len(digits) == 10 and digits.startswith("0"):
        return "phone", digits
    return None


def name_key(text):
    """A name for comparing: no accents, no case, no punctuation, words in alphabetical order (so 'Smith, Jon' is 'Jon Smith')."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    plain = re.sub(r"['\u2019`]", "", plain)  # O'Brien is OBrien
    words = re.sub(r"[^a-z0-9 ]+", " ", plain).split()
    return " ".join(sorted(words))


def name_similarity(a, b):
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return 0.0
    return 1.0 if ka == kb else difflib.SequenceMatcher(None, ka, kb).ratio()


def user_identifiers(user):
    """The tidied identifiers an account has, as a set of (kind, value)."""
    found = {normalise_identifier(user["student_number"]), normalise_identifier(user["email"]), normalise_identifier(user["phone"])}
    return {f for f in found if f}


def candidates(naming, namer, entries, users, dismissed=frozenset()):
    """The entries `naming` (a row with id, entry_id, text, identifier) may mean, strongest first. `namer` is the entry that named; `entries`
    the entries that can still be paired (rows with id, user_id, level); `users` {user_id: row with full_name, phone, email, student_number,
    role}; `dismissed` the (naming id, entry id) suggestions already turned down."""
    wanted = normalise_identifier(naming["identifier"])
    namer_user = users.get(namer["user_id"]) if namer else None
    out = []
    for entry in entries:
        if entry["id"] == naming["entry_id"] or (naming["id"], entry["id"]) in dismissed:
            continue
        user = users.get(entry["user_id"])
        if not user:
            continue
        if wanted and wanted in user_identifiers(user):
            evidence, score = "identifier", 1.0
        else:
            score = name_similarity(naming["text"], user["full_name"])
            if score == 1.0:  # the same name; the same level as theirs makes it more likely (partners usually dance at one level)
                evidence = "name+level" if namer and namer["level"] == entry["level"] else "name"
            elif score >= FUZZY_MIN:
                evidence = "name"
            else:
                continue
        warnings = rules.check_pair(namer["level"] if namer else None, namer_user["role"] if namer_user else None,
                                    entry["level"], user["role"]).warnings
        out.append(Candidate(entry["id"], evidence, score, warnings))
    return sorted(out, key=lambda c: (-STRENGTH[c.evidence], -c.score, c.entry_id))


def strong_match(cands):
    """The one entry that can be linked without asking: exactly one identifier match (two would be ambiguous), else None."""
    strong = [c for c in cands if c.evidence == "identifier"]
    return strong[0] if len(strong) == 1 else None
