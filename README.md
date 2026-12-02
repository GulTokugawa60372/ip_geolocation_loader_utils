# ip_geolocation_loader_utils

Load an IPv4-to-country CSV file into a sorted index and look up the country
code for an address with a binary search.

```python
from ip_geolocation_loader_utils import IPGeolocationIndex

CSV = """\
start_ip,end_ip,country_code
1.0.0.0,1.0.0.255,AU
1.0.1.0,1.0.3.255,CN
2.0.0.0,2.255.255.255,US
"""

index = IPGeolocationIndex.from_csv(CSV)

index.lookup("1.0.0.5")   # 'AU'
index.lookup("1.0.2.9")   # 'CN'
index.lookup("1.0.4.0")   # None, address falls in a gap
index.lookup("0.0.0.1")   # None, below the first range
```

The same index can be built from a file:

```python
index = IPGeolocationIndex.from_csv_file("ranges.csv")
```

And the low-level helpers are exported too:

```python
from ip_geolocation_loader_utils import parse_ipv4, format_ipv4

parse_ipv4("1.0.0.0")          # 16777216
format_ipv4(16777216)          # '1.0.0.0'
```

## Why this exists

Geolocation CSVs are large and sorted by start address, but the obvious
implementation — scan every row for each query — is O(n) per lookup. This
library sorts the ranges once at load time and keeps a parallel list of start
addresses, so a lookup is a `bisect_right` plus a containment check. The
trade-off is memory: every range is stored twice (once as a `CountryRange`,
once as a start integer) and the whole file is read into memory. For the
few-hundred-thousand-row datasets this format is used for, that is a few
tens of megabytes, which is the right trade for sub-microsecond lookups.

## Edge cases

- **Overlapping ranges.** The format does not forbid them, and different
datasets disagree about how to resolve them. This library picks one rule:
the record with the greatest start address that is still `<=` the query wins.
So if `1.0.0.0-1.0.0.255` is `AU` and `1.0.0.128-1.0.0.255` is `US`, then
`1.0.0.200` is `US` and `1.0.0.10` is `AU`. The rule is deterministic and
matches what `bisect_right` naturally selects.
- **Header detection.** If the first row's first field is not a valid IPv4
address it is treated as a header and skipped. Pass `has_header=True` or
`has_header=False` to `from_csv` to force the decision when the first row is
unusual.
- **Leading zeros.** `010.0.0.1` is rejected rather than parsed as octal or
decimal, because the two readings disagree and no real dataset uses it.
- **Gaps.** A query between two ranges returns `None`, not the nearest
neighbour. The lookup checks containment on the candidate range rather than
assuming the ranges tile the address space.

## API

The package exports:

- `IPGeolocationIndex(ranges)` — build from an iterable of `CountryRange`.
  - `IPGeolocationIndex.from_csv(text, *, has_header=None)`
  - `IPGeolocationIndex.from_csv_file(path, *, encoding='utf-8')`
  - `lookup(address: str) -> str | None`
  - `lookup_int(address: int) -> str | None`
  - `__len__`, `__iter__`, `__getitem__` over the sorted ranges.
- `CountryRange(start, end, country_code)` — frozen dataclass with
  `contains(address: int) -> bool` and `__len__`.
- `parse_ipv4(text) -> int` and `format_ipv4(value) -> str`.
- `InvalidRecordError` — raised for malformed rows and bad addresses.

Malformed rows (wrong field count, unparseable address, reversed range, empty
country code) raise `InvalidRecordError` with the line number rather than
being skipped.
