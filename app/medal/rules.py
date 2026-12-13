"""The rules hook: what may be paired and who is tested. For now it allows everything and only warns; the warnings are shown to the
coordinator and never block. Stricter rules (level filtering, the intervarsity rules) come here later."""
from dataclasses import dataclass, field

from ..members import LEVELS

LEVEL_RANK = {slug: i for i, (slug, _) in enumerate(LEVELS)}  # in the order the site lists them: used only for a default


def default_evaluated(level_a, level_b):
    """Who is being tested when two people dance together: both if they are at the same level, otherwise the lower-level one (the other
    supports). Returns 'both', 'a' or 'b' (a is the first of the pair). A default only: the coordinator can change it."""
    if level_a == level_b:
        return "both"
    return "a" if LEVEL_RANK.get(level_a, 0) < LEVEL_RANK.get(level_b, 0) else "b"


@dataclass
class Result:
    ok: bool = True
    warnings: list = field(default_factory=list)


def check_pair(level_a, role_a, level_b, role_b):
    """May these two dance together? Always yes for now, with a warning for two leads or two follows."""
    result = Result()
    if role_a == role_b and role_a in ("lead", "follow"):
        result.warnings.append(f"both are {role_a}s")
    return result
