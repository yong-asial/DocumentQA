"""
Private Document Q&A
Ask questions about your own files. The documents are read from a folder on
this machine, and both the embedding model and the chat model run here under
Ollama. Nothing is uploaded anywhere.
"""

import streamlit as st

import rag

# How many previous turns to carry into the next question. Two exchanges is
# enough for "and the second one?" to resolve, and short enough that the
# retrieved sources still dominate the answer.
HISTORY_TURNS = 2

st.set_page_config(page_title="Private Document Q&A", page_icon="📚", layout="wide")
st.title("📚 Private Document Q&A")
st.caption(
    "Ask questions about your own documents. "
    "Runs entirely on this computer — nothing is uploaded."
)

chat_models, embed_models = rag.list_models()

if not chat_models or not embed_models:
    missing = []
    if not embed_models:
        missing.append("`ollama pull nomic-embed-text`   (274 MB — turns text into vectors)")
    if not chat_models:
        missing.append("`ollama pull llama3:8b`          (4.7 GB — writes the answers)")
    st.error(
        "This app needs two models and at least one is missing.\n\n"
        + "\n\n".join(missing)
        + "\n\nRun the command above in a terminal, then reload this page. "
        "If they are already installed, check the Ollama app is running."
    )
    st.stop()


def show_sources(hits) -> None:
    """The passages behind an answer, verbatim.

    st.code rather than st.caption: a passage is document text, not markdown,
    and letting Streamlit interpret it turns a heading in the source into a
    heading on the page — which misrepresents what the model was actually
    given. The height cap keeps five sources browsable.
    """
    with st.expander(f"Sources ({len(hits)})"):
        for number, hit in enumerate(hits, start=1):
            label = f"{hit['file']}{' ' + hit['loc'] if hit['loc'] else ''}"
            st.markdown(f"**[{number}] {label}** · match {hit['score']:.2f}")
            st.code(hit["text"], language=None, wrap_lines=True, height=180)


# --- Sidebar: the knowledge base ---------------------------------------------

with st.sidebar:
    st.subheader("Knowledge base")
    st.caption(f"Folder: `{rag.KNOWLEDGE_DIR}`")

    with st.expander("Models", expanded=False):
        chat_model = st.selectbox("Answers written by", chat_models)
        embed_model = st.selectbox(
            "Text understood by", embed_models,
            help="Changing this re-reads every document, which takes a moment.",
        )

    # The key is what lets the uploader be emptied after a save: Streamlit
    # rebuilds a widget from scratch when its key changes. Without that the
    # file stays listed in the uploader as well as in the document list below,
    # and removing the document leaves a chip behind that looks like it is
    # still there. It also means the same file can be re-added later.
    round_number = st.session_state.setdefault("upload_round", 0)
    uploads = st.file_uploader(
        "Add documents",
        type=sorted(s.lstrip(".") for s in rag.SUPPORTED),
        accept_multiple_files=True,
        key=f"uploads-{round_number}",
        help="Copied into the folder above, so they are still there next time.",
    )

if uploads:
    saved, duplicate, renamed = [], [], []
    for file in uploads:
        _, status = rag.save_upload(file.name, file.getvalue())
        {"saved": saved, "duplicate": duplicate, "renamed": renamed}[status].append(file.name)

    if saved:
        st.session_state["notice"] = ("success", f"Added {len(saved)} document(s).")
    if renamed:
        st.session_state["notice"] = (
            "warning",
            f"{', '.join(renamed)}: a different file already had that name, "
            "so the new one was saved alongside it.",
        )
    if duplicate and not saved and not renamed:
        st.session_state["notice"] = (
            "info", f"{', '.join(duplicate)} was already in the knowledge base.")

    st.session_state["upload_round"] = round_number + 1
    st.rerun()


# --- Build (or reuse) the index ----------------------------------------------

def folder_signature() -> tuple:
    """Changes whenever a document is added, edited or removed."""
    return tuple((p.name, p.stat().st_size, int(p.stat().st_mtime))
                 for p in rag.documents())


