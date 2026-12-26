"""Reads one document and says what is in it. Started by path in the environment that has the libraries (`harness_documents.LIBRARIES`); it knows nothing of the
harness.

In: a line of JSON (`_read` in `__init__`), and then the bytes of the file. Out: lines of JSON, as soon as each is known, so that what was read is there if this
is ended before it is done: `{"text": text}`, to be put together in this order; `{"image": {"page", "mimeType", "data"}}`; `{"missing": [where, why]}`;
`{"encoding": name}`, `{"scanned": true}`, `{"complete": false}`; and `{"end": true}`.

The text is Markdown. In a cell of a table `|` is escaped and a line break is a space."""

from __future__ import annotations

import base64
import io
import json
import os
import posixpath
import re
import sys
import zipfile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Full(Exception):
    """No more text is wanted."""


class Out:
    def __init__(self, stream, most):
        self.stream, self.left, self.begun = stream, most, False

    def say(self, **what):
        self.stream.write(json.dumps(what).encode() + b"\n")
        self.stream.flush()

    def missing(self, where, why):
        self.say(missing=[where, why])

    def text(self, part, until=""):
        """One whole unit, such as a page or a row, with what separates it from the one before. `until` says up to where there is text if this one has no place any
        more; one that is longer than all there is place for is cut if it is the first."""
        if not part:
            return
        if len(part) > self.left:
            if not self.begun:
                self.say(text=part[:self.left])
            self.missing(f"what follows {until}" if until and self.begun else "what follows", "it is longer than what can be given")
            raise Full
        self.begun, self.left = True, self.left - len(part)
        self.say(text=part)


def cell(value):
    return " ".join(str(value).replace("|", "\\|").split())


# Text.


