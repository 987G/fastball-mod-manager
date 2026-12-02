"""Reading and writing the game's LE90 databases (FRONTEND/STATS/ROSTERS.BIN, PLAYERS.BIN, their _LIVE and
_INJ copies, STATS.BIN).

An LE90 file is a list of table layouts (the [DESC] block) followed by the tables themselves (the [DATA] block).
A record of a top-level table may be followed by small child tables that belong to it. Database keeps the file's
bytes in one buffer and points into it, so a field is read or replaced in place and every byte nobody touched is
written back exactly as it was. Any file that does not add up is refused with Le90Error and one plain sentence.

Written from a specification of the file format (no third-party code).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field as _dc_field

MAGIC = b"LE90"
DESC = b"[DESC]"
DATA = b"[DATA]"

_NAME = 16          # bytes in a table name
_FIELD_NAME = 22    # bytes in a field name
_FIELD_DESC = 32    # bytes in one field description
_TABLE_HEAD = _NAME + 8   # a table description's name, declared size and field count
_U32 = struct.Struct("<I")
_FIELD_TAIL = struct.Struct("<5H")


class Le90Error(ValueError):
    """The file is not a database the manager can read, or a field was asked for that it does not have."""


def _plain(raw: bytes) -> str:
    """The text of a fixed-size name: the bytes before the first zero, as Latin-1."""
    cut = raw.find(b"\0")
    return (raw if cut < 0 else raw[:cut]).decode("latin-1")


@dataclass(frozen=True)
class Field:
    name: str
    fid: int
    ftype: int
    count: int
    size: int
    offset: int


@dataclass
class Schema:
    """One table's layout: its fields packed back to back."""
    name: str
    declared: int
    fields: list[Field]
    size: int = 0
    by_name: dict[str, Field] = _dc_field(default_factory=dict)

    def __post_init__(self):
        self.size = sum(f.size for f in self.fields)
        self.by_name = {}
        for f in self.fields:
            self.by_name.setdefault(f.name, f)

    def field(self, name: str) -> Field:
        found = self.by_name.get(name)
        if found is None:
            raise Le90Error(f"the table {self.name} has no field called {name}")
        return found


class Record:
    """One record: where it starts in the file and the child tables it owns."""
    __slots__ = ("schema", "start", "children")

    def __init__(self, schema: Schema, start: int):
        self.schema = schema
        self.start = start
        self.children: dict[str, Rows] = {}


class Rows:
    """A table as stored: its 16 name bytes and its records."""
    __slots__ = ("name_raw", "records")

    def __init__(self, name_raw: bytes, records: list):
        self.name_raw = name_raw
        self.records = records


