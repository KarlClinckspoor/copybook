"""Make Me a Hanzi data: downloading, converting to SQLite and querying.

Two files from https://github.com/skishore/makemeahanzi are used:

* ``dictionary.txt`` - readings (pinyin) per character, and which component
  each stroke belongs to (``matches``, for the "parts" stroke colours)
* ``graphics.txt``   - stroke outlines and medians, in stroke order

Both are JSON-lines files. They are converted once into SQLite databases so
look-ups during a build are fast.
"""

from __future__ import annotations

import bisect
import json
import sqlite3
import urllib.request
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from copybook import CopybookError

DEFAULT_DATA_DIR = Path("data/makemeahanzi")

_BASE_URLS = (
    "https://raw.githubusercontent.com/skishore/makemeahanzi/master",
    "https://raw.githubusercontent.com/skritter/makemeahanzi/master",
)


@dataclass(frozen=True)
class Dataset:
    name: str
    source: str  # file name in the upstream repository
    table: str

    def jsonl(self, data_dir: Path) -> Path:
        return data_dir / f"{self.name}.jsonl"

    def sqlite(self, data_dir: Path) -> Path:
        return data_dir / f"{self.name}.sqlite3"

    def urls(self) -> list[str]:
        return [f"{base}/{self.source}" for base in _BASE_URLS]


DICTIONARY = Dataset("dictionary", "dictionary.txt", "entries")
GRAPHICS = Dataset("graphics", "graphics.txt", "graphics")


# ---------------------------------------------------------------------------
# Preparation
# ---------------------------------------------------------------------------


def _download(urls: list[str], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(destination.name + ".part")
    errors = []
    for url in urls:
        print(f"Downloading {url}")
        try:
            with urllib.request.urlopen(url, timeout=60) as response, open(tmp, "wb") as f:
                while chunk := response.read(1 << 20):
                    f.write(chunk)
            tmp.replace(destination)
            return
        except Exception as exc:  # noqa: BLE001 - try the next mirror
            errors.append(f"{url}: {exc}")
            tmp.unlink(missing_ok=True)
    raise CopybookError("Download failed:\n  " + "\n  ".join(errors))


def _iter_jsonl(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _reading(obj: dict) -> str:
    value = obj.get("pinyin")
    if isinstance(value, list):
        return " ".join(str(v).strip() for v in value if str(v).strip())
    if isinstance(value, str):
        return value.strip()
    return ""


def _groups(obj: dict) -> list[int] | None:
    """Each stroke's top-level component, from ``matches`` (-1 where unknown)."""
    matches = obj.get("matches")
    if not isinstance(matches, list) or not matches:
        return None
    return [m[0] if isinstance(m, list) and m and isinstance(m[0], int) else -1 for m in matches]


def _build_dictionary(jsonl: Path, db: Path) -> int:
    conn = sqlite3.connect(db)
    with conn:
        conn.execute(
            "CREATE TABLE entries (hanzi TEXT PRIMARY KEY, pinyin TEXT NOT NULL, definition TEXT, groups TEXT)"
        )
        rows = (
            (
                obj.get("character"),
                _reading(obj),
                str(obj.get("definition") or ""),
                json.dumps(g) if (g := _groups(obj)) else None,
            )
            for obj in _iter_jsonl(jsonl)
        )
        conn.executemany(
            "INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?)",
            (r for r in rows if isinstance(r[0], str) and len(r[0]) == 1 and r[1]),
        )
    count = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    conn.close()
    return count


def _build_graphics(jsonl: Path, db: Path) -> int:
    conn = sqlite3.connect(db)
    with conn:
        conn.execute(
            "CREATE TABLE graphics (hanzi TEXT PRIMARY KEY, strokes TEXT NOT NULL, medians TEXT)"
        )
        rows = (
            (
                obj.get("character"),
                json.dumps(obj.get("strokes")),
                json.dumps(obj.get("medians")) if obj.get("medians") else None,
            )
            for obj in _iter_jsonl(jsonl)
            if isinstance(obj.get("character"), str)
            and len(obj["character"]) == 1
            and isinstance(obj.get("strokes"), list)
            and obj["strokes"]
        )
        conn.executemany("INSERT OR REPLACE INTO graphics VALUES (?, ?, ?)", rows)
    count = conn.execute("SELECT COUNT(*) FROM graphics").fetchone()[0]
    conn.close()
    return count


def _row_count(db: Path, table: str) -> int:
    if not db.is_file():
        return 0
    try:
        with sqlite3.connect(db) as conn:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.Error:
        return 0


def _has_column(db: Path, table: str, column: str) -> bool:
    try:
        with sqlite3.connect(db) as conn:
            return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))
    except sqlite3.Error:
        return False