def decoded(data, out, charset=None):
    """The text of bytes, strictly read, None if no encoding is recognised. One that was inferred is said."""
    for given in (charset, "utf-32" if data[:4] in (b"\xff\xfe\0\0", b"\0\0\xfe\xff") else "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else None, "utf-8-sig"):
        try:
            if given:
                return data.decode(given)
        except (UnicodeDecodeError, LookupError):
            pass
    import chardet

    # Only the lines that are not all ASCII say anything: many others lead it astray.
    telling = b"\n".join(line for line in data.split(b"\n") if any(byte > 127 for byte in line))
    asked = telling if len(telling) < 200_000 else telling[:telling.rfind(b"\n", 0, 200_000) + 1 or 200_000]
    tried = []
    for one in [chardet.detect(asked), *chardet.detect_all(asked, ignore_threshold=True)]:
        name = (one["encoding"] or "").lower()
        name = "gb18030" if name in ("gb2312", "gbk", "gb18030") else name
        if not name or name in tried or name == "ascii":
            continue
        tried.append(name)
        try:
            text = data.decode(name)
        except (UnicodeDecodeError, LookupError):
            continue
        if any(ord(letter) < 32 and letter not in "\t\n\r\f\x1b" for letter in text):  # bytes of something that is no text
            continue
        out.say(encoding=name.upper())
        return text
    return None


def text(data, name, out, options):
    if (said := decoded(data, out)) is None:
        return out.missing("the whole file", "its encoding is not recognised")
    if len(said) > out.left:
        end = said.rfind("\n", 0, out.left) + 1 or out.left
        out.text(said[:end])
        return out.missing(f"what follows after {end} of {len(said)} characters", "it is longer than what can be given")
    out.text(said)


def markdown(html):
    from bs4 import BeautifulSoup
    from markdownify import MarkdownConverter

    soup = BeautifulSoup(html, "lxml")
    scripts = len(soup("script"))
    for one in soup(["script", "style", "noscript", "template"]):
        one.decompose()
    for one in soup(["td", "th"]):
        for part in one.find_all(string=lambda text: "|" in text):
            part.replace_with(part.replace("|", "\\|"))
    said = MarkdownConverter(heading_style="ATX", table_infer_header=True, escape_misc=False, escape_underscores=False, escape_asterisks=False).convert_soup(soup)
    return re.sub(r"\n{3,}", "\n\n", said).strip(), scripts


def paragraphs(said, out):
    done = 0
    for part in re.split(r"(?<=\n\n)", said):
        done += len(part)
        out.text(part, f"the first {done - len(part)} of {len(said)} characters")


def html(data, name, out, options):
    found = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", data[:4096], re.I)
    if (said := decoded(data, out, found and found[1].decode("ascii"))) is None:
        return out.missing("the whole file", "its encoding is not recognised")
    said, scripts = markdown(said)
    if scripts:
        out.missing("what the page's scripts would show", "no script was executed")
    paragraphs(said, out)


def rtf(data, name, out, options):
    from striprtf.striprtf import rtf_to_text

    paragraphs(rtf_to_text(data.decode("latin-1"), errors="replace").strip(), out)


# Office.


def docx(data, name, out, options):
    import mammoth

    with zipfile.ZipFile(io.BytesIO(data)) as parts:
        names = parts.namelist()
    images = 0

    def image(one):
        nonlocal images
        images += 1
        return {"src": "", "alt": f"image: {one.alt_text}" if one.alt_text else "image"}

    got = mammoth.convert_to_html(io.BytesIO(data), style_map="comment-reference => sup", convert_image=mammoth.images.img_element(image))
    said, _ = markdown(got.value)
    if images:
        out.missing(f"{images} image{'s' * (images > 1)}", "only where each is, is said")
    for part, what in (("word/header", "headers"), ("word/footer", "footers"), ("word/charts/", "charts"), ("word/diagrams/", "diagrams")):
        if any(one.startswith(part) for one in names):
            out.missing(what, "they are not read")
    for message in dict.fromkeys(one.message for one in got.messages if "style" not in one.message.lower()):
        out.missing(message, "it is not read")
    paragraphs(said, out)


def pptx(data, name, out, options):
    from pptx import Presentation

    left = 0

    def said_by(shapes):
        nonlocal left
        for shape in shapes:
            if shape.shape_type == 6:
                yield from said_by(shape.shapes)
            elif getattr(shape, "has_table", False) and shape.has_table:
                rows = ["| " + " | ".join(cell(one.text) for one in row.cells) + " |" for row in shape.table.rows]
                yield "\n".join([rows[0], "|" + " --- |" * len(shape.table.columns), *rows[1:]])
            elif getattr(shape, "has_chart", False) and shape.has_chart:
                for plot in shape.chart.plots:
                    yield "Chart: | " + " | ".join(map(cell, plot.categories)) + " |"
                    yield from (f"| {cell(one.name)} | " + " | ".join(map(str, one.values)) + " |" for one in plot.series)
            elif shape.has_text_frame:
                yield shape.text_frame.text
            else:
                left += 1
                yield f"[not read: {shape.name}]"

    slides = list(Presentation(io.BytesIO(data)).slides)
    try:
        for number, slide in enumerate(slides, 1):
            part = [f"## Slide {number}" + (" (hidden)" if slide._element.get("show") == "0" else ""), *(one for one in said_by(slide.shapes) if one.strip())]
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None and slide.notes_slide.notes_text_frame.text.strip():
                part.append("Notes: " + slide.notes_slide.notes_text_frame.text)
            out.text("\n\n".join(part) + "\n\n", f"slide {number - 1} of {len(slides)}")
    finally:
        if left:
            out.missing(f"{left} image{'s' * (left > 1)} or other shape{'s' * (left > 1)}", "only where each is, is said")


def table(rows, out, title, sheet):
    """The rows of a sheet, each `(number, [text or None, ...])`, those without anything left out."""
    out.text(f"## {title}\n\n", f"the sheets before {sheet!r}")
    width, last = 0, 0
    for number, values in rows:
        while values and values[-1] is None:
            values.pop()
        if not values:
            continue
        begins = ""
        if len(values) > width:  # it is wider than what the header has columns for
            width = len(values)
            begins = ("\n" if last else "") + "| |" + "".join(f" {column(place)} |" for place in range(1, width + 1)) + "\n|" + " --- |" * (width + 1) + "\n"
        out.text(begins + f"| {number} |" + "".join(f" {'' if one is None else cell(one)} |" for one in values) + "\n", f"row {last} of {sheet!r}")
        last = number
    out.text("\n")


def column(number):
    said = ""
    while number:
        number, rest = divmod(number - 1, 26)
        said = chr(65 + rest) + said
    return said


def xlsx(data, name, out, options):
    import openpyxl

    with zipfile.ZipFile(io.BytesIO(data)) as parts:
        names = parts.namelist()
    for part, what in (("xl/charts/", "charts"), ("xl/media/", "images"), ("xl/comments", "comments")):
        if any(one.startswith(part) for one in names):
            out.missing(what, "they are not read")
    values, formulas = (openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=only) for only in (True, False))
    for sheet in values:
        if not hasattr(sheet, "iter_rows"):  # a sheet that is a chart
            continue

        def rows(sheet=sheet):
            for number, (row, by) in enumerate(zip(sheet.iter_rows(values_only=True), formulas[sheet.title].iter_rows(values_only=True)), 1):
                yield number, [f"{value} ({formula})" if value is not None and _is_formula(formula) else formula if value is None and _is_formula(formula) else value
                               for value, formula in zip(row, by)]

        table(rows(), out, sheet.title + ("" if sheet.sheet_state == "visible" else " (hidden)"), sheet.title)


