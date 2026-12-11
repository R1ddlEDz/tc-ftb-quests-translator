"""Locate locale data in CurseForge installations and export overlays."""

from io import BytesIO
import os
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from .protection import verify
from .snbt import Document, label, parse

LANG = "config/ftbquests/quests/lang"
ZIP_MEMBER = f"{LANG}/zh_tw.snbt"
MAX_SOURCE_BYTES = 64 * 1024 * 1024


def read_text(path: Path) -> str:
    with path.open("rb") as stream:
        data = stream.read(MAX_SOURCE_BYTES + 1)
    return decode(data)


def decode(data: bytes) -> str:
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("locale data exceeds 64 MiB")
    return data.decode("utf-8-sig")


def load_parts(parts: list[tuple[str, str]]) -> Document:
    documents = []
    for name, source in parts:
        try:
            documents.append(parse(source))
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
    if len(documents) == 1:
        return documents[0]
    bodies = [doc.source[doc.body[0]:doc.body[1]] for doc in documents]
    return parse("{\n" + "\n".join(bodies) + "\n}\n")


def source_document(path: Path) -> Document:
    if path.is_file() and path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            names = set(archive.namelist())
            for prefix in (f"overrides/{LANG}", LANG):
                single = f"{prefix}/en_us.snbt"
                split = sorted(name for name in names if name.startswith(f"{prefix}/en_us/")
                               and name.endswith(".snbt"))
                selected = [single] if single in names else split
                if selected:
                    infos = [info for info in archive.infolist() if info.filename in selected]
                    if len(infos) != len(selected):
                        raise ValueError("ZIP contains duplicate locale paths")
                    if sum(info.file_size for info in infos) > MAX_SOURCE_BYTES:
                        raise ValueError("ZIP locale data exceeds 64 MiB")
                    return load_parts([(name, decode(archive.read(name))) for name in selected])
    elif path.is_file() and path.suffix.lower() == ".snbt":
        return load_parts([(str(path), read_text(path))])
    elif path.is_dir():
        roots = [path / LANG, path / "overrides" / LANG, path]
        for root in roots:
            single = root / "en_us.snbt"
            if single.is_file():
                return load_parts([(str(single), read_text(single))])
            split_dir = root if root.name == "en_us" else root / "en_us"
            files = sorted(file for file in split_dir.rglob("*.snbt") if file.is_file())
            if files:
                if sum(file.stat().st_size for file in files) > MAX_SOURCE_BYTES:
                    raise ValueError("split locale data exceeds 64 MiB")
                return load_parts([(str(file), read_text(file)) for file in files])
    raise ValueError(f"{path}: cannot find en_us.snbt or en_us/*.snbt locale data")


def validate(source: Document, target: Document):
    if source.shape != target.shape:
        missing = source.shape.keys() - target.shape.keys()
        extra = target.shape.keys() - source.shape.keys()
        changed = {key for key in source.shape.keys() & target.shape.keys()
                   if source.shape[key] != target.shape[key]}
        details = ", ".join(label(key) or "/" for key in sorted(missing | extra | changed, key=label)[:5])
        raise ValueError(f"SNBT keys, list lengths, or non-text values differ: {details}")
    for key, entry in source.entries.items():
        try:
            verify(entry.value, target.entries[key].value)
        except ValueError as error:
            raise ValueError(f"{label(key)}: {error}") from error


def approved_translations(source: Document, original: Document, approved: Document):
    validate(original, approved)
    if not original.entries:
        raise ValueError("approved translation source has no text entries")
    for key, shape in original.shape.items():
        if source.shape.get(key) != shape:
            raise ValueError(f"approved source structure drift at {label(key)}")
        if shape == "list":
            # A seed must include a whole list so indexes continue to refer to the same text.
            old_children = sum(1 for child in original.shape if child[:-1] == key and child)
            new_children = sum(1 for child in source.shape if child[:-1] == key and child)
            if old_children != new_children:
                raise ValueError(f"approved source list length changed at {label(key)}")
    for key, entry in original.entries.items():
        if source.entries[key].value != entry.value:
            raise ValueError(f"approved source text changed at {label(key)}")
    return {key: entry.value for key, entry in approved.entries.items()}


def validate_approved(target: Document, approved):
    for key, value in approved.items():
        if key not in target.entries or target.entries[key].value != value:
            raise ValueError(f"approved translation changed at {label(key)}")


def atomic_write(path: Path, data: bytes, *, force: bool):
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists; use --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
    try:
        pending.write_bytes(data)
        if force:
            os.replace(pending, path)
        elif os.name == "nt":
            pending.rename(path)
        else:
            os.link(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def package(source: Document, target: Document, output: Path, *, force: bool):
    validate(source, target)
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr(ZIP_MEMBER, target.source.encode("utf-8"))
    atomic_write(output, stream.getvalue(), force=force)

