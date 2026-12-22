"""Harness that loads the real Budokai 3 client against pinned Archipelago.

Mocks stay at the boundaries: PINE memory, the Archipelago socket, and time.
Production modules are imported from the installed apworld, not copied.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
WORLD_ROOT = TESTS_DIR.parent

_REAL_ASYNCIO_SLEEP = asyncio.sleep
_REAL_TIME_SLEEP = time.sleep
_REAL_MONOTONIC = time.monotonic

_loaded = False
b3client = None
b3interface = None
constants = None
locations = None
pending_checks = None
process_server_cmd = None
CommonContext = None
NetworkSlot = None
SlotType = None


def archipelago_available() -> bool:
    root = os.environ.get("ARCHIPELAGO_ROOT", "").strip()
    if not root:
        return False
    root_path = Path(root).expanduser().resolve()
    return (root_path / "Generate.py").is_file() and (root_path / "worlds").is_dir()


def load_real_client():
    """Install the world into the pinned checkout and import production modules."""
    global _loaded, b3client, b3interface, constants, locations, pending_checks
    global process_server_cmd, CommonContext, NetworkSlot, SlotType

    if _loaded:
        return b3client

    if str(WORLD_ROOT) not in sys.path:
        sys.path.insert(0, str(WORLD_ROOT))
    if str(TESTS_DIR) not in sys.path:
        sys.path.insert(0, str(TESTS_DIR))

    from tests.archipelago_harness import WORLD_FOLDER_NAME, prepare_archipelago

    prepare_archipelago()

    import CommonClient
    from CommonClient import CommonContext as _CommonContext
    from CommonClient import process_server_cmd as _process_server_cmd
    from NetUtils import NetworkSlot as _NetworkSlot
    from NetUtils import SlotType as _SlotType

    b3client = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.B3Client")
    b3interface = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.B3Interface")
    constants = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.data.Constants")
    locations = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.Locations")
    pending_checks = importlib.import_module(
        f"worlds.{WORLD_FOLDER_NAME}.budokai3_pending_checks"
    )
    process_server_cmd = _process_server_cmd
    CommonContext = _CommonContext
    NetworkSlot = _NetworkSlot
    SlotType = _SlotType
    _loaded = True
    return b3client


class ManualClock:
    """Controllable clock. Duration sleeps advance time and yield; they do not wait."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleep_calls: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, delay: float) -> None:
        self.sleep_calls.append(float(delay))
        self.now += float(delay)

    async def asleep(self, delay: float, result: Any = None) -> Any:
        self.sleep_calls.append(float(delay))
        self.now += float(delay)
        await _REAL_ASYNCIO_SLEEP(0)
        return result


class FakeSocket:
    """In-memory stand-in for the Archipelago websocket."""

    def __init__(self) -> None:
        self.open = True
        self.closed = False
        self.sent: list[str] = []

    async def send(self, data: str) -> None:
        if self.closed:
            raise ConnectionError("socket closed")
        self.sent.append(data)

    async def close(self) -> None:
        self.closed = True
        self.open = False


class FakeEndpoint:
    def __init__(self) -> None:
        self.socket = FakeSocket()


def connected_packet(
    *,
    slot: int = 1,
    team: int = 0,
    seed: str = "harness_seed",
    checked_locations: Optional[list[int]] = None,
    missing_locations: Optional[list[int]] = None,
    slot_data: Optional[dict] = None,
) -> dict:
    game = "Dragon Ball Z Budokai 3"
    data = {
        "goal": 1,
        "starting_character": "Goku DU",
        "seed": seed,
        "map_helper": 0,
        "map_item_labels": 0,
        "shop_item_labels": 0,
        "death_link": 0,
        "dragon_arena_fights": 0,
        "arenasanity": 0,
        "dragonsanity": 0,
        "fighter_unlocks": 0,
        "extra_skills": [],
        "start_with_dragon_radar": 0,
        "saga_locks": 0,
    }
    if slot_data:
        data.update(slot_data)
    return {
        "cmd": "Connected",
        "team": team,
        "slot": slot,
        "players": [(team, slot, "B3Harness", "B3Harness")],
        "missing_locations": list(missing_locations or []),
        "checked_locations": list(checked_locations or []),
        "slot_data": data,
        "slot_info": {
            str(slot): NetworkSlot("B3Harness", game, SlotType.player),
        },
        "hint_points": 0,
    }


