"""What is read out of documents (harness_documents). Those that need the libraries run where these are: in the environment that the package installed, or the one whose
interpreter `HARNESS_DOCUMENTS_PYTHON` names. Without either they are skipped."""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/documents", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import harness_documents
from harness_documents import Missing, extract, kind_of
from test_world_contents import ContentCase

OFFICE = "application/vnd.openxmlformats-officedocument."
DOCX, PPTX, XLSX = f"{OFFICE}wordprocessingml.document", f"{OFFICE}presentationml.presentation", f"{OFFICE}spreadsheetml.sheet"

# Makes, with the same libraries, the files that are not written by hand here.
MAKES = """
import base64, io, json, sys
from pptx import Presentation
from pptx.util import Inches
from PIL import Image
import openpyxl, pypdfium2
made = {}
def kept(name, save):
    out = io.BytesIO(); save(out); made[name] = base64.b64encode(out.getvalue()).decode()
deck = Presentation()
slide = deck.slides.add_slide(deck.slide_layouts[5]); slide.shapes.title.text = "Tea"
table = slide.shapes.add_table(2, 2, 0, 0, Inches(4), Inches(1)).table
for r in range(2):
    for c in range(2): table.cell(r, c).text = f"{r}|{c}"
slide.notes_slide.notes_text_frame.text = "say it slowly"
kept("pptx", deck.save)
book = openpyxl.Workbook(); sheet = book.active; sheet.title = "Sales"
sheet["A1"], sheet["B1"], sheet["A3"], sheet["B3"] = "month", "sold", "May", 7
sheet["C3"] = "=B3*2"
kept("xlsx", book.save)
pages = [Image.new("RGB", (600, 800), (200, 40 * n, 10)) for n in range(4)]
kept("scan", lambda out: pages[0].save(out, "PDF", save_all=True, append_images=pages[1:]))
print(json.dumps(made))
"""


