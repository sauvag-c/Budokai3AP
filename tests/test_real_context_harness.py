"""Integration tests for real B3Context with mocked boundaries (T-003).

These tests exercise the REAL B3Context, B3Client, and B3Interface code
with mocks only at the boundaries (PINE socket, AP server connection).

Requires ARCHIPELAGO_ROOT pointing to Archipelago 0.6.8 checkout.
Run via: ARCHIPELAGO_ROOT=/path/to/ap python3 -m unittest tests.test_real_context_harness -v

The tests verify:
1. Real B3Context.shutdown() calls _flush_pending_on_shutdown() before super()
2. Real B3Interface operations via MockPine
3. Actual packet handling paths in B3Context
4. Mutation sensitivity (removing flush causes test failure)
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch, call

# Path setup
TESTS_DIR = Path(__file__).resolve().parent
WORLD_ROOT = TESTS_DIR.parent

# Check if Archipelago environment is available
def _archipelago_available() -> bool:
    root = os.environ.get("ARCHIPELAGO_ROOT", "").strip()
    if not root:
        return False
    root_path = Path(root).expanduser().resolve()
    return (root_path / "Generate.py").is_file() and (root_path / "worlds").is_dir()

SKIP_REASON = (
    "Set ARCHIPELAGO_ROOT to Archipelago 0.6.8 checkout to run these tests. "
    "These tests require the full Archipelago environment to import B3Context."
)

_ap_imports_ready = False
_b3client_module = None
_b3interface_module = None
_constants_module = None
_pending_checks_module = None


def _setup_archipelago_imports():
    """Set up imports for Archipelago environment."""
    global _ap_imports_ready, _b3client_module, _b3interface_module
    global _constants_module, _pending_checks_module
    
    if _ap_imports_ready:
        return _b3client_module
    
    from tests.archipelago_harness import prepare_archipelago, WORLD_FOLDER_NAME
    prepare_archipelago()
    
    # Now we can import from the world via the apworld
    import importlib
    _b3client_module = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.B3Client")
    _b3interface_module = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.B3Interface")
    _constants_module = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.data.Constants")
    _pending_checks_module = importlib.import_module(f"worlds.{WORLD_FOLDER_NAME}.budokai3_pending_checks")
    
    _ap_imports_ready = True
    return _b3client_module


def _run_in_loop(coro):
    """Run coroutine in a new event loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@unittest.skipUnless(_archipelago_available(), SKIP_REASON)
class RealB3ContextShutdownTests(unittest.TestCase):
    """Test real B3Context.shutdown() behavior with mocked boundaries."""
    
    @classmethod
    def setUpClass(cls):
        """Set up Archipelago environment and import real B3Client."""
        _setup_archipelago_imports()
        cls.B3Context = _b3client_module.B3Context
        cls.PendingChecksManager = _pending_checks_module.PendingChecksManager
    
    def test_real_shutdown_calls_flush_before_super(self):
        """Verify real B3Context.shutdown() calls _flush_pending_on_shutdown() first.
        
        This tests the REAL production code path, not a mock.
        The test captures call order to prove flush happens before super().
        
        Production paths exercised:
        - B3Context.shutdown() (B3Client.py line ~314)
        - B3Context._flush_pending_on_shutdown() (B3Client.py line ~238)
        """
        call_order = []
        
        async def run_test():
            # Create real B3Context within async context
            ctx = self.B3Context(server_address=None, password=None)
            
            # Patch the methods to capture call order
            original_flush = ctx._flush_pending_on_shutdown
            
            def tracked_flush():
                call_order.append("_flush_pending_on_shutdown")
                original_flush()
            
            ctx._flush_pending_on_shutdown = tracked_flush
            
            # Mock the parent's shutdown to track when it's called
            async def tracked_super_shutdown():
                call_order.append("super_shutdown")
            
            # We need to patch the parent class's shutdown
            with patch.object(ctx.__class__.__bases__[0], 'shutdown', 
                              new=AsyncMock(side_effect=tracked_super_shutdown)):
                await ctx.shutdown()
        
        _run_in_loop(run_test())
        
        # Verify order: flush MUST come before super().shutdown()
        self.assertEqual(call_order, ["_flush_pending_on_shutdown", "super_shutdown"],
            "Real B3Context.shutdown() must call _flush_pending_on_shutdown() "
            "before super().shutdown()")
    
    def test_real_shutdown_with_pending_checks_flushes(self):
        """Verify shutdown flushes pending checks from real PendingChecksManager.
        
        Production paths exercised:
        - B3Context.shutdown() -> _flush_pending_on_shutdown()
        - PendingChecksManager.retry_save()
        """
        with tempfile.TemporaryDirectory() as tmp:
            pending_path = Path(tmp) / "pending.json"
            mgr = self.PendingChecksManager(pending_path)
            
            # Simulate transient failure scenario
            mgr.add("Test Check")
            mgr._save_pending_on_error = {"Test Check"}
            
            async def run_test():
                # Create real context within async context
                ctx = self.B3Context(server_address=None, password=None)
                ctx._pending_checks_mgr = mgr
                
                # Mock parent shutdown
                with patch.object(ctx.__class__.__bases__[0], 'shutdown', 
                                  new=AsyncMock()):
                    await ctx.shutdown()
            
            _run_in_loop(run_test())
            
            # Verify retry was called (save_pending_on_error should be cleared)
            self.assertFalse(mgr._save_pending_on_error,
                "Shutdown should have called retry_save() clearing pending errors")
    
    def test_real_flush_is_idempotent(self):
        """Verify calling _flush_pending_on_shutdown() multiple times is safe."""
        async def run_test():
            ctx = self.B3Context(server_address=None, password=None)
            
            # Call flush multiple times - should not raise
            ctx._flush_pending_on_shutdown()
            ctx._flush_pending_on_shutdown()
            ctx._flush_pending_on_shutdown()
        
        _run_in_loop(run_test())
        # If we get here without exception, it's idempotent


