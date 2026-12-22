"""Archipelago integration tests for Budokai 3 seed generation.

These tests need a real Archipelago install pinned in tests/archipelago_pin.env.
They load the world as budokai3.apworld, generate YAML templates, roll player
options, and run Archipelago's fill pipeline. PCSX2 is not used.

The offline seed-contract tests stay independent: this module skips itself
unless ARCHIPELAGO_ROOT points at the pinned checkout.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from archipelago_harness import (
    GAME_NAME,
    MATRIX_CONFIGS,
    PINNED_COMMIT,
    PINNED_VERSION,
    SEEDS,
    SLOT_DATA_KEYS,
    STARTING_CHARACTER_ITEMS,
    WORLD_FOLDER_NAME,
    archipelago_root,
    decode_multidata,
    dump_failure_context,
    expected_location_count,
    generate_from_yamls,
    integration_enabled,
    prepare_archipelago,
    write_player_yaml,
)

SKIP_REASON = (
    "Set ARCHIPELAGO_ROOT to a checkout of Archipelago "
    f"{PINNED_VERSION} ({PINNED_COMMIT}) to run integration tests."
)


def _merged_options(overrides: dict) -> dict:
    merged = {
        "goal": "dark_star_dragon_balls",
        "starting_character": "random",
        "dark_star_balls_required": 7,
        "dark_star_balls_total": 7,
        "shop_slots": 30,
        "dragon_arena_fights": 10,
        "arenasanity": False,
        "dragonsanity": "all",
        "map_helper": True,
        "saga_locks": True,
        "interactsanity": "both",
        "fighter_unlocks": True,
        "extra_skills": True,
    }
    merged.update(overrides)
    if not merged.get("map_helper", True):
        # generate_early turns these off when Map Helper is off.
        merged["saga_locks"] = False
        merged["interactsanity"] = "off"
    return merged


@unittest.skipUnless(integration_enabled(), SKIP_REASON)
class ArchipelagoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ap_root = prepare_archipelago()
        from worlds import AutoWorldRegister, failed_world_loads
        from worlds.Files import APWorldContainer
        import Utils

        cls.Utils = Utils
        cls.AutoWorldRegister = AutoWorldRegister
        cls.failed_world_loads = failed_world_loads
        cls.APWorldContainer = APWorldContainer
        cls.custom_worlds = Path(Utils.user_path("custom_worlds"))
        cls.apworld_path = cls.custom_worlds / f"{WORLD_FOLDER_NAME}.apworld"

    def test_pinned_archipelago_version(self) -> None:
        self.assertEqual(self.Utils.__version__, PINNED_VERSION)
        root = archipelago_root()
        self.assertIsNotNone(root)
        head = root / ".git"
        if head.exists():
            import subprocess
            commit = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                text=True,
            ).strip()
            self.assertEqual(commit, PINNED_COMMIT)

    def test_apworld_loads_as_budokai3(self) -> None:
        self.assertTrue(self.apworld_path.is_file(), f"missing {self.apworld_path}")
        with zipfile.ZipFile(self.apworld_path) as archive:
            names = archive.namelist()
        self.assertTrue(any(name.startswith(f"{WORLD_FOLDER_NAME}/") for name in names))
        self.assertIn(f"{WORLD_FOLDER_NAME}/__init__.py", names)
        self.assertIn(f"{WORLD_FOLDER_NAME}/client_progress.py", names)
        self.assertIn(f"{WORLD_FOLDER_NAME}/B3Client.py", names)
        self.assertNotIn(WORLD_FOLDER_NAME, self.failed_world_loads)
        self.assertIn(GAME_NAME, self.AutoWorldRegister.world_types)
        world_type = self.AutoWorldRegister.world_types[GAME_NAME]
        self.assertEqual(len(world_type.item_name_to_id), 459)
        self.assertEqual(len(world_type.location_name_to_id), 1173)
        self.assertIn(".apworld", str(world_type.__file__))

    def test_apworld_manifest_is_readable(self) -> None:
        with zipfile.ZipFile(self.apworld_path) as archive:
            names = archive.namelist()
        manifest_names = [name for name in names if name.endswith("archipelago.json")]
        self.assertTrue(
            manifest_names,
            "budokai3.apworld has no archipelago.json manifest. "
            "Archipelago 0.6.8 still loads the world and logs that it will "
            "stop working with 0.7.0.",
        )
        container = self.APWorldContainer(str(self.apworld_path))
        try:
            container.read()
        except Exception as exc:
            self.fail(
                "budokai3.apworld has no readable archipelago.json manifest. "
                "Archipelago 0.6.8 still loads the world and logs that it will "
                f"stop working with 0.7.0. Error: {exc}"
            )
        self.assertEqual(container.game, GAME_NAME)

    def test_yaml_template_generation(self) -> None:
        from Options import generate_yaml_templates
        import yaml

        with tempfile.TemporaryDirectory() as tmp:
            generate_yaml_templates(tmp, generate_hidden=True)
            template_path = Path(tmp) / f"{GAME_NAME}.yaml"
            self.assertTrue(template_path.is_file(), f"missing generated YAML {template_path}")
            data = yaml.safe_load(template_path.read_text(encoding="utf-8"))

        self.assertEqual(data["game"], GAME_NAME)
        self.assertIn(GAME_NAME, data)
        game_options = data[GAME_NAME]
        world_type = self.AutoWorldRegister.world_types[GAME_NAME]
        missing = [
            name for name in world_type.options_dataclass.type_hints
            if name not in game_options
        ]
        self.assertEqual(missing, [], f"generated YAML is missing options: {missing}")
        self.assertEqual(str(data.get("requires", {}).get("version")), PINNED_VERSION)

    def _generate_config(self, config_name: str, options: dict, seed: int, extra_players=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        players_dir = Path(tmp.name) / "Players"
        output_dir = Path(tmp.name) / "output"
        players_dir.mkdir()
        write_player_yaml(players_dir / "b3_player.yaml", "B3One", GAME_NAME, options)
        if extra_players:
            for filename, player_name, game, player_options in extra_players:
                write_player_yaml(players_dir / filename, player_name, game, player_options)
        try:
            multiworld = generate_from_yamls(players_dir, output_dir, seed)
        except Exception as exc:
            self.fail(dump_failure_context(config_name, seed, options, exc))
        return multiworld, output_dir

    def _assert_solo_generation(self, config_name: str, options: dict, seed: int) -> None:
        multiworld, output_dir = self._generate_config(config_name, options, seed)
        world = multiworld.worlds[1]
        player = 1
        locations = list(multiworld.get_locations(player))
        expected = expected_location_count(_merged_options(options))
        self.assertEqual(
            len(locations),
            expected,
            f"{config_name} seed {seed}: location count {len(locations)} != expected {expected}",
        )
        unfilled = [location.name for location in locations if location.item is None]
        self.assertEqual(unfilled, [], f"{config_name} seed {seed}: unfilled locations {unfilled}")

        placed_items = [location.item for location in locations]
        self.assertEqual(
            len(placed_items),
            len(locations),
            f"{config_name} seed {seed}: item/location counts differ "
            f"({len(placed_items)} items, {len(locations)} locations)",
        )
        player_item_names = world.item_name_to_id
        unknown_items = sorted({
            item.name for item in placed_items
            if item.player == player and item.name not in player_item_names
        })
        self.assertEqual(
            unknown_items,
            [],
            f"{config_name} seed {seed}: placed items missing from the datapackage {unknown_items}",
        )

        for location in locations:
            if location.locked:
                self.assertIsNotNone(
                    location.item,
                    f"{config_name} seed {seed}: locked location {location.name} has no item",
                )
                self.assertEqual(location.item.player, player)
                self.assertIs(
                    location.item.location,
                    location,
                    f"{config_name} seed {seed}: locked location {location.name} "
                    "is not bound to its placed item",
                )

        item_counts: dict[str, int] = {}
        for item in placed_items:
            if item.player == player:
                item_counts[item.name] = item_counts.get(item.name, 0) + 1
        shop_slots = int(world.options.shop_slots.value)
        restocks = max(0, (shop_slots - 1) // 10)
        self.assertEqual(
            item_counts.get("Shop Restock", 0),
            restocks,
            f"{config_name} seed {seed}: Shop Restock count "
            f"{item_counts.get('Shop Restock', 0)} != {restocks}",
        )
        arena_fights = 380 if int(world.options.arenasanity.value) else int(
            world.options.dragon_arena_fights.value
        )
        expected_ticket = 1 if arena_fights else 0
        expected_rank_ups = max(0, (arena_fights - 1) // 10) if arena_fights else 0
        self.assertEqual(item_counts.get("Dragon Arena Ticket", 0), expected_ticket)
        self.assertEqual(item_counts.get("Dragon Arena Rank Up", 0), expected_rank_ups)
        if int(world.options.saga_locks.value):
            for saga_item in ("Frieza Saga Unlock", "Cell Saga Unlock", "Buu Saga Unlock"):
                self.assertEqual(
                    item_counts.get(saga_item, 0),
                    1,
                    f"{config_name} seed {seed}: missing {saga_item}",
                )
        else:
            for saga_item in ("Frieza Saga Unlock", "Cell Saga Unlock", "Buu Saga Unlock"):
                self.assertEqual(item_counts.get(saga_item, 0), 0)

        precollected = [item.name for item in multiworld.precollected_items[player]]
        self.assertEqual(len(precollected), 1, f"{config_name} seed {seed}: precollected {precollected}")
        starting = world.starting_character
        self.assertEqual(precollected, [starting])
        requested = options.get("starting_character")
        if requested in STARTING_CHARACTER_ITEMS:
            self.assertEqual(starting, STARTING_CHARACTER_ITEMS[requested])

        placed_starting = [
            location.item.name
            for location in locations
            if location.item and location.item.player == player and location.item.name == starting
        ]
        self.assertEqual(
            placed_starting,
            [],
            f"{config_name} seed {seed}: starting character {starting} is also in the item pool",
        )

        self.assertTrue(
            multiworld.can_beat_game(),
            f"{config_name} seed {seed}: victory is not reachable under Archipelago logic",
        )
        self.assertTrue(
            multiworld.fulfills_accessibility(),
            f"{config_name} seed {seed}: accessibility check failed",
        )

        regions = list(multiworld.get_regions(player))
        region_names = [region.name for region in regions]
        self.assertIn("Menu", region_names)
        self.assertEqual(multiworld.get_region("Menu", player).name, "Menu")
        location_names = {location.name for location in locations}
        region_location_names = {
            location.name for region in regions for location in region.locations
        }
        self.assertEqual(
            location_names,
            region_location_names,
            f"{config_name} seed {seed}: locations and region membership differ",
        )
        for region in regions:
            for entrance in region.exits:
                self.assertIsNotNone(
                    entrance.connected_region,
                    f"{config_name} seed {seed}: entrance {entrance.name} is not connected",
                )

        start_state = multiworld.state.__class__(multiworld)
        self.assertTrue(
            multiworld.get_region("Menu", player).can_reach(start_state),
            f"{config_name} seed {seed}: Menu is not reachable from the start state",
        )
        self.assertTrue(
            start_state.has(starting, player),
            f"{config_name} seed {seed}: starting character {starting} is not collected",
        )

        merged = _merged_options(options)
        if int(world.options.saga_locks.value):
            goku_buu = multiworld.get_entrance("Menu -> Goku DU - Buu Saga", player)
            self.assertFalse(
                goku_buu.can_reach(start_state),
                f"{config_name} seed {seed}: Goku Buu saga is reachable with only the start item",
            )
        arena_fights = 380 if int(world.options.arenasanity.value) else int(
            world.options.dragon_arena_fights.value
        )
        if arena_fights:
            arena_locations = [
                location for location in locations if location.name.startswith("Dragon Arena Fight ")
            ]
            self.assertTrue(arena_locations)
            self.assertFalse(
                arena_locations[0].can_reach(start_state),
                f"{config_name} seed {seed}: Dragon Arena is reachable without the ticket",
            )
            if arena_fights > 10:
                self.assertFalse(
                    arena_locations[10].can_reach(start_state),
                    f"{config_name} seed {seed}: Dragon Arena fight 11 is reachable "
                    "without ticket and rank ups",
                )

        slot_data = world.fill_slot_data()
        self.assertEqual(set(slot_data), SLOT_DATA_KEYS)
        json.dumps(slot_data)
        self.assertEqual(slot_data["starting_character"], starting)
        self.assertEqual(slot_data["seed"], multiworld.seed_name)
        self.assertIsInstance(slot_data["extra_skills"], list)
        self.assertEqual(int(slot_data["map_helper"]), int(world.options.map_helper.value))
        self.assertEqual(int(slot_data["saga_locks"]), int(world.options.saga_locks.value))
        self.assertEqual(int(slot_data["interactsanity"]), int(world.options.interactsanity.value))

        placed_balls = sum(
            1
            for location in multiworld.get_filled_locations()
            if location.item
            and location.item.player == player
            and location.item.name == "Dark Star Dragon Ball"
        )
        goal = int(world.options.goal.value)
        required = int(world.options.dark_star_balls_required.value)
        total = int(world.options.dark_star_balls_total.value)
        if goal in (1, 2):
            self.assertGreaterEqual(
                placed_balls,
                required,
                f"{config_name} seed {seed}: placed {placed_balls} Dark Star balls, need {required}",
            )
            self.assertEqual(
                placed_balls,
                max(total, required),
                f"{config_name} seed {seed}: placed {placed_balls} balls, "
                f"expected max(total={total}, required={required})",
            )
        else:
            self.assertEqual(placed_balls, 0)

        multidata = decode_multidata(output_dir)
        self.assertIn(player, multidata["slot_data"])
        archived = multidata["slot_data"][player]
        self.assertEqual(set(archived), SLOT_DATA_KEYS)
        json.dumps(archived)
        self.assertEqual(archived["starting_character"], starting)

        if not bool(options.get("map_helper", True)):
            self.assertEqual(int(world.options.saga_locks.value), 0)
            self.assertEqual(int(world.options.interactsanity.value), 0)

        if merged["arenasanity"]:
            self.assertEqual(
                sum(1 for location in locations if location.name.startswith("Dragon Arena Fight ")),
                380,
            )

    def test_generation_matrix(self) -> None:
        failures: list[str] = []
        generated = 0
        for config_name, options in MATRIX_CONFIGS.items():
            for seed in SEEDS:
                generated += 1
                try:
                    self._assert_solo_generation(config_name, options, seed)
                except AssertionError as exc:
                    failures.append(str(exc))
                except Exception as exc:
                    failures.append(dump_failure_context(config_name, seed, options, exc))
        self.assertEqual(
            failures,
            [],
            f"{len(failures)} generation checks failed out of {generated}:\n" + "\n".join(failures),
        )

    def test_dark_star_slot_data_total_matches_placed_balls(self) -> None:
        options = MATRIX_CONFIGS["dark_star_required_above_total"]
        seed = SEEDS[0]
        multiworld, _output_dir = self._generate_config(
            "dark_star_required_above_total", options, seed
        )
        world = multiworld.worlds[1]
        placed_balls = sum(
            1
            for location in multiworld.get_filled_locations()
            if location.item
            and location.item.player == 1
            and location.item.name == "Dark Star Dragon Ball"
        )
        slot_data = world.fill_slot_data()
        self.assertEqual(
            int(slot_data["dark_star_balls_total"]),
            placed_balls,
            "slot_data dark_star_balls_total does not match the Dark Star balls "
            f"placed in the seed. config=dark_star_required_above_total seed={seed} "
            f"options={options} slot_total={slot_data['dark_star_balls_total']} "
            f"placed={placed_balls} required={slot_data['dark_star_balls_required']}",
        )

    def test_dark_star_slot_data_regression_cases(self) -> None:
        """Regression tests for Dark Star slot_data total across all edge cases."""
        test_cases = [
            ("dark_star_required_above_total", 7, 1, 7),  # total < required -> placed = required
            ("dark_star_default", 7, 7, 7),               # total = required -> placed = total
            ("dark_star_extra_total", 1, 7, 7),           # total > required -> placed = total
            ("dark_star_min", 1, 1, 1),                   # min case: both = 1
        ]
        failures: list[str] = []
        for config_name, expected_required, yaml_total, expected_placed in test_cases:
            options = MATRIX_CONFIGS[config_name]
            for seed in SEEDS:
                try:
                    multiworld, _output_dir = self._generate_config(config_name, options, seed)
                    world = multiworld.worlds[1]
                    placed_balls = sum(
                        1
                        for location in multiworld.get_filled_locations()
                        if location.item
                        and location.item.player == 1
                        and location.item.name == "Dark Star Dragon Ball"
                    )
                    slot_data = world.fill_slot_data()
                    if int(slot_data["dark_star_balls_total"]) != placed_balls:
                        failures.append(
                            f"{config_name} seed={seed}: slot_data total "
                            f"({slot_data['dark_star_balls_total']}) != placed ({placed_balls})"
                        )
                    if placed_balls != expected_placed:
                        failures.append(
                            f"{config_name} seed={seed}: placed ({placed_balls}) != "
                            f"expected ({expected_placed})"
                        )
                except Exception as exc:
                    failures.append(dump_failure_context(config_name, seed, options, exc))
        self.assertEqual(failures, [], "\n".join(failures))

    def test_dark_star_slot_data_non_dark_star_goal(self) -> None:
        """Non-Dark Star goals should report 0 balls in slot_data."""
        options = MATRIX_CONFIGS["goal_du_completions"]
        for seed in SEEDS:
            multiworld, _output_dir = self._generate_config("goal_du_completions", options, seed)
            world = multiworld.worlds[1]
            placed_balls = sum(
                1
                for location in multiworld.get_filled_locations()
                if location.item
                and location.item.player == 1
                and location.item.name == "Dark Star Dragon Ball"
            )
            slot_data = world.fill_slot_data()
            self.assertEqual(
                placed_balls, 0,
                f"goal_du_completions seed={seed}: should place 0 Dark Star balls, got {placed_balls}",
            )
            self.assertEqual(
                int(slot_data["dark_star_balls_total"]), 0,
                f"goal_du_completions seed={seed}: slot_data total should be 0, "
                f"got {slot_data['dark_star_balls_total']}",
            )

    def test_two_budokai_players(self) -> None:
        failures: list[str] = []
        for seed in SEEDS:
            try:
                multiworld, output_dir = self._generate_config(
                    "two_b3_players",
                    {"starting_character": "goku", "goal": "dark_star_dragon_balls"},
                    seed,
                    extra_players=[
                        (
                            "b3_second.yaml",
                            "B3Two",
                            GAME_NAME,
                            {
                                "starting_character": "broly",
                                "goal": "du_completions",
                                "dragonsanity": "off",
                            },
                        )
                    ],
                )
                self.assertEqual(multiworld.player_name[1], "B3One")
                self.assertEqual(multiworld.player_name[2], "B3Two")
                self.assertEqual(multiworld.game[1], GAME_NAME)
                self.assertEqual(multiworld.game[2], GAME_NAME)
                self.assertEqual(multiworld.worlds[1].starting_character, "Goku DU")
                self.assertEqual(multiworld.worlds[2].starting_character, "Broly DU")
                self.assertTrue(multiworld.can_beat_game())
                self.assertTrue(multiworld.fulfills_accessibility())
                for player in (1, 2):
                    locations = list(multiworld.get_locations(player))
                    self.assertTrue(locations)
                    self.assertTrue(all(location.item is not None for location in locations))
                    slot_data = multiworld.worlds[player].fill_slot_data()
                    self.assertEqual(set(slot_data), SLOT_DATA_KEYS)
                    json.dumps(slot_data)
                decode_multidata(output_dir)
            except Exception as exc:
                failures.append(dump_failure_context("two_b3_players", seed, {}, exc))
        self.assertEqual(failures, [], "\n".join(failures))

    def test_multiworld_with_official_checksfinder(self) -> None:
        self.assertIn("ChecksFinder", self.AutoWorldRegister.world_types)
        failures: list[str] = []
        for seed in SEEDS:
            try:
                multiworld, output_dir = self._generate_config(
                    "b3_with_checksfinder",
                    {},
                    seed,
                    extra_players=[("checksfinder.yaml", "CFOne", "ChecksFinder", {})],
                )
                self.assertEqual(multiworld.game[2], "ChecksFinder")
                self.assertTrue(multiworld.can_beat_game())
                self.assertTrue(multiworld.fulfills_accessibility())
                decode_multidata(output_dir)
            except Exception as exc:
                failures.append(dump_failure_context("b3_with_checksfinder", seed, {}, exc))
        self.assertEqual(failures, [], "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