def prepare(data_dir: Path = DEFAULT_DATA_DIR, force_download: bool = False, force_build: bool = False) -> None:
    """Download both datasets (if missing) and build their SQLite databases.

    A dictionary built before stroke components were kept is rebuilt.
    """
    builders = {DICTIONARY: _build_dictionary, GRAPHICS: _build_graphics}
    for dataset, build in builders.items():
        jsonl, db = dataset.jsonl(data_dir), dataset.sqlite(data_dir)

        if force_download or not jsonl.is_file() or jsonl.stat().st_size == 0:
            _download(dataset.urls(), jsonl)
        else:
            print(f"Using existing {jsonl}")

        outdated = dataset is DICTIONARY and db.is_file() and not _has_column(db, dataset.table, "groups")
        if force_build or force_download or outdated or _row_count(db, dataset.table) == 0:
            db.unlink(missing_ok=True)
            count = build(jsonl, db)
            if count == 0:
                db.unlink(missing_ok=True)
                raise CopybookError(f"{jsonl} produced no rows; is it the right file?")
            print(f"Built {db} ({count} characters)")
        else:
            print(f"Using existing {db} ({_row_count(db, dataset.table)} characters)")


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


class HanziData:
    """Read-only access to readings and stroke graphics."""

    def __init__(self, data_dir: Path = DEFAULT_DATA_DIR):
        self._conns: dict[str, sqlite3.Connection] = {}
        for dataset in (DICTIONARY, GRAPHICS):
            db = dataset.sqlite(Path(data_dir))
            if _row_count(db, dataset.table) == 0:
                raise CopybookError(
                    f"Missing or empty database: {db}\nRun `copybook data` to download and build it."
                )
            self._conns[dataset.name] = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        self.readings = lru_cache(maxsize=None)(self._readings)
        self.strokes = lru_cache(maxsize=None)(self._strokes)
        self._has_groups: bool | None = None

    def _readings(self, char: str) -> str | None:
        """Space-separated tone-marked readings, or None if unknown."""
        row = self._conns["dictionary"].execute(
            "SELECT pinyin FROM entries WHERE hanzi = ?", (char,)
        ).fetchone()
        return row[0] if row else None

    def _strokes(self, char: str) -> tuple[str, ...] | None:
        """SVG path data per stroke in writing order, or None if unknown."""
        row = self._conns["graphics"].execute(
            "SELECT strokes FROM graphics WHERE hanzi = ?", (char,)
        ).fetchone()
        return tuple(json.loads(row[0])) if row else None

    def medians(self, char: str) -> tuple | None:
        """Per stroke, the points along its centre line (source units), or None."""
        row = self._conns["graphics"].execute(
            "SELECT medians FROM graphics WHERE hanzi = ?", (char,)
        ).fetchone()
        return tuple(tuple(tuple(p) for p in line) for line in json.loads(row[0])) if row and row[0] else None

    def groups(self, char: str) -> tuple[int, ...] | None:
        """Per stroke, the index of its top-level component (-1: none), or None."""
        conn = self._conns["dictionary"]
        if self._has_groups is None:
            self._has_groups = any(r[1] == "groups" for r in conn.execute("PRAGMA table_info(entries)"))
        if not self._has_groups:
            raise CopybookError(
                "The character database predates stroke components; run `copybook data` to update it."
            )
        row = conn.execute("SELECT groups FROM entries WHERE hanzi = ?", (char,)).fetchone()
        return tuple(json.loads(row[0])) if row and row[0] else None

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()

    def __enter__(self) -> HanziData:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Shards, for the web version
# ---------------------------------------------------------------------------
#
# The browser cannot open the SQLite databases without downloading all of
# them, so the web build cuts the same data into small JSON pieces by code
# point. A book downloads only the pieces holding its characters.


