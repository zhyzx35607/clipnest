"""Lightweight, explainable matching for potentially duplicate clips."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

_TEXT_FIELDS = (
    ("content", 1.0, 32),
    ("title", 0.96, 18),
    ("notes", 0.9, 32),
)
_URL_WEIGHT = 0.95


def find_similar_clips(
    clip: Mapping[str, object],
    candidates: Iterable[Mapping[str, object]],
    *,
    threshold: float = 0.76,
    limit: int = 5,
) -> list[dict[str, object]]:
    """Return the strongest similar clips, with their score and matching fields.

    Similarity scores are between 0 and 1. Text fields need a minimum amount of
    alphanumeric evidence, while URL matches require a shared host and a
    meaningful path. Results are sorted strongest-first, keeping input order for
    ties.
    """
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")
    if limit < 1:
        raise ValueError("limit must be at least 1")

    matches: list[dict[str, object]] = []
    clip_id = clip.get("id")
    for candidate in candidates:
        if candidate is clip or (
            clip_id is not None and candidate.get("id") == clip_id
        ):
            continue

        similarity, sources = _clip_similarity(clip, candidate, threshold)
        if similarity < threshold:
            continue

        result = dict(candidate)
        result["similarity"] = round(similarity, 4)
        result["match_sources"] = sources
        matches.append(result)

    matches.sort(key=lambda item: float(item["similarity"]), reverse=True)
    return matches[:limit]


def _clip_similarity(
    first: Mapping[str, object], second: Mapping[str, object], threshold: float
) -> tuple[float, list[str]]:
    weighted_scores: list[tuple[str, float]] = []
    for field, weight, minimum_length in _TEXT_FIELDS:
        first_text = _text_value(first.get(field))
        second_text = _text_value(second.get(field))
        if (
            len(_compact(first_text)) < minimum_length
            or len(_compact(second_text)) < minimum_length
        ):
            continue
        score = _text_similarity(first_text, second_text)
        if score:
            weighted_scores.append((field, score * weight))

    url_score = _url_similarity(first.get("url"), second.get("url"))
    if url_score:
        weighted_scores.append(("url", url_score * _URL_WEIGHT))

    if not weighted_scores:
        return 0.0, []

    similarity = max(score for _, score in weighted_scores)
    sources = [
        field
        for field in ("content", "title", "url", "notes")
        if any(name == field and score >= threshold for name, score in weighted_scores)
    ]
    return similarity, sources


def _text_value(value: object) -> str:
    return value if isinstance(value, str) else ""


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(
        "".join(character if character.isalnum() else " " for character in normalized).split()
    )


def _compact(value: str) -> str:
    return "".join(character for character in value if character.isalnum())


def _text_similarity(first: str, second: str) -> float:
    first_normalized = _normalize_text(first)
    second_normalized = _normalize_text(second)
    if not first_normalized or not second_normalized:
        return 0.0
    if first_normalized == second_normalized:
        return 1.0

    first_grams = _character_ngrams(first_normalized)
    second_grams = _character_ngrams(second_normalized)
    shared_grams = len(first_grams & second_grams)
    if not shared_grams:
        return 0.0

    jaccard = shared_grams / len(first_grams | second_grams)
    containment = shared_grams / min(len(first_grams), len(second_grams))
    length_ratio = min(len(_compact(first_normalized)), len(_compact(second_normalized))) / max(
        len(_compact(first_normalized)), len(_compact(second_normalized))
    )
    return 0.65 * jaccard + 0.25 * containment + 0.1 * length_ratio


def _character_ngrams(value: str) -> set[str]:
    compact = value.replace(" ", "")
    width = min(3, len(compact))
    if not compact:
        return set()
    return {compact[index : index + width] for index in range(len(compact) - width + 1)}


def _url_similarity(first: object, second: object) -> float:
    first_url = _url_parts(first)
    second_url = _url_parts(second)
    if first_url is None or second_url is None:
        return 0.0
    first_host, first_path = first_url
    second_host, second_path = second_url
    if first_host != second_host:
        return 0.0

    first_compact = _compact(first_path)
    second_compact = _compact(second_path)
    if min(len(first_compact), len(second_compact)) < 6:
        return 0.0
    if first_path == second_path:
        return 1.0

    return _text_similarity(first_path, second_path)


def _url_parts(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
        host = parsed.netloc.casefold()
    except ValueError:
        return None
    if not parsed.scheme or not host:
        return None

    path = parsed.path.rstrip("/")
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return host, unicodedata.normalize("NFKC", path).casefold()
