# Private Document Q&A

Ask questions about your own documents. Both models run on this machine under
Ollama, so nothing leaves it.

## Requirements

- **Ollama 0.4 or newer**, running. Check with `ollama --version`.
- Python 3.9+
- Two models: one that turns text into vectors, one that writes the answers.

## Setup

1. Install [Ollama](https://ollama.com) and make sure it is running.
2. Download both models:
   ```
   ollama pull nomic-embed-text    # 274 MB — reads the documents
   ollama pull llama3:8b           # 4.7 GB — writes the answers
   ```
   `llama3.1:8b` is a newer drop-in and should behave the same, but the
   numbers below were measured on `llama3:8b`.

3. Install the Python libraries:
   ```
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

## Run

From the repository root:

```
./run.command
```

That starts Ollama if it isn't already running, then opens the app at
http://localhost:8501.

Or directly:

```
.venv/bin/streamlit run app.py
```

## How it works

```
documents/*.{txt,md,csv,log,json,pdf,docx}
    │
    ├─ read     one piece per PDF page, otherwise the whole file
    ├─ chunk    ~1200 characters, 200 of overlap, split on paragraph
    │           then sentence boundaries — never mid-word
    ├─ embed    nomic-embed-text → a 768-number vector per chunk,
    │           L2-normalised and cached in .index/ by content hash
    │
    question ─ embed ─ dot product against every chunk ─ top 5
    │
    └─ answer   the 5 chunks plus the question go to the chat model,
                which must cite them as [1], [2] … or decline
```

Four details that matter more than they look:

**The cache is keyed by content, not by filename.** Renaming a file, or saving
it again unchanged, costs nothing. Editing it re-embeds only that file.
Changing the embedding model re-embeds everything, because the two models'
vectors are not comparable.

**nomic-embed-text needs task prefixes.** It was trained with
`search_document: ` on stored passages and `search_query: ` on questions.
Without them a question and the passage answering it land measurably further
apart. `_prefix()` adds them for nomic models and leaves others alone.

**Retrieval is a dot product, not a database.** The vectors are normalised at
write time, so cosine similarity is `vectors @ query` — 9 ms over 300
passages. A vector database earns its keep in the tens of thousands of
documents; below that it is a dependency you maintain for nothing.

**The prompt tells the model to read every source before refusing.** Without
that line an 8B model declines questions whose answer is sitting in front of
it, worded differently from the question — 10/12 on the samples without it,
11/12 with it. (The twelfth needs £20 compared against a £25 threshold; no
wording fixes that one.) The refusal rule has to stay narrow, though: a looser
variant answered both of the missing questions and then rambled at the
questions it should have declined.

## Tested

Three sample documents (`samples/`) — an English staff handbook, an English
technical spec, and Japanese meeting notes — with 11 questions whose answers
are in them, 3 that sound plausible but are not, and 2 that need a comparison.

| Model | Facts right | Cited the right file | Refused correctly |
|---|---|---|---|
| `llama3:8b` | **11/11** | **11/11** | **3/3** |
| `mistral-openorca:7b` | 11/11 | 1/11 | 3/3 |

`mistral-openorca` is the cautionary case: every fact it returned was correct,
and it almost never used the `[1]` citation markers. An answer you cannot
trace back to a document is the thing this app exists to avoid, so accuracy
alone is not enough.

Speed on an M-series Mac, 184 KB of text (about 120 pages):

| | |
|---|---|
| First index | 2.8 s (300 passages, ~66 KB/s) |
| Re-open, nothing changed | 0.00 s — read from `.index/` |
| Search | 9 ms |
| Answer | 1–6 s, depending on length |
| Index on disk | ~1.1 MB per 184 KB of text |

## Known limits

**Cross-language retrieval is weak.** `nomic-embed-text` is English-centric.
Asked in Japanese, the Japanese meeting notes are found first (0.70); asked
the same thing in English — "How much is the monthly rent for the new
office?" — the English handbook wins instead (0.59) and the answer is missed.
Same-language questions are fine in both languages. If your library mixes
languages, use a multilingual embedding model:

```
ollama pull bge-m3
```

**The answer's language follows the model, not the instruction.** The prompt
asks for an answer in the question's language; `llama3:8b` replies to Japanese
questions in English anyway. A Qwen model handles this better.

**Questions needing a comparison get declined.** "Do I need a receipt for a
£20 taxi?" requires noticing that £20 is under the £25 threshold. An 8B model
usually says it cannot find the answer instead. Declining beats guessing, but
it is a real limit — ask for the rule rather than the verdict.

**Scanned PDFs do not work.** A PDF with no text layer is reported as skipped;
there is no OCR here.

**The similarity score is a hint, not a gate.** Measured on these documents,
relevant questions score 0.57–0.70 and irrelevant ones 0.41–0.63 — the ranges
overlap, so no threshold separates them. Same-language noise outscores
cross-language signal. `WEAK_MATCH` only drives the "may be a refusal"
caption; the real guard is the prompt.

## Model list

The dropdowns ask Ollama what each model can do rather than guessing from its
name, so embedding models never appear as answerers and chat models never
appear as embedders. `llama3.2-vision` is excluded: it advertises its
capabilities and then fails to load, because Ollama removed the `mllama`
architecture.

## Where things live

| | |
|---|---|
| `documents/` | the knowledge base — uploads land here and stay |
| `.index/` | cached vectors, keyed by content hash; safe to delete |
| `samples/` | example documents, copied in by the sidebar button |
| `DOCQA_DOCS` | env var to point the app at a different folder |
| `DOCQA_INDEX` | env var for the cache location |

## Tests

```
app/.venv/bin/python tests/test_edge.py  nomic-embed-text   # 71 unit tests
app/.venv/bin/python tests/test_qa.py    llama3:8b          # answer quality
```

`test_edge.py` runs against a scratch folder, so your own documents are never
touched. Its first five sections need no models at all.

Browser test (needs the app running and `pip install playwright`):

```
app/.venv/bin/python tests/test_ui.py [port]   # ask, upload, ask again, remove
```

`tests/make_pdf.py` writes the small PDFs the tests read, so the PDF path is
exercised without adding a PDF-writing dependency.
