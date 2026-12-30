"""Parser for [[wiki-link]] references inside Markdown bodies."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Strip fenced code blocks and inline code spans before scanning for wiki-links
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WIKILINK_RE = re.compile(r"\[\[([^\[\]\r\n]+?)\]\]")


@dataclass(frozen=True)
class ParsedWikiLink:
    target: str
    relation_type: str = "references"
    is_explicit_id: bool = False


def extract_wikilinks(markdown_body: str) -> list[ParsedWikiLink]:
    """Extract unique [[target]] or [[target|relation_type]] links from Markdown."""
    if not markdown_body:
        return []

    cleaned = _FENCED_CODE_RE.sub("", markdown_body)
    cleaned = _INLINE_CODE_RE.sub("", cleaned)

    seen: set[tuple[str, str, bool]] = set()
    results: list[ParsedWikiLink] = []

    for match in _WIKILINK_RE.finditer(cleaned):
        raw = match.group(1).strip()
        if not raw:
            continue
        if "|" in raw:
            target_part, relation_part = raw.split("|", 1)
            target = target_part.strip()
            relation = relation_part.strip() or "references"
        else:
            target = raw
            relation = "references"

        if not target:
            continue

        is_id = False
        if target.lower().startswith("node:"):
            target = target[5:].strip()
            is_id = True
        if not target:
            continue

        key = (target.lower(), relation.lower(), is_id)
        if key in seen:
            continue
        seen.add(key)
        results.append(
            ParsedWikiLink(target=target, relation_type=relation, is_explicit_id=is_id)
        )

    return results
