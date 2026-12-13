"""Deterministic title and topic-angle similarity checks across history and archives."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

DEFAULT_STOPWORDS = {
    "the", "and", "or", "for", "with", "in", "on", "to", "of", "a", "an",
    "how", "choosing", "guide", "using", "from", "by", "at", "into",
    "dan", "atau", "yang", "untuk", "dengan", "pada", "di", "ke", "dari",
    "dalam", "ini", "itu", "adalah", "cara", "tips", "panduan", "memilih", "mengenal",
}

TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class SimilarityMatch:
    candidate_title: str
    existing_title: str
    source: str
    score: float


def normalize_tokens(text: str, extra_stopwords: Iterable[str] | None = None) -> list[str]:
    stops = DEFAULT_STOPWORDS if not extra_stopwords else (DEFAULT_STOPWORDS | {s.lower() for s in extra_stopwords})
    tokens = TOKEN_RE.findall(text.lower())
    return [t for t in tokens if t not in stops and len(t) > 1]


def compute_similarity(
    text_a: str,
    text_b: str,
    extra_stopwords: Iterable[str] | None = None,
) -> float:
    toks_a = set(normalize_tokens(text_a, extra_stopwords))
    toks_b = set(normalize_tokens(text_b, extra_stopwords))
    if not toks_a or not toks_b:
        return 0.0
    jaccard = len(toks_a & toks_b) / len(toks_a | toks_b)
    seq = SequenceMatcher(None, " ".join(sorted(toks_a)), " ".join(sorted(toks_b))).ratio()
    return max(jaccard, seq * 0.85)


def find_similar_topics(
    candidate_text: str,
    existing_items: list[tuple[str, str]],
    threshold: float = 0.55,
    extra_stopwords: Iterable[str] | None = None,
) -> list[SimilarityMatch]:
    matches: list[SimilarityMatch] = []
    for existing_title, source in existing_items:
        if not existing_title.strip():
            continue
        score = compute_similarity(candidate_text, existing_title, extra_stopwords=extra_stopwords)
        if score >= threshold:
            matches.append(
                SimilarityMatch(
                    candidate_title=candidate_text,
                    existing_title=existing_title,
                    source=source,
                    score=round(score, 3),
                )
            )
    matches.sort(key=lambda m: m.score, reverse=True)
    return matches