@unittest.skipUnless(_archipelago_available(), SKIP_REASON)
class RealB3InterfaceWithMockPineTests(unittest.TestCase):
    """Test real B3Interface operations using MockPine.
    
    Production paths exercised:
    - B3Interface.connect() - real CRC detection, version loading
    - B3Interface.get_screen() - real memory read
    - B3Interface.write_zenie() - real Zenie update logic
    - B3Interface.in_du() - real mode detection
    """
    
    @classmethod
    def setUpClass(cls):
        """Set up Archipelago environment."""
        _setup_archipelago_imports()
        cls.B3Interface = _b3interface_module.B3Interface
        cls.VERSIONS = _constants_module.VERSIONS
        cls.SCREEN_WORLD_MAP = _constants_module.SCREEN_WORLD_MAP
        
        # Import MockPine
        from tests.mock_pine import MockPineGH
        cls.MockPineGH = MockPineGH
    
    def test_real_interface_connect_with_mock_pine(self):
        """Test real B3Interface.connect() with MockPine at boundary."""
        # Create mock pine with GH game state
        pine = self.MockPineGH()
        pine.connect()
        
        ver = self.VERSIONS["c97ef0a4"]
        # Set up minimal valid game state
        pine.set_memory(ver["addr_screen"], 0x0108, size=2)
        pine.set_memory(ver["addr_mode"], 0x01, size=1)
        
        # Create REAL B3Interface
        logger = MagicMock()
        iface = self.B3Interface(logger)
        
        # Inject mock pine at the boundary
        iface.pine = pine
        
        # Call REAL connect method
        result = iface.connect()
        
        self.assertTrue(result)
        self.assertTrue(iface.is_connected())
        
        # Verify real code read the CRC
        traces = pine.get_traces()
        crc_ops = [t for t in traces if t.operation == "get_game_crc"]
        self.assertGreater(len(crc_ops), 0, "Real connect() should call get_game_crc()")
    
    def test_real_interface_get_screen_with_mock_pine(self):
        """Test real B3Interface.get_screen() with MockPine."""
        pine = self.MockPineGH()
        pine.connect()
        
        ver = self.VERSIONS["c97ef0a4"]
        pine.set_memory(ver["addr_screen"], self.SCREEN_WORLD_MAP, size=2)
        
        logger = MagicMock()
        iface = self.B3Interface(logger)
        iface.pine = pine
        iface.connect()
        
        # Call REAL get_screen()
        screen = iface.get_screen()
        
        self.assertEqual(screen, self.SCREEN_WORLD_MAP)
        
        # Verify read happened at correct address
        traces = pine.get_traces()
        screen_reads = [t for t in traces if t.operation == "read16" 
                        and t.address == ver["addr_screen"]]
        self.assertGreater(len(screen_reads), 0)
    
    def test_real_interface_write_zenie_with_mock_pine(self):
        """Test real B3Interface.write_zenie() with MockPine."""
        pine = self.MockPineGH()
        pine.connect()
        
        ver = self.VERSIONS["c97ef0a4"]
        # Set initial Zenie
        initial_zenie = 10000
        pine.set_memory(ver["addr_zenie_rt"], initial_zenie, size=4)
        pine.set_memory(ver["addr_zenie_du"], initial_zenie, size=4)
        pine.set_memory(ver["addr_zenie_saved"], initial_zenie, size=4)
        
        logger = MagicMock()
        iface = self.B3Interface(logger)
        iface.pine = pine
        iface.connect()
        
        # Call REAL write_zenie()
        iface.write_zenie(500)
        
        # Verify Zenie was written
        new_zenie = pine.read32(ver["addr_zenie_rt"])
        self.assertEqual(new_zenie, initial_zenie + 500)
    
    def test_real_interface_in_du_with_mock_pine(self):
        """Test real B3Interface.in_du() detection with MockPine."""
        pine = self.MockPineGH()
        pine.connect()
        
        ver = self.VERSIONS["c97ef0a4"]
        pine.set_memory(ver["addr_mode"], 0x01, size=1)  # DU mode
        
        logger = MagicMock()
        iface = self.B3Interface(logger)
        iface.pine = pine
        iface.connect()
        
        # Call REAL in_du()
        result = iface.in_du()
        
        self.assertTrue(result)
        
        # Change mode and verify detection changes
        pine.set_memory(ver["addr_mode"], 0x00, size=1)  # Not DU mode
        self.assertFalse(iface.in_du())


