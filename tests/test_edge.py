"""Unit tests: chunking, file handling, PDF reading, the index cache.

Runs against a scratch knowledge folder, so your real documents are untouched.
Only sections 6 and 7 need Ollama; everything before them is pure Python.

    app/.venv/bin/python tests/test_edge.py [embed-model]
"""

import importlib
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, "scratch")

# Point the module at a scratch folder before importing it — KNOWLEDGE_DIR is
# read at import time.
shutil.rmtree(SCRATCH, ignore_errors=True)
os.makedirs(os.path.join(SCRATCH, "documents"))
os.environ["DOCQA_DOCS"] = os.path.join(SCRATCH, "documents")
os.environ["DOCQA_INDEX"] = os.path.join(SCRATCH, "index")

sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
rag = importlib.import_module("rag")

sys.path.insert(0, HERE)
from make_pdf import write_pdf

EMBED_MODEL = sys.argv[1] if len(sys.argv) > 1 else "nomic-embed-text"

passed = failed = 0


def check(label, got, want):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(f"  [{'ok  ' if ok else 'MISS'}] {label}"
          + ("" if ok else f"\n         got  {got!r}\n         want {want!r}"))


def check_that(label, condition, detail=""):
    global passed, failed
    passed, failed = passed + bool(condition), failed + (not condition)
    print(f"  [{'ok  ' if condition else 'MISS'}] {label}"
          + ("" if condition or not detail else f"\n         {detail}"))


print("=" * 70)
print("1. chunk_text() splits on natural boundaries")
print("=" * 70)

check("short text stays one chunk", rag.chunk_text("Hello there."), ["Hello there."])
check("empty text yields nothing", rag.chunk_text(""), [])
check("whitespace only yields nothing", rag.chunk_text("   \n\n  \t "), [])

paragraphs = "\n\n".join(f"Paragraph {i}. " + "word " * 40 for i in range(10))
chunks = rag.chunk_text(paragraphs)
check_that("long text splits into several chunks", len(chunks) > 1, f"{len(chunks)} chunks")

overlaps = [n for n in range(len(chunks) - 1)
            if chunks[n][-30:].strip() and chunks[n][-30:].strip() in chunks[n + 1]]
check("every chunk boundary carries an overlap", len(overlaps), len(chunks) - 1)
check_that("no chunk exceeds the size limit",
           all(len(c) <= rag.CHUNK_CHARS for c in chunks),
           f"largest {max(len(c) for c in chunks)} > {rag.CHUNK_CHARS}")

single = "x" * 5000
check_that("one monster word is still split",
           all(len(c) <= rag.CHUNK_CHARS for c in rag.chunk_text(single)),
           f"{[len(c) for c in rag.chunk_text(single)]}")

sentences = " ".join(f"This is sentence number {i} of the paragraph." for i in range(120))
pieces = rag.chunk_text(sentences)
check_that("a long paragraph breaks between sentences, not mid-word",
           all(not p.endswith(("sentenc", "paragrap")) for p in pieces))

japanese = "".join(f"これは第{i}文です。" for i in range(300))
jp_chunks = rag.chunk_text(japanese)
check_that("Japanese without spaces still chunks",
           len(jp_chunks) > 1 and all(len(c) <= rag.CHUNK_CHARS for c in jp_chunks),
           f"{[len(c) for c in jp_chunks]}")
check_that("no text is lost when chunking",
           "第299文" in "".join(jp_chunks))

print()
print("=" * 70)
print("2. safe_name() refuses to escape the knowledge folder")
print("=" * 70)

check("path traversal", rag.safe_name("../../etc/passwd"), "passwd")
check("absolute path", rag.safe_name("/etc/hosts"), "hosts")
check("windows path", rag.safe_name(r"C:\Windows\notes.txt"), "notes.txt")
check("plain name untouched", rag.safe_name("report 2024.md"), "report 2024.md")
check("japanese name untouched", rag.safe_name("会議メモ.txt"), "会議メモ.txt")
check("hidden file loses the dot", rag.safe_name(".bashrc"), "bashrc")
check("control characters stripped", rag.safe_name("bad\nname.txt"), "bad_name.txt")
check("empty falls back", rag.safe_name("..."), "document")

print()
print("=" * 70)
print("3. save_upload() / remove_document()")
print("=" * 70)

path, status = rag.save_upload("notes.txt", b"first version")
check("new file saved", status, "saved")
check("landed in the knowledge folder", str(path.parent), os.environ["DOCQA_DOCS"])

_, status = rag.save_upload("notes.txt", b"first version")
check("identical re-upload is a duplicate", status, "duplicate")
check("no second copy made", len(rag.documents()), 1)

path2, status = rag.save_upload("notes.txt", b"different content")
check("same name, different content is renamed", status, "renamed")
check("renamed file keeps the extension", path2.name, "notes (2).txt")
check("both files present", len(rag.documents()), 2)

