import hashlib

from pydantic import BaseModel, ConfigDict

MAX_CHUNK_CHARS = 1500
INTRO_SECTION = "Overview"


class Chunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc: str
    position: int
    title: str
    section: str
    content: str

    def embedding_text(self) -> str:
        return f"{self.title}\n{self.section}\n{self.content}"

    def sha256(self, model: str) -> str:
        return hashlib.sha256(f"{model}\n{self.embedding_text()}".encode()).hexdigest()


def split_long(text: str, max_chars: int) -> list[str]:
    pieces: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if current and len(candidate) > max_chars:
            pieces.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def chunk_markdown(doc: str, text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    title = doc
    sections: list[tuple[str, list[str]]] = [(INTRO_SECTION, [])]
    for line in text.splitlines():
        if line.startswith("# ") and title == doc:
            title = line[2:].strip()
        elif line.startswith("## "):
            sections.append((line[3:].strip(), []))
        else:
            sections[-1][1].append(line)

    chunks: list[Chunk] = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        for piece in split_long(body, max_chars) if body else []:
            chunks.append(
                Chunk(doc=doc, position=len(chunks), title=title, section=section, content=piece)
            )
    return chunks
