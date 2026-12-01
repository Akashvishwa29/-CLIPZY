"""Local, evidence-based selection of ordered transcript excerpts."""
from __future__ import annotations

import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Sequence

from .analyze import HighlightCandidate
from .transcribe import TranscriptSegment

_STOP_WORDS = frozenset("""
a an and are as at be but by for from has have i in is it of on or so that the
their them then there this to was we were what when will with you your
ab aur hai hain hum ka ke ki ko kya mein mera se tha to wala waale yeh
अब और है हैं हम का के की को क्या में मेरा से था तो यह एक नहीं पर भी उस इस
""".split())


@dataclass(frozen=True)
class Excerpt:
    start: float
    end: float
    text: str
    tokens: tuple[str, ...]
    terms: frozenset[str]


def _tokens(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return tuple("".join(char if unicodedata.category(char)[0] in "LMN" else " "
                         for char in normalized).split())


def _duplicate(a: Excerpt, b: Excerpt) -> bool:
    return a.tokens == b.tokens or (
        min(len(a.tokens), len(b.tokens)) >= 5
        and SequenceMatcher(None, a.tokens, b.tokens, autojunk=False).ratio() >= 0.86
    )


def _excerpts(segments: Sequence[TranscriptSegment], duration: float, merge_lines: bool) -> list[Excerpt]:
    excerpts = []
    for segment in sorted(segments, key=lambda item: item.start):
        start = round(max(0.0, segment.start), 2)
        end = round(min(duration, segment.end), 2)
        tokens = _tokens(segment.text)
        if end - start >= 0.8 and tokens and (not excerpts or start >= excerpts[-1].end):
            terms = frozenset(word for word in tokens if len(word) >= 3 and word not in _STOP_WORDS)
            if merge_lines and excerpts:
                previous = excerpts[-1]
                if (start - previous.end <= 0.30 and end - previous.start <= 12
                        and not previous.text.rstrip().endswith((".", "!", "?", "।"))):
                    excerpts[-1] = Excerpt(
                        previous.start, end, f"{previous.text} {segment.text}",
                        previous.tokens + tokens, previous.terms | terms,
                    )
                    continue
            excerpts.append(Excerpt(start, end, segment.text, tokens, terms))
    return excerpts


def _theme_groups(excerpts: list[Excerpt], limit: float):
    term_index: dict[str, list[int]] = defaultdict(list)
    for index, excerpt in enumerate(excerpts):
        for term in excerpt.terms:
            term_index[term].append(index)
    for index, seed in enumerate(excerpts):
        group = [seed]
        length = seed.end - seed.start
        matches = Counter(neighbor for term in seed.terms for neighbor in term_index[term] if neighbor > index)
        for neighbor in sorted(matches):
            excerpt = excerpts[neighbor]
            if matches[neighbor] < 2 or any(_duplicate(excerpt, item) for item in group):
                continue
            extra = excerpt.end - excerpt.start
            if length + extra <= limit + 0.001:
                group.append(excerpt)
                length += extra
            if len(group) == 8:
                break
        if len(group) >= 2:
            yield group


def _story_groups(excerpts: list[Excerpt], limit: float):
    for index, first in enumerate(excerpts):
        group = [first]
        length = first.end - first.start
        previous = first
        for excerpt in excerpts[index + 1:index + 12]:
            if excerpt.start - previous.end > 12:
                break
            previous = excerpt
            if any(_duplicate(excerpt, item) for item in group):
                continue
            extra = excerpt.end - excerpt.start
            if length + extra > limit + 0.001:
                break
            group.append(excerpt)
            length += extra
            if len(group) >= 3:
                yield list(group)
            if len(group) == 8:
                break


def select_sequences(
    segments: Sequence[TranscriptSegment],
    candidates: Sequence[HighlightCandidate],
    duration: float,
    mode: str,
    minimum: float,
    target: float,
    limit: float,
    count: int,
) -> list[tuple[list[Excerpt], HighlightCandidate | None]]:
    excerpts = _excerpts(segments, duration, merge_lines=mode == "theme_based")
    if mode == "theme_based":
        groups = _theme_groups(excerpts, limit)
    else:
        groups = _story_groups(excerpts, limit)

    ranked = []
    for group in groups:
        length = sum(part.end - part.start for part in group)
        if length + 0.001 < minimum:
            continue
        if mode == "story_mode":
            # Require an observed highlight in a middle beat, with speech on both sides.
            anchor = max(
                (item for item in candidates if any(
                    part.start <= item.main_event_time < part.end for part in group[1:-1]
                ) and max(item.signals.values(), default=0) >= 0.2),
                key=lambda item: item.score, default=None,
            )
            if anchor is None:
                continue
            rank = (anchor.score, -abs(length - target))

        else:
            shared = sum(len(group[0].terms & part.terms) for part in group[1:]) / (len(group) - 1)
            rank = (-abs(length - target), shared)
            anchor = None
        ranked.append((rank, group, anchor))

    results = []
    used: list[Excerpt] = []
    for _, group, anchor in sorted(ranked, key=lambda row: row[0], reverse=True):
        if any(_duplicate(part, old) or (part.start < old.end and old.start < part.end)
               for part in group for old in used):
            continue
        results.append((group, anchor))
        used.extend(group)
        if len(results) >= count:
            break
    return sorted(results, key=lambda row: row[0][0].start)