class Database:
    """A parsed LE90 file. `schemas`: table name -> Schema in [DESC] order; `tables`: top-level table name ->
    its records (the first time the name appears at top level), in [DATA] order."""

    def __init__(self, data: bytes):
        self._buf = bytearray(data)
        self.schemas: dict[str, Schema] = {}
        self.tables: dict[str, list[Record]] = {}
        self._stored: list[Rows] = []   # every top-level table, in file order, for writing back
        self._names: dict[bytes, str] = {}
        data_at = self._read_head()
        self._read_layouts(data_at)
        self._read_tables(data_at + len(DATA))

    # ---- parsing -------------------------------------------------------------------------------------------------
    def _u32(self, at: int) -> int:
        return _U32.unpack_from(self._buf, at)[0]

    def _name_at(self, at: int) -> tuple[bytes, str]:
        raw = bytes(self._buf[at:at + _NAME])
        name = self._names.get(raw)
        if name is None:
            name = self._names[raw] = _plain(raw)
        return raw, name

    def _read_head(self) -> int:
        buf = self._buf
        if len(buf) < 8 + len(DESC):
            raise Le90Error("the file is too short to be a stats database")
        if buf[:4] != MAGIC:
            raise Le90Error("the file does not start the way a stats database does")
        if buf[8:8 + len(DESC)] != DESC:
            raise Le90Error("the file has no table list where a stats database has one")
        data_at = 8 + self._u32(4)
        if data_at + len(DATA) > len(buf) or buf[data_at:data_at + len(DATA)] != DATA:
            raise Le90Error("the file's table list does not end where its header says")
        self._head = bytes(buf[:8])
        self._desc = bytes(buf[8:data_at])
        return data_at

    def _read_layouts(self, data_at: int) -> None:
        buf, at = self._buf, 8 + len(DESC)
        while at < data_at:
            if data_at - at < _TABLE_HEAD:
                raise Le90Error("a table layout in the file is cut short")
            _raw, name = self._name_at(at)
            declared, count = self._u32(at + _NAME), self._u32(at + _NAME + 4)
            at += _TABLE_HEAD
            if count > (data_at - at) // _FIELD_DESC:
                raise Le90Error(f"the layout of {name} lists more fields than the file holds")
            fields, offset = [], 0
            for _ in range(count):
                fname = _plain(bytes(buf[at:at + _FIELD_NAME]))
                fid, ftype, fcount, size, _pad = _FIELD_TAIL.unpack_from(buf, at + _FIELD_NAME)
                fields.append(Field(fname, fid, ftype, fcount, size, offset))
                offset += size
                at += _FIELD_DESC
            self.schemas.pop(name, None)   # a table laid out twice: the later layout counts
            self.schemas[name] = Schema(name, declared, fields)

    def _rows_at(self, at: int, end: int) -> tuple[Rows, Schema, int]:
        """The table head at `at`: its stored name bytes, its layout, and its record count (checked against the
        bytes left so a made-up count can never run the reader long)."""
        if end - at < _NAME + 4:
            raise Le90Error("a table in the file is cut short")
        raw, name = self._name_at(at)
        schema = self.schemas.get(name)
        if schema is None:
            raise Le90Error(f"the file has a table called {name or 'nothing'} that its table list does not describe")
        count = self._u32(at + _NAME)
        if count * max(schema.size, 1) > end - at - _NAME - 4:
            raise Le90Error(f"the table {name} claims more records than the file holds")
        return Rows(raw, []), schema, count

    def _read_tables(self, at: int) -> None:
        end = len(self._buf)
        while at < end:
            rows, schema, count = self._rows_at(at, end)
            at += _NAME + 4
            kinds: set[str] | None = None   # child tables the first record owns; later records may own only those
            for n in range(count):
                rec = Record(schema, at)
                at += schema.size
                if at > end:
                    raise Le90Error(f"the table {schema.name} runs past the end of the file")
                at = self._read_children(rec, at, end, kinds)
                if n == 0:
                    kinds = set(rec.children)
                rows.records.append(rec)
            self._stored.append(rows)
            self.tables.setdefault(schema.name, rows.records)
        if at != end:
            raise Le90Error("the file's tables do not end where the file ends")

    def _read_children(self, rec: Record, at: int, end: int, kinds: set[str] | None) -> int:
        while end - at >= _NAME + 4:
            if kinds is not None and not kinds:
                break
            _raw, name = self._name_at(at)
            if (name not in self.schemas or name == rec.schema.name or name in rec.children
                    or (kinds is not None and name not in kinds)):
                break
            rows, schema, count = self._rows_at(at, end)
            at += _NAME + 4
            for _ in range(count):
                rows.records.append(Record(schema, at))
                at += schema.size
            rec.children[name] = rows
        return at

    # ---- fields --------------------------------------------------------------------------------------------------
    def span(self, rec: Record, field) -> tuple[int, int]:
        f = field if isinstance(field, Field) else rec.schema.field(field)
        start = rec.start + f.offset
        return start, start + f.size

    def get(self, rec: Record, field) -> bytes:
        a, b = self.span(rec, field)
        return bytes(self._buf[a:b])

    def int(self, rec: Record, field) -> int:
        a, b = self.span(rec, field)
        return int.from_bytes(self._buf[a:b], "little")

    def text(self, rec: Record, field) -> str:
        return _plain(self.get(rec, field))

    def put(self, rec: Record, field, value: bytes) -> None:
        a, b = self.span(rec, field)
        if len(value) != b - a:
            name = field.name if isinstance(field, Field) else field
            raise Le90Error(f"the field {name} holds {b - a} bytes, not {len(value)}")
        self._buf[a:b] = value

    def record_bytes(self, rec: Record) -> bytes:
        return bytes(self._buf[rec.start:rec.start + rec.schema.size])

    # ---- writing back --------------------------------------------------------------------------------------------
    def _emit(self, out: bytearray, rows: Rows) -> None:
        out += rows.name_raw
        out += _U32.pack(len(rows.records))
        for rec in rows.records:
            out += self._buf[rec.start:rec.start + rec.schema.size]
            for kid in rec.children.values():
                self._emit(out, kid)

    def to_bytes(self) -> bytes:
        """The file rebuilt from its parts: header, table list, then every table with its records' current bytes."""
        out = bytearray(self._head)
        out += self._desc
        out += DATA
        for rows in self._stored:
            self._emit(out, rows)
        return bytes(out)
