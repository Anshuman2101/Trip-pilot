"""The rule book: markdown documents, one chunk per ``##`` section."""

import re
from dataclasses import dataclass
from pathlib import Path

DOCS_DIR = Path(__file__).parent / "docs"
ALL = "All"  # a document that applies to every airline or every fare


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # document file name + section, e.g. "monsoon-air-saver#baggage-allowance"
    airline: str
    fare: str
    document: str
    section: str
    text: str

    @property
    def citation(self) -> str:
        return f"{self.document} > {self.section}"

    @property
    def search_text(self) -> str:
        """What is embedded and keyword-indexed: the section with its context written in."""
        scope = (
            "All airlines and fares" if self.airline == ALL else f"{self.airline} {self.fare} fare"
        )
        return f"{scope}. {self.section}. {self.text}"


def load_chunks(directory: Path = DOCS_DIR) -> list[Chunk]:
    chunks = []
    for path in sorted(directory.glob("*.md")):
        meta, body = _split_front_matter(path.read_text(encoding="utf-8"))
        title = next(line[2:].strip() for line in body.splitlines() if line.startswith("# "))
        for section, text in _sections(body):
            chunks.append(
                Chunk(
                    chunk_id=f"{path.stem}#{_slug(section)}",
                    airline=meta["airline"],
                    fare=meta["fare"],
                    document=title,
                    section=section,
                    text=text,
                )
            )
    return chunks


def _split_front_matter(content: str) -> tuple[dict[str, str], str]:
    _, header, body = content.split("---\n", 2)
    meta = dict(line.split(":", 1) for line in header.strip().splitlines())
    return {key.strip(): value.strip() for key, value in meta.items()}, body


def _sections(body: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, list[str]]] = []
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections and line.strip():
            sections[-1][1].append(line.strip())
    return [(title, " ".join(lines)) for title, lines in sections]


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
