"""Helpers for real Archipelago integration tests.

These helpers talk to a pinned Archipelago checkout. They do not stub
BaseClasses, Options, World, Generate, or fill. The world is packaged as
``budokai3.apworld`` and loaded from ``custom_worlds/``, matching the
documented player install path.
"""

from __future__ import annotations

import json
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

WORLD_ROOT = Path(__file__).resolve().parents[1]
PIN_FILE = Path(__file__).resolve().parent / "archipelago_pin.env"
GAME_NAME = "Dragon Ball Z Budokai 3"
WORLD_FOLDER_NAME = "budokai3"
SEEDS = (1, 2, 3)

# Files that belong to the world package. Tests, CI, and git metadata stay out.
_WORLD_SKIP_DIRS = {".git", ".github", "tests", "__pycache__"}
_WORLD_SKIP_SUFFIXES = {".pyc", ".pyo"}


def load_pin() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in PIN_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


PIN = load_pin()
PINNED_VERSION = PIN["ARCHIPELAGO_VERSION"]
PINNED_COMMIT = PIN["ARCHIPELAGO_COMMIT"]


def archipelago_root() -> Path | None:
    raw = os.environ.get("ARCHIPELAGO_ROOT", "").strip()
    if not raw:
        return None
    root = Path(raw).expanduser().resolve()
    if not (root / "Generate.py").is_file() or not (root / "worlds").is_dir():
        return None
    return root


def integration_enabled() -> bool:
    return archipelago_root() is not None


