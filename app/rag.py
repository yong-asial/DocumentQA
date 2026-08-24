"""
Indexing and retrieval for the Private Document Q&A app.

Plain Python only: no Streamlit and no UI state, so the tests can import this
module directly and so the same code runs from a script if you ever want it to.
Everything happens on this machine — the embedding model and the chat model
both run under Ollama.
"""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np
import ollama

# --- Where things live -------------------------------------------------------

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent

# The predefined knowledge folder. Anything dropped in here is answerable.
# The env var exists so the tests can point at a scratch folder instead.
KNOWLEDGE_DIR = Path(os.environ.get("DOCQA_DOCS") or (ROOT / "documents"))

# Embeddings are expensive to compute and cheap to store, so they are cached
# here, keyed by file content. Deleting this folder only costs re-embedding.
INDEX_DIR = Path(os.environ.get("DOCQA_INDEX") or (ROOT / ".index"))

SAMPLES_DIR = ROOT / "samples"

# --- Configuration -----------------------------------------------------------

SUPPORTED = {".txt", ".md", ".markdown", ".csv", ".log", ".json", ".pdf", ".docx"}

# ~1200 characters is roughly 300 tokens: big enough to hold a whole argument,
# small enough that a top-5 retrieval still fits comfortably in context.
CHUNK_CHARS = 1200

# Overlap stops an answer from being cut in half at a chunk boundary.
CHUNK_OVERLAP = 200

# How many chunks to put in front of the model for one question.
TOP_K = 5

# Cosine similarity below this means nothing in the library really matched.
# It only drives a UI hint; the real guard against answering from thin air is
# the prompt, which tells the model to refuse when the sources don't cover the
# question. A hard cutoff would be worse than useless here: measured on
# nomic-embed-text, relevant questions score 0.57-0.70 and irrelevant ones
# 0.41-0.63, so the two ranges overlap and no threshold separates them
# cleanly. Same-language noise scores higher than cross-language signal.
WEAK_MATCH = 0.50

# Bumping this invalidates every cached embedding. Change it when chunking or
# the prompt-prefix rules change, otherwise old and new chunks get mixed.
INDEX_VERSION = 1

# The "read every source before you answer" rule is not padding. Without it,
# an 8B model refuses questions whose answer is sitting in the context but
# worded differently from the question — measured at 10/12 on the sample
# documents, and 11/12 with it. (The twelfth needs £20 compared against a £25
# threshold, which the rule does not fix.) The refusal instruction has to stay
# narrow for the same reason: loosen it further and genuine refusals turn into
# waffle — a looser variant answered both, then rambled at questions it should
# have declined.
ANSWER_PROMPT = """You are answering questions about a private collection of \
documents. The numbered sources below are the only knowledge you have.

Rules:
- Answer using ONLY the sources. Do not use anything you know from training.
- Read every source before you answer. A source can hold the answer while
  wording it completely differently from the question, and some questions need
  a figure in the question compared against a figure in a source.
- Cite the sources you used inline, like [1] or [2][3], right after the claim
  they support.
- Only when you have read all of them and none covers the question, reply
  exactly: "I couldn't find that in your documents." Then say in one sentence
  what the documents do cover that is closest. Never guess and never fill a gap
  from general knowledge.
- If the sources disagree with each other, say so and cite both.
- Quote figures, names and dates exactly as they appear. Do not round or
  convert them.
- Answer in the language of the question.

Sources:
{context}

Question: {question}"""


# --- Reading documents -------------------------------------------------------

