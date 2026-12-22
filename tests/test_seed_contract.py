"""Offline checks for the v0.4.x seed contract.

These tests read the world tables without PCSX2 and without a running
Archipelago server. World modules that import BaseClasses are loaded with a
minimal stub when Archipelago is not installed.
"""

from __future__ import annotations

import ast
import importlib
import sys
import types
import unittest
from collections import Counter
from pathlib import Path

WORLD_ROOT = Path(__file__).resolve().parents[1]


def _install_baseclasses_stub() -> None:
    """Provide the BaseClasses names Items.py, Locations.py and Regions.py import."""
    if "BaseClasses" in sys.modules:
        return
    try:
        importlib.import_module("BaseClasses")
        return
    except ModuleNotFoundError:
        pass

    stub = types.ModuleType("BaseClasses")

    class Item:
        def __init__(self, *args, **kwargs):
            pass

    class ItemClassification:
        progression = "progression"
        useful = "useful"
        filler = "filler"
        trap = "trap"

    class Location:
        def __init__(self, *args, **kwargs):
            pass

    class Region:
        def __init__(self, *args, **kwargs):
            pass

    class MultiWorld:
        pass

    stub.Item = Item
    stub.ItemClassification = ItemClassification
    stub.Location = Location
    stub.Region = Region
    stub.MultiWorld = MultiWorld
    sys.modules["BaseClasses"] = stub


def _ensure_world_package() -> None:
    """Register the repo root as the budokai3 package without running __init__.py."""
    if "budokai3" not in sys.modules:
        package = types.ModuleType("budokai3")
        package.__path__ = [str(WORLD_ROOT)]
        package.__package__ = "budokai3"
        sys.modules["budokai3"] = package
    if "budokai3.data" not in sys.modules:
        data = types.ModuleType("budokai3.data")
        data.__path__ = [str(WORLD_ROOT / "data")]
        data.__package__ = "budokai3.data"
        sys.modules["budokai3.data"] = data


def load_world_modules():
    """Import the table modules used by the seed contract tests."""
    _install_baseclasses_stub()
    _ensure_world_package()
    return {
        "items": importlib.import_module("budokai3.Items"),
        "locations": importlib.import_module("budokai3.Locations"),
        "regions": importlib.import_module("budokai3.Regions"),
        "constants": importlib.import_module("budokai3.data.Constants"),
        "map_data": importlib.import_module("budokai3.data.MapData"),
        "map_data_bl": importlib.import_module("budokai3.data.MapDataBL"),
        "map_locations": importlib.import_module("budokai3.data.MapLocations"),
    }


def _duplicate_values(mapping: dict) -> list:
    counts = Counter(mapping.values())
    return sorted(value for value, count in counts.items() if count > 1)


def _fight_location_names(locations) -> set[str]:
    return set(locations.DU_BATTLE_LOCATIONS) | set(locations.DU_BATTLE_LOCATIONS_MAP_HELPER)


def _saga_fight_names(regions) -> set[str]:
    names: set[str] = set()
    for table in (regions.DU_CHARACTER_SAGAS, regions.DU_CHARACTER_SAGAS_MAP_HELPER):
        for sagas in table.values():
            for fight_names in sagas.values():
                names.update(fight_names)
    return names


def _interact_points(saga_points, interact_kind) -> list[tuple[int, str]]:
    points = []
    for sagas in saga_points.values():
        for saga in sagas.values():
            for point in saga["points"]:
                kind = interact_kind(point)
                if kind is not None:
                    points.append((point.code, kind))
    return points


