"""Mask FTB, Minecraft, and common pack-specific placeholders."""

from dataclasses import dataclass
import re

MARKER = re.compile(r"\[\[\[FTB_\d+\]\]\]")
PERCENTAGE = r"\d+(?:\.\d+)?[ \u00A0\u202F]*%"
TOKEN = re.compile(
    r"\[\[\[FTB_\d+\]\]\]"                              # Literal marker in source
    r"|\x60+[^\r\n\x60]+\x60+"                          # Inline code
    r"|(?m:^[ \t]*/[a-z][a-z0-9_:-]*(?:[ \t].*)?$)"     # Standalone command
    r"|(?<=[&§][0-9a-fk-orA-FK-OR])/[a-z][a-z0-9_:-]*"
    r"[^\r\n]*?(?=[&§][0-9a-fk-orA-FK-OR])"            # Color-delimited command
    r"|(?:https?://|file:///|mailto:)[^\s<>{}\[\]\"'，。！？；、）]+"
    r"(?<![.,!?;:])"                                    # URLs without sentence punctuation
    r"|\$\{[^{}\r\n]+\}|\{\{[^{}\r\n]+\}\}|\{[^{}\r\n]+\}"
    r"|[&§]x(?:[&§][0-9a-fA-F]){6}|[&§]#[0-9a-fA-F]{6}|[&§][0-9a-fk-orA-FK-OR]"
    rf"|(?<![0-9.]){PERCENTAGE}"                         # Percentages in quest instructions
    r"|%(?:[A-Za-z_][A-Za-z0-9_.:-]*%|(?:\d+\$)?[-#+ 0,(<]*\d*"
    r"(?:\.\d+)?(?:[tT][a-zA-Z]|[bBhHsScCdoxXeEfgGaAn])(?![A-Za-z]|\d)|%)"
    r"|(?:(?<![A-Za-z0-9_.])|(?<=[&§][0-9a-fk-orA-FK-OR]))"
    r"[#a-z0-9_.-]*[a-z0-9_][a-z0-9_.-]*:[a-z0-9_/-]+"
    r"(?:[./-][a-z0-9_/-]+)*"
    r"|(?:(?<![0-9A-Za-z])|(?<=[&§][0-9a-fk-orA-FK-OR]))"
    r"[0-9A-Fa-f]{16}(?![0-9A-Za-z])"
    r"|(?:\r\n|[\r\n\t]|\\[nrt\\])"
)

# Preserve raw text components as opaque data. Their event payloads may contain commands.
COMPONENT = re.compile(r"""^\s*(?:\[\s*)?\{\s*["'][\w-]+["']\s*:""")
LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def tokens(text: str) -> list[str]:
    if COMPONENT.match(text):
        return [text]
    return [re.sub(r"\s+", "", value) if re.fullmatch(PERCENTAGE, value) else value
            for value in TOKEN.findall(text)]


@dataclass(frozen=True)
class Protected:
    text: str
    values: list[str]

    def restore(self, translated: str) -> str:
        expected = [f"[[[FTB_{index}]]]" for index in range(len(self.values))]
        if MARKER.findall(translated) != expected:
            raise ValueError("protected markers changed, reordered, or repeated")
        return MARKER.sub(lambda match: self.values[int(match[0][7:-3])], translated)


def protect(text: str) -> Protected:
    values = []

    def replace(match: re.Match) -> str:
        index = len(values)
        values.append(match[0])
        return f"[[[FTB_{index}]]]"

    if COMPONENT.match(text):
        return Protected("[[[FTB_0]]]", [text])
    return Protected(TOKEN.sub(replace, text), values)


def has_prose(masked: str) -> bool:
    return LETTER.search(MARKER.sub("", masked)) is not None


def verify(source: str, translated: str):
    if tokens(source) != tokens(translated):
        raise ValueError("formatting codes, references, or other protected text changed")
    readable = has_prose(protect(source).text)
    if not readable and translated != source:
        raise ValueError("a non-translatable value changed")
    if readable and not has_prose(protect(translated).text):
        raise ValueError("translation removed the readable text")
    if any((ord(char) < 32 and char not in "\r\n\t") or 0xD800 <= ord(char) <= 0xDFFF
           for char in translated):
        raise ValueError("translation contains an unsupported control or surrogate character")