rag.save_upload("../escape.txt", b"nope")
check_that("traversal upload stayed in the folder",
           (rag.KNOWLEDGE_DIR / "escape.txt").exists()
           and not (rag.KNOWLEDGE_DIR.parent / "escape.txt").exists())

check("remove works", rag.remove_document("escape.txt"), True)
check("removing a missing file is False", rag.remove_document("ghost.txt"), False)
check("remove cannot traverse", rag.remove_document("../samples/handbook.md"), False)

for leftover in rag.documents():
    leftover.unlink()

print()
print("=" * 70)
print("4. documents() lists only what can be read")
print("=" * 70)

(rag.KNOWLEDGE_DIR / "keep.md").write_text("# keep")
(rag.KNOWLEDGE_DIR / "skip.exe").write_bytes(b"MZ")
(rag.KNOWLEDGE_DIR / ".hidden.txt").write_text("hidden")
(rag.KNOWLEDGE_DIR / "subdir").mkdir(exist_ok=True)

names = [p.name for p in rag.documents()]
check("unsupported extension ignored", "skip.exe" in names, False)
check("dotfile ignored", ".hidden.txt" in names, False)
check("directory ignored", "subdir" in names, False)
check("supported file listed", names, ["keep.md"])

print()
print("=" * 70)
print("5. read_document() handles the formats the uploader accepts")
print("=" * 70)

pdf = os.path.join(SCRATCH, "two-pager.pdf")
write_pdf(pdf, [["Meridian dispatch latency is 40 ms."],
                ["The dead letter queue fires an alert."]])
from pathlib import Path

pages = rag.read_document(Path(pdf))
check("pdf yields one piece per page", len(pages), 2)
check("page one cites p.1", pages[0][1], "p.1")
check_that("page one text extracted", "40 ms" in pages[0][0], pages[0][0][:80])
check_that("page two text extracted", "dead letter" in pages[1][0], pages[1][0][:80])

utf8 = rag.KNOWLEDGE_DIR / "utf8.txt"
utf8.write_text("価格は1,180円です。", encoding="utf-8")
check("utf-8 read", rag.read_document(utf8)[0][0], "価格は1,180円です。")

cp932 = rag.KNOWLEDGE_DIR / "cp932.txt"
cp932.write_bytes("日本語のテキスト".encode("cp932"))
check("cp932 (Excel-exported Japanese) read", rag.read_document(cp932)[0][0], "日本語のテキスト")

bom = rag.KNOWLEDGE_DIR / "bom.csv"
bom.write_bytes("\ufeffname,total\nCafé,12.50\n".encode("utf-8"))
check_that("utf-8 BOM stripped", rag.read_document(bom)[0][0].startswith("name,"),
           repr(rag.read_document(bom)[0][0][:20]))

empty = rag.KNOWLEDGE_DIR / "empty.txt"
empty.write_text("")
check("empty file reads as empty", rag.chunk_text(rag.read_document(empty)[0][0]), [])

for leftover in list(rag.documents()):
    leftover.unlink()

# --- Anything below here needs Ollama ---------------------------------------

try:
    import ollama

    ollama.list()
    ONLINE = True
except Exception as exc:
    ONLINE = False
    print(f"\n!! Ollama unreachable ({exc}); skipping sections 6-7")

def _pairs():
    """{cache key: which of .json/.npy exist} — both must, or it re-embeds."""
    grouped = {}
    for entry in rag.INDEX_DIR.iterdir():
        grouped.setdefault(entry.stem, set()).add(entry.suffix)
    return grouped