async def deliver(ctx, packet: dict) -> None:
    """Feed one decoded server packet through the real Archipelago client path."""
    await process_server_cmd(ctx, packet)
    # Let tasks created by B3Context.on_package finish without a real delay.
    for _ in range(20):
        await _REAL_ASYNCIO_SLEEP(0)


async def create_context(server_address: str = "127.0.0.1:38281"):
    load_real_client()
    ctx = b3client.B3Context(server_address, None)
    ctx.auth = "B3Harness"
    ctx.server = FakeEndpoint()
    # Keep-alive only exists to ping a live socket. Cancel it so tests do not
    # sit on its one-second timer.
    keep_alive = getattr(ctx, "keep_alive_task", None)
    if keep_alive is not None and not keep_alive.done():
        keep_alive.cancel()
        try:
            await keep_alive
        except (asyncio.CancelledError, Exception):
            pass
    return ctx


async def close_context(ctx) -> None:
    if ctx is None:
        return
    task = getattr(ctx, "pcsx2_sync_task", None)
    if task is not None and not task.done():
        ctx.exit_event.set()
        try:
            await asyncio.wait_for(task, timeout=1)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
    keep_alive = getattr(ctx, "keep_alive_task", None)
    if keep_alive is not None and not keep_alive.done():
        keep_alive.cancel()
        try:
            await keep_alive
        except (asyncio.CancelledError, Exception):
            pass
    try:
        await ctx.shutdown()
    except Exception:
        pass


@contextmanager
def isolated_user_path(root: Path) -> Iterator[Path]:
    """Redirect Archipelago user files into a temporary directory."""
    import Utils

    root.mkdir(parents=True, exist_ok=True)

    def _user_path(*parts: str) -> str:
        path = root.joinpath(*parts) if parts else root
        if parts:
            path.parent.mkdir(parents=True, exist_ok=True)
        else:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)

    with patch.object(Utils, "user_path", side_effect=_user_path):
        yield root


@contextmanager
def controlled_time(clock: Optional[ManualClock] = None) -> Iterator[ManualClock]:
    clock = clock or ManualClock()
    # Do not patch time.monotonic: asyncio uses it to measure task runtime.
    # Production code that schedules with monotonic still sees a real clock;
    # duration sleeps are what would otherwise make tests wait.
    with patch("asyncio.sleep", side_effect=clock.asleep), \
         patch("time.sleep", side_effect=clock.sleep):
        yield clock


def attach_mock_pine(ctx, pine) -> None:
    """Replace the live PINE client on the real interface."""
    ctx.iface.pine = pine


def gh_world_map(pine) -> None:
    ver = constants.VERSIONS["c97ef0a4"]
    pine.set_memory(ver["addr_screen"], constants.SCREEN_WORLD_MAP, size=2)
    pine.set_memory(ver["addr_mode"], 0x01, size=1)
    pine.set_memory(ver["addr_du_char"], 0x00, size=1)


def decoded_sends(ctx) -> list:
    from NetUtils import decode

    messages = []
    for raw in ctx.server.socket.sent:
        messages.extend(decode(raw))
    return messages


class IsolatedSession:
    """Temporary files, controllable time, and a real B3Context."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = ManualClock()
        self.ctx = None
        self._user_path = None
        self._time = None

    async def __aenter__(self):
        load_real_client()
        self._user_path = isolated_user_path(self.root)
        self._user_path.__enter__()
        self._time = controlled_time(self.clock)
        self._time.__enter__()
        self.ctx = await create_context()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await close_context(self.ctx)
        if self._time is not None:
            self._time.__exit__(exc_type, exc, tb)
        if self._user_path is not None:
            self._user_path.__exit__(exc_type, exc, tb)
        self._tmp.cleanup()
