"""Deterministic intent classification: text -> concepts, with evidence.

The vocabulary comes from the semantic model in the graph: each concept's name, its
Ossie synonyms (``ai_context.synonyms``) and the names of the metrics defined on or
derived from it. Matching is longest-phrase-first over normalized tokens, so "portfolio
performance" wins over "portfolio". No model is involved; an LLM can replace this later
behind the same function.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

from neo4j import Driver

from graph import queries

HISTORICAL = {"history", "historical", "trend", "trends", "over time", "last year", "past",
              "month end", "monthly", "archive", "archived"}  # fmt: skip


@dataclass(frozen=True)
class Term:
    phrase: tuple[str, ...]
    concept: str  # uid
    domain: str
    kind: str  # name | synonym | metric


@dataclass(frozen=True)
class Match:
    concept: str
    domain: str
    term: str
    kind: str


def tokens(text: str) -> list[str]:
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return [_singular(w) for w in words]


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def vocabulary(driver: Driver, database: str, at: datetime) -> list[Term]:
    terms: list[Term] = []
    with driver.session(database=database) as s:
        for r in s.run(queries.load("intent_vocabulary"), at=at):
            definition = json.loads(r["definition"] or "{}")
            ai = definition.get("ai_context") or {}
            synonyms = ai.get("synonyms", []) if isinstance(ai, dict) else []
            for phrase, kind in ([(r["name"], "name")] + [(x, "synonym") for x in synonyms]
                                 + [(x, "metric") for x in r["metrics"]]):  # fmt: skip
                toks = tuple(tokens(phrase))
                if toks:
                    terms.append(Term(toks, r["uid"], r["domain"], kind))
    return terms


def classify(text: str, terms: list[Term]) -> list[Match]:
    """Concepts the text mentions, longest phrase first; each token is used once."""
    toks = tokens(text)
    by_len = sorted(terms, key=lambda t: (-len(t.phrase), t.concept, t.kind))
    used = [False] * len(toks)
    found: dict[str, Match] = {}
    for term in by_len:
        n = len(term.phrase)
        for i in range(len(toks) - n + 1):
            if tuple(toks[i : i + n]) == term.phrase and not any(used[i : i + n]):
                for j in range(i, i + n):
                    used[j] = True
                found.setdefault(term.concept, Match(term.concept, term.domain,
                                                     " ".join(term.phrase), term.kind))  # fmt: skip
    return sorted(found.values(), key=lambda m: m.concept)


def is_historical(text: str) -> bool:
    flat = " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())
    return any(re.search(rf"\b{re.escape(h)}\b", flat) for h in HISTORICAL)
