"""Write a small multi-page PDF with a real text layer.

Just enough PDF to give the reader something to extract. Writing it by hand
keeps the test suite from needing a PDF library that the app itself doesn't
use.
"""

import os


def _escape(line: str) -> str:
    return line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def _content(lines) -> bytes:
    body = ["BT", "/F1 11 Tf", "50 780 Td", "14 TL"]
    for line in lines:
        body.append(f"({_escape(line)}) Tj T*")
    body.append("ET")
    return "\n".join(body).encode("latin-1", errors="replace")


def write_pdf(path: str, pages) -> str:
    """pages: a list of lists of lines, one list per page."""
    objects = []                       # index 0 is object 1

    page_count = len(pages)
    first_page_obj = 3                 # 1 catalog, 2 pages, then page/content pairs
    kids = " ".join(f"{first_page_obj + 2 * i} 0 R" for i in range(page_count))

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode())

    font_obj = first_page_obj + 2 * page_count
    for i, lines in enumerate(pages):
        content_obj = first_page_obj + 2 * i + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_obj} 0 R >> >> "
            f"/Contents {content_obj} 0 R >>".encode()
        )
        stream = _content(lines)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"

    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref_at))

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    return path


if __name__ == "__main__":
    print(write_pdf("sample.pdf", [["Page one."], ["Page two."]]))
