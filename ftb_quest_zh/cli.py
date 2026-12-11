"""Command-line entry point for FTB Quests localization."""

import argparse
import os
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import BadZipFile

from .openai_api import DEFAULT_MODEL
from .pack import (approved_translations, atomic_write, package, read_text, source_document,
                   validate, validate_approved, ZIP_MEMBER)
from .snbt import parse
from .translate import candidates, load_glossary, translate


def env_file(path: Path) -> dict[str, str]:
    settings = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{path}:{number}: expected NAME=VALUE")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError(f"{path}:{number}: unclosed quoted value")
            value = value[1:-1]
        settings[name] = value
    return settings


def batch_size(value: str) -> int:
    count = int(value)
    if not 1 <= count <= 100:
        raise argparse.ArgumentTypeError("batch size must be between 1 and 100")
    return count


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Translate FTB Quests locale data to zh_tw.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="count source strings without an API call")
    inspect.add_argument("source", type=Path, help="instance, exported ZIP, lang folder or source SNBT")
    run = commands.add_parser("translate", help="generate a zh_tw.snbt file via the OpenAI API")
    run.add_argument("source", type=Path)
    run.add_argument("--out", type=Path, default=Path("build/zh_tw.snbt"))
    run.add_argument("--glossary", type=Path)
    run.add_argument("--env-file", type=Path, default=Path(".env"))
    run.add_argument("--cache", type=Path, default=Path(".ftb-quest-zh.sqlite3"))
    run.add_argument("--model")
    run.add_argument("--batch-size", type=batch_size, default=24)
    run.add_argument("--force", action="store_true")
    check = commands.add_parser("validate", help="compare target structure and placeholders to its source")
    check.add_argument("source", type=Path)
    check.add_argument("target", type=Path)
    archive = commands.add_parser("package", help="build a ZIP overlay for an installed CurseForge instance")
    archive.add_argument("target", type=Path)
    archive.add_argument("--source", type=Path, required=True, help="English locale used to validate the target")
    archive.add_argument("--out", type=Path, default=Path("build/ftb-quests-zh_tw.zip"))
    archive.add_argument("--force", action="store_true")
    for command in (inspect, run, check, archive):
        command.add_argument("--approved-source", type=Path, help="original SNBT subset for a reviewed translation")
        command.add_argument("--approved-target", type=Path, help="reviewed zh_tw SNBT subset to preserve")
    return parser.parse_args(argv)


def load_approved(args: argparse.Namespace, source):
    if args.approved_source is None and args.approved_target is None:
        return {}
    if args.approved_source is None or args.approved_target is None:
        raise ValueError("provide both --approved-source and --approved-target")
    original = parse(read_text(args.approved_source))
    target = parse(read_text(args.approved_target))
    return approved_translations(source, original, target)


def run_translation(args: argparse.Namespace):
    if args.out.name != "zh_tw.snbt":
        raise ValueError("translation output must be named zh_tw.snbt")
    if args.out.exists() and not args.force:
        raise FileExistsError(f"{args.out} already exists; use --force to replace it")
    paths = [path.resolve() for path in (args.source, args.cache, args.out, args.env_file, args.glossary,
                                        args.approved_source, args.approved_target)
             if path is not None]
    if len(set(paths)) != len(paths):
        raise ValueError("source, output, cache, glossary, .env, and approved files must have distinct paths")
    source = source_document(args.source)
    approved = load_approved(args, source)
    settings = env_file(args.env_file) if args.env_file.exists() else {}
    api_key = os.environ.get("OPENAI_API_KEY", settings.get("OPENAI_API_KEY", "")).strip()
    if not api_key and any(key not in approved for key, _, _ in candidates(source)):
        raise ValueError("set OPENAI_API_KEY in .env or the environment")
    model = args.model or os.environ.get("OPENAI_MODEL") or settings.get("OPENAI_MODEL") or DEFAULT_MODEL
    result = translate(source, api_key, model, load_glossary(args.glossary), args.cache, args.batch_size,
                       approved=approved)
    atomic_write(args.out, result.encode("utf-8"), force=args.force)
    print(f"Wrote {args.out}")


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    try:
        if args.command == "inspect":
            document = source_document(args.source)
            approved = load_approved(args, document)
            count = sum(1 for key, _, _ in candidates(document) if key not in approved)
            print(f"Text values: {len(document.entries)}; translation candidates: {count}")
            if approved:
                print(f"Approved values to preserve: {len(approved)}")
        elif args.command == "translate":
            run_translation(args)
        else:
            source = source_document(args.source)
            target = parse(read_text(args.target))
            validate_approved(target, load_approved(args, source))
            if args.command == "package":
                if args.out.suffix.lower() != ".zip":
                    raise ValueError("overlay output must have the .zip extension")
                inputs = (args.source, args.target, args.approved_source, args.approved_target)
                if args.out.resolve() in {path.resolve() for path in inputs if path is not None}:
                    raise ValueError("overlay output must differ from every input path")
                package(source, target, args.out, force=args.force)
                print(f"Wrote {args.out} ({ZIP_MEMBER})")
            else:
                validate(source, target)
                print(f"Validated {len(source.entries)} text values")
    except (OSError, ValueError, BadZipFile, sqlite3.Error) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0

