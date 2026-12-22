"""Mock Archipelago transport for deterministic testing without network.

This module provides mock implementations of Archipelago network operations,
allowing tests to simulate server connections, item sends/receives, and
check confirmations without a live server.

Design principles:
- No real network: All operations are synchronous and in-memory
- Journaled sends: All sent checks/items are logged for verification  
- Configurable ACKs: Control when server confirmations arrive
- Error injection: Simulate network failures and late ACKs

Limitations vs real AP server:
- No multiworld logic (items don't route to other players)
- No authentication (password checks are skipped)
- No data package updates (item/location names are static)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Callable, Optional
from unittest.mock import AsyncMock, MagicMock

logger = logging.getLogger("MockAPTransport")


class ServerState(Enum):
    """Mock server connection states."""
    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    AUTHENTICATED = auto()


@dataclass
class SentMessage:
    """Record of a message sent to the server."""
    cmd: str
    args: dict[str, Any]
    timestamp: float = 0.0  # For ordering (mock time)


@dataclass
class ReceivedItem:
    """Mock NetworkItem structure."""
    item: int  # Item ID
    location: int  # Location ID
    player: int  # Sending player slot
    flags: int = 0
    index: int = 0


@dataclass
class MockAPConfig:
    """Configuration for mock AP behavior."""
    # Server info
    seed_name: str = "test_seed"
    slot: int = 1
    team: int = 0
    player_name: str = "TestPlayer"
    
    # Slot data to return on Connect
    slot_data: dict = field(default_factory=lambda: {
        "goal": 1,  # dark_star_dragon_balls
        "dark_star_balls_required": 7,
        "dark_star_balls_total": 7,
        "starting_character": "Goku DU",
        "seed": "test_seed",
        "map_helper": 1,
        "saga_locks": 1,
        "shop_slots": 30,
        "dragon_arena_fights": 10,
        "dragonsanity": 1,
        "fighter_unlocks": 1,
        "extra_skills": 1,
        "randomize_fights": 1,
        "randomize_player1": 0,
        "randomize_player2": 1,
        "randomize_stages": 1,
        "randomize_music": 0,
        "randomize_transformations": 0,
        "drain_trap": 0,
        "start_with_dragon_radar": 1,
        "required_du_completions": 1,
        "arenasanity": 0,
        "interactsanity": 3,
        "map_free_travel": 0,
        "map_item_labels": 1,
        "shop_item_labels": 1,
        "death_link": 0,
        "extra_skills": [],
    })
    
    # Data package (item/location IDs and names)
    item_name_to_id: dict = field(default_factory=dict)
    location_name_to_id: dict = field(default_factory=dict)
    
    # Initial checked locations (server-side state)
    checked_locations: set = field(default_factory=set)
    
    # Initial received items
    received_items: list = field(default_factory=list)
    
    # Error injection
    fail_connect: bool = False
    fail_send: bool = False
    ack_delay_checks: set = field(default_factory=set)  # Location names with delayed ACK
    ack_never_checks: set = field(default_factory=set)  # Location names that never ACK


class MockAPTransport:
    """Mock Archipelago transport for testing.
    
    This simulates the server side of an AP connection, providing
    synchronous control over what the client sees and when.
    
    Usage:
        config = MockAPConfig(seed_name="test", slot=1)
        transport = MockAPTransport(config)
        
        # Connect
        await transport.connect()
        
        # Send a check and get immediate ACK
        transport.send_check("Goku DU - Saiyan Saga - Ch.1 - Raditz")
        await transport.process_pending()  # Triggers ACK
        
        # Verify what was sent
        journal = transport.get_send_journal()
    """
    
    def __init__(self, config: Optional[MockAPConfig] = None):
        self.config = config or MockAPConfig()
        self._state = ServerState.DISCONNECTED
        self._send_journal: list[SentMessage] = []
        self._pending_checks: list[int] = []  # Location IDs pending ACK
        self._pending_acks: set[int] = set()  # Location IDs to ACK next process
        self._mock_time: float = 0.0
        
        # Callbacks for the client to register
        self._on_package: Optional[Callable[[str, dict], None]] = None
        
        # Build reverse mappings
        self._id_to_item_name = {v: k for k, v in self.config.item_name_to_id.items()}
        self._id_to_location_name = {v: k for k, v in self.config.location_name_to_id.items()}
        
        # Server state
        self._server_checked_locations: set[int] = set(self.config.checked_locations)
        self._items_received: list[ReceivedItem] = list(self.config.received_items)
        
        # DeathLink
        self._death_link_enabled = False
        self._pending_deaths: list[dict] = []
    
    # ── Connection Management ─────────────────────────────────────────────────
    
    async def connect(self) -> bool:
        """Simulate connecting to AP server."""
        if self.config.fail_connect:
            self._state = ServerState.DISCONNECTED
            return False
        
        self._state = ServerState.CONNECTING
        await asyncio.sleep(0)  # Yield control
        self._state = ServerState.CONNECTED
        return True
    
    async def authenticate(self, slot: int = None, password: str = None) -> bool:
        """Simulate authentication (always succeeds unless configured)."""
        if self._state != ServerState.CONNECTED:
            return False
        
        self._state = ServerState.AUTHENTICATED
        
        # Trigger Connected package
        if self._on_package:
            self._on_package("Connected", {
                "slot": slot or self.config.slot,
                "team": self.config.team,
                "slot_data": self.config.slot_data,
                "checked_locations": list(self._server_checked_locations),
                "players": [{
                    "slot": self.config.slot,
                    "name": self.config.player_name,
                    "game": "Dragon Ball Z Budokai 3",
                }],
            })
        
        # Send initial ReceivedItems if any
        if self._items_received and self._on_package:
            self._on_package("ReceivedItems", {
                "index": 0,
                "items": self._items_received,
            })
        
        return True
    
    def disconnect(self):
        """Disconnect from mock server."""
        self._state = ServerState.DISCONNECTED
    
    def is_connected(self) -> bool:
        """Check if connected and authenticated."""
        return self._state == ServerState.AUTHENTICATED
    
    # ── Sending Messages ──────────────────────────────────────────────────────
    
    def send_check(self, location_name: str) -> bool:
        """Simulate sending a location check.
        
        Args:
            location_name: The location name to check
            
        Returns:
            True if the send succeeded (queued for ACK)
        """
        if self.config.fail_send:
            return False
        
        location_id = self.config.location_name_to_id.get(location_name)
        if location_id is None:
            # Unknown location
            logger.warning(f"Unknown location: {location_name}")
            return False
        
        self._send_journal.append(SentMessage(
            cmd="LocationChecks",
            args={"locations": [location_id]},
            timestamp=self._mock_time
        ))
        
        # Queue for ACK unless configured to delay/never
        if location_name in self.config.ack_never_checks:
            # Never ACK this check
            self._pending_checks.append(location_id)
        elif location_name in self.config.ack_delay_checks:
            # Delay ACK (requires explicit ack_check call)
            self._pending_checks.append(location_id)
        else:
            # Immediate ACK on next process
            self._pending_acks.add(location_id)
        
        return True
    
    def send_checks(self, location_names: list[str]) -> bool:
        """Send multiple checks at once."""
        location_ids = []
        for name in location_names:
            loc_id = self.config.location_name_to_id.get(name)
            if loc_id is not None:
                location_ids.append(loc_id)
        
        if not location_ids:
            return False
        
        if self.config.fail_send:
            return False
        
        self._send_journal.append(SentMessage(
            cmd="LocationChecks",
            args={"locations": location_ids},
            timestamp=self._mock_time
        ))
        
        for loc_id in location_ids:
            loc_name = self._id_to_location_name.get(loc_id, "")
            if loc_name in self.config.ack_never_checks:
                self._pending_checks.append(loc_id)
            elif loc_name in self.config.ack_delay_checks:
                self._pending_checks.append(loc_id)
            else:
                self._pending_acks.add(loc_id)
        
        return True
    
    def send_goal(self) -> bool:
        """Simulate sending goal completion."""
        if self.config.fail_send:
            return False
        
        self._send_journal.append(SentMessage(
            cmd="StatusUpdate",
            args={"status": 30},  # ClientStatus.CLIENT_GOAL
            timestamp=self._mock_time
        ))
        return True
    
    def send_death(self, cause: str = "unknown") -> bool:
        """Simulate sending a DeathLink death."""
        if self.config.fail_send:
            return False
        
        self._send_journal.append(SentMessage(
            cmd="Bounce",
            args={
                "tags": ["DeathLink"],
                "data": {"cause": cause, "source": self.config.player_name}
            },
            timestamp=self._mock_time
        ))
        return True
    
    # ── Receiving/Processing ──────────────────────────────────────────────────
    
    async def process_pending(self):
        """Process pending ACKs and trigger callbacks.
        
        Call this after sending checks to simulate server round-trip.
        """
        if self._pending_acks:
            acked = set(self._pending_acks)
            self._pending_acks.clear()
            
            # Add to server state
            self._server_checked_locations.update(acked)
            
            # Trigger RoomUpdate
            if self._on_package:
                self._on_package("RoomUpdate", {
                    "checked_locations": list(self._server_checked_locations)
                })
        
        # Process pending deaths
        for death in self._pending_deaths:
            if self._on_package:
                self._on_package("Bounce", {
                    "tags": ["DeathLink"],
                    "data": death
                })
        self._pending_deaths.clear()
    
    def ack_check(self, location_name: str):
        """Manually ACK a delayed check."""
        location_id = self.config.location_name_to_id.get(location_name)
        if location_id in self._pending_checks:
            self._pending_checks.remove(location_id)
            self._pending_acks.add(location_id)
    
    def ack_all_pending(self):
        """ACK all pending checks."""
        self._pending_acks.update(self._pending_checks)
        self._pending_checks.clear()
    
    def receive_item(self, item_name: str, from_player: int = 0, 
                     location_id: int = 0) -> bool:
        """Simulate receiving an item from the server."""
        item_id = self.config.item_name_to_id.get(item_name)
        if item_id is None:
            logger.warning(f"Unknown item: {item_name}")
            return False
        
        item = ReceivedItem(
            item=item_id,
            location=location_id,
            player=from_player or self.config.slot,
            index=len(self._items_received)
        )
        self._items_received.append(item)
        
        if self._on_package:
            self._on_package("ReceivedItems", {
                "index": item.index,
                "items": [item]
            })
        
        return True
    
    def trigger_deathlink(self, source: str = "Other Player", cause: str = "died"):
        """Simulate receiving a DeathLink from another player."""
        self._pending_deaths.append({
            "source": source,
            "cause": cause,
            "time": self._mock_time
        })
    
    # ── Journal/Verification ──────────────────────────────────────────────────
    
    def get_send_journal(self) -> list[SentMessage]:
        """Get all sent messages for verification."""
        return list(self._send_journal)
    
    def get_sent_checks(self) -> list[str]:
        """Get location names of all sent checks."""
        checks = []
        for msg in self._send_journal:
            if msg.cmd == "LocationChecks":
                for loc_id in msg.args.get("locations", []):
                    loc_name = self._id_to_location_name.get(loc_id, f"Unknown({loc_id})")
                    checks.append(loc_name)
        return checks
    
    def get_pending_checks(self) -> list[str]:
        """Get location names of pending (unACKed) checks."""
        return [
            self._id_to_location_name.get(loc_id, f"Unknown({loc_id})")
            for loc_id in self._pending_checks
        ]
    
    def clear_journal(self):
        """Clear the send journal."""
        self._send_journal.clear()
    
    # ── Time Control ──────────────────────────────────────────────────────────
    
    def advance_time(self, seconds: float):
        """Advance mock time."""
        self._mock_time += seconds
    
    def get_time(self) -> float:
        """Get current mock time."""
        return self._mock_time
    
    # ── Callback Registration ─────────────────────────────────────────────────
    
    def set_package_handler(self, handler: Callable[[str, dict], None]):
        """Set the callback for received packages."""
        self._on_package = handler
    
    # ── Error Injection ───────────────────────────────────────────────────────
    
    def inject_disconnect(self):
        """Force a disconnect."""
        self._state = ServerState.DISCONNECTED
    
    def inject_reconnect(self):
        """Simulate a reconnect with fresh state."""
        self._state = ServerState.AUTHENTICATED
        if self._on_package:
            self._on_package("Connected", {
                "slot": self.config.slot,
                "team": self.config.team,
                "slot_data": self.config.slot_data,
                "checked_locations": list(self._server_checked_locations),
            })
            # Resend items from index 0
            if self._items_received:
                self._on_package("ReceivedItems", {
                    "index": 0,
                    "items": self._items_received
                })


def create_mock_context_with_transport(transport: MockAPTransport):
    """Create a mock CommonContext-like object wired to the transport.
    
    This creates mocks for the asyncio-based client methods.
    """
    ctx = MagicMock()
    
    # Wire up basic properties
    ctx.server = True  # Looks connected
    ctx.slot = transport.config.slot
    ctx.team = transport.config.team
    ctx.slot_data = transport.config.slot_data
    ctx.player_names = {transport.config.slot: transport.config.player_name}
    ctx.items_received = []
    ctx.checked_locations = set()
    
    # Wire up send methods
    async def mock_send_msgs(msgs):
        for msg in msgs:
            cmd = msg.get("cmd")
            if cmd == "LocationChecks":
                for loc_id in msg.get("locations", []):
                    loc_name = transport._id_to_location_name.get(loc_id)
                    if loc_name:
                        transport.send_check(loc_name)
            elif cmd == "StatusUpdate":
                transport.send_goal()
        await transport.process_pending()
    
    ctx.send_msgs = AsyncMock(side_effect=mock_send_msgs)
    
    # Wire up death link
    async def mock_send_death(cause):
        transport.send_death(cause)
    
    ctx.send_death = AsyncMock(side_effect=mock_send_death)
    
    # Wire up package handler
    def on_package(cmd, args):
        if cmd == "ReceivedItems":
            items = args.get("items", [])
            if args.get("index", 0) == 0:
                ctx.items_received = items
            else:
                ctx.items_received.extend(items)
        elif cmd == "RoomUpdate":
            if "checked_locations" in args:
                ctx.checked_locations = set(args["checked_locations"])
        elif cmd == "Connected":
            ctx.slot_data = args.get("slot_data", {})
            ctx.checked_locations = set(args.get("checked_locations", []))
    
    transport.set_package_handler(on_package)
    
    return ctx


# ── Fixtures for T-004 Scenarios ──────────────────────────────────────────────

def create_loss_dedup_scenario() -> tuple[MockAPConfig, list[str]]:
    """Create scenario for testing loss/dedup checks.
    
    Returns:
        (config, expected_behavior) where expected_behavior lists what should happen
    """
    config = MockAPConfig(
        seed_name="loss_dedup_test",
        slot=1,
        location_name_to_id={
            "Test Location 1": 1001,
            "Test Location 2": 1002,
        },
        # Some checks that will be sent twice
        ack_delay_checks={"Test Location 1", "Test Location 2"},
    )
    expected = [
        "First send of Test Location 1 should queue for ACK",
        "Second send of Test Location 1 should deduplicate",
        "ACK should clear the pending state",
    ]
    return config, expected


def create_unknown_identity_scenario() -> MockAPConfig:
    """Create scenario for testing unknown identity handling."""
    config = MockAPConfig(
        seed_name="unknown_id_test",
        slot=1,
        fail_connect=True,  # Can't connect to learn identity
    )
    return config


def create_late_ack_scenario() -> MockAPConfig:
    """Create scenario for testing late ACK handling."""
    config = MockAPConfig(
        seed_name="late_ack_test",
        slot=1,
        location_name_to_id={
            "Delayed Check 1": 2001,
            "Delayed Check 2": 2002,
        },
        ack_delay_checks={"Delayed Check 1", "Delayed Check 2"},
    )
    return config


def create_transient_failure_scenario() -> MockAPConfig:
    """Create scenario for transient failure at shutdown."""
    config = MockAPConfig(
        seed_name="transient_failure_test",
        slot=1,
        location_name_to_id={
            "Orphan Check 1": 3001,
        },
        # Checks that never ACK (simulating server down)
        ack_never_checks={"Orphan Check 1"},
    )
    return config


def create_shop_scenario() -> MockAPConfig:
    """Create scenario for shop interaction testing."""
    return MockAPConfig(
        seed_name="shop_test",
        slot=1,
        slot_data={
            "shop_slots": 30,
            "shop_item_labels": 1,
            # ... other required fields
        }
    )


def create_deathlink_scenario() -> MockAPConfig:
    """Create scenario for DeathLink testing."""
    return MockAPConfig(
        seed_name="deathlink_test",
        slot=1,
        slot_data={
            "death_link": 1,
            # ... other required fields
        }
    )
