import unittest

from ip_geolocation_loader_utils import (
    CountryRange,
    IPGeolocationIndex,
    InvalidRecordError,
    format_ipv4,
    parse_ipv4,
)


SAMPLE_CSV = """\
start_ip,end_ip,country_code
1.0.0.0,1.0.0.255,AU
1.0.1.0,1.0.3.255,CN
2.0.0.0,2.255.255.255,US
223.255.255.0,223.255.255.255,SG
"""


class ParseIPv4Tests(unittest.TestCase):
    def test_round_trip(self):
        for text in ["0.0.0.0", "1.2.3.4", "255.255.255.255"]:
            self.assertEqual(format_ipv4(parse_ipv4(text)), text)

    def test_known_values(self):
        self.assertEqual(parse_ipv4("0.0.0.0"), 0)
        self.assertEqual(parse_ipv4("0.0.0.1"), 1)
        self.assertEqual(parse_ipv4("1.0.0.0"), 1 << 24)
        self.assertEqual(parse_ipv4("255.255.255.255"), 0xFFFFFFFF)

    def test_rejects_malformed(self):
        for bad in ["", "1.2.3", "1.2.3.4.5", "a.b.c.d", "1.2.3.-1", "1.2.3.256"]:
            with self.assertRaises(InvalidRecordError):
                parse_ipv4(bad)

    def test_rejects_leading_zero_octet(self):
        with self.assertRaises(InvalidRecordError):
            parse_ipv4("010.0.0.1")

    def test_format_rejects_out_of_range(self):
        with self.assertRaises(InvalidRecordError):
            format_ipv4(-1)
        with self.assertRaises(InvalidRecordError):
            format_ipv4(1 << 32)


class CountryRangeTests(unittest.TestCase):
    def test_contains_is_inclusive(self):
        rng = CountryRange(start=10, end=20, country_code="ZZ")
        self.assertTrue(rng.contains(10))
        self.assertTrue(rng.contains(20))
        self.assertFalse(rng.contains(9))
        self.assertFalse(rng.contains(21))

    def test_len(self):
        rng = CountryRange(start=10, end=20, country_code="ZZ")
        self.assertEqual(len(rng), 11)


class IndexFromCsvTests(unittest.TestCase):
    def test_header_is_detected_and_skipped(self):
        index = IPGeolocationIndex.from_csv(SAMPLE_CSV)
        self.assertEqual(len(index), 4)

    def test_header_can_be_forced_off(self):
        text = "1.0.0.0,1.0.0.255,AU\n"
        index = IPGeolocationIndex.from_csv(text, has_header=False)
        self.assertEqual(len(index), 1)

    def test_blank_lines_are_skipped(self):
        text = "\n1.0.0.0,1.0.0.255,AU\n\n"
        index = IPGeolocationIndex.from_csv(text)
        self.assertEqual(len(index), 1)

    def test_wrong_field_count_raises(self):
        with self.assertRaises(InvalidRecordError):
            IPGeolocationIndex.from_csv("1.0.0.0,1.0.0.255\n")

    def test_reversed_range_raises(self):
        with self.assertRaises(InvalidRecordError):
            IPGeolocationIndex.from_csv("1.0.0.255,1.0.0.0,AU\n")

    def test_empty_country_code_raises(self):
        with self.assertRaises(InvalidRecordError):
            IPGeolocationIndex.from_csv("1.0.0.0,1.0.0.255,\n")

    def test_ranges_are_sorted_by_start(self):
        text = "2.0.0.0,2.0.0.255,US\n1.0.0.0,1.0.0.255,AU\n"
        index = IPGeolocationIndex.from_csv(text)
        starts = [rng.start for rng in index]
        self.assertEqual(starts, sorted(starts))


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.index = IPGeolocationIndex.from_csv(SAMPLE_CSV)

    def test_lookup_inside_range(self):
        self.assertEqual(self.index.lookup("1.0.0.5"), "AU")
        self.assertEqual(self.index.lookup("1.0.3.255"), "CN")
        self.assertEqual(self.index.lookup("2.128.0.1"), "US")

    def test_lookup_at_boundaries(self):
        self.assertEqual(self.index.lookup("1.0.0.0"), "AU")
        self.assertEqual(self.index.lookup("1.0.0.255"), "AU")
        self.assertEqual(self.index.lookup("1.0.1.0"), "CN")

    def test_lookup_in_gap_returns_none(self):
        self.assertIsNone(self.index.lookup("1.0.4.0"))
        self.assertIsNone(self.index.lookup("3.0.0.1"))

    def test_lookup_below_first_range_returns_none(self):
        self.assertIsNone(self.index.lookup("0.255.255.255"))

    def test_lookup_above_last_range_returns_none(self):
        self.assertIsNone(self.index.lookup("224.0.0.1"))

    def test_lookup_int_matches_lookup(self):
        self.assertEqual(
            self.index.lookup_int(parse_ipv4("1.0.2.9")),
            self.index.lookup("1.0.2.9"),
        )

    def test_lookup_rejects_bad_address(self):
        with self.assertRaises(InvalidRecordError):
            self.index.lookup("not-an-ip")

    def test_lookup_int_rejects_out_of_range(self):
        with self.assertRaises(InvalidRecordError):
            self.index.lookup_int(-1)
        with self.assertRaises(InvalidRecordError):
            self.index.lookup_int(1 << 32)

    def test_empty_index_returns_none(self):
        index = IPGeolocationIndex([])
        self.assertEqual(len(index), 0)
        self.assertIsNone(index.lookup("1.2.3.4"))

    def test_overlapping_ranges_pick_greatest_start(self):
        # Documented behaviour: the later record (greater start) wins.
        text = "1.0.0.0,1.0.0.255,AU\n1.0.0.128,1.0.0.255,US\n"
        index = IPGeolocationIndex.from_csv(text)
        self.assertEqual(index.lookup("1.0.0.200"), "US")
        self.assertEqual(index.lookup("1.0.0.10"), "AU")

    def test_index_is_iterable_and_indexable(self):
        first = self.index[0]
        self.assertEqual(first.country_code, "AU")
        collected = list(self.index)
        self.assertEqual(len(collected), len(self.index))


if __name__ == "__main__":
    unittest.main()
