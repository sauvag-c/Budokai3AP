"""Mock PINE interface for deterministic testing without PCSX2.

This module provides a MockPine class that simulates the PINE protocol's
memory read/write operations, allowing tests to run against the real
B3Interface and B3Context code without a live emulator.

Design principles:
- Isolated memory: Each MockPine instance has its own memory space
- Traceable: All reads/writes are logged for verification
- Error injection: Simulate disconnects, reconnects, and I/O errors
- CRC detection: Simulate GH (c97ef0a4) and BL (2a4b60eb) versions

Limitations vs real PCSX2:
- No actual MIPS execution (caves are written but not run)
- No timing-sensitive behavior (memory changes are instantaneous)
- No save state interaction (memory is volatile)
- No game logic (screens don't transition automatically)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Optional

logger = logging.getLogger("MockPine")


class ConnectionState(Enum):
    """PINE connection states for simulating network behavior."""
    DISCONNECTED = auto()
    CONNECTED = auto()
    ERROR = auto()  # Simulates socket error mid-operation


@dataclass
class MemoryTrace:
    """Record of a single memory operation."""
    operation: str  # "read8", "read16", "read32", "write8", etc.
    address: int
    value: Optional[int] = None  # For writes: the value written
    result: Optional[int] = None  # For reads: the value returned
    error: Optional[str] = None  # If operation failed


@dataclass
class MockPineConfig:
    """Configuration for MockPine behavior."""
    # Game identification
    game_id: str = "SLUS-20998"
    game_crc: str = "c97ef0a4"  # GH by default; "2a4b60eb" for BL
    
    # Error injection
    fail_connect_count: int = 0  # Number of connect() calls that should fail
    fail_on_addresses: set = field(default_factory=set)  # Addresses that cause errors
    disconnect_after_ops: int = 0  # Disconnect after N operations (0 = never)
    
    # Batch behavior
    batch_ok: bool = True  # Whether batched reads/writes work


class MockPine:
    """Mock PINE client that simulates PS2 emulator memory access.
    
    Usage:
        config = MockPineConfig(game_crc="c97ef0a4")
        pine = MockPine(config)
        
        # Pre-populate memory for test scenario
        pine.set_memory(0x0046A5B0, 0x0108, size=2)  # Screen = world map
        
        # Connect and use
        pine.connect()
        screen = pine.read16(0x0046A5B0)
        
        # Verify operations
        traces = pine.get_traces()
        assert traces[-1].operation == "read16"
    """
    
    MAX_BATCH = 1500  # Same as real Pine
    
    def __init__(self, config: Optional[MockPineConfig] = None):
        self.config = config or MockPineConfig()
        self._memory: dict[int, int] = {}  # address -> byte value
        self._traces: list[MemoryTrace] = []
        self._state = ConnectionState.DISCONNECTED
        self._connect_attempts = 0
        self._operation_count = 0
        self._batch_ok = self.config.batch_ok
        self._slot = 28011
        
        # Hooks for custom behavior
        self._on_read: Optional[Callable[[int, int], Optional[int]]] = None
        self._on_write: Optional[Callable[[int, int, int], bool]] = None
    
    # ── Connection Management ─────────────────────────────────────────────────
    
    def connect(self) -> bool:
        """Simulate PINE connection."""
        self._connect_attempts += 1
        
        if self._connect_attempts <= self.config.fail_connect_count:
            self._traces.append(MemoryTrace(
                operation="connect",
                address=0,
                error=f"Connection failed (attempt {self._connect_attempts})"
            ))
            return False
        
        self._state = ConnectionState.CONNECTED
        self._traces.append(MemoryTrace(operation="connect", address=0))
        return True
    
    def disconnect(self):
        """Disconnect from mock PINE."""
        self._state = ConnectionState.DISCONNECTED
        self._traces.append(MemoryTrace(operation="disconnect", address=0))
    
    def is_connected(self) -> bool:
        """Check if connected."""
        return self._state == ConnectionState.CONNECTED
    
    def _check_connection(self) -> bool:
        """Check connection and auto-disconnect simulation."""
        if self._state != ConnectionState.CONNECTED:
            return False
        
        self._operation_count += 1
        
        # Simulate disconnect after N operations
        if (self.config.disconnect_after_ops > 0 and 
            self._operation_count >= self.config.disconnect_after_ops):
            self._state = ConnectionState.DISCONNECTED
            return False
        
        return True
    
    def _should_fail(self, address: int) -> bool:
        """Check if operation should fail due to error injection."""
        return address in self.config.fail_on_addresses
    
    # ── Memory Access ─────────────────────────────────────────────────────────
    
    def set_memory(self, address: int, value: int, size: int = 1):
        """Pre-populate memory for test setup (not traced)."""
        for i in range(size):
            byte_val = (value >> (i * 8)) & 0xFF
            self._memory[address + i] = byte_val
    
    def set_memory_bytes(self, address: int, data: bytes):
        """Pre-populate memory from raw bytes (not traced)."""
        for i, byte in enumerate(data):
            self._memory[address + i] = byte
    
    def get_memory(self, address: int, size: int = 1) -> int:
        """Read memory directly for verification (not traced)."""
        result = 0
        for i in range(size):
            result |= self._memory.get(address + i, 0) << (i * 8)
        return result
    
    def _read(self, address: int, size: int) -> int:
        """Internal read with size in bytes."""
        if not self._check_connection():
            raise ConnectionError("Not connected to PINE")
        
        if self._should_fail(address):
            raise IOError(f"Injected error at address 0x{address:08X}")
        
        # Check hook for custom read behavior
        if self._on_read:
            custom = self._on_read(address, size)
            if custom is not None:
                return custom
        
        # Read from memory
        result = 0
        for i in range(size):
            result |= self._memory.get(address + i, 0) << (i * 8)
        return result
    
    def _write(self, address: int, value: int, size: int):
        """Internal write with size in bytes."""
        if not self._check_connection():
            raise ConnectionError("Not connected to PINE")
        
        if self._should_fail(address):
            raise IOError(f"Injected error at address 0x{address:08X}")
        
        # Check hook for custom write behavior
        if self._on_write:
            if not self._on_write(address, value, size):
                return  # Hook vetoed the write
        
        # Write to memory
        for i in range(size):
            byte_val = (value >> (i * 8)) & 0xFF
            self._memory[address + i] = byte_val
    
    def read8(self, addr: int) -> int:
        """Read 8-bit value."""
        result = self._read(addr, 1)
        self._traces.append(MemoryTrace(
            operation="read8", address=addr, result=result
        ))
        return result
    
    def read16(self, addr: int) -> int:
        """Read 16-bit value (little-endian)."""
        result = self._read(addr, 2)
        self._traces.append(MemoryTrace(
            operation="read16", address=addr, result=result
        ))
        return result
    
    def read32(self, addr: int) -> int:
        """Read 32-bit value (little-endian)."""
        result = self._read(addr, 4)
        self._traces.append(MemoryTrace(
            operation="read32", address=addr, result=result
        ))
        return result
    
    def read32_many(self, addrs) -> list:
        """Read many 32-bit words, with batching simulation."""
        addrs = list(addrs)
        
        if not self._batch_ok:
            return [self._try_read32(a) for a in addrs]
        
        results = []
        for i in range(0, len(addrs), self.MAX_BATCH):
            chunk = addrs[i:i + self.MAX_BATCH]
            for addr in chunk:
                try:
                    val = self._read(addr, 4)
                    results.append(val)
                    self._traces.append(MemoryTrace(
                        operation="read32_batch", address=addr, result=val
                    ))
                except Exception as e:
                    # Fall back to single reads
                    self._batch_ok = False
                    return results + [self._try_read32(a) for a in addrs[i:]]
        
        return results
    
    def _try_read32(self, addr: int) -> int:
        """Read 32-bit with exception handling."""
        try:
            return self.read32(addr)
        except Exception:
            return 0
    
    def write8(self, addr: int, val: int):
        """Write 8-bit value."""
        self._write(addr, val & 0xFF, 1)
        self._traces.append(MemoryTrace(
            operation="write8", address=addr, value=val & 0xFF
        ))
    
    def write16(self, addr: int, val: int):
        """Write 16-bit value (little-endian)."""
        self._write(addr, val & 0xFFFF, 2)
        self._traces.append(MemoryTrace(
            operation="write16", address=addr, value=val & 0xFFFF
        ))
    
    def write32(self, addr: int, val: int):
        """Write 32-bit value (little-endian)."""
        self._write(addr, val & 0xFFFFFFFF, 4)
        self._traces.append(MemoryTrace(
            operation="write32", address=addr, value=val & 0xFFFFFFFF
        ))
    
    def write32_many(self, pairs):
        """Write many 32-bit words, with batching simulation."""
        pairs = list(pairs)
        
        for i in range(0, len(pairs), self.MAX_BATCH):
            if not self._batch_ok:
                for addr, val in pairs[i:]:
                    self.write32(addr, val)
                return
            
            chunk = pairs[i:i + self.MAX_BATCH]
            for addr, val in chunk:
                try:
                    self._write(addr, val & 0xFFFFFFFF, 4)
                    self._traces.append(MemoryTrace(
                        operation="write32_batch", address=addr, 
                        value=val & 0xFFFFFFFF
                    ))
                except Exception:
                    self._batch_ok = False
    
    def write_bytes(self, addr: int, data: bytes):
        """Write bytes at address."""
        for i in range(0, len(data), 4):
            chunk = data[i:i+4]
            if len(chunk) < 4:
                chunk += b"\x00" * (4 - len(chunk))
            val = int.from_bytes(chunk, "little")
            self.write32(addr + i, val)
    
    # ── Game Identification ───────────────────────────────────────────────────
    
    def get_game_id(self) -> str:
        """Return configured game ID."""
        if not self._check_connection():
            raise ConnectionError("Not connected")
        self._traces.append(MemoryTrace(
            operation="get_game_id", address=0, 
            result=hash(self.config.game_id) & 0xFFFFFFFF
        ))
        return self.config.game_id
    
    def get_game_crc(self) -> str:
        """Return configured game CRC."""
        if not self._check_connection():
            raise ConnectionError("Not connected")
        self._traces.append(MemoryTrace(
            operation="get_game_crc", address=0,
            result=int(self.config.game_crc, 16)
        ))
        return self.config.game_crc
    
    # ── Trace Management ──────────────────────────────────────────────────────
    
    def get_traces(self) -> list[MemoryTrace]:
        """Get all operation traces."""
        return list(self._traces)
    
    def clear_traces(self):
        """Clear operation traces."""
        self._traces.clear()
    
    def get_writes_to(self, address: int) -> list[MemoryTrace]:
        """Get all writes to a specific address."""
        return [
            t for t in self._traces 
            if t.operation.startswith("write") and t.address == address
        ]
    
    def get_reads_from(self, address: int) -> list[MemoryTrace]:
        """Get all reads from a specific address."""
        return [
            t for t in self._traces 
            if t.operation.startswith("read") and t.address == address
        ]
    
    # ── Hooks for Custom Behavior ─────────────────────────────────────────────
    
    def set_read_hook(self, hook: Callable[[int, int], Optional[int]]):
        """Set a hook called on every read.
        
        Args:
            hook: Function(address, size) -> Optional[int].
                  Return a value to override the read, or None for default.
        """
        self._on_read = hook
    
    def set_write_hook(self, hook: Callable[[int, int, int], bool]):
        """Set a hook called on every write.
        
        Args:
            hook: Function(address, value, size) -> bool.
                  Return False to veto the write.
        """
        self._on_write = hook
    
    # ── Error Injection ───────────────────────────────────────────────────────
    
    def inject_disconnect(self):
        """Force a disconnect (simulates network failure)."""
        self._state = ConnectionState.DISCONNECTED
    
    def inject_error_at(self, address: int):
        """Make operations at address fail."""
        self.config.fail_on_addresses.add(address)
    
    def clear_error_at(self, address: int):
        """Remove error injection at address."""
        self.config.fail_on_addresses.discard(address)
    
    def reset_connection_attempts(self):
        """Reset connection attempt counter."""
        self._connect_attempts = 0
    
    def reset_operation_count(self):
        """Reset operation counter for disconnect-after-ops."""
        self._operation_count = 0


class MockPineGH(MockPine):
    """MockPine pre-configured for Greatest Hits (NTSC-U)."""
    
    def __init__(self, **kwargs):
        config = MockPineConfig(
            game_id="SLUS-20998",
            game_crc="c97ef0a4",
            **kwargs
        )
        super().__init__(config)


class MockPineBL(MockPine):
    """MockPine pre-configured for Black Label."""
    
    def __init__(self, **kwargs):
        config = MockPineConfig(
            game_id="SLES-XXXXX",
            game_crc="2a4b60eb",
            **kwargs
        )
        super().__init__(config)


def setup_world_map_state(pine: MockPine):
    """Set up memory for a typical Dragon Universe world map state.
    
    This configures memory addresses so that B3Interface sees:
    - Screen: World Map (0x0108)
    - Mode: Dragon Universe (0x01)
    - DU Character: Goku (0x00)
    """
    # Import with fallback for different running contexts
    try:
        from data.Constants import VERSIONS
    except ImportError:
        from ..data.Constants import VERSIONS
    
    crc = pine.config.game_crc
    ver = VERSIONS.get(crc, VERSIONS["c97ef0a4"])
    
    # Set screen to world map
    screen_addr = ver.get("addr_screen", 0x0046A5B0)
    pine.set_memory(screen_addr, 0x0108, size=2)
    
    # Set mode to DU
    mode_addr = ver.get("addr_mode", 0x00543C20)
    pine.set_memory(mode_addr, 0x01, size=1)
    
    # Set DU character to Goku
    du_char_addr = ver.get("addr_du_char", 0x00543C24)
    pine.set_memory(du_char_addr, 0x00, size=1)


def setup_shop_state(pine: MockPine):
    """Set up memory for Skill Shop screen."""
    try:
        from data.Constants import VERSIONS, SCREEN_SHOP
    except ImportError:
        from ..data.Constants import VERSIONS, SCREEN_SHOP
    
    crc = pine.config.game_crc
    ver = VERSIONS.get(crc, VERSIONS["c97ef0a4"])
    
    screen_addr = ver.get("addr_screen", 0x0046A5B0)
    pine.set_memory(screen_addr, SCREEN_SHOP, size=2)


def setup_du_battle_state(pine: MockPine, char_id: int = 0):
    """Set up memory for Dragon Universe battle screen.
    
    Args:
        char_id: DU character ID (0=Goku, 2=Kid Gohan, etc.)
    """
    try:
        from data.Constants import VERSIONS, SCREEN_DU_BATTLE
    except ImportError:
        from ..data.Constants import VERSIONS, SCREEN_DU_BATTLE
    
    crc = pine.config.game_crc
    ver = VERSIONS.get(crc, VERSIONS["c97ef0a4"])
    
    screen_addr = ver.get("addr_screen", 0x0046A5B0)
    pine.set_memory(screen_addr, SCREEN_DU_BATTLE, size=2)
    
    mode_addr = ver.get("addr_mode", 0x00543C20)
    pine.set_memory(mode_addr, 0x01, size=1)
    
    du_char_addr = ver.get("addr_du_char", 0x00543C24)
    pine.set_memory(du_char_addr, char_id, size=1)
