"""The output of a command in UTF-8, whatever encoding its programs write. It is part of what runs on another machine as well (`ssh`),
where only a Python 3 is known to be: standard library only, and nothing newer than Python 3.7."""
import codecs
import locale
import os


def other_encoding(environment):
    """The encoding of the text of a program that does not write UTF-8: what its system or the `environment` it was given says."""
    if os.name == "nt":
        name = locale.getencoding() if hasattr(locale, "getencoding") else locale.getpreferredencoding(False)
    else:
        told = next((environment[key] for key in ("LC_ALL", "LC_CTYPE", "LANG") if environment.get(key)), "")
        name = locale.normalize(told).partition(".")[2].partition("@")[0]
    try:
        name = codecs.lookup(name).name
    except LookupError:
        return "utf-8"
    return "gb18030" if name in ("gb2312", "gbk") else name  # which has all of these


class Utf8Output:
    """Takes the bytes of an output as they come and gives them in UTF-8. What is UTF-8 stays as it is. A line that is not is text in
    `other`: programs of one command may write different encodings, but one line is hardly ever of two. So what is not ASCII waits for the
    end of its line: the beginning of a text in another encoding can look like UTF-8."""

    LONGEST = 65536  # bytes that wait at most

    def __init__(self, other):
        self.other, self.held = other, b""

    def write(self, data, last=False):
        data = self.held + data
        end = len(data) if last else max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
        done, rest = b"".join(self._line(line) for line in data[:end].splitlines(True)), data[end:]
        plain = next((at for at, byte in enumerate(rest) if byte > 127), len(rest))
        done, self.held = done + rest[:plain], rest[plain:]
        if len(self.held) > self.LONGEST:
            encoding = "utf-8"
            try:
                codecs.getincrementaldecoder(encoding)().decode(self.held)
            except UnicodeDecodeError:
                encoding = self.other
            decoder = codecs.getincrementaldecoder(encoding)("replace")
            done += decoder.decode(self.held).encode("utf-8")
            self.held = decoder.getstate()[0]
        return done

    def _line(self, line):
        try:
            line.decode("utf-8")
            return line
        except UnicodeDecodeError:
            return line.decode(self.other, "replace").encode("utf-8")
