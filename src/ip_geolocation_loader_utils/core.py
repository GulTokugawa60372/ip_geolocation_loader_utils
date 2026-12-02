"""Load and index IPv4-to-country CSV data for fast range lookup.

The input format is a CSV file with one record per row:

    start_ip,end_ip,country_code

`start_ip` and `end_ip` are dotted-quad IPv4 strings. `country_code` is an
opaque string (typically ISO 3166-1 alpha-2). Rows may be preceded by a
header, which is detected and skipped when the first field is not a valid
IPv4 address.

Lookups use binary search over the ranges sorted by their start address.
The library assumes the ranges do not overlap; if they do, the record with
the greatest start address that is still <= the query wins. This is a
deliberate choice: overlapping data is ambiguous, and picking a single
well-defined winner keeps lookups deterministic instead of raising.
"""

from __future__ import annotations

import csv
import io
from bisect import bisect_right
from dataclasses import dataclass
from typing import Iterable, Iterator, List, Optional, Tuple

__all__ = [
    "CountryRange",
    "IPGeolocationIndex",
    "InvalidRecordError",
    "parse_ipv4",
    "format_ipv4",
]


class InvalidRecordError(ValueError):
    """Raised when a CSV row cannot be interpreted as a range record."""


_MAX_IPV4 = 0xFFFFFFFF


def parse_ipv4(text: str) -> int:
    """Parse a dotted-quad IPv4 string into a 32-bit unsigned integer.

    Leading zeros in octets are rejected because they are ambiguous
    (some tools read them as octal) and no real geolocation dataset uses
    them. This keeps the parser strict and predictable.
    """
    if not isinstance(text, str):
        raise InvalidRecordError("IP address must be a string")
    parts = text.split(".")
    if len(parts) != 4:
        raise InvalidRecordError("IPv4 address must have four octets: %r" % (text,))
    value = 0
    for part in parts:
        if not part or not part.isdigit():
            raise InvalidRecordError("IPv4 octet is not numeric: %r" % (text,))
        if len(part) > 1 and part[0] == "0":
            raise InvalidRecordError("IPv4 octet has a leading zero: %r" % (text,))
        octet = int(part)
        if octet > 255:
            raise InvalidRecordError("IPv4 octet out of range: %r" % (text,))
        value = (value << 8) | octet
    return value


