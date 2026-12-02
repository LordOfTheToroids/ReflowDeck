"""Search the bundled paste catalog and keep local CSV imports."""

import csv
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing
from urllib.parse import urlparse


class PasteIdentityRequired(ValueError):
    """The CSV has curve points and needs a paste name from the user."""


def data_directory():
    if os.environ.get("REFLOWDECK_DATA_DIR"):
        return Path(os.environ["REFLOWDECK_DATA_DIR"]).expanduser()
    if os.name == "nt":
        default = Path.home() / "AppData/Roaming"
        return Path(os.environ.get("APPDATA", default)) / "ReflowDeck"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/ReflowDeck"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "reflowdeck"


def paste_key(paste):
    return paste["maker"].strip().casefold(), paste["part"].strip().casefold()


def search_key(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def exact_paste_match(paste, query):
    names = [paste["part"], *paste.get("aliases", []), f"{paste['maker']} {paste['part']}"]
    return bool(query) and query in map(search_key, names)


def find_pastes(pastes, search):
    query = search_key(search)
    terms = [term for term in map(search_key, search.split()) if term]
    matched = []
    for paste in pastes:
        text = search_key(" ".join([paste["maker"], paste["part"], paste["alloy"], *paste.get("aliases", [])]))
        exact = exact_paste_match(paste, query)
        if query in text or all(term in text for term in terms):
            matched.append((not exact, *paste_key(paste), paste))
    return [entry[-1] for entry in sorted(matched, key=lambda entry: entry[:3])]


def load_bundled_catalog(path=None):
    path = path or Path(__file__).with_name("paste_profiles.json")
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def load_catalog(bundled=None, database=None):
    database = database or data_directory() / "pastes.sqlite3"
    catalog = {paste_key(paste): paste for paste in load_bundled_catalog(bundled)}
    if database.is_file():
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            ready = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pastes'").fetchone()
            if ready:
                for (record,) in connection.execute("SELECT record FROM pastes"):
                    paste = json.loads(record)
                    catalog[paste_key(paste)] = paste
    return list(catalog.values())


def save_import(pastes, database=None):
    database = database or data_directory() / "pastes.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS pastes (
                maker TEXT NOT NULL, part TEXT NOT NULL, record TEXT NOT NULL,
                PRIMARY KEY (maker, part)
            )
        """)
        connection.executemany("""
            INSERT INTO pastes (maker, part, record) VALUES (?, ?, ?)
            ON CONFLICT (maker, part) DO UPDATE SET record = excluded.record
        """, [(*paste_key(paste), json.dumps(paste, ensure_ascii=False)) for paste in pastes])


def read_paste_csv(path, details=None):
    """Read a catalog CSV or a single curve exported by a plotting tool."""
    with Path(path).open(newline="", encoding="utf-8-sig") as source:
        sample = source.read(4096)
        source.seek(0)
        if not sample.strip():
            raise ValueError("The CSV contains no points.")
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            header = sample.splitlines()[0]
            delimiter = max((",", ";", "\t"), key=header.count)
            rows = csv.DictReader(source, delimiter=delimiter, strict=True)
        else:
            rows = csv.DictReader(source, dialect=dialect, strict=True)
        columns = [field.strip().casefold() for field in (rows.fieldnames or [])]
        if len(set(columns)) != len(columns):
            raise ValueError("There are duplicate CSV column names.")
        rows.fieldnames = columns
        time_col = next((name for name in ("elapsed_s", "time_s") if name in columns), None)
        temp_col = next((name for name in ("temperature_c", "board_temperature_c") if name in columns), None)
        if time_col is None or temp_col is None:
            raise ValueError("The CSV needs elapsed_s or time_s, and temperature_c or board_temperature_c.")
        identity_columns = {"maker", "part"} & set(columns)
        if identity_columns and len(identity_columns) != 2:
            raise ValueError("A catalog CSV needs both maker and part columns.")
        if not identity_columns and details is None:
            raise PasteIdentityRequired("Enter a maker and part number for this curve.")

        def number(value, field, line):
            try:
                value = value.replace(",", ".") if rows.reader.dialect.delimiter != "," else value
                parsed = float(value)
            except ValueError as exc:
                raise ValueError(f"Line {line}: enter a number for {field}.") from exc
            if not math.isfinite(parsed):
                raise ValueError(f"Line {line}: {field} must be finite.")
            return parsed

        catalog = {}
        for raw in rows:
            line = rows.line_num
            if None in raw or any(value is None for value in raw.values()):
                raise ValueError(f"Line {line}: column count differs from the header.")
            row = {key: value.strip() for key, value in raw.items()}
            if not any(row.values()):
                continue
            metadata = row if identity_columns else details
            fields = {name: metadata.get(name, "").strip() for name in ("maker", "part", "alloy", "source", "summary")}
            if not fields["maker"] or not fields["part"]:
                raise ValueError(f"Line {line}: maker and part are required.")
            if fields["source"]:
                source_url = urlparse(fields["source"])
                if source_url.scheme not in {"http", "https"} or not source_url.hostname:
                    raise ValueError(f"Line {line}: source must be a web URL.")
            threshold = metadata.get("threshold_c", "").strip()
            if threshold:
                fields["threshold_c"] = number(threshold, "threshold_c", line)
                if fields["threshold_c"] < -273.15:
                    raise ValueError(f"Line {line}: threshold temperature is below absolute zero.")
            seconds = number(row[time_col], time_col, line)
            temperature = number(row[temp_col], temp_col, line)
            if seconds < 0 or temperature < -273.15:
                raise ValueError(f"Line {line}: elapsed time or temperature is out of range.")
            key = paste_key(fields)
            if key not in catalog:
                catalog[key] = {"maker": fields["maker"], "part": fields["part"], "curve": [], "origin": "Imported CSV"}
            entry = catalog[key]
            for name in ("alloy", "source", "summary", "threshold_c"):
                if name in fields and fields[name] != "":
                    if name in entry and entry[name] != fields[name]:
                        raise ValueError(f"Line {line}: conflicting {name} for {fields['part']}.")
                    entry[name] = fields[name]
            entry["curve"].append((seconds, temperature))

    if not catalog:
        raise ValueError("The CSV contains no points.")
    for paste in catalog.values():
        points = paste["curve"]
        points.sort()
        if len(points) < 2 or len({seconds for seconds, _ in points}) != len(points):
            raise ValueError(f"{paste['part']} needs at least two points with different elapsed times.")
        paste.setdefault("alloy", "")
        paste.setdefault("source", "")
        paste.setdefault("summary", "Locally imported curve.")
    return list(catalog.values())
