"""Fuzzy "did you mean" suggestions for mistyped opcode and directive tokens.

Damerau-Levenshtein (optimal string alignment): insertions, deletions,
substitutions and adjacent transpositions, so "ocnst" -> "const" is one
edit. difflib's ratio is not an edit distance and ranks "cons/4" ->
"const/16" (3 edits) next to "cons/4" -> "const/4" (1 edit), which is why
it is not used here.

Candidates within a length-scaled distance budget are ranked by (distance,
shared prefix, length delta, name); ties resolve deterministically.
"""

from __future__ import annotations

from smalisp import grammar

# Beyond this many edits a name is no longer "the same token mistyped".
MAX_DISTANCE = 3

# First tokens of every directive statement in the vendored grammar. A
# multi-word statement like ".end method" only contributes its first token;
# the fix replaces the typo, the rest of the line stays.
DIRECTIVES = (
    ".annotation",
    ".array-data",
    ".catch",
    ".catchall",
    ".class",
    ".end",
    ".enum",
    ".epilogue",
    ".field",
    ".implements",
    ".line",
    ".local",
    ".locals",
    ".method",
    ".packed-switch",
    ".param",
    ".parameter",
    ".prologue",
    ".registers",
    ".restart",
    ".source",
    ".sparse-switch",
    ".subannotation",
    ".super",
)

_OPCODE_NAMES = tuple(
    instruction["name"].lower() for instruction in grammar.GRAMMAR if instruction.get("name")
)


def opcode_names() -> tuple[str, ...]:
    """All opcode names from the grammar, lowercased."""
    return _OPCODE_NAMES


def osa_distance(a: str, b: str, cap: int = MAX_DISTANCE) -> int | None:
    """Optimal string alignment distance between a and b, or None past cap.

    Banded dynamic programming: only cells within `cap` of the main diagonal
    are computed, and the search aborts once a whole row exceeds the budget,
    so rejecting unrelated names stays near-linear in the shorter length.
    """
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > cap:
        return None
    big = cap + 1
    prev2 = None
    prev = [j if j <= cap else big for j in range(lb + 1)]
    for i in range(1, la + 1):
        lo, hi = max(1, i - cap), min(lb, i + cap)
        cur = [big] * (lb + 1)
        cur[0] = i if i <= cap else big
        row_min = cur[0]
        for j in range(lo, hi + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (
                prev2 is not None
                and i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
            ):
                d = min(d, prev2[j - 2] + 1)
            cur[j] = d
            row_min = min(row_min, d)
        if row_min > cap:
            return None
        prev2, prev = prev, cur
    d = prev[lb]
    return d if d <= cap else None


def budget(token: str, candidate: str) -> int:
    """Distance budget: one edit per three characters of the longer name,
    always at least one, never more than MAX_DISTANCE."""
    return min(MAX_DISTANCE, max(1, max(len(token), len(candidate)) // 3))


def _rank_key(token: str, candidate: str, distance: int) -> tuple[int, int, int, str]:
    prefix = 0
    for t, c in zip(token, candidate):
        if t != c:
            break
        prefix += 1
    return (distance, -prefix, abs(len(candidate) - len(token)), candidate)


def suggest(token: str, names: tuple[str, ...] | list[str], limit: int = 3) -> list[str]:
    """Ranked replacement candidates for a mistyped token, closest first.

    An exact match is not a typo and yields no candidates. Comparison is
    case-insensitive; returned names keep the candidates' own casing.
    """
    token = token.lower()
    if any(name.lower() == token for name in names):
        return []
    matches = []
    for name in names:
        lower = name.lower()
        d = osa_distance(token, lower, budget(token, lower))
        if d is not None:
            matches.append((d, lower))
    matches.sort(key=lambda m: _rank_key(token, m[1], m[0]))
    return [name for _, name in matches[:limit]]
