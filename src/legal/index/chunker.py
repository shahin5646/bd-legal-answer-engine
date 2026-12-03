"""Section chunker and document_recipe definition."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from legal.parse.bdlaws import ParsedAct, ParsedSection, normalize_unicode_nfc

LONG_SECTION_CHARS = 2500

DOCUMENT_RECIPE_VERSION = "doc_recipe_v2_nfc"

DOCUMENT_RECIPE = (
    "NFC normalize; prepend '<title> (<year>, Act <act_no>) | Sec <number> [| <heading>]\\n' "
    "(omitting missing year/act_no/heading); 1 chunk per section, or split by subsection "
    "if section body > 2500 chars and > 1 subsection."
)


@dataclass(frozen=True)
class ChunkRecord:
    """A single chunk ready for Postgres insertion."""

    id: str
    section_id: int
    act_id: int
    part_index: int
    text: str


def build_chunk_header(act: ParsedAct, sec: ParsedSection) -> str:
    """Build the standardized header prepended to every chunk."""
    act_meta_parts: list[str] = []
    if act.year is not None:
        act_meta_parts.append(str(act.year))
    if act.act_no:
        act_meta_parts.append(f"Act {act.act_no}")

    title_part = act.title
    if act_meta_parts:
        title_part = f"{act.title} ({', '.join(act_meta_parts)})"

    parts = [title_part, f"Sec {sec.number}"]
    if sec.heading:
        parts.append(sec.heading)
    return normalize_unicode_nfc(" | ".join(parts))


def chunk_act_sections(
    act: ParsedAct,
    act_id: int,
    section_ids: Sequence[int],
) -> list[ChunkRecord]:
    """Build ChunkRecords for all sections of a parsed Act."""
    if len(act.sections) != len(section_ids):
        raise ValueError("section_ids length must match act.sections length")

    chunks: list[ChunkRecord] = []
    for sec, sec_id in zip(act.sections, section_ids, strict=True):
        header = build_chunk_header(act, sec)
        if len(sec.body) > LONG_SECTION_CHARS and len(sec.subsections) > 1:
            for part_idx, sub in enumerate(sec.subsections):
                body_norm = normalize_unicode_nfc(sub)
                chunks.append(
                    ChunkRecord(
                        id=f"act{act_id}_sec{sec_id}_p{part_idx}",
                        section_id=sec_id,
                        act_id=act_id,
                        part_index=part_idx,
                        text=f"{header}\n{body_norm}",
                    )
                )
        else:
            body_norm = normalize_unicode_nfc(sec.body)
            chunks.append(
                ChunkRecord(
                    id=f"act{act_id}_sec{sec_id}_p0",
                    section_id=sec_id,
                    act_id=act_id,
                    part_index=0,
                    text=f"{header}\n{body_norm}",
                )
            )
    return chunks