def format_ipv4(value: int) -> str:
    """Render a 32-bit unsigned integer as a dotted-quad IPv4 string."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidRecordError("IPv4 value must be an integer")
    if value < 0 or value > _MAX_IPV4:
        raise InvalidRecordError("IPv4 value out of range: %r" % (value,))
    return "%d.%d.%d.%d" % (
        (value >> 24) & 0xFF,
        (value >> 16) & 0xFF,
        (value >> 8) & 0xFF,
        value & 0xFF,
    )


@dataclass(frozen=True)
class CountryRange:
    """A single inclusive IPv4 range mapped to a country code.

    `start` and `end` are integer representations of the addresses so that
    lookups never touch string formatting on the hot path.
    """

    start: int
    end: int
    country_code: str

    def contains(self, address: int) -> bool:
        """Return True when `address` falls inside this inclusive range."""
        return self.start <= address <= self.end

    def __len__(self) -> int:
        return self.end - self.start + 1


class IPGeolocationIndex:
    """An immutable, sorted index of IPv4 ranges for binary-search lookup.

    Build one from an iterable of `CountryRange` objects or from CSV text
    via `from_csv`. Once built, the index is read-only and safe to share
    between threads.
    """

    __slots__ = ("_ranges", "_starts")

    def __init__(self, ranges: Iterable[CountryRange]) -> None:
        ordered = sorted(ranges, key=lambda r: (r.start, r.end))
        starts: List[int] = []
        previous_start = -1
        previous_end = -1
        for item in ordered:
            if not isinstance(item, CountryRange):
                raise InvalidRecordError(
                    "expected CountryRange, got %r" % (type(item).__name__,)
                )
            if item.start < 0 or item.end > _MAX_IPV4 or item.start > item.end:
                raise InvalidRecordError(
                    "invalid range %s-%s"
                    % (format_ipv4(item.start), format_ipv4(item.end))
                )
            if item.start <= previous_end and starts:
                # Overlap detected. We keep the later record (greater start)
                # because bisect_right will select it, and document that
                # behaviour rather than failing the whole load.
                pass
            starts.append(item.start)
            previous_start = item.start
            previous_end = max(previous_end, item.end)
        self._ranges: Tuple[CountryRange, ...] = tuple(ordered)
        self._starts: Tuple[int, ...] = tuple(starts)

    @classmethod
    def from_csv(cls, text: str, *, has_header: Optional[bool] = None) -> "IPGeolocationIndex":
        """Build an index from CSV text.

        When `has_header` is None the first row is treated as a header only
        if its first field cannot be parsed as an IPv4 address. Pass True or
        False to force the decision for datasets with unusual first rows.
        """
        return cls(_iter_csv_records(text, has_header=has_header))

    @classmethod
    def from_csv_file(cls, path: str, *, encoding: str = "utf-8") -> "IPGeolocationIndex":
        """Build an index from a CSV file on disk."""
        with io.open(path, "r", encoding=encoding, newline="") as handle:
            return cls.from_csv(handle.read())

    def __len__(self) -> int:
        return len(self._ranges)

    def __iter__(self) -> Iterator[CountryRange]:
        return iter(self._ranges)

    def __getitem__(self, position: int) -> CountryRange:
        return self._ranges[position]

    def lookup(self, address: str) -> Optional[str]:
        """Return the country code for an IPv4 string, or None if unknown.

        Raises InvalidRecordError when `address` is not a valid IPv4 string.
        """
        return self.lookup_int(parse_ipv4(address))

    def lookup_int(self, address: int) -> Optional[str]:
        """Return the country code for an integer address, or None.

        The lookup uses the greatest start address that is <= the query.
        The candidate range is then checked for containment, so a query
        that lands in a gap between ranges correctly returns None.
        """
        if not isinstance(address, int) or isinstance(address, bool):
            raise InvalidRecordError("address must be an integer")
        if address < 0 or address > _MAX_IPV4:
            raise InvalidRecordError("address out of range: %r" % (address,))
        if not self._starts:
            return None
        position = bisect_right(self._starts, address) - 1
        if position < 0:
            return None
        candidate = self._ranges[position]
        if candidate.contains(address):
            return candidate.country_code
        return None


def _iter_csv_records(
    text: str, *, has_header: Optional[bool]
) -> Iterator[CountryRange]:
    """Yield CountryRange objects from CSV text.

    Blank lines are skipped. A row with the wrong number of fields raises
    InvalidRecordError rather than being silently discarded, because a
    malformed dataset should be loud.
    """
    reader = csv.reader(io.StringIO(text))
    first = True
    for line_number, row in enumerate(reader, start=1):
        if not row:
            continue
        if all(field.strip() == "" for field in row):
            continue
        if first:
            first = False
            if has_header is True:
                continue
            if has_header is None:
                try:
                    parse_ipv4(row[0].strip())
                except InvalidRecordError:
                    continue
        if len(row) != 3:
            raise InvalidRecordError(
                "line %d: expected 3 fields, got %d" % (line_number, len(row))
            )
        try:
            start = parse_ipv4(row[0].strip())
            end = parse_ipv4(row[1].strip())
        except InvalidRecordError as exc:
            raise InvalidRecordError("line %d: %s" % (line_number, exc)) from exc
        country_code = row[2].strip()
        if not country_code:
            raise InvalidRecordError("line %d: empty country code" % line_number)
        if start > end:
            raise InvalidRecordError(
                "line %d: start address is greater than end address" % line_number
            )
        yield CountryRange(start=start, end=end, country_code=country_code)