def _read_pdf(path: Path) -> list:
    """Return [(text, "p.3"), ...] — one piece per page, so hits cite a page."""
    from pypdf import PdfReader

    pieces = []
    for number, page in enumerate(PdfReader(str(path)).pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pieces.append((text, f"p.{number}"))
    return pieces


def _read_docx(path: Path) -> list:
    """Paragraphs plus table cells, in document order as far as python-docx sees it."""
    import docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return [("\n\n".join(parts), "")] if parts else []


def _read_text(path: Path) -> list:
    """Plain text, tolerating whatever encoding the file turned up in."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp932", "latin-1"):
        try:
            return [(raw.decode(encoding), "")]
        except UnicodeDecodeError:
            continue
    return [(raw.decode("utf-8", errors="replace"), "")]


def read_document(path: Path) -> list:
    """Return [(text, location_label), ...] for one file.

    Scanned PDFs come back empty here: there is no text layer to extract and
    this app has no OCR. The caller reports that as a skipped file rather than
    silently indexing nothing.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".docx":
        return _read_docx(path)
    return _read_text(path)


# --- Chunking ----------------------------------------------------------------

def _paragraphs(text: str) -> list:
    """Blank-line separated blocks, with runs of spaces and tabs collapsed."""
    blocks = re.split(r"\n\s*\n", text)
    return [re.sub(r"[ \t]+", " ", b).strip() for b in blocks if b.strip()]


def _split_long(block: str, size: int) -> list:
    """Break an oversized paragraph on sentence ends, then bluntly if it must."""
    out, buffer = [], ""
    # Latin and Japanese sentence enders; the lookbehind keeps the punctuation.
    for sentence in re.split(r"(?<=[.!?。！？])\s*", block):
        while len(sentence) > size:      # one sentence longer than a whole chunk
            out.append(sentence[:size])
            sentence = sentence[size:]
        if not sentence:
            continue
        if buffer and len(buffer) + len(sentence) + 1 > size:
            out.append(buffer)
            buffer = sentence
        else:
            buffer = f"{buffer} {sentence}".strip()
    if buffer:
        out.append(buffer)
    return out


def _carry_over(previous: str, unit: str, size: int, overlap: int) -> str:
    """Open the next chunk with the tail of the last one, then the new unit.

    The tail is trimmed to whatever room is left, so a chunk never ends up over
    `size` — the whole point of a fixed chunk size is that a top-k retrieval
    has a predictable cost in context.
    """
    room = min(overlap, size - len(unit) - 2)
    if room <= 0:
        return unit
    tail = previous[-room:]
    # Start the overlap at a word boundary so it doesn't open mid-word.
    # Japanese has no spaces, so there the whole tail is carried over.
    space = tail.find(" ")
    if space != -1:
        tail = tail[space + 1:]
    return f"{tail}\n\n{unit}".strip() if tail else unit


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list:
    """Split text into overlapping chunks that end on natural boundaries.

    Splitting every N characters is simpler but cuts sentences in half, and a
    half sentence embeds to roughly the wrong place. So paragraphs are the unit
    and only a paragraph too big to fit is broken up further — and it is broken
    into `size - overlap` pieces, leaving room for the carried-over tail.
    """
    target = max(1, size - overlap - 2)
    units = []
    for block in _paragraphs(text):
        units.extend(_split_long(block, target) if len(block) > target else [block])

    chunks, buffer = [], ""
    for unit in units:
        if buffer and len(buffer) + len(unit) + 2 > size:
            chunks.append(buffer)
            buffer = _carry_over(buffer, unit, size, overlap)
        else:
            buffer = f"{buffer}\n\n{unit}".strip() if buffer else unit
    if buffer:
        chunks.append(buffer)
    return chunks


# --- Embeddings --------------------------------------------------------------

def _prefix(texts: list, model: str, is_query: bool) -> list:
    """Apply the task prefixes nomic-embed-text was trained with.

    nomic-embed-text expects "search_document: " on stored text and
    "search_query: " on questions. Without them a question and the passage
    answering it land noticeably further apart, and retrieval quietly gets
    worse. Other models are left alone.
    """
    if "nomic-embed" not in model.lower():
        return texts
    tag = "search_query: " if is_query else "search_document: "
    return [tag + t for t in texts]


def embed(texts: list, model: str, is_query: bool = False, batch: int = 16) -> np.ndarray:
    """Embed a list of strings, L2-normalised so cosine similarity is a dot product."""
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)

    vectors = []
    prepared = _prefix(list(texts), model, is_query)
    for start in range(0, len(prepared), batch):
        window = prepared[start:start + batch]
        try:
            reply = ollama.embed(model=model, input=window)
            vectors.extend(reply["embeddings"])
        except AttributeError:
            # ollama-python before 0.4 only had the one-string endpoint.
            for text in window:
                vectors.append(ollama.embeddings(model=model, prompt=text)["embedding"])

    array = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return array / np.maximum(norms, 1e-12)