def _is_formula(value):
    return isinstance(value, str) and value.startswith("=")


def sheets(data, name, out, options):
    from python_calamine import CalamineWorkbook

    out.missing("formulas and the errors in cells", "this format is read without them")
    book = CalamineWorkbook.from_filelike(io.BytesIO(data))
    for title in book.sheet_names:
        rows = book.get_sheet_by_name(title).to_python(skip_empty_area=False)
        table(((number, [None if value == "" else int(value) if isinstance(value, float) and value.is_integer() else value for value in row])
               for number, row in enumerate(rows, 1)), out, title, title)


# PDF.


def pdf(data, name, out, options):
    import pypdfium2
    from pypdfium2 import raw

    document = pypdfium2.PdfDocument(data)
    count, scans, blank, others = len(document), [], [], []
    try:
        for number in range(1, count + 1):
            page = document[number - 1]
            said = page.get_textpage().get_text_bounded().replace("\r\n", "\n").strip()
            objects = list(page.get_objects(max_depth=2))
            images = sum(one.type == raw.FPDF_PAGEOBJ_IMAGE for one in objects)
            if said:
                out.text(f"## Page {number}\n\n{said}\n\n", f"page {number - 1} of {count}")
                if images:
                    others.append((number, images))
            else:
                (scans if objects else blank).append(number)
            page.close()
    except Full:
        out.say(complete=False)
    if blank:
        out.missing(pages(blank), "nothing is on it" if len(blank) == 1 else "nothing is on them")
    if others:
        out.missing(f"{(found := sum(images for _, images in others))} image{'s' * (found > 1)} on {pages([number for number, _ in others])}", "only the text there is read")
    if not scans:
        return
    out.say(scanned=True)
    no_text = "it has no text, it is an image" if len(scans) == 1 else "they have no text, they are images"
    room = options["room"]
    if not room:
        out.say(complete=False)
        return out.missing(pages(scans), no_text)
    given = []
    for number in scans:
        image = drawn(document[number - 1], options)
        if len(image["data"]) > room:
            break
        room -= len(image["data"])
        given.append(number)
        out.say(image={"page": number, **image})
    if given:
        out.missing(f"the text of {pages(given)}", f"{no_text}, which follow{'s' * (len(given) == 1)}")
    if len(given) < len(scans):
        out.say(complete=False)
        out.missing(f"{pages(scans[len(given):])}, from page {scans[len(given)]} on", f"{no_text}, and there is no room for more images")


def pages(numbers):
    runs = []
    for number in numbers:
        if runs and runs[-1][1] == number - 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ("page " if len(numbers) == 1 else "pages ") + ", ".join(f"{first}" if first == last else f"{first}-{last}" for first, last in runs)


def drawn(page, options):
    picture = page.render(scale=options["dpi"] / 72).to_pil().convert("RGB")
    for form, more in (("PNG", {}), ("JPEG", {"quality": 80})):
        kept = io.BytesIO()
        picture.save(kept, form, **more)
        coded = base64.b64encode(kept.getvalue()).decode("ascii")
        if len(coded) <= options["most_image"]:
            break
    return {"mimeType": f"image/{form.lower()}", "data": coded}


# What contains others.


