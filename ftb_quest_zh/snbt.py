"""Read the FTB SNBT dialect and retain source spans for quest text."""

from dataclasses import dataclass
import re

TOKEN = re.compile(
    r"(?P<space>\s+|(?:\#|//)[^\r\n]*|/\*[\s\S]*?\*/)"
    r"""|(?P<string>"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*')"""
    r"|(?P<symbol>[{}\[\]:,;])|(?P<bare>[A-Za-z0-9_.+-]+)"
)
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[bBsSlLfFdD]?")
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
Key = tuple[str | int, ...]


@dataclass(frozen=True)
class Entry:
    start: int
    end: int
    value: str
    quote: str


@dataclass
class Document:
    source: str
    entries: dict[Key, Entry]
    shape: dict[Key, str]
    body: tuple[int, int]

    def render(self, changes: dict[Key, str]) -> str:
        edits = sorted(
            ((self.entries[key], value) for key, value in changes.items()
             if value != self.entries[key].value),
            key=lambda edit: edit[0].start,
        )
        parts = []
        cursor = 0
        for entry, value in edits:
            quote = entry.quote
            raw = self.source[entry.start:entry.end]
            controls = {"\r": [], "\n": [], "\t": []}
            for spelling in re.findall(r"\\[\s\S]|[\r\n\t]", raw):
                decoded = ESCAPES.get(spelling[1:], spelling)
                if decoded in controls:
                    controls[decoded].append(spelling)
            escaped = value.replace("\\", "\\\\").replace(quote, "\\" + quote)
            for char, original in controls.items():
                spellings = iter(original)
                fallback = "\\" + {"\r": "r", "\n": "n", "\t": "t"}[char]
                escaped = re.sub(char, lambda _: next(spellings, fallback), escaped)
            parts.extend((self.source[cursor:entry.start], quote + escaped + quote))
            cursor = entry.end
        parts.append(self.source[cursor:])
        return "".join(parts)


def unquote(token: str) -> str:
    return re.sub(r"\\([\s\S])", lambda match: ESCAPES.get(match[1], match[0]), token[1:-1])


def label(path: Key) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f"/{part}" for part in path)


class Parser:
    def __init__(self, text: str):
        self.text = text
        self.pos = 0
        self.entries: dict[Key, Entry] = {}
        self.shape: dict[Key, str] = {}
        self.next()

    def error(self, message: str) -> ValueError:
        line = self.text.count("\n", 0, self.start) + 1
        column = self.start - self.text.rfind("\n", 0, self.start)
        return ValueError(f"SNBT {line}:{column}: {message}")

    def next(self):
        self.start = self.pos
        self.token = self.kind = ""
        while self.pos < len(self.text):
            self.start = self.pos
            match = TOKEN.match(self.text, self.pos)
            if not match:
                raise self.error(f"unexpected character {self.text[self.pos]!r}")
            self.pos = match.end()
            if match.lastgroup != "space":
                self.token, self.kind = match[0], match.lastgroup
                return
        self.start = self.pos

    def expect(self, token: str):
        if self.token != token:
            raise self.error(f"expected {token!r}, found {self.token!r}")
        self.next()

    def end_item(self, end: str, previous_end: int):
        if self.token == ",":
            self.next()
        elif self.token != end and not re.search(r"[\r\n]", self.text[previous_end:self.start]):
            raise self.error(f"expected comma, line break or {end!r}")

    def compound(self, path: Key) -> tuple[int, int]:
        body_start = self.pos
        self.expect("{")
        self.shape[path] = "compound"
        while self.token != "}":
            if self.kind not in {"bare", "string"}:
                raise self.error("expected a compound key")
            name = unquote(self.token) if self.kind == "string" else self.token
            key = (*path, name)
            if key in self.shape:
                raise self.error(f"duplicate key {name!r}")
            self.next()
            self.expect(":")
            last = self.value(key)
            self.end_item("}", last)
        return body_start, self.start

    def value(self, path: Key) -> int:
        if len(path) > 128:
            raise self.error("SNBT nesting exceeds 128 levels")
        if self.token == "{":
            self.compound(path)
        elif self.token == "[":
            self.next()
            self.shape[path] = "list"
            typed = self.token in {"B", "I", "L"} and self.text[self.pos:].lstrip().startswith(";")
            if typed:
                self.shape[path] = f"array:{self.token}"
                self.next()
                self.expect(";")
            index = 0
            while self.token != "]":
                if typed and (self.kind != "bare" or not NUMBER.fullmatch(self.token)):
                    raise self.error("expected a number in typed array")
                last = self.value((*path, index))
                self.end_item("]", last)
                index += 1
        elif self.kind == "string":
            self.entries[path] = Entry(self.start, self.pos, unquote(self.token), self.token[0])
            self.shape[path] = "string"
        elif self.kind == "bare":
            if self.token.lower() in {"true", "false"} or NUMBER.fullmatch(self.token):
                self.shape[path] = f"scalar:{self.token}"
            else:
                self.entries[path] = Entry(self.start, self.pos, self.token, '"')
                self.shape[path] = "string"
        else:
            raise self.error("expected a value")
        end = self.pos
        self.next()
        return end


def parse(text: str) -> Document:
    parser = Parser(text)
    body = parser.compound(())
    parser.expect("}")
    if parser.token:
        raise parser.error("unexpected content after the root compound")
    return Document(text, parser.entries, parser.shape, body)

