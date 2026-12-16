import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.service import InconsistentSnapshot, collect_transactions


class PaginationTests(unittest.TestCase):
    def test_complete_snapshot(self):
        pages = {1: ([{'id': 'a'}, {'id': 'b'}], 3), 2: ([{'id': 'c'}], 3)}
        self.assertEqual(len(collect_transactions(lambda page, size: pages[page], 2)), 3)

    def test_equal_totals_and_unique_ids_cannot_prove_a_stable_snapshot(self):
        # A concurrent insertion and deletion can shift page boundaries while
        # preserving both the total and unique IDs in the collected pages.
        pages = {1: ([{'id': '5'}, {'id': '4'}], 4), 2: ([{'id': '2'}, {'id': '1'}], 4)}
        result = collect_transactions(lambda page, size: pages[page], 2)
        self.assertEqual([row['id'] for row in result], ['5', '4', '2', '1'])

    def test_empty_snapshot(self):
        self.assertEqual(collect_transactions(lambda page, size: ([], 0)), [])

    def test_changed_total(self):
        with self.assertRaises(InconsistentSnapshot):
            collect_transactions(lambda page, size: ([{'id': str(page)}], 2 if page == 1 else 3), 1)

    def test_incomplete_page(self):
        with self.assertRaises(InconsistentSnapshot):
            collect_transactions(lambda page, size: ([{'id': 'a'}], 3), 2)

    def test_duplicate_and_missing_ids(self):
        for rows in ([{'id': 'a'}, {'id': 'a'}], [{'id': 'a'}, {}]):
            with self.subTest(rows=rows), self.assertRaises(InconsistentSnapshot):
                collect_transactions(lambda page, size: (rows, 2), 2)

    def test_non_scalar_or_boolean_ids_are_invalid(self):
        for identifier in (True, False, [], {}, 1.5):
            with self.subTest(identifier=identifier), self.assertRaises(InconsistentSnapshot):
                collect_transactions(lambda page, size: ([{'id': identifier}], 1))

    def test_invalid_page_size_and_total(self):
        with self.assertRaises(ValueError):
            collect_transactions(lambda page, size: ([], 0), 0)
        with self.assertRaises(InconsistentSnapshot):
            collect_transactions(lambda page, size: ([], True))


if __name__ == '__main__':
    unittest.main()
