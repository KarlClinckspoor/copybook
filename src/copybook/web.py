"""The bridge between the web app (``web/``) and copybook, run inside Pyodide.

The browser never builds command lines itself: :func:`form` describes the
options of a command (taken from the CLI's own argument parser, so the web
form and the CLI cannot drift apart), and :func:`build` turns the values the
form sends back into a normal ``copybook`` command with ``--engine pdf``.

Differences from the CLI, as agreed for the web version: page markers, the
cover QR code and the geometry sidecar are off unless switched on, and the
Chinese font is a free one shipped with the site (or the user's own file).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
from pathlib import Path

from copybook.cli import build_parser, main

WORK = Path("/tmp/copybook-web")

# Options the page sets itself, or that make no sense in a browser.
_HIDDEN = {"help", "output", "build_dir", "cache_dir", "data_dir", "engine", "font", "file", "func", "book_id"}

# Rarely changed options: shown under "More options" in each group.
_ADVANCED = {
    "page_width", "page_height", "hui_scale", "tall_width", "tall_height", "guide_ink", "line_ink",
    "frame_width", "line_width", "guide_width", "marker_size", "marker_quiet", "marker_outer_margin",
    "marker_gutter_margin", "sheets_per_signature", "shade_step", "shade_min_ink", "keep_duplicates",
    "missing", "index_title",
}

# "--no-x" switches are shown as a box for "x"; these start unticked on the web.
_WEB_OFF = {"no_markers"}

_LABELS = {
    "no_markers": "Page markers, cover and sidecar for the calligraphy checker",
    "no_book_qr": "Cover page with the book QR code (needs page markers)",
    "no_index": "Index",
    "no_stroke_order": "Stroke-order strip",
    "impose": "Also make an A4 booklet",
    "page_numbers": "Page numbers",
    "chars": "Characters or words",
}

# Text fields that get a large box (characters are often pasted in bulk).
_LONG = {"chars"}


def _subparser(command: str) -> argparse.ArgumentParser:
    parser = build_parser()
    for action in parser._actions:  # noqa: SLF001 - argparse has no public way to reach subparsers
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            return action.choices[command]
    raise KeyError(command)


def _help(action: argparse.Action) -> str:
    text = action.help or ""
    if "%(" in text:
        text = text % {"default": action.default}
    return text.replace(" (default: None)", "")


def form(command: str) -> str:
    """The options of ``command`` as JSON: groups of fields the page turns into a form."""
    sub = _subparser(command)
    groups = []
    for group in sub._action_groups:  # noqa: SLF001
        fields = []
        for action in group._group_actions:  # noqa: SLF001
            if action.dest in _HIDDEN or not action.option_strings:
                continue
            field = {
                "name": action.dest,
                "flag": max(action.option_strings, key=len),
                "label": _LABELS.get(action.dest, action.dest.replace("_", " ").capitalize()),
                "help": _help(action),
                "advanced": action.dest in _ADVANCED,
            }
            if isinstance(action, argparse._StoreTrueAction):  # noqa: SLF001
                if action.dest.startswith("no_"):
                    # the CLI's help describes the "no" switch, which reads backwards next to a box
                    field.update(kind="check", invert=True, default=action.dest not in _WEB_OFF, help="")
                    field["label"] = _LABELS.get(action.dest, action.dest[3:].replace("_", " ").capitalize())
                else:
                    field.update(kind="check", invert=False, default=False)
            elif action.choices:
                field.update(kind="choice", choices=list(action.choices), default=action.default)
            elif action.nargs in ("+", "*"):
                field.update(kind="text", multiple=True, default=" ".join(action.default or []), long=action.dest in _LONG)
            elif action.type in (int, float):
                field.update(kind="number", integer=action.type is int, default=action.default)
            else:
                field.update(kind="text", default=action.default or "")
            fields.append(field)
        if fields:
            title = group.title if group.title not in ("options", "optional arguments") else command
            title = title[:1].upper() + title[1:]
            groups.append({"title": title, "fields": fields})
    return json.dumps({"command": command, "groups": groups}, ensure_ascii=False)


def arguments(command: str, values: dict) -> list[str]:
    """A ``copybook`` command line from the form's values (unknown names are refused)."""
    known = {a.dest: a for a in _subparser(command)._actions}  # noqa: SLF001
    argv = [command]
    for name, value in values.items():
        action = known.get(name)
        if action is None or name in _HIDDEN:
            raise ValueError(f"unknown option {name!r}")
        flag = max(action.option_strings, key=len)
        if isinstance(action, argparse._StoreTrueAction):  # noqa: SLF001
            if value:
                argv.append(flag)
        elif action.nargs in ("+", "*"):
            words = str(value).split()
            if words:
                argv += [flag, *words]
        elif value is not None and value != "":
            argv += [flag, str(value)]
    return argv


def build(command: str, values_json: str, font: str, data_dir: str = "/data", book_id: str | None = None) -> dict:
    """Build a PDF. Returns ``{"files": {name: bytes}, "log": str, "ok": bool}``.

    ``book_id`` fixes the book id (tests); the web page leaves it random.
    """
    values = json.loads(values_json)
    for name in _WEB_OFF:  # off unless the page asks for them
        values.setdefault(name, True)
    if WORK.exists():
        shutil.rmtree(WORK)
    out = WORK / "out"
    out.mkdir(parents=True)
    argv = arguments(command, values) + [
        "--engine", "pdf", "--font", font, "-o", str(out / f"{command}.pdf"),
        "--build-dir", str(WORK / "build"), "--cache-dir", str(WORK / "cache"),
    ]
    if command != "practice":
        argv += ["--data-dir", data_dir]
    if book_id:
        argv += ["--book-id", book_id]
    log = io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            code = main(argv)
        except SystemExit as exc:  # argparse refuses a value
            code = exc.code if isinstance(exc.code, int) else 2
    files = {p.name: p.read_bytes() for p in sorted(out.iterdir())} if code == 0 else {}
    return {"ok": code == 0, "files": files, "log": log.getvalue()}


def use_font_pieces(name: str, index_json: str, fetch) -> None:
    """Register a font cut into pieces under ``name``; ``fetch(file)`` returns a piece's bytes."""
    from copybook.fonts import FontPieces, register_font

    def load(file: str) -> bytes:
        data = fetch(file)
        if hasattr(data, "to_bytes"):  # a JavaScript Uint8Array
            data = data.to_bytes()
        return bytes(data)

    register_font(name, FontPieces(json.loads(index_json), load, name=name))


def use_font_file(name: str, data: bytes) -> int:
    """Register a whole font file (the user's own font) under ``name``.

    Returns how many CJK ideographs it has, so the page can warn about a font without Chinese.
    Raises :class:`copybook.CopybookError` if the file is not a font.
    """
    from copybook.fonts import Font, register_font

    if hasattr(data, "to_bytes"):
        data = data.to_bytes()
    font = Font(bytes(data), name=name)
    register_font(name, font)
    return sum(1 for cp in font.cmap if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x3134F)


def use_data_shards(index_json: str, fetch) -> None:
    """Answer character look-ups from the site's data shards; ``fetch(file)`` returns a shard's bytes."""
    from copybook.data import ShardedHanziData, register_data

    def load(file: str) -> bytes:
        data = fetch(file)
        if hasattr(data, "to_bytes"):
            data = data.to_bytes()
        return bytes(data)

    register_data(ShardedHanziData(json.loads(index_json), load))