def _copy_world_tree(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(WORLD_ROOT):
        dirs[:] = [name for name in dirs if name not in _WORLD_SKIP_DIRS]
        relative = Path(root).relative_to(WORLD_ROOT)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if Path(name).suffix in _WORLD_SKIP_SUFFIXES:
                continue
            source = Path(root) / name
            target_dir.joinpath(name).write_bytes(source.read_bytes())


def build_apworld(output_path: Path) -> Path:
    """Package the current tree as budokai3.apworld, the documented install format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    staging_parent = output_path.parent / f".{WORLD_FOLDER_NAME}-stage"
    staging = staging_parent / WORLD_FOLDER_NAME
    if staging_parent.exists():
        for leftover in sorted(staging_parent.rglob("*"), reverse=True):
            if leftover.is_file():
                leftover.unlink()
            else:
                leftover.rmdir()
        staging_parent.rmdir()
    _copy_world_tree(staging)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in staging.rglob("*"):
            if path.is_file():
                archive.write(path, Path(WORLD_FOLDER_NAME) / path.relative_to(staging))
    for leftover in sorted(staging_parent.rglob("*"), reverse=True):
        if leftover.is_file():
            leftover.unlink()
        else:
            leftover.rmdir()
    staging_parent.rmdir()
    return output_path


def prepare_archipelago() -> Path:
    """Install the world into the pinned Archipelago checkout and load worlds."""
    root = archipelago_root()
    if root is None:
        raise RuntimeError(
            "ARCHIPELAGO_ROOT must point at an Archipelago "
            f"{PINNED_VERSION} checkout before integration tests can run."
        )

    os.environ["SKIP_REQUIREMENTS_UPDATE"] = "1"
    root_str = str(root)
    # The repo root contains Options.py. Archipelago core does `import Options`,
    # so the checkout has to come before the world folder on sys.path.
    blocked = {"", str(WORLD_ROOT), str(Path(__file__).resolve().parent)}
    sys.path = [entry for entry in sys.path if entry not in blocked]
    sys.path.insert(0, root_str)

    import Utils

    if Utils.__version__ != PINNED_VERSION:
        raise AssertionError(
            f"Archipelago version is {Utils.__version__}, expected pinned {PINNED_VERSION}"
        )

    custom_worlds = Path(Utils.user_path("custom_worlds"))
    custom_worlds.mkdir(parents=True, exist_ok=True)
    build_apworld(custom_worlds / f"{WORLD_FOLDER_NAME}.apworld")

    if "worlds" in sys.modules:
        from worlds import AutoWorldRegister
        if GAME_NAME not in AutoWorldRegister.world_types:
            raise RuntimeError(
                "Archipelago worlds were imported before budokai3.apworld was installed. "
                "Start a new process after setting ARCHIPELAGO_ROOT."
            )
        return root

    import worlds  # noqa: F401  # loads custom_worlds
    from worlds import AutoWorldRegister

    if GAME_NAME not in AutoWorldRegister.world_types:
        raise AssertionError(f"{GAME_NAME} did not load from {custom_worlds}")
    return root


def write_player_yaml(path: Path, player_name: str, game: str, options: dict[str, Any]) -> None:
    import yaml

    payload = {
        "name": player_name,
        "description": player_name,
        "game": game,
        game: options,
    }
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def generate_from_yamls(players_dir: Path, output_dir: Path, seed: int):
    """Generate with Archipelago's YAML roller and Main.main fill pipeline."""
    import Generate
    from Main import main as generate_multiworld

    output_dir.mkdir(parents=True, exist_ok=True)
    args = Generate.mystery_argparse([
        "--seed", str(seed),
        "--player_files_path", str(players_dir),
        "--outputpath", str(output_dir),
        "--spoiler", "1",
    ])
    rolled_args, rolled_seed = Generate.main(args)
    return generate_multiworld(rolled_args, rolled_seed)


def decode_multidata(output_dir: Path) -> dict[str, Any]:
    import pickle
    import zlib

    archives = sorted(output_dir.glob("AP_*.zip"))
    if len(archives) != 1:
        raise AssertionError(f"expected one AP_*.zip in {output_dir}, found {archives}")
    with zipfile.ZipFile(archives[0]) as archive:
        names = [name for name in archive.namelist() if name.endswith(".archipelago")]
        if len(names) != 1:
            raise AssertionError(f"expected one .archipelago file, found {names}")
        raw = archive.read(names[0])
    format_version = raw[0]
    if format_version > 3:
        raise AssertionError(f"unsupported multidata format version {format_version}")
    decoded = pickle.loads(zlib.decompress(raw[1:]))
    if not isinstance(decoded, dict):
        raise AssertionError("multidata is not a dict")
    return decoded


def expected_location_count(options: dict[str, Any]) -> int:
    """Location count implied by the world's option constraints."""
    map_helper = bool(options.get("map_helper", True))
    fights = 128 if map_helper else 100
    shop_slots = int(options.get("shop_slots", 30))
    arena = 380 if options.get("arenasanity", False) else int(options.get("dragon_arena_fights", 10))
    dragonsanity = options.get("dragonsanity", "all")
    if dragonsanity in (1, "all", True):
        balls, wishes = 77, 11
    elif dragonsanity in (2, "wishes"):
        balls, wishes = 0, 11
    else:
        balls, wishes = 0, 0
    interact = options.get("interactsanity", "both")
    if not map_helper:
        interact_count = 0
    elif interact in (1, "items"):
        interact_count = 204
    elif interact in (2, "talks"):
        interact_count = 312
    elif interact in (3, "both"):
        interact_count = 516
    else:
        interact_count = 0
    return fights + shop_slots + 11 + arena + balls + wishes + interact_count


# Named configs covering the ticket matrix. Unlisted options keep YAML defaults.
MATRIX_CONFIGS: dict[str, dict[str, Any]] = {
    "default": {},
    "minimal": {
        "goal": "du_completions",
        "starting_character": "goku",
        "map_helper": False,
        "shop_slots": 0,
        "dragon_arena_fights": 0,
        "dragonsanity": "off",
        "fighter_unlocks": False,
        "extra_skills": False,
        "required_du_completions": 1,
        "drain_trap": False,
        "death_link": False,
    },
    "maximal": {
        "goal": "both",
        "starting_character": "goku",
        "map_helper": True,
        "map_free_travel": True,
        "saga_locks": True,
        "interactsanity": "both",
        "dragonsanity": "all",
        "arenasanity": True,
        "shop_slots": 50,
        "fighter_unlocks": True,
        "extra_skills": True,
        "drain_trap": True,
        "required_du_completions": 11,
        "dark_star_balls_required": 7,
        "dark_star_balls_total": 7,
        "death_link": True,
        "randomize_player1": True,
        "randomize_music": True,
        "randomize_transformations": True,
    },
    "goal_du_completions": {"goal": "du_completions", "required_du_completions": 1},
    "goal_dark_star": {"goal": "dark_star_dragon_balls"},
    "goal_both": {"goal": "both", "required_du_completions": 11},
    "start_goku": {"starting_character": "goku"},
    "start_kid_gohan": {"starting_character": "kid_gohan"},
    "start_teen_gohan": {"starting_character": "teen_gohan"},
    "start_adult_gohan": {"starting_character": "adult_gohan"},
    "start_vegeta": {"starting_character": "vegeta"},
    "start_krillin": {"starting_character": "krillin"},
    "start_piccolo": {"starting_character": "piccolo"},
    "start_tien": {"starting_character": "tien"},
    "start_yamcha": {"starting_character": "yamcha"},
    "start_uub": {"starting_character": "uub"},
    "start_broly": {"starting_character": "broly"},
    "start_random": {"starting_character": "random"},
    "dragonsanity_off": {"dragonsanity": "off"},
    "dragonsanity_all": {"dragonsanity": "all"},
    "dragonsanity_wishes": {"dragonsanity": "wishes"},
    "interactsanity_off": {"interactsanity": "off"},
    "interactsanity_items": {"interactsanity": "items"},
    "interactsanity_talks": {"interactsanity": "talks"},
    "interactsanity_both": {"interactsanity": "both"},
    "saga_locks_on": {"saga_locks": True, "map_helper": True},
    "saga_locks_off": {"saga_locks": False, "map_helper": True},
    "map_helper_on": {"map_helper": True},
    "map_helper_off_forces_dependents_off": {
        "map_helper": False,
        "saga_locks": True,
        "interactsanity": "both",
    },
    "arena_0": {"dragon_arena_fights": 0, "arenasanity": False},
    "arena_10": {"dragon_arena_fights": 10, "arenasanity": False},
    "arena_11": {"dragon_arena_fights": 11, "arenasanity": False},
    "arena_380": {"dragon_arena_fights": 380, "arenasanity": False},
    "arenasanity": {"arenasanity": True, "dragon_arena_fights": 10},
    "dark_star_min": {
        "goal": "dark_star_dragon_balls",
        "dark_star_balls_required": 1,
        "dark_star_balls_total": 1,
    },
    "dark_star_default": {
        "goal": "dark_star_dragon_balls",
        "dark_star_balls_required": 7,
        "dark_star_balls_total": 7,
    },
    "dark_star_extra_total": {
        "goal": "dark_star_dragon_balls",
        "dark_star_balls_required": 1,
        "dark_star_balls_total": 7,
    },
    "dark_star_required_above_total": {
        "goal": "dark_star_dragon_balls",
        "dark_star_balls_required": 7,
        "dark_star_balls_total": 1,
    },
}

STARTING_CHARACTER_ITEMS = {
    "goku": "Goku DU",
    "kid_gohan": "Kid Gohan DU",
    "teen_gohan": "Teen Gohan DU",
    "adult_gohan": "Adult Gohan DU",
    "vegeta": "Vegeta DU",
    "krillin": "Krillin DU",
    "piccolo": "Piccolo DU",
    "tien": "Tien DU",
    "yamcha": "Yamcha DU",
    "uub": "Uub DU",
    "broly": "Broly DU",
}

SLOT_DATA_KEYS = {
    "goal",
    "dark_star_balls_required",
    "dark_star_balls_total",
    "randomize_fights",
    "randomize_player1",
    "randomize_player2",
    "randomize_stages",
    "randomize_music",
    "randomize_transformations",
    "shop_slots",
    "drain_trap",
    "start_with_dragon_radar",
    "required_du_completions",
    "dragon_arena_fights",
    "arenasanity",
    "dragonsanity",
    "map_helper",
    "map_free_travel",
    "map_item_labels",
    "shop_item_labels",
    "saga_locks",
    "interactsanity",
    "fighter_unlocks",
    "extra_skills",
    "death_link",
    "seed",
    "starting_character",
}


def dump_failure_context(config_name: str, seed: int, options: dict[str, Any], error: BaseException) -> str:
    return (
        f"config={config_name} seed={seed} options={json.dumps(options, sort_keys=True)} "
        f"error={type(error).__name__}: {error}"
    )