def mail(data, name, out, options):
    import email
    import email.policy

    message = email.message_from_bytes(data, policy=email.policy.default)
    head = "\n".join(f"{field}: {message[field]}" for field in ("Subject", "From", "To", "Cc", "Date") if message[field])
    body = message.get_body(("plain", "html"))
    said = ""
    if body is not None:
        raw = body.get_payload(decode=True) or b""
        said = decoded(raw, out, body.get_content_charset()) or ""
        if body.get_content_type() == "text/html":
            said, _ = markdown(said)
    paragraphs(f"{head}\n\n{said.strip()}\n\n", out)
    for part in message.iter_attachments():
        called = part.get_filename() or "attachment"
        content = part.get_content()
        content = content.as_bytes() if hasattr(content, "as_bytes") else content.encode() if isinstance(content, str) else content
        end = called.rpartition(".")[2].lower()
        reader = {"pdf": pdf, "docx": docx, "pptx": pptx, "xlsx": xlsx, "xlsm": xlsx, "xls": sheets, "xlsb": sheets, "ods": sheets, "html": html, "htm": html, "eml": mail,
                  "epub": epub, "rtf": rtf}.get(end) or (text if part.get_content_maintype() == "text" else None)
        if reader is None:
            out.missing(f"the attachment {called!r}, {len(content)} bytes", "it is no document that is read here")
            continue
        out.text(f"## Attachment: {called}\n\n", f"the attachments before {called!r}")
        try:
            reader(content, called, out, options | {"room": 0})
            out.text("\n\n")
        except Full:
            raise
        except Exception as error:
            out.missing(f"the attachment {called!r}", why(error, content))


def epub(data, name, out, options):
    from bs4 import BeautifulSoup

    with zipfile.ZipFile(io.BytesIO(data)) as parts:
        root = BeautifulSoup(parts.read("META-INF/container.xml"), "xml").find("rootfile")["full-path"]
        book = BeautifulSoup(parts.read(root), "xml")
        there = {one["id"]: one["href"] for one in book.find("manifest").find_all("item")}
        order = [there[one["idref"]] for one in book.find("spine").find_all("itemref") if one["idref"] in there]
        for number, one in enumerate(order, 1):
            said, _ = markdown(parts.read(posixpath.normpath(posixpath.join(posixpath.dirname(root), one.partition("#")[0]))))
            if said:
                out.text(said + "\n\n", f"part {number - 1} of {len(order)}")
    if any(item.get("media-type", "").startswith("image/") for item in book.find("manifest").find_all("item")):
        out.missing("the images", "only the text is read")


READERS = {"pdf": pdf, "docx": docx, "pptx": pptx, "xlsx": xlsx, "sheets": sheets, "html": html, "mail": mail, "epub": epub, "rtf": rtf, "text": text}


def why(error, data):
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":  # what has a password is in the container of the old formats
        return "it has a password" if "EncryptedPackage".encode("utf-16-le") in data else "it is of an old Office format, which is not read here"
    if "password" in str(error).lower():
        return "it has a password"
    if isinstance(error, MemoryError):
        return "reading it takes more memory than it may"
    return f"it cannot be read: {type(error).__name__}: {' '.join(str(error).split())[:200]}"


# What this process may do.


def limited(memory):
    """This process gets no more memory than this."""
    if os.name != "nt":
        import resource

        try:
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        except (ValueError, OSError):  # macOS may not have it
            pass
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t),
                    ("l", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job, limit = kernel.CreateJobObjectW(None, None), Extended()
    limit.Basic.LimitFlags, limit.ProcessMemoryLimit = 0x100, memory
    if not (kernel.SetInformationJobObject(job, 9, ctypes.byref(limit), ctypes.sizeof(limit)) and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "the memory of the process cannot be limited")


def refuse(event, arguments):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn")) or event in (
            "os.system", "os.startfile", "os.fork", "os.remove", "os.rename", "os.rmdir", "os.mkdir", "shutil.rmtree"):
        raise PermissionError(f"what reads a document does not do this: {event}")
    if event == "open" and (isinstance(arguments[1], str) and set(arguments[1]) & set("wax+") or not isinstance(arguments[1], str)
                            and arguments[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
        raise PermissionError("what reads a document writes no file")


def main():
    asked = json.loads(sys.stdin.buffer.readline())
    data = sys.stdin.buffer.read(asked["size"])
    said = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # what a library prints is no answer
    out = Out(said, asked["most_text"])
    limited(asked["memory"])
    sys.dont_write_bytecode = True
    sys.addaudithook(refuse)
    try:
        READERS[asked["kind"]](data, asked["name"], out, asked)
    except Full:
        pass
    except Exception as error:
        out.missing("the rest" if out.begun else "the whole file", why(error, data))
    out.say(end=True)


if __name__ == "__main__":
    main()
