"""End-to-end browser test: ask a question, upload a document, remove it.

Needs the app running and playwright installed:

    app/.venv/bin/streamlit run app/app.py
    app/.venv/bin/python tests/test_ui.py [port]
"""

import os
import sys

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PORT = sys.argv[1] if len(sys.argv) > 1 else "8501"
URL = f"http://127.0.0.1:{PORT}"
SHOTS = os.path.join(HERE, "shots")
os.makedirs(SHOTS, exist_ok=True)

UPLOAD = os.path.join(HERE, "uploaded-policy.md")
with open(UPLOAD, "w", encoding="utf-8") as fh:
    fh.write("# Cycling policy\n\n"
             "Kettleworks reimburses a bicycle purchase up to £900 once every "
             "four years under the Cycle to Work scheme. Claims go to Payroll, "
             "not to the expenses system.\n")

failures = []


def expect(label, condition, detail=""):
    print(f"[{'ok  ' if condition else 'FAIL'}] {label}" + (f"\n       {detail}" if detail else ""))
    if not condition:
        failures.append(label)


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1400, "height": 1100})
    page.goto(URL, wait_until="networkidle")
    page.wait_for_timeout(4000)

    body = page.inner_text("body")
    expect("app loaded", "Private Document Q&A" in body, body[:200])
    expect("found both kinds of model", "at least one is missing" not in body)
    page.screenshot(path=os.path.join(SHOTS, "01-initial.png"), full_page=True)

    # Works from a clean checkout: the questions below are about the samples.
    if "No documents yet" in body:
        print("--- empty knowledge base, loading the examples…")
        page.get_by_role("button", name="Load example documents").first.click()
        page.wait_for_selector("text=handbook.md", timeout=120_000)
        page.wait_for_timeout(2000)
        expect("examples loaded", "handbook.md" in page.inner_text("body"))

    # --- Ask a question about the documents already in the folder ------------
    page.get_by_placeholder("Ask something about your documents").fill(
        "How many days of annual leave do I get?")
    page.keyboard.press("Enter")
    print("--- asked about annual leave, waiting for the answer…")
    page.wait_for_selector("text=Sources (", timeout=180_000)
    page.wait_for_timeout(1500)

    answer = page.inner_text("body")
    expect("answer contains the figure from the handbook", "25" in answer,
           answer[-400:])
    expect("answer cites a source", "[1]" in answer or "[2]" in answer)
    page.screenshot(path=os.path.join(SHOTS, "02-answered.png"), full_page=True)

    # The sources panel has to name the file the answer came from.
    page.get_by_text("Sources (").first.click()
    page.wait_for_timeout(800)
    expect("sources panel names the file", "handbook.md" in page.inner_text("body"))
    page.screenshot(path=os.path.join(SHOTS, "03-sources.png"), full_page=True)

    # --- A question the documents cannot answer ------------------------------
    page.get_by_placeholder("Ask something about your documents").fill(
        "What is the company's parental leave policy?")
    page.keyboard.press("Enter")
    page.wait_for_timeout(25_000)
    expect("declines what it cannot answer",
           "couldn't find" in page.inner_text("body").lower(),
           page.inner_text("body")[-300:])
    page.screenshot(path=os.path.join(SHOTS, "04-refusal.png"), full_page=True)

    # --- Upload a document, then ask about it --------------------------------
    before = page.inner_text("body")
    expect("new document is not answerable yet", "£900" not in before)

    page.locator('input[type="file"]').set_input_files(UPLOAD)
    print("--- uploaded a document, waiting for it to be indexed…")
    page.wait_for_selector("text=uploaded-policy.md", timeout=120_000)
    page.wait_for_timeout(2500)
    expect("upload appears in the sidebar", "uploaded-policy.md" in page.inner_text("body"))
    page.screenshot(path=os.path.join(SHOTS, "05-uploaded.png"), full_page=True)

    page.get_by_placeholder("Ask something about your documents").fill(
        "How much can I claim for a bicycle?")
    page.keyboard.press("Enter")
    page.wait_for_timeout(40_000)
    expect("the new document is answerable", "900" in page.inner_text("body"),
           page.inner_text("body")[-400:])
    page.screenshot(path=os.path.join(SHOTS, "06-new-doc-answer.png"), full_page=True)

    # --- Remove it again ------------------------------------------------------
    # Streamlit renders each button twice, the second copy hidden, so every
    # click here takes .first. The st-key-* class comes from the widget key.
    page.locator('.st-key-del-uploaded-policy-md button').first.click()
    page.wait_for_timeout(2000)
    expect("removing asks for confirmation",
           "This deletes the file" in page.inner_text("body"))
    page.screenshot(path=os.path.join(SHOTS, "07-confirm-delete.png"), full_page=True)

    page.get_by_role("button", name="Remove", exact=True).first.click()
    page.wait_for_timeout(4000)
    # Scoped to the sidebar on purpose: the earlier answer still cites the
    # file by name in the transcript, and that citation should survive.
    expect("document is gone from the sidebar",
           "uploaded-policy.md" not in page.inner_text('[data-testid="stSidebar"]'))
    expect("the earlier answer keeps its citation",
           "uploaded-policy.md" in page.inner_text("body"))
    expect("the file is gone from disk",
           not os.path.exists(os.path.join(ROOT, "documents", "uploaded-policy.md")))
    page.screenshot(path=os.path.join(SHOTS, "08-removed.png"), full_page=True)

    browser.close()

os.remove(UPLOAD)
print()
if failures:
    print(f"=== {len(failures)} UI CHECK(S) FAILED: {failures} ===")
    sys.exit(1)
print("=== UI TEST PASSED ===")