# --- The index ---------------------------------------------------------------

def documents() -> list:
    """Every indexable file in the knowledge folder, sorted by name."""
    if not KNOWLEDGE_DIR.exists():
        return []
    return sorted(
        (p for p in KNOWLEDGE_DIR.iterdir()
         if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in SUPPORTED),
        key=lambda p: p.name.lower(),
    )


def _key(path: Path, embed_model: str) -> str:
    """Cache key: file content plus everything that changes what we'd store.

    Keyed by content rather than by name and mtime, so re-saving a file
    unchanged, or renaming it, costs nothing.

    The ":latest" suffix is dropped because Ollama treats "nomic-embed-text"
    and "nomic-embed-text:latest" as the same model, but they are different
    strings — and the UI uses the long form while a command line usually uses
    the short one. Keeping both spellings would re-embed the whole library on
    the way from one to the other.
    """
    model = embed_model[:-7] if embed_model.endswith(":latest") else embed_model
    digest = hashlib.sha1(path.read_bytes())
    digest.update(f"|{model}|{CHUNK_CHARS}|{CHUNK_OVERLAP}|{INDEX_VERSION}".encode())
    return digest.hexdigest()[:16]


def _index_one(path: Path, embed_model: str) -> dict:
    """Chunk and embed one file, reusing the cached vectors when they exist."""
    key = _key(path, embed_model)
    meta_file = INDEX_DIR / f"{key}.json"
    vector_file = INDEX_DIR / f"{key}.npy"

    if meta_file.exists() and vector_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta["vectors"] = np.load(vector_file)
        meta["key"] = key
        meta["cached"] = True
        # A rename doesn't change the content hash, so refresh the label.
        meta["file"] = path.name
        return meta

    chunks = []
    for text, location in read_document(path):
        for piece in chunk_text(text):
            chunks.append({"text": piece, "loc": location})

    if not chunks:
        raise ValueError(
            "no readable text — a scanned PDF or an empty file "
            "(this app reads text, it does not do OCR)"
        )

    vectors = embed([c["text"] for c in chunks], embed_model)

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    np.save(vector_file, vectors)
    meta_file.write_text(
        json.dumps({"file": path.name, "chunks": chunks}, ensure_ascii=False),
        encoding="utf-8",
    )
    return {"file": path.name, "chunks": chunks, "vectors": vectors,
            "key": key, "cached": False}


def _prune(live_keys: set) -> None:
    """Drop cached vectors for files that are gone, or for a different model.

    The listing is taken before anything is deleted: deleting while iterating
    iterdir() can skip entries, which used to leave a .json behind without its
    .npy. That orphan is harmless — _index_one needs both files and re-embeds
    otherwise — but it never gets cleaned up either.
    """
    if not INDEX_DIR.exists():
        return
    for stale in list(INDEX_DIR.iterdir()):
        if stale.suffix in (".json", ".npy") and stale.stem not in live_keys:
            stale.unlink(missing_ok=True)


