"""Batch translation, placeholder checks, and resumable caching."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Callable

from .openai_api import INSTRUCTIONS, ResponseFormatError, translate_batch
from .pack import validate, validate_approved
from .protection import has_prose, protect, verify
from .snbt import Document, Key, label, parse

CACHE_VERSION = 1
MAX_BATCH_CHARS = 6000


def load_glossary(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    pairs = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(pairs, dict) or any(
        not key.strip() or not isinstance(value, str) or not value.strip()
        for key, value in pairs.items()
    ):
        raise ValueError("glossary must be a JSON object of nonempty source and target strings")
    return pairs


def candidates(source: Document):
    for key, entry in source.entries.items():
        masked = protect(entry.value)
        if has_prose(masked.text):
            yield key, entry, masked


def translate(source: Document, api_key: str, model: str, glossary: dict[str, str],
              cache: Path, batch_size: int, progress: Callable[[str], None] = print,
              *, approved: dict[Key, str] | None = None) -> str:
    approved = approved or {}
    changes = dict(approved)
    pending = []
    failures = []
    size = 0
    cache.parent.mkdir(parents=True, exist_ok=True)
    glossary_patterns = {
        term: re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
        for term in glossary
    }
    namespace = [CACHE_VERSION, INSTRUCTIONS, model, glossary]

    with closing(sqlite3.connect(cache)) as database:
        database.execute("CREATE TABLE IF NOT EXISTS translations (digest TEXT PRIMARY KEY, text TEXT NOT NULL)")

        def process(batch):
            entries = [{"id": index, "key": label(key), "text": masked.text}
                       for index, (key, _, masked, _) in enumerate(batch)]
            combined_text = "\n".join(entry["text"] for entry in entries)
            terms = {term: glossary[term] for term, pattern in glossary_patterns.items()
                     if pattern.search(combined_text)}
            try:
                translated = translate_batch(api_key, model, terms, entries)
            except ResponseFormatError as error:
                if len(batch) == 1:
                    return [(batch[0], str(error))]
                middle = len(batch) // 2
                progress(f"Invalid response for {len(batch)} entries; retrying in smaller batches")
                return process(batch[:middle]) + process(batch[middle:])
            rows = []
            rejected = []
            for item, result in zip(batch, translated, strict=True):
                key, entry, masked, digest = item
                try:
                    value = masked.restore(result)
                    verify(entry.value, value)
                except ValueError as error:
                    rejected.append((item, str(error)))
                    continue
                changes[key] = value
                rows.append((digest, value))
            if rows:
                with database:
                    database.executemany("INSERT OR REPLACE INTO translations VALUES (?, ?)", rows)
                progress(f"Validated {len(changes)} / {total} ({len(rows)} newly cached)")
            return rejected

        def flush():
            if not pending:
                return
            rejected = process(pending)
            if len(pending) > 1:
                rejected = [failure for item, _ in rejected for failure in process([item])]
            for (key, _, _, _), error in rejected:
                message = f"{label(key)}: {error}"
                progress(f"Needs retry: {message}")
                failures.append(message)
            pending.clear()

        jobs = [item for item in candidates(source) if item[0] not in approved]
        total = len(jobs) + len(approved)
        progress(f"Reusing {len(approved)} approved values; checking cache for {len(jobs)} candidates")
        for key, entry, masked in jobs:
            identity = json.dumps([namespace, key, entry.value], sort_keys=True, ensure_ascii=False)
            digest = sha256(identity.encode("utf-8")).hexdigest()
            row = database.execute("SELECT text FROM translations WHERE digest = ?", (digest,)).fetchone()
            if row is not None:
                try:
                    verify(entry.value, row[0])
                except ValueError:
                    progress(f"Cached value needs retranslation: {label(key)}")
                else:
                    changes[key] = row[0]
                    continue
            cost = len(masked.text) + len(label(key))
            if pending and (len(pending) >= batch_size or size + cost > MAX_BATCH_CHARS):
                flush()
                size = 0
            pending.append((key, entry, masked, digest))
            size += cost
        flush()

    if failures:
        raise ValueError(f"{len(failures)} entries failed validation; {failures[0]}. Rerun to retry only uncached entries.")
    result = source.render(changes)
    target = parse(result)
    validate(source, target)
    validate_approved(target, approved)
    return result