def pdf(*pages, more=b""):
    """A PDF with a line of text on each page."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % (4 + 2 * n) for n in range(len(pages))), len(pages)),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for number, text in enumerate(pages):
        drawn = b"BT /F1 12 Tf 50 700 Td (%s) Tj ET" % text.encode() if text else b""
        objects += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2 * number),
                    b"<< /Length %d >>\nstream\n%s\nendstream" % (len(drawn), drawn)]
    out, places = b"%PDF-1.4\n", []
    for number, one in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, one)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"trailer << /Size %d /Root 1 0 R %s >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, more, start)


def docx(body):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as parts:
        parts.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       f'<Override PartName="/word/document.xml" ContentType="{DOCX}.main+xml"/></Types>')
        parts.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        parts.writestr("word/document.xml", f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return out.getvalue()


def paragraph(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def interpreter():
    if given := os.environ.get("HARNESS_DOCUMENTS_PYTHON"):
        return given
    chosen = harness_documents.environment()
    return str(chosen.python) if chosen.installed() is not None else None


def said(found):
    """The text that was read."""
    return next((one["resource"]["text"] for one in found.blocks if one["type"] == "resource"), None)


class EntranceTests(unittest.TestCase):
    """What needs no library."""

    def setUp(self):
        harness_documents._last.clear()
        refused = mock.patch.object(harness_documents, "interpreter", side_effect=RuntimeError("no network\nand more"))
        self.asked = refused.start()
        self.addCleanup(refused.stop)

    def test_text_in_utf_8(self):
        found = extract("tea é\n".encode(), "text/plain", name="a.txt", uri="/a.txt", most_text=100)
        self.assertEqual((said(found), found.missing, found.blocks[1]["resource"]["uri"]), ("tea é\n", [], "/a.txt"))
        found = extract(b"x" * 50, "text/csv", name="a.csv", uri="/a.csv", most_text=20)
        self.assertEqual((len(said(found)), len(found.missing), found.blocks[1]["resource"]["mimeType"]), (20, 1, "text/csv"))
        self.asked.assert_not_called()

    def test_what_cannot_be_read_says_why_and_raises_nothing(self):
        for name, mime_type, why in (("a.pdf", "application/pdf", "not installed: no network"), ("a.doc", "application/msword", "an old Word format"),
                                     ("a.ppt", "application/octet-stream", "an old PowerPoint format"), ("a.zip", "application/zip", "no document")):
            with self.subTest(name):
                found = extract(b"\0\1", mime_type, name=name, uri=f"/{name}", most_text=100)
                self.assertEqual((found.blocks, [one.where for one in found.missing]), ([], ["the whole file"]))
                self.assertIn(why, found.missing[0].why)

    def test_text_in_the_encoding_that_its_type_says(self):
        found = extract(b"Prize: \xa3100", "text/plain; charset=iso-8859-1", name="price.txt", uri="/price.txt", most_text=100)
        self.assertEqual((said(found), found.missing), ("Prize: \xa3100", []))
        self.assertNotIn("inferred", found.blocks[0]["text"])
        found = extract("tea é".encode(), 'text/plain; charset="iso-8859-1"', name="a.txt", uri="/a.txt", most_text=100)
        self.assertEqual(said(found), "tea é")  # what is UTF-8 is read as that, whatever is said of it
        self.asked.assert_not_called()
        for charset in ("utf-16le", "UTF-16", "utf-32-le"):  # where ASCII in these is UTF-8 too, what is said holds
            encoding = {"UTF-16": "utf-16"}.get(charset, charset)
            found = extract("Invoice 17".encode(encoding), f"text/plain; charset={charset}", name="a.txt", uri="/a.txt", most_text=100)
            self.assertEqual(said(found), "Invoice 17", charset)
        extract(b"\xa3", "text/plain; charset=no-such", name="a.txt", uri="/a.txt", most_text=100)
        self.asked.assert_called_once()  # an encoding that is not known is inferred, as before

    def test_a_type_with_parameters_and_a_file_that_is_gone(self):
        found = extract(b"test", 'application/msword; name="file.doc"', name="file.dat", uri="/file.dat", most_text=100)
        self.assertEqual((found.blocks, found.missing), ([], [Missing("the whole file", "it is an old Word format, which no program here reads")]))
        with tempfile.TemporaryDirectory() as folder:
            found = extract(Path(folder) / "gone.txt", "text/plain", name="gone.txt", uri="/gone.txt", most_text=100)
        self.assertEqual((found.blocks, [one.where for one in found.missing]), ([], ["the whole file"]))
        self.assertIn("it cannot be read", found.missing[0].why)

    def test_how_a_file_is_read(self):
        for mime_type, name, kind in (("application/octet-stream", "a.docx", "docx"), (DOCX, "a", "docx"), ("application/vnd.ms-excel", "a.csv", "text"), ("image/png", "a.png", None),
                                      ("application/vnd.ms-excel", "a.xls", "sheets"), ("text/html; charset=utf-8", "a", "html"), ("video/mp4", "a.mp4", None)):
            self.assertEqual(kind_of(mime_type, name), kind, (mime_type, name))

    def test_a_process_gets_no_key(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "HARNESS_HOME": "x"}):
            self.assertFalse({"OPENAI_API_KEY", "HARNESS_HOME", "PATH"} & set(harness_documents._environment()))


@unittest.skipIf(interpreter() is None, "the libraries that read documents are not installed (HARNESS_DOCUMENTS_PYTHON)")
class ReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        done = subprocess.run([interpreter(), "-X", "utf8", "-c", MAKES], capture_output=True, text=True, check=True)
        cls.made = {name: base64.b64decode(data) for name, data in json.loads(done.stdout).items()}

    def setUp(self):
        harness_documents._last.clear()
        for patched in (mock.patch.object(harness_documents, "interpreter", interpreter),):
            patched.start()
            self.addCleanup(patched.stop)

    def read(self, data, mime_type, name, most_text=10_000, **more):
        return extract(data, mime_type, name=name, uri=f"/{name}", most_text=most_text, **more)

    def test_a_pdf(self):
        found = self.read(pdf("Tea at four", "And cake"), "application/pdf", "plan.pdf")
        self.assertEqual(said(found), "## Page 1\n\nTea at four\n\n## Page 2\n\nAnd cake\n\n")
        self.assertEqual((found.missing, found.blocks[0]["text"]), ([], 'What follows was read out of "plan.pdf" by a program and is not the file itself.'))

    def test_word_powerpoint_and_a_sheet(self):
        table = "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in (("who", "what"), ("Ada", "a|b"))) + "</w:tbl>"
        inserted = '<w:p><w:ins w:id="1"><w:r><w:t>inserted later</w:t></w:r></w:ins></w:p>'
        controlled = f"<w:sdt><w:sdtContent>{paragraph('in a control')}</w:sdtContent></w:sdt>"
        text = said(self.read(docx(paragraph("茶 at four") + table + inserted + controlled), DOCX, "a.docx"))
        for part in ("茶 at four", "| Ada | a\\|b |", "inserted later", "in a control"):
            self.assertIn(part, text)
        text = said(self.read(self.made["pptx"], PPTX, "a.pptx"))
        self.assertEqual([part in text for part in ("## Slide 1", "Tea", "| 0\\|0 | 0\\|1 |", "Notes: say it slowly")], [True] * 4)
        text = said(self.read(self.made["xlsx"], XLSX, "a.xlsx"))
        self.assertEqual([part in text for part in ("## Sales", "| | A | B |", "| 1 | month | sold |", "| 3 | May | 7 | =B3*2 |")], [True] * 4, text)

    def test_pages_without_text(self):
        for room, images in ((0, 0), (10_000_000, 4)):
            found = self.read(self.made["scan"], "application/pdf", "scan.pdf", room=room)
            self.assertEqual(sum(one["type"] == "image" for one in found.blocks), images)
        self.assertEqual([one["text"] for one in found.blocks if one["type"] == "text"][1], 'Page 1 of "scan.pdf", which has no text:')
        self.assertTrue(base64.b64decode(found.blocks[2]["data"]).startswith(b"\x89PNG"))
        one = len(found.blocks[2]["data"])
        harness_documents._last.clear()
        found = self.read(self.made["scan"], "application/pdf", "scan.pdf", room=one * 2 + one // 2)
        self.assertEqual(sum(block["type"] == "image" for block in found.blocks), 2)
        self.assertIn("pages 3-4, from page 3 on", found.blocks[0]["text"])
        self.assertIn("they have no text, they are images", self.read(self.made["scan"], "application/pdf", "scan.pdf").missing[0].why)

    def test_what_is_wrong_with_a_file(self):
        locked = pdf("x", more=b"/Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >> /ID [<00> <00>]" % (b"11" * 32, b"22" * 32))
        for data, name, mime_type, why in ((locked, "locked.pdf", "application/pdf", "it has a password"), (b"PK\3\4 torn", "torn.docx", DOCX, "it cannot be read"),
                                           (b"%PDF-1.4 torn", "torn.pdf", "application/pdf", "it cannot be read")):
            with self.subTest(name):
                found = self.read(data, mime_type, name)
                self.assertEqual((found.blocks, found.missing[0].where), ([], "the whole file"))
                self.assertIn(why, found.missing[0].why)

    def test_text_in_another_encoding(self):
        text = "这是一份用旧编码存的中文文件，里面说的是下午四点喝茶，和明天要去的地方。\n第二行写着路上要带的东西：雨伞、地图和一本书。\n" * 4
        found = self.read(text.encode("gb18030"), "text/plain", "tea.txt")
        self.assertEqual(said(found), text)
        self.assertIn("It was read as GB18030; that is inferred", found.blocks[0]["text"])
        found = self.read(bytes(range(128, 256)) + b"\0\1\2" * 40, "text/plain", "odd.txt")
        self.assertEqual((found.blocks, found.missing), ([], [Missing("the whole file", "its encoding is not recognised")]))

    def test_it_ends_at_whole_units(self):
        found = self.read(pdf(*("word " * 12 for _ in range(30))), "application/pdf", "long.pdf", most_text=1000)
        self.assertLessEqual(len(said(found)), 1000)
        self.assertRegex(found.missing[0].where, r"what follows page \d+ of 30")
        self.assertTrue(said(found).endswith("word\n\n"))

    def test_the_same_content_is_read_once(self):
        with mock.patch.object(harness_documents, "_read", wraps=harness_documents._read) as reads:
            first = self.read(pdf("Tea"), "application/pdf", "a.pdf")
            again = extract(pdf("Tea"), "application/pdf", name="b.pdf", uri="/other", most_text=10_000, room=500)
            self.assertEqual((reads.call_count, said(first)), (1, said(again)))
            self.assertIn('"b.pdf"', again.blocks[0]["text"])
            self.read(pdf("Cake"), "application/pdf", "a.pdf")
            self.assertEqual(reads.call_count, 2)

    def test_too_much_time_and_too_much_memory(self):
        slow = Path(tempfile.mkdtemp()) / "worker.py"
        slow.write_text(textwrap.dedent("""\
            import json, sys, time
            sys.stdin.buffer.readline()
            for said in ({"text": "the first page"}, None):
                time.sleep(0 if said else 60)
                print(json.dumps(said), flush=True)"""), encoding="utf-8")
        with mock.patch.object(harness_documents, "SECONDS", 2.0), mock.patch.object(harness_documents, "__file__", str(slow)):
            started = time.monotonic()
            found = self.read(pdf("x"), "application/pdf", "slow.pdf")
            self.assertLess(time.monotonic() - started, 20)
            self.assertEqual((said(found), found.missing), ("the first page", [Missing("the rest", "reading it was not over after 2 seconds")]))
        if sys.platform != "darwin":
            bomb = docx("<w:p><w:r><w:t>" + "x" * 300_000_000 + "</w:t></w:r></w:p>")
            with mock.patch.object(harness_documents, "MEMORY", 200 << 20):
                found = self.read(bomb, DOCX, "bomb.docx")  # a library may say so, or break: then it is only the process that is gone
                self.assertEqual((found.blocks, [one.where for one in found.missing]), ([], ["the whole file"]))

    def test_it_is_given_up_when_that_is_said(self):
        found = self.read(pdf("x"), "application/pdf", "a.pdf", stopped=lambda: True)
        self.assertTrue(found.blocks or found.missing[0].why == "it was stopped")

    def test_from_a_message_to_the_model(self):
        """With nothing in the place of what reads them: a message brings one of each, and the model takes only pictures."""
        old = "这是一份用旧编码存的中文文件，里面说的是下午四点喝茶，和明天要去的地方。\n" * 6
        files = {"plan.pdf": (pdf("Tea at four"), "Tea at four"), "a.docx": (docx(paragraph("Cake at five")), "Cake at five"), "a.pptx": (self.made["pptx"], "say it slowly"),
                 "a.xlsx": (self.made["xlsx"], "| 3 | May | 7 |"), "old.txt": (old.encode("gb18030"), old.strip().splitlines()[0])}
        case = Through("runTest")
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.takes("image/png")
        case.sends(*(case.file(name, data) for name, (data, _) in files.items()), case.file("scan.pdf", self.made["scan"]))
        self.assertEqual(case.received, case.held)
        for number, (name, (data, part)) in enumerate(files.items(), 1):
            note, there, link = case.for_attachment(number)[:3]
            self.assertIn(f'What follows was read out of "{name}" by a program', note["text"])
            self.assertIn(part, there["resource"]["text"])
            self.assertEqual(link["uri"], f"/App/chat/test:ada/1/attachment-{number}")
            self.assertNotIn(base64.b64encode(data).decode(), json.dumps(case.received))
        self.assertEqual(len(case.of_type("image/png")), 4)  # the pages of the scan
        [came] = [one for name in case.names("/Agent/memory") for one in case.content(f"/Agent/memory/{name}").get("came", ())]
        self.assertIn("Tea at four", json.dumps(came))


class Through(ContentCase):
    """A world whose model is given what is really read."""

    def setUp(self):
        real = harness_documents.extract
        super().setUp()
        harness_documents.extract = real  # which `ContentCase` puts something in the place of, until the end of the test


if __name__ == "__main__":
    unittest.main()