def build_index(embed_model: str, on_progress=None) -> dict:
    """Index every document in the knowledge folder.

    Returns {"vectors", "chunks", "files", "errors", "embedded"}. Files already
    embedded under this model come back from disk, so only genuinely new or
    edited documents cost anything.
    """
    entries, errors, embedded = [], [], 0
    paths = documents()

    for number, path in enumerate(paths, start=1):
        if on_progress:
            on_progress(number, len(paths), path.name)
        try:
            entry = _index_one(path, embed_model)
        except Exception as exc:
            errors.append((path.name, str(exc)))
            continue
        embedded += not entry["cached"]
        entries.append(entry)

    _prune({e["key"] for e in entries})

    chunks, blocks = [], []
    for entry in entries:
        blocks.append(entry["vectors"])
        for position, chunk in enumerate(entry["chunks"]):
            chunks.append({"file": entry["file"], "loc": chunk["loc"],
                           "text": chunk["text"], "n": position})

    vectors = np.vstack(blocks) if blocks else np.zeros((0, 1), dtype=np.float32)
    files = [{"name": e["file"], "chunks": len(e["chunks"])} for e in entries]
    return {"vectors": vectors, "chunks": chunks, "files": files,
            "errors": errors, "embedded": embedded}


# --- Retrieval ---------------------------------------------------------------

def search(index: dict, question: str, embed_model: str, k: int = TOP_K) -> list:
    """Return the k chunks closest to the question, best first."""
    if not index["chunks"]:
        return []

    query = embed([question], embed_model, is_query=True)[0]
    scores = index["vectors"] @ query

    # argpartition finds the top k without sorting all of them; on a big
    # library that is the difference between instant and noticeably not.
    k = min(k, len(scores))
    top = np.argpartition(-scores, k - 1)[:k]
    top = top[np.argsort(-scores[top])]

    return [dict(index["chunks"][i], score=float(scores[i])) for i in top]


def format_sources(hits: list) -> str:
    """Lay the retrieved chunks out as the numbered list the prompt refers to."""
    blocks = []
    for number, hit in enumerate(hits, start=1):
        label = f"{hit['file']}{' ' + hit['loc'] if hit['loc'] else ''}"
        blocks.append(f"[{number}] {label}\n{hit['text']}")
    return "\n\n".join(blocks)


def answer(question: str, hits: list, chat_model: str, history: list = None):
    """Stream the model's answer to the question, grounded in `hits`.

    `history` is the last few turns, so follow-ups like "and the second one?"
    still make sense. It is deliberately short: the retrieved sources should
    drive the answer, not a long conversation the model might drift into.
    """
    messages = list(history or [])
    messages.append({
        "role": "user",
        "content": ANSWER_PROMPT.format(context=format_sources(hits), question=question),
    })

    stream = ollama.chat(
        model=chat_model,
        messages=messages,
        # Same reason as the receipt reader: temperature 0 means asking the
        # same question twice gives the same answer twice.
        options={"temperature": 0},
        stream=True,
    )
    for part in stream:
        piece = part.get("message", {}).get("content", "")
        if piece:
            yield piece


# Words that point at something said earlier rather than naming it.
REFERRING = re.compile(
    r"\b(it|its|they|them|their|those|these|this|that|there|he|she|his|her|him"
    r"|same|other|others|second|third|former|latter|above|instead|else)\b"
    r"|それ|その|これ|この|あれ|あの|そこ|同じ|上記|他に",
    re.IGNORECASE,
)


def search_query(question: str, history: list) -> str:
    """What to actually embed when the question leans on the previous turn.

    "How much did that cost?" retrieves nothing useful on its own, so the
    previous question is glued on. This is cruder than asking the model to
    rewrite the query, but it costs no extra round trip and it fails in an
    obvious way rather than a subtle one.

    Only referring or very short questions get the treatment: folding the
    previous question into a self-contained one drags retrieval back toward
    the old topic, which is exactly wrong when the subject has changed.
    """
    previous = [m["content"] for m in (history or []) if m["role"] == "user"]
    if not previous:
        return question
    stripped = question.strip()
    if len(stripped) < 30 or REFERRING.search(stripped):
        return f"{previous[-1]}\n{stripped}"
    return question


# --- Managing the knowledge folder -------------------------------------------