def _fill_slot_data_keys() -> set[str]:
    source = (WORLD_ROOT / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "fill_slot_data":
            for statement in node.body:
                if isinstance(statement, ast.Return) and isinstance(statement.value, ast.Dict):
                    return {ast.literal_eval(key) for key in statement.value.keys}
    raise AssertionError("fill_slot_data does not return a dict literal")


def _client_slot_data_keys() -> set[str]:
    """Collect string keys the client reads from slot_data or its local alias sd."""
    source = (WORLD_ROOT / "B3Client.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    keys: set[str] = set()

    class SlotDataVisitor(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and _is_slot_data_receiver(node.func.value)
            ):
                keys.add(node.args[0].value)
            self.generic_visit(node)

        def visit_Subscript(self, node: ast.Subscript) -> None:
            if (
                _is_slot_data_receiver(node.value)
                and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)
            ):
                keys.add(node.slice.value)
            self.generic_visit(node)

    SlotDataVisitor().visit(tree)
    return keys


def _is_slot_data_receiver(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "slot_data":
        return True
    if isinstance(node, ast.Name) and node.id == "sd":
        return True
    return False


class SeedContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.modules = load_world_modules()

    def test_item_and_location_ids_are_unique(self) -> None:
        items = self.modules["items"]
        locations = self.modules["locations"]

        item_groups = (
            items.CHARACTER_ITEMS,
            items.CAPSULE_ITEMS,
            items.EXTRA_SKILL_ITEMS,
            items.FIGHTER_ITEMS,
            items.EXPERIENCE_ITEMS,
            items.TRAP_ITEMS,
            items.SPECIAL_ITEMS,
            items.SAGA_UNLOCK_ITEMS,
            items.MCGUFFIN_ITEMS,
            items.ITEM_CAPSULE_ITEMS,
        )
        location_groups = (
            locations.DU_BATTLE_LOCATIONS,
            locations.DU_BATTLE_LOCATIONS_MAP_HELPER,
            locations.INTERACT_LOCATIONS,
            locations.SHOP_LOCATIONS,
            locations.DU_COMPLETION_LOCATIONS,
            locations.DRAGON_ARENA_LOCATIONS,
            locations.DRAGON_BALL_LOCATIONS,
            locations.WISH_LOCATIONS,
        )

        self.assertEqual(
            sum(len(group) for group in item_groups),
            len(items.item_table),
            "item_table dropped names while merging the item groups",
        )
        self.assertEqual(
            sum(len(group) for group in location_groups),
            len(locations.location_table),
            "location_table dropped names while merging the location groups",
        )
        self.assertEqual(
            _duplicate_values(items.item_table),
            [],
            "item ids are not unique",
        )
        self.assertEqual(
            _duplicate_values(locations.location_table),
            [],
            "location ids are not unique",
        )
        self.assertEqual(
            set(items.item_table.values()) & set(locations.location_table.values()),
            set(),
            "an item id is reused as a location id",
        )

    def test_fight_names_match_location_table(self) -> None:
        constants = self.modules["constants"]
        locations = self.modules["locations"]
        fight_names = set(constants.FIGHT_LOCATIONS.values())
        location_fights = _fight_location_names(locations)

        self.assertEqual(len(constants.FIGHT_LOCATIONS), 128)
        self.assertEqual(len(fight_names), 128)
        self.assertEqual(len(locations.DU_BATTLE_LOCATIONS), 100)
        self.assertEqual(len(locations.DU_BATTLE_LOCATIONS_MAP_HELPER), 28)
        self.assertEqual(len(location_fights), 128)
        self.assertEqual(
            fight_names,
            location_fights,
            "FIGHT_LOCATIONS names and Locations.py fight names differ: "
            f"only in FIGHT_LOCATIONS={sorted(fight_names - location_fights)}; "
            f"only in Locations.py={sorted(location_fights - fight_names)}",
        )

    def test_fights_are_present_in_saga_tables(self) -> None:
        constants = self.modules["constants"]
        regions = self.modules["regions"]
        fight_names = set(constants.FIGHT_LOCATIONS.values())
        saga_names = _saga_fight_names(regions)

        self.assertEqual(len(saga_names), 128)
        self.assertEqual(
            fight_names,
            saga_names,
            "saga tables and FIGHT_LOCATIONS differ: "
            f"missing from Regions.py={sorted(fight_names - saga_names)}; "
            f"extra in Regions.py={sorted(saga_names - fight_names)}",
        )

    def test_interactsanity_event_codes_match_across_map_data(self) -> None:
        map_locations = self.modules["map_locations"]
        greatest_hits = _interact_points(
            self.modules["map_data"].SAGA_POINTS, map_locations.interact_kind
        )
        black_label = _interact_points(
            self.modules["map_data_bl"].SAGA_POINTS, map_locations.interact_kind
        )
        gh_codes = {code for code, _kind in greatest_hits}
        bl_codes = {code for code, _kind in black_label}

        self.assertEqual(len(greatest_hits), 516)
        self.assertEqual(len(gh_codes), 516)
        self.assertEqual(len(black_label), 516)
        self.assertEqual(len(bl_codes), 516)
        self.assertEqual(
            gh_codes,
            bl_codes,
            "Interactsanity event codes differ between MapData.py and MapDataBL.py: "
            f"only Greatest Hits={sorted(gh_codes - bl_codes)}; "
            f"only Black Label={sorted(bl_codes - gh_codes)}",
        )
        self.assertEqual(set(map_locations.INTERACT_BY_EVENT), gh_codes)

    def test_interactsanity_counts(self) -> None:
        map_locations = self.modules["map_locations"]
        kinds = list(map_locations.INTERACT_KIND.values())
        greatest_hits = _interact_points(
            self.modules["map_data"].SAGA_POINTS, map_locations.interact_kind
        )
        black_label = _interact_points(
            self.modules["map_data_bl"].SAGA_POINTS, map_locations.interact_kind
        )

        self.assertEqual(kinds.count("item"), 204)
        self.assertEqual(kinds.count("talk"), 312)
        self.assertEqual(sum(1 for _code, kind in greatest_hits if kind == "item"), 204)
        self.assertEqual(sum(1 for _code, kind in greatest_hits if kind == "talk"), 312)
        self.assertEqual(sum(1 for _code, kind in black_label if kind == "item"), 204)
        self.assertEqual(sum(1 for _code, kind in black_label if kind == "talk"), 312)

    def test_fill_slot_data_includes_keys_the_client_reads(self) -> None:
        fill_keys = _fill_slot_data_keys()
        client_keys = _client_slot_data_keys()

        self.assertTrue(client_keys, "no slot_data keys were found in B3Client.py")
        missing = sorted(client_keys - fill_keys)
        self.assertEqual(
            missing,
            [],
            f"fill_slot_data is missing keys the client reads: {missing}",
        )


if __name__ == "__main__":
    unittest.main()
