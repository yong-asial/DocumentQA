# Stop Pasting Your Documents Into Someone Else's Chatbot

## A question-and-answer tool for your own files that never leaves your laptop

You know the folder. Staff handbook, a couple of contracts, last year's
technical spec, meeting notes nobody has opened since, the PDF someone emailed
round in March. Somewhere in there is the answer to the question you have right
now, and there are two unappealing ways to find it: open files one at a time
and skim until something looks familiar, or paste chunks into a chatbot and let
a company you've never met read your handbook.

I've done both. The second bothers me more than it seems to bother most people.
It isn't only that the documents get uploaded — it's what's in them. A staff
handbook has your salary bands. A contract has your client's terms. Meeting
notes have the thing that was said before it was decided. Those are exactly the
documents you'd never email to a stranger, and pasting them into a text box is
emailing them to a stranger with extra steps.

There's a third option now, and it's finally good enough to bother with. A
model that can read a folder of your documents and answer questions about them,
with citations, runs on an ordinary laptop, offline, for nothing. No account, no
API key, no upload. This post is the build.

---

## What you get

A page in your browser with a sidebar and a chat box. The sidebar is your
knowledge base — every document the app can see, and buttons to add or remove
them. The chat box answers questions using those documents and nothing else.

![A cited answer, and a question the documents don't cover](images/app-answer.png)

Two things in that screenshot matter more than the answer itself.

The first is `[2]`. Every claim carries a marker pointing at the passage it came
from, and the **Sources** panel underneath shows those passages verbatim, so you
can check the answer against the document in about four seconds.

The second is the reply below it. "What is the company's parental leave policy?"
is a perfectly reasonable question that these documents happen not to answer, and
the model says so instead of writing three confident paragraphs about parental
leave from whatever it absorbed during training. That refusal is the feature. A
tool that answers everything is worse than useless for this job, because you
can't tell the real answers from the invented ones.

Setup takes about 15 minutes. After that it's two or three seconds a question.

Worth saying plainly up front: this replaces the searching, not the reading. It
finds the paragraph and tells you what it says. For anything that matters you
open the source and read it yourself, which is what the citations are for.

---

## What you need first

- A Mac or Windows laptop from the last four years or so. Both models run
  locally, which is the only real requirement here.
- 8 GB of RAM. The model that reads your documents is tiny; the one that writes
  the answers is the one that wants memory.
- About 5 GB of free disk for the two downloads.

---

## Two things to get out of the way

**This was built on a Mac.** Ollama, Python and Streamlit all run on Windows
perfectly well, so I expect the whole thing works there too. Where something
differs on Windows I've put in a note:

> **On Windows:** notes like this one.

Take those as the Windows equivalents as far as I know them, not as steps I've
verified end to end.

**Check the licence before you use this for paid work.** Free to download and
free to use in a business are two different things, and it's easy to conflate
them because nothing in the process ever asks you to agree to anything.
`ollama pull` just downloads. Every model in the library comes with its own
terms and they vary a lot. Some are permissive, some are research-only, some are
fine until you cross a revenue or user threshold, some put conditions on what
you're allowed to do with the output.

This app pulls two models, so that's two licences to read, and they are not the
same licence. Sizes within one family don't necessarily match either, so check
the tag you actually pulled rather than the family name. Locally:

```bash
ollama show llama3:8b --license
ollama show nomic-embed-text --license
```

Read those and the model cards on the vendors' own sites before you point this
at a client's contracts.

---

## Step 1: Install Ollama

Ollama runs AI models on your computer. After the initial model download it
doesn't talk to the internet.

Get it from **[ollama.com](https://ollama.com)**, install it like anything else,
and open it once. A small llama shows up in your menu bar on a Mac or the system
tray on Windows, which means the engine is running. No signup, no account, no
card.

> **On Windows:** you get a single `OllamaSetup.exe`, and it installs into your
> own user folder rather than `Program Files`, so it won't ask for an admin
> password. It does add `ollama` to your `PATH`, but a terminal window you
> already had open won't have picked that up. Close it and open a fresh one
> before Step 2, or you'll get `'ollama' is not recognized as an internal or
> external command` and assume something went wrong with the install.

---

## Step 2: Get the two models

Open a terminal. On a Mac, `Cmd+Space`, type Terminal, Enter. On Windows, Start
key, type Command Prompt, Enter.

> **On Windows:** PowerShell works just as well as Command Prompt and pastes with
> `Ctrl+V` like a normal application, where the old Command Prompt may want a
> right-click instead. Either is fine for everything in this post. The one thing
> to avoid is WSL. Ollama installed inside WSL is a separate engine from Ollama
> installed on Windows, and you'll download the models twice before working out
> why the app can't see them.

This is the one real difference from a normal chatbot setup: you need two
models, and they do completely different jobs.

```bash
ollama pull nomic-embed-text
```

274 MB, and it never writes a word of English. Its only job is to turn a chunk
of text into a list of 768 numbers, positioned so that two chunks about the same
thing end up near each other. That's what makes "how much holiday do I get?"
find a paragraph headed "## Holiday" that never uses the word "get".

```bash
ollama pull llama3:8b
```

4.7 GB, and this is the one that writes the answers. It never sees your library
— only the five passages the first model picked out, plus your question.

> **On Windows:** models go to `C:\Users\<you>\.ollama\models`, so the 5 GB has
> to be free on `C:` specifically. A spacious `D:` drive won't help you. The Mac
> equivalent is `~/.ollama/models`.

Any chat model in Ollama will work here — the dropdown in the app lists whatever
you have — but see the table at the end before you assume they're
interchangeable. They are not, and the way they differ is not the way I
expected.

---

## Step 3: Five Python libraries

Same terminal:

```bash
pip install streamlit ollama numpy pypdf python-docx
```

streamlit makes the web page, ollama talks to the engine, numpy does the
maths that finds the right passage, and pypdf and python-docx pull the text out
of PDFs and Word files.

If `pip` isn't recognised, get Python from [python.org](https://python.org) and
tick "Add Python to PATH" while installing.

> **On Windows:** Python isn't preinstalled, so you'll almost certainly need that
> download, and "Add Python to PATH" on the first installer screen is the
> checkbox everyone skips. Avoid the Microsoft Store version of Python too; its
> sandboxed file permissions produce strange Streamlit failures that are no fun
> to debug. Once it's in, use:
>
> ```
> py -m pip install streamlit ollama numpy pypdf python-docx
> ```
>
> `py -m pip` rather than plain `pip` makes sure you're installing into the same
> Python that ends up running the app.

On a Mac you may get `error: externally-managed-environment` instead. That's a
Python safety guard, not something you broke. Either use
`pip3 install --user streamlit ollama numpy pypdf python-docx`, or set up a
virtual environment in the project folder with
`python3 -m venv .venv && source .venv/bin/activate` and install inside that.

---

## Step 4: Get the app

Copying a few hundred lines out of a blog post is a great way to lose a bracket
somewhere on line 300, so download it instead:

```bash
cd ~/Desktop
git clone https://github.com/yong-asial/DocumentQA.git
cd DocumentQA
```

If you don't have `git`, open [the repository][repo] in your browser, click the
green **Code** button, choose **Download ZIP**, and unzip it onto your Desktop.
GitHub names the unzipped folder `DocumentQA-main`, so rename it to `DocumentQA`
and the commands in the next step will match.

The repo pins the same five libraries from Step 3 in `app/requirements.txt`, so
`pip install -r app/requirements.txt` from inside the folder does the whole of
Step 3 in one line.

> **On Windows:** `cd %USERPROFILE%\Desktop` first, and if OneDrive is syncing
> your Desktop the real path is `%USERPROFILE%\OneDrive\Desktop`. Run
> `dir %USERPROFILE%` to see which of the two you have. The ZIP route works the
> same; right-click the download and choose **Extract All**.

You don't need to read the code to use it. But the part people expect to be
complicated is worth showing, because it isn't.

**Turning text into numbers** is one call to Ollama and a little tidying after
it:

```python
reply = ollama.embed(model=model, input=window)
vectors.extend(reply["embeddings"])

array = np.asarray(vectors, dtype=np.float32)
norms = np.linalg.norm(array, axis=1, keepdims=True)
return array / np.maximum(norms, 1e-12)
```

That last line scales every vector to length 1. It looks like housekeeping and
it's actually the whole reason the next part is one line.

**Finding the right passage** is a multiplication:

```python
query = embed([question], embed_model, is_query=True)[0]
scores = index["vectors"] @ query
```

`index["vectors"]` is every chunk of every document, stacked. That `@` compares
the question against all of them at once and hands back a score for each. Take
the best five and you're done — 9 milliseconds across 300 passages on my
laptop.

This is the part I'd tell anyone building something similar. Retrieval-augmented
generation has an industry of vector databases around it, and at this size you
don't need one. A dot product over a numpy array is the same maths, it's
instant, and it's a dependency you never have to maintain.

**Getting the answer** is the same seven lines any chatbot uses, with the
retrieved passages pasted into the prompt. The prompt is the interesting half,
and it's just English:

```python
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
```

The second rule is there because of a bug I spent an afternoon on. My first
version of this prompt was shorter and stricter, and the app kept refusing
questions whose answers were sitting right there in the context. Ask "how many
unused holiday days can I carry over?" and it would say it couldn't find that,
while source [2] plainly read *"Up to 5 unused days carry over into the next
year."* Ten of twelve test questions answered, two refused for no reason.

The model wasn't failing to retrieve. It was failing to read. Adding *"Read
every source before you answer"* — and, importantly, moving the refusal from a
rule it could reach for immediately to one gated behind *"only when you have
read all of them"* — took it to eleven of twelve.

I also tried the obvious fix of softening the refusal rule generally. That
answered both missing questions and broke something worse: asked about a
parental leave policy the documents don't contain, the model replied *"I'm ready
to answer your question. Please go ahead and ask it!"* Refusing well and
answering well pull against each other, and the wording above is the balance I
landed on. If you change one rule, re-run `tests/test_qa.py` before you trust
it.

---

## Step 5: Run it

Back in the terminal:

```bash
cd ~/Desktop/DocumentQA
streamlit run app/app.py
```

On a Mac you can also just double-click `run.command` in the folder, which
starts Ollama first if it isn't already running.

> **On Windows:** backslashes, and it's safest to spell the path out:
>
> ```
> cd %USERPROFILE%\Desktop\DocumentQA
> py -m streamlit run app\app.py
> ```
>
> In PowerShell, use `cd $HOME\Desktop\DocumentQA` instead. If bare `streamlit`
> isn't recognised, `py -m streamlit` always works; it's the same program found
> a more reliable way. `run.command` is a Mac double-click launcher and won't do
> anything useful on Windows. You may also get a firewall prompt the first time,
> which you can safely cancel, since nothing here needs to accept connections
> from anywhere.

The browser opens by itself, and the first time it will be empty:

![The app before you have added any documents](images/app-empty.png)

Your knowledge base is the `documents` folder inside the project. Two ways to
fill it: drop files straight into that folder in Finder or Explorer, or use
**Add documents** in the sidebar, which copies them into the same place. Either
way they're still there tomorrow. It reads `.txt`, `.md`, `.csv`, `.log`,
`.json`, `.pdf` and `.docx`.

No documents to hand? Click **Load example documents** and it copies in the
three I used for testing — an English staff handbook, an English technical spec
and some Japanese meeting notes — so you have something to ask about
immediately.

Then ask. The first question takes about six seconds while the model loads into
memory; after that it's two to three seconds each. Open the **Sources** panel
under any answer and you get the passages it actually used, with a match score:

![The Sources panel, showing the passages behind an answer](images/app-sources.png)

That screenshot shows something worth understanding. The top-scoring passage,
`[1]` at 0.71, is about *expenses* — it doesn't contain the answer at all. The
answer came from `[2]` at 0.62. Similarity search gets you close, not exact, and
that's precisely why five passages go to the model instead of one. If you ever
build this yourself and find it retrieving one chunk to save tokens, this is the
failure you'll get.

To remove a document, click the **✕** next to it. It asks first, because it
deletes the actual file from the actual folder — this is a file manager as well
as a chat window, and I'd rather it were annoying than surprising.

`Ctrl+C` in the terminal stops it. Tomorrow, same two commands. (That's `Ctrl`
and not `Cmd`, even on a Mac.)

---

## What it gets wrong

I'd rather you hear these from me than find them at the wrong moment.

**Ask in the language the document is written in.** `nomic-embed-text` is
English-centric. Asked in Japanese, the Japanese meeting notes come first with a
score of 0.70. Asked the same thing in English — "how much is the monthly rent
for the new office?" — the *English* handbook wins at 0.59 and the answer is
missed entirely. Same-language questions are fine in either language; it's
crossing over that fails. If your folder mixes languages, `ollama pull bge-m3`
and pick it in the Models dropdown.

**Questions that need a comparison get declined.** "Do I need a receipt for a
£20 taxi?" requires noticing that £20 is under the £25 threshold in the
handbook. An 8B model usually says it can't find the answer instead. Ask for the
rule — "what's the receipt threshold?" — rather than the verdict. This is the
twelfth question that prompt fix didn't rescue.

**Scanned PDFs don't work.** A PDF with no text layer is listed as skipped, with
a note saying why. There's no OCR here.

**The match score is a hint, not a guarantee.** I measured relevant questions at
0.57–0.70 and irrelevant ones at 0.41–0.63. Those ranges overlap, so there's no
threshold that separates them, and the app doesn't pretend otherwise — the score
is displayed, and the refusal rule in the prompt does the actual work.

---

## So, was it worth it?

You now have something that reads a folder of your own documents and answers
questions about them, with citations, for nothing per question, on a plane, with
no subscription and no data processing agreement to read. The documents never
leave the folder they're already in.

The thing that surprised me had nothing to do with accuracy. I tested two chat
models against eleven questions with known answers:

| Model | Facts right | Cited the right file | Refused correctly |
|---|---|---|---|
| `llama3:8b` | **11/11** | **11/11** | **3/3** |
| `mistral-openorca:7b` | 11/11 | 1/11 | 3/3 |

Read that second row twice. `mistral-openorca` got every single fact right and
refused every question it should have refused. It also almost never told me
where anything came from. If I'd tested only for correct answers I'd have called
them equivalent and shipped either one.

An answer you can't trace isn't much use in the situation this tool exists for —
you're asking because you don't already know, which means you can't tell a good
answer from a plausible one without opening the source. Citations aren't a nice
touch on top of a document Q&A tool. They're the part that makes it a tool
rather than a party trick, and they're the first thing I'd check on any model
you swap in.

The code is on [GitHub][repo]. It's two files — a Streamlit page and a
retrieval module you can read in a sitting — and the answer prompt is English
you can edit in a text editor — point it at your own folder,
change the rules to suit your own documents, or lift the dot product into
something of your own. The same pattern works for a wiki export, a codebase, a
year of meeting notes, or any other pile of text you'd rather ask than search.

Technical detail — how the chunking works, why the cache is keyed by file
contents, the full measurement tables — is in [app/README.md](app/README.md).

[repo]: https://github.com/yong-asial/DocumentQA