def _graphics_rows(jsonl: Path):
    for obj in _iter_jsonl(jsonl):
        ch = obj.get("character")
        if isinstance(ch, str) and len(ch) == 1 and isinstance(obj.get("strokes"), list) and obj["strokes"]:
            yield ch, obj["strokes"], obj.get("medians") or None


def _extra_name(name: str) -> str:
    return name.replace(".json.z", ".extra.json.z")


def _write_z(path: Path, body: dict) -> None:
    data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    path.write_bytes(zlib.compress(data, 9))


def write_shards(data_dir: Path, out_dir: Path, size: int = 200) -> int:
    """Write zlib-compressed JSON shards and ``index.json``; return the shard count.

    Each shard maps a character to ``[readings or null, strokes or null]``
    with exactly the values the SQLite databases give back. Beside each one,
    an ``.extra`` shard holds ``[medians or null, groups or null]``, which only
    the stroke colours and numbers need, so ordinary books never fetch it.
    """
    readings: dict[str, str] = {}
    groups: dict[str, list[int]] = {}
    for obj in _iter_jsonl(DICTIONARY.jsonl(data_dir)):
        ch, value = obj.get("character"), _reading(obj)
        if isinstance(ch, str) and len(ch) == 1 and value:
            readings[ch] = value
            if g := _groups(obj):
                groups[ch] = g
    strokes, medians = {}, {}
    for ch, paths, lines in _graphics_rows(GRAPHICS.jsonl(data_dir)):
        strokes[ch] = paths
        if lines:
            medians[ch] = lines
    chars = sorted(set(readings) | set(strokes))
    out_dir.mkdir(parents=True, exist_ok=True)
    ranges = []
    for n, start in enumerate(range(0, len(chars), size)):
        part = chars[start:start + size]
        name = f"{n:03d}.json.z"
        _write_z(out_dir / name, {ch: [readings.get(ch), strokes.get(ch)] for ch in part})
        extra = {ch: [medians.get(ch), groups.get(ch)] for ch in part if ch in medians or ch in groups}
        _write_z(out_dir / _extra_name(name), extra)
        ranges.append([ord(part[0]), ord(part[-1]), name])
    (out_dir / "index.json").write_text(json.dumps({"ranges": ranges}))
    return len(ranges)


class ShardedHanziData:
    """The same queries as :class:`HanziData`, answered from shards.

    ``index`` is the parsed ``index.json``; ``load(name)`` returns a shard's bytes.
    """

    def __init__(self, index: dict, load: Callable[[str], bytes]):
        self._ranges = sorted(index["ranges"])
        self._firsts = [r[0] for r in self._ranges]
        self._load = load
        self._shards: dict[str, dict] = {}

    def _entry(self, char: str, extra: bool = False):
        if len(char) != 1:
            return None
        cp = ord(char)
        i = bisect.bisect_right(self._firsts, cp) - 1
        if i < 0 or cp > self._ranges[i][1]:
            return None
        name = self._ranges[i][2]
        if extra:
            name = _extra_name(name)
        if name not in self._shards:
            self._shards[name] = json.loads(zlib.decompress(self._load(name)))
        return self._shards[name].get(char)

    def readings(self, char: str) -> str | None:
        entry = self._entry(char)
        return entry[0] if entry else None

    def strokes(self, char: str) -> tuple[str, ...] | None:
        entry = self._entry(char)
        return tuple(entry[1]) if entry and entry[1] else None

    def medians(self, char: str) -> tuple | None:
        entry = self._entry(char, extra=True)
        return tuple(tuple(tuple(p) for p in line) for line in entry[0]) if entry and entry[0] else None

    def groups(self, char: str) -> tuple[int, ...] | None:
        entry = self._entry(char, extra=True)
        return tuple(entry[1]) if entry and entry[1] else None

    def close(self) -> None:
        pass

    def __enter__(self) -> ShardedHanziData:
        return self

    def __exit__(self, *exc) -> None:
        pass


_REGISTERED_DATA: ShardedHanziData | None = None


def register_data(source: ShardedHanziData | None) -> None:
    """Answer every later look-up from ``source`` instead of the databases (web version)."""
    global _REGISTERED_DATA
    _REGISTERED_DATA = source


def open_data(data_dir: Path = DEFAULT_DATA_DIR):
    """The registered data source if there is one, otherwise the SQLite databases."""
    return _REGISTERED_DATA if _REGISTERED_DATA is not None else HanziData(data_dir)