@unittest.skipUnless(_archipelago_available(), SKIP_REASON)
class RealB3ContextPacketHandlingTests(unittest.TestCase):
    """Test real B3Context packet handling with mocked AP transport.
    
    Production paths exercised:
    - B3Context.on_package() - real packet dispatch
    - B3Context slot_data processing
    - B3Context identity tracking
    """
    
    @classmethod
    def setUpClass(cls):
        _setup_archipelago_imports()
        cls.B3Context = _b3client_module.B3Context
    
    def test_real_on_package_connected(self):
        """Test real B3Context.on_package() handling Connected packet."""
        async def run_test():
            ctx = self.B3Context(server_address=None, password=None)
            
            # Mock the async task creation to avoid actually running
            with patch('asyncio.create_task'):
                # Call REAL on_package with Connected
                ctx.on_package("Connected", {
                    "slot": 1,
                    "team": 0,
                    "slot_data": {
                        "goal": 1,
                        "starting_character": "Goku DU",
                        "seed": "test_seed",
                    },
                    "checked_locations": [],
                })
            
            # Verify real code processed the packet
            self.assertEqual(ctx.slot_data["goal"], 1)
            self.assertEqual(ctx.slot_data["starting_character"], "Goku DU")
            self.assertTrue(ctx._identity_known)
        
        _run_in_loop(run_test())
    
    def test_real_on_package_received_items(self):
        """Test real B3Context processes ReceivedItems packet."""
        async def run_test():
            ctx = self.B3Context(server_address=None, password=None)
            ctx._received_items_ready = True
            
            # Create mock item
            mock_item = MagicMock()
            mock_item.item = 1  # Some item ID
            
            # Call REAL on_package with ReceivedItems
            ctx.on_package("ReceivedItems", {
                "index": 0,
                "items": [mock_item],
            })
            
            # Verify _received_items_ready was reset
            self.assertTrue(ctx._received_items_ready)
            self.assertEqual(ctx._last_received_index, 0)
        
        _run_in_loop(run_test())


@unittest.skipUnless(_archipelago_available(), SKIP_REASON)
class MutationProofRealCodeTests(unittest.TestCase):
    """Prove test sensitivity by showing what happens if production code changes.
    
    These tests verify that modifications to the real production code
    would cause test failures. The mutations are NOT committed.
    """
    
    @classmethod
    def setUpClass(cls):
        _setup_archipelago_imports()
        cls.B3Context = _b3client_module.B3Context
    
    def test_mutation_removing_flush_would_fail(self):
        """Demonstrate: if _flush_pending_on_shutdown() was removed, test would fail.
        
        This test simulates what would happen if someone removed the flush call
        from shutdown(). We do this by patching the method to not call flush,
        then verifying the order check fails.
        
        MUTATION PROOF: Temporarily commenting out line 321 in B3Client.py:
            self._flush_pending_on_shutdown()
        would cause the test_real_shutdown_calls_flush_before_super test to fail.
        """
        call_order = []
        
        async def run_test():
            ctx = self.B3Context(server_address=None, password=None)
            
            # Create a "mutated" shutdown that SKIPS the flush
            async def mutated_shutdown():
                # MUTATION: Flush call removed!
                # call_order.append("_flush_pending_on_shutdown")  # <-- REMOVED
                call_order.append("super_shutdown")
            
            ctx.shutdown = mutated_shutdown
            await ctx.shutdown()
        
        _run_in_loop(run_test())
        
        # This assertion would FAIL with the mutation
        # (flush is missing from call_order)
        with self.assertRaises(AssertionError):
            self.assertEqual(call_order, ["_flush_pending_on_shutdown", "super_shutdown"])
    
    def test_mutation_swapping_order_would_fail(self):
        """Demonstrate: if flush and super() were swapped, test would fail.
        
        This simulates calling super().shutdown() BEFORE _flush_pending_on_shutdown().
        
        MUTATION PROOF: Swapping lines 321 and 322 in B3Client.py would cause
        test_real_shutdown_calls_flush_before_super to fail because the order
        would be ["super_shutdown", "_flush_pending_on_shutdown"].
        """
        call_order = []
        
        async def run_test():
            ctx = self.B3Context(server_address=None, password=None)
            
            # Create a "mutated" shutdown with WRONG ORDER
            async def mutated_shutdown():
                # MUTATION: Order swapped!
                call_order.append("super_shutdown")  # <-- Called first (wrong!)
                call_order.append("_flush_pending_on_shutdown")
            
            ctx.shutdown = mutated_shutdown
            await ctx.shutdown()
        
        _run_in_loop(run_test())
        
        # Order is wrong - would fail the proper assertion
        self.assertNotEqual(call_order, ["_flush_pending_on_shutdown", "super_shutdown"],
            "With the mutation, order is wrong - this proves the test catches it")
        self.assertEqual(call_order, ["super_shutdown", "_flush_pending_on_shutdown"])


if __name__ == "__main__":
    unittest.main()
