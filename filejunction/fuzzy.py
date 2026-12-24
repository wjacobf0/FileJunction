"""Tiny fuzzy matcher used by the sidebar filter and the command palette."""
from __future__ import annotations


def score(query: str, text: str) -> int | None:
    """Subsequence match. Returns None if no match, else a score (higher = better)."""
    q, t = query.lower().strip(), text.lower()
    if not q:
        return 0
    if q in t:
        return 1000 - t.index(q) - len(t) // 10      # substring beats scattered matches
    pos, s, last = 0, 0, -2
    for ch in q.replace(" ", ""):
        i = t.find(ch, pos)
        if i < 0:
            return None
        s += 10 if i == last + 1 else 1               # reward consecutive characters
        s += 5 if i == 0 or t[i - 1] in " ._-/@" else 0   # reward word starts
        last, pos = i, i + 1
    return s


def rank(query, items, key):
    scored = []
    for it in items:
        sc = score(query, key(it))
        if sc is not None:
            scored.append((sc, it))
    scored.sort(key=lambda p: -p[0])       # stable: keeps original order on ties
    return [it for _, it in scored]