def safe_name(name: str) -> str:
    """A plain filename: no directories, no leading dots, nothing exotic.

    Splits on both separators by hand rather than trusting Path().name, which
    on macOS and Linux does not treat a backslash as one — so a file uploaded
    from a Windows machine arrives as the single name "C:\\Users\\me\\notes.txt".
    """
    name = re.split(r"[\\/]", name)[-1]
    name = re.sub(r'[:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name or "document"


def save_upload(name: str, data: bytes) -> tuple:
    """Write an uploaded file into the knowledge folder.

    Returns (path, status) where status is "saved", "duplicate" (identical file
    already there) or "renamed" (name taken by different content).
    """
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    target = KNOWLEDGE_DIR / safe_name(name)

    if target.exists():
        if target.read_bytes() == data:
            return target, "duplicate"
        stem, suffix, counter = target.stem, target.suffix, 2
        while target.exists():
            target = KNOWLEDGE_DIR / f"{stem} ({counter}){suffix}"
            counter += 1
        target.write_bytes(data)
        return target, "renamed"

    target.write_bytes(data)
    return target, "saved"


def remove_document(name: str) -> bool:
    """Delete one document from the knowledge folder. Its cached vectors are
    cleaned up by the next _prune(), which build_index() always runs."""
    target = KNOWLEDGE_DIR / safe_name(name)
    if target.is_file() and target.parent == KNOWLEDGE_DIR:
        target.unlink()
        return True
    return False


def copy_samples() -> int:
    """Copy the bundled example documents into the knowledge folder."""
    if not SAMPLES_DIR.is_dir():
        return 0
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    copied = 0
    for path in sorted(SAMPLES_DIR.iterdir()):
        if path.is_file() and path.suffix.lower() in SUPPORTED:
            destination = KNOWLEDGE_DIR / path.name
            if not destination.exists():
                shutil.copy2(path, destination)
                copied += 1
    return copied


# --- Model discovery ---------------------------------------------------------

# Ordered best-first from what these models are generally good at; the dropdown
# just needs a sensible default at the top.
PREFERRED_CHAT = ("qwen3", "llama3.1", "llama3", "gemma3", "mistral", "phi4", "granite")
PREFERRED_EMBED = ("nomic-embed-text", "mxbai-embed-large", "bge-m3",
                   "snowflake-arctic-embed", "all-minilm")

# Ollama removed the mllama architecture. llama3.2-vision still downloads and
# still advertises its capabilities, then fails to load with
# "unknown model architecture: 'mllama'". Offering it can only waste a question.
BROKEN_ARCHITECTURES = {"mllama"}


def _field(obj, name, default=None):
    """Read a field from an Ollama response, which may be an object or a dict."""
    if obj is None:
        return default
    value = getattr(obj, name, None)
    if value is None and hasattr(obj, "get"):
        try:
            value = obj.get(name)
        except Exception:
            value = None
    return default if value is None else value


def list_models() -> tuple:
    """Return (chat models, embedding models), each best-first.

    Ollama reports what each model can actually do, so this asks rather than
    guessing from names: an embedding model cannot answer a question and a chat
    model makes poor embeddings, and mixing them up produces confusing failures
    several steps later.
    """
    try:
        names = [m.get("model") or m.get("name") for m in ollama.list()["models"]]
    except Exception:
        return (), ()

    chat, embedders = [], []
    for name in [n for n in names if n]:
        try:
            info = ollama.show(name)
            caps = {str(c).lower() for c in _field(info, "capabilities", [])}
            arch = str(_field(_field(info, "modelinfo", {}), "general.architecture", "")).lower()
            family = str(_field(_field(info, "details", {}), "family", "")).lower()
        except Exception:
            continue                     # can't confirm it works, so don't offer it

        if "embedding" in caps:
            embedders.append(name)
        elif "completion" in caps and not {arch, family} & BROKEN_ARCHITECTURES:
            chat.append(name)

    def ranker(preferred):
        def rank(name: str) -> tuple:
            low = name.lower()
            for position, family in enumerate(preferred):
                if family in low:
                    return (0, position, low)
            return (1, 0, low)
        return rank

    return (tuple(sorted(chat, key=ranker(PREFERRED_CHAT))),
            tuple(sorted(embedders, key=ranker(PREFERRED_EMBED))))
