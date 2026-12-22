"""Keep v0.4.3 datapackage ids and names stable.

The uniqueness checks in test_seed_contract.py still pass if a historical id or
name is remapped, as long as the new values stay unique. This module compares
the current item and location tables with a snapshot taken from tag v0.4.3
(commit de630d250f2b2c242056750e446d6fc3a01e4afa). New names may be added.
Removing or changing a historical name or id fails.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_seed_contract import load_world_modules

SNAPSHOT_PATH = Path(__file__).resolve().parent / "snapshots" / "v0.4.3_ids_and_names.json"
SOURCE_TAG = "v0.4.3"
SOURCE_COMMIT = "de630d250f2b2c242056750e446d6fc3a01e4afa"


def _load_snapshot() -> dict:
    with SNAPSHOT_PATH.open(encoding="utf-8") as snapshot_file:
        return json.load(snapshot_file)


def _historical_mismatches(current: dict, historical: dict) -> tuple[list[str], list[str]]:
    missing = []
    changed = []
    for name, expected_id in historical.items():
        if name not in current:
            missing.append(name)
        elif current[name] != expected_id:
            changed.append(f"{name}: {expected_id} -> {current[name]}")
    return missing, changed


class HistoricalIdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.modules = load_world_modules()
        cls.snapshot = _load_snapshot()

    def test_snapshot_comes_from_verified_v043_tag(self) -> None:
        self.assertEqual(self.snapshot.get("source_tag"), SOURCE_TAG)
        self.assertEqual(self.snapshot.get("source_commit"), SOURCE_COMMIT)
        self.assertEqual(len(self.snapshot["items"]), 459)
        self.assertEqual(len(self.snapshot["locations"]), 1173)

    def test_historical_item_ids_and_names_are_unchanged(self) -> None:
        missing, changed = _historical_mismatches(
            self.modules["items"].item_table,
            self.snapshot["items"],
        )
        self.assertEqual(missing, [], f"historical item names missing: {missing}")
        self.assertEqual(changed, [], f"historical item ids changed: {changed}")

    def test_historical_location_ids_and_names_are_unchanged(self) -> None:
        missing, changed = _historical_mismatches(
            self.modules["locations"].location_table,
            self.snapshot["locations"],
        )
        self.assertEqual(missing, [], f"historical location names missing: {missing}")
        self.assertEqual(changed, [], f"historical location ids changed: {changed}")


if __name__ == "__main__":
    unittest.main()
