"""Version parsing and constraint matching (">=8.2", ">=8.1,<9", "^8.2", "~8.2", "==8.5")."""
import re

from .errors import ValidationError

_CLAUSE = re.compile(r"^\s*(>=|<=|>|<|==|\^|~)?\s*([0-9]+(?:\.[0-9]+){0,2})\s*$")


def parse(v):
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)*)", str(v))
    if not m:
        raise ValidationError(f"Unparseable version {v!r}")
    nums = [int(x) for x in m.group(1).split(".")]
    return tuple((nums + [0, 0, 0])[:3])


def satisfies(version, constraint):
    v = parse(version)
    for clause in constraint.split(","):
        m = _CLAUSE.match(clause)
        if not m:
            raise ValidationError(f"Invalid version constraint {constraint!r}")
        op, raw = m.group(1) or "==", m.group(2)
        depth = raw.count(".") + 1
        target = parse(raw)
        if op == ">=" and not v >= target:
            return False
        if op == ">" and not v > target:
            return False
        if op == "<=" and not v <= target:
            return False
        if op == "<" and not v < target:
            return False
        if op == "==" and v[:depth] != target[:depth]:
            return False
        if op == "^":
            upper = (target[0] + 1, 0, 0)
            if not (target <= v < upper):
                return False
        if op == "~":
            upper = (target[0], target[1] + 1, 0) if depth >= 2 else (target[0] + 1, 0, 0)
            if not (target <= v < upper):
                return False
    return True