if ONLINE:
    print()
    print("=" * 70)
    print(f"6. build_index() with {EMBED_MODEL}")
    print("=" * 70)

    for name in ("handbook.md", "product-spec.txt"):
        shutil.copy(os.path.join(os.path.dirname(HERE), "samples", name),
                    rag.KNOWLEDGE_DIR / name)
    shutil.copy(pdf, rag.KNOWLEDGE_DIR / "two-pager.pdf")

    index = rag.build_index(EMBED_MODEL)
    check("no errors", index["errors"], [])
    check("three files indexed", len(index["files"]), 3)
    check("everything was embedded fresh", index["embedded"], 3)
    check("vector count matches chunk count",
          index["vectors"].shape[0], len(index["chunks"]))
    check_that("vectors are L2-normalised",
               abs(float((index["vectors"][0] ** 2).sum()) - 1.0) < 1e-4)
    check_that("pdf chunks carry a page label",
               any(c["loc"] == "p.2" for c in index["chunks"]))

    again = rag.build_index(EMBED_MODEL)
    check("second build embeds nothing", again["embedded"], 0)
    check("cached index is identical",
          [c["text"] for c in again["chunks"]], [c["text"] for c in index["chunks"]])

    # Editing a file must invalidate its cache: the key is the content hash.
    (rag.KNOWLEDGE_DIR / "handbook.md").write_text("# Kettleworks\n\nCore hours moved to 09:00.")
    edited = rag.build_index(EMBED_MODEL)
    check("edited file is re-embedded", edited["embedded"], 1)
    check_that("old text is gone from the index",
               not any("37.5 hours" in c["text"] for c in edited["chunks"]))

    (rag.KNOWLEDGE_DIR / "two-pager.pdf").unlink()
    pruned = rag.build_index(EMBED_MODEL)
    check("removed file drops out", len(pruned["files"]), 2)
    check_that("its chunks are gone from the index",
               not any(c["file"] == "two-pager.pdf" for c in pruned["chunks"]))
    check("its cached vectors were deleted from disk",
          len(list(rag.INDEX_DIR.iterdir())), 2 * len(pruned["files"]))

    check_that("no orphaned cache files are left behind",
               all(len(v) == 2 for v in _pairs().values()), _pairs())

    tagged = rag.build_index(EMBED_MODEL + ":latest")
    check("':latest' reuses the same cached vectors", tagged["embedded"], 0)

    scanned = rag.KNOWLEDGE_DIR / "scanned.pdf"
    write_pdf(str(scanned), [[]])          # a page with no text layer
    broken = rag.build_index(EMBED_MODEL)
    check("text-free pdf is reported, not indexed", len(broken["errors"]), 1)
    check_that("the error explains why",
               "OCR" in broken["errors"][0][1], broken["errors"][0][1])
    scanned.unlink()

    print()
    print("=" * 70)
    print("7. search() puts the right passage first")
    print("=" * 70)

    shutil.copy(os.path.join(os.path.dirname(HERE), "samples", "handbook.md"),
                rag.KNOWLEDGE_DIR / "handbook.md")
    index = rag.build_index(EMBED_MODEL)

    queries = [
        ("How many days of annual leave do I get?", "25 days", "handbook.md"),
        ("What is the p99 dispatch latency target?", "250 ms", "product-spec.txt"),
        ("Which database backs the queue?", "PostgreSQL", "product-spec.txt"),
        ("How much can I spend on lunch abroad?", "£50", "handbook.md"),
        ("What happens to a job after four failures?", "dead letter", "product-spec.txt"),
    ]
    for question, needle, expected_file in queries:
        hits = rag.search(index, question, EMBED_MODEL)
        top = hits[0]
        found = any(needle.lower() in h["text"].lower() for h in hits)
        check_that(f"{question!r}\n         -> {top['file']} ({top['score']:.2f})",
                   found and top["file"] == expected_file,
                   f"{needle!r} in top-{len(hits)}: {found}; wanted {expected_file}")

    # The scores below are why WEAK_MATCH is only a hint: the two ranges are
    # close enough that a hard cutoff would drop real answers.
    on_topic = min(rag.search(index, q, EMBED_MODEL)[0]["score"]
                   for q, _, _ in queries)
    off_topic = max(rag.search(index, q, EMBED_MODEL)[0]["score"] for q in
                    ("Who won the 1998 World Cup?", "How do I bake sourdough bread?",
                     "What is the capital of Peru?", "recipe for tomato soup"))
    print(f"         (worst relevant {on_topic:.2f} vs best irrelevant {off_topic:.2f})")
    check_that("relevant questions outscore unrelated ones",
               on_topic > off_topic, f"{on_topic:.2f} <= {off_topic:.2f}")
    check_that(f"unrelated questions fall under WEAK_MATCH ({rag.WEAK_MATCH})",
               off_topic < rag.WEAK_MATCH, f"best irrelevant scored {off_topic:.2f}")

    check("search on an empty index returns nothing",
          rag.search({"chunks": [], "vectors": None}, "anything", EMBED_MODEL), [])

    print()
    print("=" * 70)
    print("8. search_query() folds in the previous turn")
    print("=" * 70)

    history = [{"role": "user", "content": "What is the holiday allowance?"},
               {"role": "assistant", "content": "25 days."}]
    check_that("a short follow-up borrows context",
               "holiday allowance" in rag.search_query("And after five years?", history))
    check("a self-contained question is left alone",
          rag.search_query("What is the meal allowance while travelling abroad?", history),
          "What is the meal allowance while travelling abroad?")
    check("no history, no change", rag.search_query("Why?", []), "Why?")
    check_that("a pronoun triggers folding even in a long question",
               "holiday allowance" in rag.search_query(
                   "Does it apply to people who joined during the last quarter?", history))
    check("a new topic in a long question is not folded",
          rag.search_query("Which database backs the Meridian job queue in production?",
                           history),
          "Which database backs the Meridian job queue in production?")

print()
print("=" * 70)
print(f"{passed} passed, {failed} failed")
print("=" * 70)
shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(1 if failed else 0)
