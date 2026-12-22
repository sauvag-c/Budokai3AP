"""Offline checks for reconnect-safe client progress.

These tests import only the helper module. They do not need PCSX2 or a
running Archipelago server.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

WORLD_ROOT = Path(__file__).resolve().parents[1]


def _load_client_progress():
    spec = importlib.util.spec_from_file_location(
        "client_progress", WORLD_ROOT / "client_progress.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


progress = _load_client_progress()


class ClientProgressTests(unittest.TestCase):
    def test_starting_character_strips_du_suffix(self) -> None:
        self.assertEqual(progress.starting_character_name(None), "Goku")
        self.assertEqual(
            progress.starting_character_name({"starting_character": "Vegeta DU"}),
            "Vegeta",
        )
        self.assertEqual(
            progress.starting_character_name({"starting_character": "Piccolo"}),
            "Piccolo",
        )

    def test_zenie_total_and_unpaid_delta(self) -> None:
        names = ["Zenie x500", "Vegeta DU", "Zenie x2000", "Zenie x1000"]
        self.assertEqual(progress.zenie_total_from_names(names), 3500)
        self.assertEqual(progress.zenie_delta(3500, 0), 3500)
        self.assertEqual(progress.zenie_delta(3500, 3500), 0)
        self.assertEqual(progress.zenie_delta(3500, 4000), 0)
        self.assertEqual(progress.zenie_delta(4000, 3500), 500)

    def test_reconnect_rebuild_keeps_unlocks_and_counters(self) -> None:
        names = [
            "Vegeta DU",
            "Fighter: Frieza",
            "Skill: Kamehameha",
            "Capsule: Health Drink",
            "Frieza Saga Unlock",
            "Shop Restock",
            "Shop Restock",
            "Dragon Arena Ticket",
            "Dragon Arena Rank Up",
            "Zenie x500",
            "Zenie x500",
        ]
        rebuilt = progress.progress_from_item_names("Goku", names)
        self.assertEqual(rebuilt["unlocked_characters"], {"Goku", "Vegeta"})
        self.assertEqual(rebuilt["unlocked_fighters"], {"Frieza"})
        self.assertEqual(rebuilt["granted_skills"], {"Kamehameha"})
        self.assertEqual(rebuilt["granted_capsules"], {"Health Drink"})
        self.assertEqual(rebuilt["unlocked_sagas"], {0x01})
        self.assertEqual(rebuilt["restocks_received"], 2)
        self.assertEqual(rebuilt["da_rank_ups"], 1)
        self.assertTrue(rebuilt["da_ticket"])
        self.assertEqual(rebuilt["zenie_due"], 1000)

        # A reconnect that only restored the starting character would drop Vegeta.
        starting_only = progress.progress_from_item_names("Goku", [])
        self.assertEqual(starting_only["unlocked_characters"], {"Goku"})
        self.assertNotEqual(
            starting_only["unlocked_characters"], rebuilt["unlocked_characters"])

    def test_restock_count_is_capped(self) -> None:
        names = ["Shop Restock"] * 6
        rebuilt = progress.progress_from_item_names("Goku", names)
        self.assertEqual(rebuilt["restocks_received"], 4)

    def test_received_index_resets_when_list_shrinks(self) -> None:
        self.assertEqual(progress.received_index_after_list_reset(5, 5), 5)
        self.assertEqual(progress.received_index_after_list_reset(5, 0), 0)
        self.assertEqual(progress.received_index_after_list_reset(5, 3), 0)
        self.assertEqual(progress.received_index_after_list_reset(0, 4), 0)

    def test_saga_ids_match_game_constants(self) -> None:
        constants_path = WORLD_ROOT / "data" / "Constants.py"
        spec = importlib.util.spec_from_file_location("b3_constants", constants_path)
        constants = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(constants)
        self.assertEqual(progress.SAGA_UNLOCK_IDS, constants.SAGA_UNLOCK_IDS)


if __name__ == "__main__":
    unittest.main()