@st.cache_resource(show_spinner=False)
def get_index(embed_model: str, signature: tuple):
    """Index the folder. Cached on (model, folder contents), so a rerun that
    changed nothing — clicking a button, typing in the box — is free.

    `signature` is unused inside the function on purpose: it is the cache key.
    """
    return rag.build_index(embed_model, on_progress=_progress)


def _progress(done: int, total: int, name: str) -> None:
    status = st.session_state.get("status_box")
    if status:
        status.update(label=f"Reading {name} ({done}/{total})…")


documents = rag.documents()

if not documents:
    index = get_index(embed_model, folder_signature())
else:
    with st.status("Reading your documents…", expanded=False) as status:
        st.session_state["status_box"] = status
        index = get_index(embed_model, folder_signature())
        st.session_state["status_box"] = None
        if index["embedded"]:
            status.update(label=f"Read {index['embedded']} new document(s).",
                          state="complete")
        else:
            status.update(label=f"{len(index['chunks'])} passages ready.",
                          state="complete")


# --- Sidebar: what is in the library, and removing things --------------------

with st.sidebar:
    if index["errors"]:
        for name, error in index["errors"]:
            st.warning(f"Skipped **{name}** — {error}")

    if not documents:
        st.info("No documents yet. Add some above.")
        if rag.SAMPLES_DIR.is_dir() and st.button("Load example documents"):
            rag.copy_samples()
            st.rerun()
    else:
        chunk_count = {f["name"]: f["chunks"] for f in index["files"]}
        st.caption(f"{len(documents)} document(s), {len(index['chunks'])} passages")

        pending = st.session_state.get("confirm_delete")
        for path in documents:
            row, button = st.columns([5, 1], vertical_alignment="center")
            passages = chunk_count.get(path.name)
            row.markdown(
                f"{path.name}  \n"
                f"<span style='color:#888;font-size:0.8em'>"
                f"{path.stat().st_size / 1024:.0f} KB"
                f"{f' · {passages} passages' if passages else ' · not indexed'}"
                f"</span>",
                unsafe_allow_html=True,
            )
            # Two steps, because this deletes the user's actual file.
            if button.button("✕", key=f"del-{path.name}", help="Remove this document"):
                st.session_state["confirm_delete"] = path.name
                st.rerun()

        if pending:
            st.warning(f"Remove **{pending}** from the folder? This deletes the file.")
            yes, no = st.columns(2)
            if yes.button("Remove", type="primary", use_container_width=True):
                rag.remove_document(pending)
                st.session_state.pop("confirm_delete", None)
                st.rerun()
            if no.button("Cancel", use_container_width=True):
                st.session_state.pop("confirm_delete", None)
                st.rerun()

    st.divider()
    if st.button("Clear conversation", use_container_width=True):
        st.session_state["messages"] = []
        st.rerun()


# --- Notices from the last rerun ---------------------------------------------

notice = st.session_state.pop("notice", None)
if notice:
    getattr(st, notice[0])(notice[1])


# --- Conversation ------------------------------------------------------------

messages = st.session_state.setdefault("messages", [])

for message in messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("sources"):
            show_sources(message["sources"])

if not index["chunks"]:
    st.info("Add a document in the sidebar, then ask a question about it.")
    st.stop()

question = st.chat_input("Ask something about your documents…")

if question:
    messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        # Only the previous turns' plain text goes back to the model — not the
        # sources block, which would blow up the context after a few questions.
        history = [{"role": m["role"], "content": m["content"]}
                   for m in messages[:-1]][-HISTORY_TURNS * 2:]

        with st.spinner("Searching your documents…"):
            hits = rag.search(index, rag.search_query(question, history), embed_model)

        if hits and hits[0]["score"] < rag.WEAK_MATCH:
            st.caption(
                "Nothing in the documents looks like a close match — "
                "the answer below may be a refusal."
            )

        try:
            reply = st.write_stream(rag.answer(question, hits, chat_model, history))
        except Exception as exc:
            reply = f"The model failed to answer: {exc}"
            st.error(reply)
            hits = []

        if hits:
            show_sources(hits)

    messages.append({"role": "assistant", "content": reply, "sources": hits})
