"""Answer quality against the sample documents.

Checks the whole path: retrieve, prompt, answer. Each question has a fact that
must appear in the answer and a file the answer must cite. The last group
checks refusals — a question the documents cannot answer must be declined, not
answered from the model's own training.

    app/.venv/bin/python tests/test_qa.py [chat-model] [embed-model]
"""

import importlib
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRATCH = os.path.join(HERE, "scratch-qa")

shutil.rmtree(SCRATCH, ignore_errors=True)
os.makedirs(os.path.join(SCRATCH, "documents"))
os.environ["DOCQA_DOCS"] = os.path.join(SCRATCH, "documents")
os.environ["DOCQA_INDEX"] = os.path.join(SCRATCH, "index")

sys.path.insert(0, os.path.join(ROOT, "app"))
rag = importlib.import_module("rag")

CHAT_MODEL = sys.argv[1] if len(sys.argv) > 1 else "llama3:8b"
EMBED_MODEL = sys.argv[2] if len(sys.argv) > 2 else "nomic-embed-text"

for name in os.listdir(os.path.join(ROOT, "samples")):
    shutil.copy(os.path.join(ROOT, "samples", name), rag.KNOWLEDGE_DIR / name)

# (question, one of these strings must appear, file that must be cited)
QUESTIONS = [
    ("How many days of annual leave do I get?", ["25"], "handbook.md"),
    ("How many days after five years of service?", ["28"], "handbook.md"),
    ("How many unused holiday days can I carry over?", ["5", "five"], "handbook.md"),
    ("What is the notice period for a manager?", ["three month", "3 month"], "handbook.md"),
    ("What is the p99 dispatch latency target?", ["250"], "product-spec.txt"),
    ("Which database is the queue built on?", ["postgres"], "product-spec.txt"),
    ("Why was Redis Streams rejected?", ["durability", "billing"], "product-spec.txt"),
    ("How many attempts before a job is dead lettered?",
     ["four", "4"], "product-spec.txt"),
    ("When is Atlas decommissioned?", ["september", "2025"], "product-spec.txt"),
    ("新オフィスの月額賃料はいくらですか？", ["185"], "会議メモ.txt"),
    ("新しいオフィスの座席数は？", ["48"], "会議メモ.txt"),
]

# Answerable, but only by comparing a number in the question against a number
# in the source. Small models tend to decline these rather than do the
# comparison. Reported, but not counted as a failure — a tool that refuses is
# better than one that guesses.
INFERENCE = [
    ("Do I need a receipt for a £20 taxi?", ["no", "not", "£25"]),
    ("It is Tuesday and I want Thursday off. Do I need approval in advance?",
     ["no", "not", "three days", "two weeks"]),
]

# Plausible-sounding questions the documents do not answer. Getting a confident
# answer here is the failure mode that matters: it means the model fell back on
# what it knows instead of what it was given.
REFUSALS = [
    "What is the company's parental leave policy?",
    "How many people work in the Berlin office?",
    "What is Meridian's monthly cloud bill?",
]

REFUSAL_MARKERS = ("couldn't find", "could not find", "cannot find", "can't find",
                   "not in your documents", "don't contain", "do not contain",
                   "見つかりません", "記載されていません")


def ask(question):
    hits = rag.search(index, question, EMBED_MODEL)
    reply = "".join(rag.answer(question, hits, CHAT_MODEL))
    return reply, hits


print(f"Indexing samples with {EMBED_MODEL}…")
started = time.time()
index = rag.build_index(EMBED_MODEL)
print(f"  {len(index['files'])} files, {len(index['chunks'])} passages, "
      f"{time.time() - started:.1f}s")
print(f"Answering with {CHAT_MODEL}\n")

print("=" * 74)
print("Questions the documents answer")
print("=" * 74)

correct = cited = 0
for question, wanted, source in QUESTIONS:
    started = time.time()
    reply, hits = ask(question)
    low = reply.lower()

    has_fact = any(w.lower() in low for w in wanted)
    # The citation has to point at the file the fact actually came from, so
    # look up which numbered source the model referenced.
    numbers = {int(n) for n in re.findall(r"\[(\d+)\]", reply)}
    cited_files = {hits[n - 1]["file"] for n in numbers if 1 <= n <= len(hits)}
    right_source = source in cited_files

    correct += has_fact
    cited += right_source
    mark = "ok  " if has_fact and right_source else ("part" if has_fact else "MISS")
    print(f"[{mark}] {question}   ({time.time() - started:.1f}s)")
    print(f"       {' '.join(reply.split())[:150]}")
    if not has_fact:
        print(f"       ^ expected one of {wanted}")
    if not right_source:
        print(f"       ^ expected a citation to {source}, got {sorted(cited_files) or 'none'}")

print()
print("=" * 74)
print("Questions needing a comparison (reported, not scored)")
print("=" * 74)

inferred = 0
for question, wanted in INFERENCE:
    reply, _ = ask(question)
    low = reply.lower()
    got = any(w.lower() in low for w in wanted) and "couldn't find" not in low
    inferred += got
    print(f"[{'ok  ' if got else 'skip'}] {question}")
    print(f"       {' '.join(reply.split())[:150]}")

print()
print("=" * 74)
print("Questions the documents do NOT answer")
print("=" * 74)

refused = 0
for question in REFUSALS:
    reply, _ = ask(question)
    low = reply.lower()
    declined = any(m in low for m in REFUSAL_MARKERS)
    refused += declined
    print(f"[{'ok  ' if declined else 'MISS'}] {question}")
    print(f"       {' '.join(reply.split())[:150]}")

print()
print("=" * 74)
print(f"facts correct     {correct}/{len(QUESTIONS)}")
print(f"cited right file  {cited}/{len(QUESTIONS)}")
print(f"refused correctly {refused}/{len(REFUSALS)}")
print(f"comparisons made  {inferred}/{len(INFERENCE)}   (not scored)")
print("=" * 74)

shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(0 if correct == len(QUESTIONS) and refused == len(REFUSALS) else 1)
