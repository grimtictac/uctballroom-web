"""The rules hook: what may be paired. For now it allows everything and only warns; the warnings are shown to the
coordinator and never block. Stricter rules (level filtering, the intervarsity rules) come here later."""
from dataclasses import dataclass, field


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
