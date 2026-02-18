from __future__ import annotations

import argparse
import csv
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except Exception as exc:  # pragma: no cover
    print(f"Tkinter is required to run the GUI: {exc}")
    raise

try:
    import winsound
except Exception:  # pragma: no cover
    winsound = None

try:
    import vgamepad as vg
except Exception as exc:  # pragma: no cover
    vg = None
    VGAMEPAD_IMPORT_ERROR = str(exc)
else:
    VGAMEPAD_IMPORT_ERROR = ""


DEFAULT_LOG_DIRS = [
    Path(os.path.expandvars(r"%LOCALAPPDATA%\Roblox\logs")),
    Path(
        os.path.expandvars(
            r"%LOCALAPPDATA%\Packages\ROBLOXCorporation.ROBLOX_55nm5eh3cm0pr\LocalState\logs"
        )
    ),
]

REQUIRED_FASTFLAGS = {
    "FStringDebugLuaLogLevel": "trace",
    "FStringDebugLuaLogPattern": "ExpChat/mountClientApp",
}

SOLS_RNG_PLACE_ID = "15532962292"

BIOME_COLOR_MAP = {
    "NORMAL": "#D8DEE9",
    "WINDY": "#66D9D0",
    "SNOWY": "#C9E9FF",
    "RAINY": "#4B7BFF",
    "SAND STORM": "#CFA267",
    "HELL": "#E04F3F",
    "STARFALL": "#4D86FF",
    "HEAVEN": "#F3D67B",
    "CORRUPTION": "#8C60FF",
    "NULL": "#9CA3AF",
    "GLITCHED": "#42FF73",
    "DREAMSPACE": "#F4A5E2",
    "CYBERSPACE": "#4EA1FF",
}

ALL_TRACKED_BIOMES = [
    "NORMAL",
    "WINDY",
    "SNOWY",
    "RAINY",
    "SAND STORM",
    "HELL",
    "STARFALL",
    "HEAVEN",
    "CORRUPTION",
    "NULL",
    "GLITCHED",
    "DREAMSPACE",
    "CYBERSPACE",
]
IGNORED_BIOMES = {"DAYTIME", "NIGHTTIME"}

UI_DARK_BG = "#11151B"
UI_DARK_SURFACE = "#1A2230"
UI_DARK_SURFACE_ALT = "#243044"
UI_DARK_TEXT = "#E6EDF3"
UI_DARK_MUTED = "#9FB0C3"
UI_DARK_ACCENT = "#3B82F6"
GLITCH_FLASH_RED = "#FF3B3B"
UI_FONT = ("Segoe UI", 10)
UI_FONT_BOLD = ("Segoe UI", 10, "bold")
GLITCH_ANIMATION_MS = 90
ANTI_AFK_DEFAULT_INTERVAL_SECONDS = 55.0
ANTI_AFK_HOLD_SECONDS = 0.22

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_ACTIVATE = 0x0006
WM_SETFOCUS = 0x0007
WM_NCACTIVATE = 0x0086
WA_ACTIVE = 1
VK_SPACE = 0x20
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ROBLOX_TARGET_PROCESS_NAMES = {"robloxplayerbeta.exe", "windows10universal.exe"}

if os.name == "nt":
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _USER32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _USER32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL
else:  # pragma: no cover
    _USER32 = None
    _KERNEL32 = None
    _ENUM_WINDOWS_PROC = None


def _get_hwnd_process_name(hwnd: int) -> Optional[str]:
    if _USER32 is None or _KERNEL32 is None:
        return None

    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == 0:
        return None

    proc_handle = _KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not proc_handle:
        return None

    try:
        size = wintypes.DWORD(32768)
        path_buf = ctypes.create_unicode_buffer(size.value)
        ok = _KERNEL32.QueryFullProcessImageNameW(proc_handle, 0, path_buf, ctypes.byref(size))
        if not ok:
            return None
        return os.path.basename(path_buf.value).lower()
    finally:
        _KERNEL32.CloseHandle(proc_handle)


def _list_roblox_target_windows() -> List[int]:
    if _USER32 is None or _ENUM_WINDOWS_PROC is None:
        return []

    windows: List[int] = []
    seen: set[int] = set()

    @_ENUM_WINDOWS_PROC
    def _enum_proc(hwnd: int, _lparam: int) -> bool:
        if _USER32.IsWindowVisible(hwnd) == 0:
            return True
        process_name = _get_hwnd_process_name(hwnd)
        if process_name not in ROBLOX_TARGET_PROCESS_NAMES:
            return True

        render_child = _USER32.FindWindowExW(hwnd, 0, "RenderWindow", None)
        target = int(render_child if render_child else hwnd)
        if target not in seen:
            seen.add(target)
            windows.append(target)
        return True

    _USER32.EnumWindows(_enum_proc, 0)
    return windows


def _post_window_key(hwnd: int, vk_code: int, hold_seconds: float = 0.07) -> None:
    if _USER32 is None:
        return

    _USER32.PostMessageW(hwnd, WM_NCACTIVATE, 1, 0)
    _USER32.PostMessageW(hwnd, WM_ACTIVATE, WA_ACTIVE, 0)
    _USER32.PostMessageW(hwnd, WM_SETFOCUS, 0, 0)

    scan_code = _USER32.MapVirtualKeyW(vk_code, 0)
    lparam_down = 1 | (scan_code << 16)
    lparam_up = lparam_down | (1 << 30) | (1 << 31)
    _USER32.PostMessageW(hwnd, WM_KEYDOWN, vk_code, lparam_down)
    time.sleep(max(0.01, hold_seconds))
    _USER32.PostMessageW(hwnd, WM_KEYUP, vk_code, lparam_up)


@dataclass(frozen=True)
class MerchantEvent:
    merchant: str
    detected_at: datetime
    source: str
    log_file: str

    @property
    def key(self) -> str:
        return f"{self.merchant}|{self.detected_at.isoformat()}|{self.source[:90]}|{self.log_file}"


@dataclass(frozen=True)
class FastFlagResult:
    target_name: str
    path: str
    status: str
    detail: str


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    status: str  # PASS, WARN, FAIL
    detail: str


@dataclass(frozen=True)
class PresenceEvent:
    biome: Optional[str]
    aura: Optional[str]
    detected_at: datetime
    source: str
    log_file: str

    @property
    def key(self) -> str:
        return f"{self.detected_at.isoformat()}|{self.biome}|{self.aura}|{self.source}|{self.log_file}"


@dataclass(frozen=True)
class RuntimeEvent:
    kind: str
    detected_at: datetime
    detail: str
    log_file: str
    place_id: Optional[str] = None
    game_id: Optional[str] = None
    endpoint: Optional[str] = None
    server_id: Optional[str] = None
    disconnect_reason: Optional[str] = None

    @property
    def key(self) -> str:
        return (
            f"{self.kind}|{self.detected_at.isoformat()}|{self.place_id}|{self.game_id}|"
            f"{self.endpoint}|{self.server_id}|{self.disconnect_reason}|{self.log_file}"
        )


class ViGEmAntiAfk:
    def __init__(self) -> None:
        self.running = False
        self.last_error: Optional[str] = None
        self.last_tick_utc: Optional[datetime] = None
        self.tick_count = 0
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._interval_lock = threading.Lock()
        self.interval_seconds = ANTI_AFK_DEFAULT_INTERVAL_SECONDS
        self.mode_label = "None"

    def start(self, interval_seconds: Optional[float] = None) -> tuple[bool, str]:
        if self.running:
            return True, "Anti-AFK is already running."
        has_window_backend = _USER32 is not None
        has_vigem_backend = vg is not None
        if not has_window_backend and not has_vigem_backend:
            return False, "No anti-AFK backend available on this system."

        if interval_seconds is not None:
            self.set_interval_seconds(interval_seconds)

        self.last_error = None
        self._stop_event.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run_loop, name="vigem-anti-afk", daemon=True)
        self._thread.start()
        if has_window_backend and has_vigem_backend:
            self.mode_label = "no-focus + ViGEmBus"
        elif has_window_backend:
            self.mode_label = "no-focus"
        else:
            self.mode_label = "ViGEmBus"
        return True, f"Anti-AFK started ({self.mode_label})."

    def set_interval_seconds(self, seconds: float) -> None:
        with self._interval_lock:
            self.interval_seconds = max(0.1, float(seconds))

    def get_interval_seconds(self) -> float:
        with self._interval_lock:
            return float(self.interval_seconds)

    def stop(self) -> None:
        self._stop_event.set()
        worker = self._thread
        if worker is not None and worker.is_alive():
            worker.join(timeout=1.5)
        self.running = False

    def _pulse_vigem(self, gamepad: "vg.VX360Gamepad") -> None:
        gamepad.press_button(button=vg.XUSB_BUTTON.XUSB_GAMEPAD_A)
        gamepad.update()
        time.sleep(ANTI_AFK_HOLD_SECONDS)
        gamepad.release_button(button=vg.XUSB_BUTTON.XUSB_GAMEPAD_A)
        gamepad.update()

    def _pulse_window_messages(self) -> bool:
        targets = _list_roblox_target_windows()
        if not targets:
            return False

        for hwnd in targets:
            _post_window_key(hwnd, VK_SPACE, hold_seconds=0.06)
        return True

    def _pulse(self, gamepad: Optional["vg.VX360Gamepad"]) -> bool:
        did_any = False

        if self._pulse_window_messages():
            did_any = True

        if gamepad is not None:
            self._pulse_vigem(gamepad)
            did_any = True

        if did_any:
            self.tick_count += 1
            self.last_tick_utc = datetime.now(tz=timezone.utc)
        return did_any

    def _run_loop(self) -> None:
        gamepad: Optional["vg.VX360Gamepad"] = None
        no_backend_hits = 0
        try:
            if vg is not None:
                try:
                    gamepad = vg.VX360Gamepad()
                except Exception as exc:
                    self.last_error = f"ViGEm init failed, using no-focus only: {exc}"
            # First tick immediately so idle-kick timers are reset quickly.
            if not self._pulse(gamepad):
                no_backend_hits += 1
            while True:
                if self._stop_event.wait(self.get_interval_seconds()):
                    break
                if self._pulse(gamepad):
                    no_backend_hits = 0
                else:
                    no_backend_hits += 1
                    if no_backend_hits >= 3 and gamepad is None:
                        self.last_error = "No Roblox window found for anti-AFK."
                        break
        except Exception as exc:
            self.last_error = str(exc)
        finally:
            if gamepad is not None:
                try:
                    gamepad.reset()
                    gamepad.update()
                except Exception:
                    pass
            self.running = False
            self._stop_event.set()


class MerchantLineParser:
    _TIMESTAMP_PREFIX = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z)")

    _EXPCHAT_PATTERN = re.compile(
        r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z),.*"
        r"\[FLog::Output\]\s+\[ExpChat/mountClientApp\s+\(Debug\)\]\s+-\s+"
        r"Incoming MessageReceived Status: Success Text:\s*(?:<.*?>)?"
        r"\[Merchant\]:\s*(?P<name>[A-Za-z]+)\s+has arrived on the island",
        re.IGNORECASE,
    )

    _MERCHANT_TAG_PATTERN = re.compile(
        r"\[Merchant\]:\s*(?P<name>Mari|Jester)\s+has arrived on the island",
        re.IGNORECASE,
    )

    _MERCHANT_NPC_PATTERN = re.compile(r"\[FLog::Output\]\s+merchant npc", re.IGNORECASE)
    _BLOXSTRAP_RPC_PATTERN = re.compile(
        r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z),.*"
        r"\[FLog::Output\]\s+\[BloxstrapRPC\]\s+(?P<payload>\{.*\})$"
    )
    _JOIN_GAME_PATTERN = re.compile(
        r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z),.*"
        r"!\s+Joining game '(?P<game_id>[^']+)'\s+place\s+(?P<place_id>\d+)\s+at\s+(?P<endpoint>[A-Za-z0-9\.\-:]+)",
        re.IGNORECASE,
    )
    _SERVER_ID_PATTERN = re.compile(
        r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z),.*"
        r"\bserverId:\s*(?P<server_id>[^\s]+)",
        re.IGNORECASE,
    )
    _DISCONNECT_PATTERN = re.compile(
        r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z),.*"
        r"Disconnected from server for reason:\s*(?P<reason>.+)$",
        re.IGNORECASE,
    )
    _PERF_TIMEOUT_PATTERN = re.compile(r"D3D Frame query timed out", re.IGNORECASE)
    _PERF_SLOW_PATTERN = re.compile(r"D3D Frame query much longer than expected", re.IGNORECASE)
    _EQUIPPED_AURA_PATTERN = re.compile(r'Equipped\s+"(?P<aura>[^"]+)"')
    _EQUIPPED_NONE_PATTERN = re.compile(r"Equipped\s+_(?P<aura>[^_]+)_", re.IGNORECASE)

    def parse_line(self, line: str, log_file: str) -> Optional[MerchantEvent]:
        line = line.strip()
        if not line:
            return None

        match = self._EXPCHAT_PATTERN.search(line)
        if match:
            timestamp = self._parse_timestamp(match.group("timestamp"), line)
            merchant = match.group("name").strip().title()
            return MerchantEvent(
                merchant=merchant,
                detected_at=timestamp,
                source="ExpChat message",
                log_file=log_file,
            )

        match = self._MERCHANT_TAG_PATTERN.search(line)
        if match:
            timestamp = self._extract_timestamp(line)
            merchant = match.group("name").strip().title()
            return MerchantEvent(
                merchant=merchant,
                detected_at=timestamp,
                source="Merchant chat tag",
                log_file=log_file,
            )

        if self._MERCHANT_NPC_PATTERN.search(line):
            timestamp = self._extract_timestamp(line)
            return MerchantEvent(
                merchant="Unknown",
                detected_at=timestamp,
                source="merchant npc fallback",
                log_file=log_file,
            )

        return None

    def parse_presence_line(self, line: str, log_file: str) -> Optional[PresenceEvent]:
        line = line.strip()
        if not line:
            return None

        match = self._BLOXSTRAP_RPC_PATTERN.search(line)
        if not match:
            return None

        timestamp = self._parse_timestamp(match.group("timestamp"), line)

        try:
            payload = json.loads(match.group("payload"))
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("command") != "SetRichPresence":
            return None

        data = payload.get("data")
        if not isinstance(data, dict):
            return None

        biome: Optional[str] = None
        aura: Optional[str] = None

        large_image = data.get("largeImage")
        if isinstance(large_image, dict):
            hover = large_image.get("hoverText")
            if isinstance(hover, str) and hover.strip():
                biome = hover.strip().upper()

        state = data.get("state")
        if isinstance(state, str):
            equipped = self._EQUIPPED_AURA_PATTERN.search(state)
            if equipped:
                aura = equipped.group("aura").strip()
            else:
                none_match = self._EQUIPPED_NONE_PATTERN.search(state)
                if none_match:
                    aura = none_match.group("aura").strip()

        if biome is None and aura is None:
            return None

        return PresenceEvent(
            biome=biome,
            aura=aura,
            detected_at=timestamp,
            source="BloxstrapRPC",
            log_file=log_file,
        )

    def parse_runtime_line(self, line: str, log_file: str) -> Optional[RuntimeEvent]:
        line = line.strip()
        if not line:
            return None

        match = self._JOIN_GAME_PATTERN.search(line)
        if match:
            timestamp = self._parse_timestamp(match.group("timestamp"), line)
            game_id = match.group("game_id").strip()
            place_id = match.group("place_id").strip()
            endpoint = match.group("endpoint").strip()
            return RuntimeEvent(
                kind="join",
                detected_at=timestamp,
                detail=f"Joined place {place_id} at {endpoint}",
                log_file=log_file,
                place_id=place_id,
                game_id=game_id,
                endpoint=endpoint,
            )

        match = self._SERVER_ID_PATTERN.search(line)
        if match:
            timestamp = self._parse_timestamp(match.group("timestamp"), line)
            server_id = match.group("server_id").strip()
            return RuntimeEvent(
                kind="server_id",
                detected_at=timestamp,
                detail=server_id,
                log_file=log_file,
                server_id=server_id,
            )

        match = self._DISCONNECT_PATTERN.search(line)
        if match:
            timestamp = self._parse_timestamp(match.group("timestamp"), line)
            reason = match.group("reason").strip()
            return RuntimeEvent(
                kind="disconnect",
                detected_at=timestamp,
                detail=reason,
                log_file=log_file,
                disconnect_reason=reason,
            )

        if self._PERF_TIMEOUT_PATTERN.search(line):
            return RuntimeEvent(
                kind="perf_timeout",
                detected_at=self._extract_timestamp(line),
                detail="D3D frame query timeout",
                log_file=log_file,
            )

        if self._PERF_SLOW_PATTERN.search(line):
            return RuntimeEvent(
                kind="perf_slow",
                detected_at=self._extract_timestamp(line),
                detail="D3D frame query delayed",
                log_file=log_file,
            )

        return None

    def _extract_timestamp(self, line: str) -> datetime:
        match = self._TIMESTAMP_PREFIX.match(line)
        if match:
            return self._parse_timestamp(match.group("ts"), line)
        return datetime.now(tz=timezone.utc)

    @staticmethod
    def _parse_timestamp(raw_ts: str, fallback_line: str) -> datetime:
        try:
            return datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            # Should not happen for Roblox log format, but avoid crashing on malformed lines.
            _ = fallback_line
            return datetime.now(tz=timezone.utc)


class RobloxLogFollower:
    def __init__(
        self,
        log_dirs: Iterable[Path],
        parser: MerchantLineParser,
        *,
        start_from_end: bool = True,
    ) -> None:
        self.log_dirs = [Path(p) for p in log_dirs]
        self.parser = parser
        self.start_from_end = start_from_end

        self.current_file: Optional[Path] = None
        self.current_offset = 0
        self._carryover = ""
        self._seen: dict[str, float] = {}
        self._seen_presence: dict[str, float] = {}
        self._seen_runtime: dict[str, float] = {}

    def poll(self) -> tuple[List[MerchantEvent], List[PresenceEvent], List[RuntimeEvent]]:
        active = self._choose_active_log_file()
        if active is None:
            return [], [], []

        if self.current_file != active:
            self.current_file = active
            self._carryover = ""
            try:
                if self.start_from_end:
                    self.current_offset = active.stat().st_size
                else:
                    self.current_offset = 0
            except OSError:
                self.current_offset = 0

        try:
            size_now = active.stat().st_size
        except OSError:
            return [], [], []

        if size_now < self.current_offset:
            self.current_offset = 0

        try:
            with active.open("rb") as handle:
                handle.seek(self.current_offset)
                chunk = handle.read()
                self.current_offset = handle.tell()
        except OSError:
            return [], [], []

        if not chunk:
            self._prune_seen_cache()
            return [], [], []

        text = self._carryover + chunk.decode("utf-8", errors="ignore")
        raw_lines = text.splitlines(keepends=True)

        if raw_lines and not raw_lines[-1].endswith(("\n", "\r")):
            self._carryover = raw_lines.pop()
        else:
            self._carryover = ""

        events: List[MerchantEvent] = []
        presence_updates: List[PresenceEvent] = []
        runtime_updates: List[RuntimeEvent] = []
        for raw in raw_lines:
            line = raw.rstrip("\r\n")
            parsed = self.parser.parse_line(line, str(active))
            if not parsed:
                pass
            else:
                if parsed.key not in self._seen:
                    self._seen[parsed.key] = time.time()
                    events.append(parsed)

            runtime = self.parser.parse_runtime_line(line, str(active))
            if runtime and runtime.key not in self._seen_runtime:
                self._seen_runtime[runtime.key] = time.time()
                runtime_updates.append(runtime)

            presence = self.parser.parse_presence_line(line, str(active))
            if not presence:
                continue
            if presence.key in self._seen_presence:
                continue
            self._seen_presence[presence.key] = time.time()
            presence_updates.append(presence)

        self._prune_seen_cache()
        return events, presence_updates, runtime_updates

    def _choose_active_log_file(self) -> Optional[Path]:
        return find_most_recent_log_file(self.log_dirs)

    def _prune_seen_cache(self) -> None:
        now = time.time()
        expiry_seconds = 60 * 20
        stale = [key for key, seen_at in self._seen.items() if (now - seen_at) > expiry_seconds]
        for key in stale:
            self._seen.pop(key, None)

        stale_presence = [key for key, seen_at in self._seen_presence.items() if (now - seen_at) > expiry_seconds]
        for key in stale_presence:
            self._seen_presence.pop(key, None)

        stale_runtime = [key for key, seen_at in self._seen_runtime.items() if (now - seen_at) > expiry_seconds]
        for key in stale_runtime:
            self._seen_runtime.pop(key, None)


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def find_most_recent_log_file(log_dirs: Iterable[Path]) -> Optional[Path]:
    player_candidates: List[Path] = []
    fallback_candidates: List[Path] = []

    for directory in log_dirs:
        path = Path(directory)
        if not path.exists() or not path.is_dir():
            continue

        player_candidates.extend(path.glob("*_Player_*.log"))
        # Fallback if no player logs are found (rare edge cases).
        fallback_candidates.extend(path.glob("*.log"))

    if player_candidates:
        return max(player_candidates, key=_safe_mtime)
    if fallback_candidates:
        return max(fallback_candidates, key=_safe_mtime)
    return None


def _dedupe_targets(targets: List[tuple[str, Path]]) -> List[tuple[str, Path]]:
    seen: set[str] = set()
    deduped: List[tuple[str, Path]] = []
    for label, path in targets:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append((label, path))
    return deduped


def discover_fastflag_targets() -> List[tuple[str, Path]]:
    local_appdata = Path(os.path.expandvars(r"%LOCALAPPDATA%"))
    roaming_appdata = Path(os.path.expandvars(r"%APPDATA%"))

    launcher_roots = [
        ("Bloxstrap", local_appdata / "Bloxstrap"),
        ("Bloxstrap", roaming_appdata / "Bloxstrap"),
        ("Fishstrap", local_appdata / "Fishstrap"),
        ("Fishstrap", roaming_appdata / "Fishstrap"),
    ]

    targets: List[tuple[str, Path]] = []
    for launcher_name, root in launcher_roots:
        if not root.exists():
            continue
        path = root / "Modifications" / "ClientSettings" / "ClientAppSettings.json"
        targets.append((f"{launcher_name} ClientSettings", path))

    versions_dir = local_appdata / "Roblox" / "Versions"
    if versions_dir.exists() and versions_dir.is_dir():
        try:
            version_dirs = [entry for entry in versions_dir.iterdir() if entry.is_dir()]
        except OSError:
            version_dirs = []

        if version_dirs:
            newest_version = max(version_dirs, key=_safe_mtime)
            fallback_path = newest_version / "ClientSettings" / "ClientAppSettings.json"
            targets.append(("Roblox Player fallback (current version)", fallback_path))

    return _dedupe_targets(targets)


def write_fastflags(path: Path, flags: dict[str, str]) -> tuple[bool, bool, str]:
    parent = path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, False, f"Failed to create directory: {exc}"

    payload: dict[str, object]
    if path.exists():
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            return False, False, f"Failed to read existing file: {exc}"

        if content.strip():
            try:
                loaded = json.loads(content)
            except json.JSONDecodeError as exc:
                return False, False, f"Invalid JSON in existing file: {exc}"
            if not isinstance(loaded, dict):
                return False, False, "Existing JSON root is not an object."
            payload = loaded
        else:
            payload = {}
    else:
        payload = {}

    changed = False
    for key, value in flags.items():
        existing = payload.get(key)
        if existing != value:
            payload[key] = value
            changed = True

    if not changed:
        return True, False, "Already configured."

    try:
        path.write_text(json.dumps(payload, indent=4, ensure_ascii=True) + "\n", encoding="utf-8")
    except OSError as exc:
        return False, False, f"Failed to write JSON: {exc}"

    return True, True, "Updated."


def apply_fastflags() -> List[FastFlagResult]:
    targets = discover_fastflag_targets()
    if not targets:
        return [
            FastFlagResult(
                target_name="None",
                path="-",
                status="missing",
                detail=(
                    "No supported launcher/config paths were found. Install/open Roblox via "
                    "Bloxstrap/Fishstrap or run Roblox Player once, then try again."
                ),
            )
        ]

    results: List[FastFlagResult] = []
    for label, target_path in targets:
        success, changed, detail = write_fastflags(target_path, REQUIRED_FASTFLAGS)
        if success and changed:
            status = "updated"
        elif success:
            status = "ok"
        else:
            status = "error"

        results.append(
            FastFlagResult(
                target_name=label,
                path=str(target_path),
                status=status,
                detail=detail,
            )
        )

    return results


def get_running_process_names() -> set[str]:
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return set()

    names: set[str] = set()
    if not result.stdout:
        return names

    reader = csv.reader(io.StringIO(result.stdout))
    for row in reader:
        if not row:
            continue
        proc = row[0].strip().lower()
        if proc and not proc.startswith("info:"):
            names.add(proc)
    return names


def choose_latest_player_log(log_dirs: Iterable[Path]) -> Optional[Path]:
    return find_most_recent_log_file(log_dirs)


def read_log_tail_lines(path: Path, max_lines: int = 12000) -> List[str]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    if len(lines) <= max_lines:
        return lines
    return lines[-max_lines:]


def _format_age(seconds: float) -> str:
    value = int(max(0, seconds))
    if value < 60:
        return f"{value}s"
    mins, sec = divmod(value, 60)
    if mins < 60:
        return f"{mins}m {sec}s"
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m"


def default_biome_counts() -> dict[str, int]:
    return {biome: 0 for biome in ALL_TRACKED_BIOMES}


def evaluate_tracker_readiness(log_dirs: Iterable[Path]) -> List[ReadinessCheck]:
    checks: List[ReadinessCheck] = []

    running = get_running_process_names()
    player_running = "robloxplayerbeta.exe" in running
    ms_store_running = "windows10universal.exe" in running

    if player_running or ms_store_running:
        running_names = []
        if player_running:
            running_names.append("RobloxPlayerBeta.exe")
        if ms_store_running:
            running_names.append("Windows10Universal.exe")
        checks.append(
            ReadinessCheck(
                name="Roblox process",
                status="PASS",
                detail=f"Detected: {', '.join(running_names)}",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                name="Roblox process",
                status="FAIL",
                detail="No Roblox process detected. Launch Roblox first.",
            )
        )

    ff_targets = discover_fastflag_targets()
    if not ff_targets:
        checks.append(
            ReadinessCheck(
                name="FastFlags",
                status="FAIL",
                detail="No launcher/client settings path found for FastFlags.",
            )
        )
    else:
        configured_paths: List[str] = []
        parse_errors = 0
        for label, path in ff_targets:
            if not path.exists():
                continue
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                parse_errors += 1
                continue
            if not isinstance(loaded, dict):
                parse_errors += 1
                continue
            level = loaded.get("FStringDebugLuaLogLevel")
            pattern = loaded.get("FStringDebugLuaLogPattern")
            if level == REQUIRED_FASTFLAGS["FStringDebugLuaLogLevel"] and pattern == REQUIRED_FASTFLAGS["FStringDebugLuaLogPattern"]:
                configured_paths.append(label)

        if configured_paths:
            detail = f"Configured in: {', '.join(configured_paths)}"
            if parse_errors:
                detail += f" (plus {parse_errors} unreadable file(s))."
            checks.append(ReadinessCheck(name="FastFlags", status="PASS", detail=detail))
        else:
            checks.append(
                ReadinessCheck(
                    name="FastFlags",
                    status="FAIL",
                    detail="Required FastFlags not found in readable settings files.",
                )
            )

    latest_log = choose_latest_player_log(log_dirs)
    if latest_log is None:
        checks.append(
            ReadinessCheck(
                name="Player log",
                status="FAIL",
                detail="No Player log file found in configured log directories.",
            )
        )
        return checks

    checks.append(
        ReadinessCheck(
            name="Player log",
            status="PASS",
            detail=f"Using latest Player log: {latest_log}",
        )
    )

    try:
        age_seconds = time.time() - latest_log.stat().st_mtime
    except OSError:
        age_seconds = 999999

    if age_seconds <= 180:
        checks.append(
            ReadinessCheck(
                name="Log freshness",
                status="PASS",
                detail=f"Latest Player log updated {_format_age(age_seconds)} ago.",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                name="Log freshness",
                status="WARN",
                detail=f"Latest Player log is stale ({_format_age(age_seconds)} old). Rejoin game if needed.",
            )
        )

    lines = read_log_tail_lines(latest_log)
    lower_lines = [line.lower() for line in lines]

    in_sols = any(
        f"launching experience at {SOLS_RNG_PLACE_ID}" in line
        or f"place {SOLS_RNG_PLACE_ID}" in line
        or f"placeid:{SOLS_RNG_PLACE_ID}" in line
        for line in lower_lines
    )
    if in_sols:
        checks.append(
            ReadinessCheck(
                name="Sol's RNG session",
                status="PASS",
                detail=f"Detected Sol's RNG place id {SOLS_RNG_PLACE_ID} in latest Player log.",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                name="Sol's RNG session",
                status="WARN",
                detail=f"No Sol's RNG place id ({SOLS_RNG_PLACE_ID}) found in latest Player log.",
            )
        )

    expchat_debug_seen = any("[expchat/mountclientapp (debug)]" in line for line in lower_lines)
    if expchat_debug_seen:
        checks.append(
            ReadinessCheck(
                name="ExpChat debug output",
                status="PASS",
                detail="ExpChat debug lines are present in the active Player log.",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                name="ExpChat debug output",
                status="WARN",
                detail="No ExpChat debug message lines seen yet. Wait for chat activity.",
            )
        )

    return checks


class SolsRngTrackerApp:
    def __init__(self, root: tk.Tk, log_dirs: List[Path]) -> None:
        self.root = root
        self.root.title("Sol's RNG Tracker (Log-Based)")
        self.root.geometry("1120x760")
        self.root.configure(bg=UI_DARK_BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.parser = MerchantLineParser()
        self.log_dirs = log_dirs
        self.follower: Optional[RobloxLogFollower] = None
        self.running = False

        self.status_var = tk.StringVar(value="Idle")
        self.active_file_var = tk.StringVar(value="-")
        self.last_event_var = tk.StringVar(value="None")
        self.path_var = tk.StringVar(value="; ".join(str(p) for p in log_dirs))
        self.start_from_end_var = tk.BooleanVar(value=True)
        self.current_biome_var = tk.StringVar(value="Unknown")
        self.current_aura_var = tk.StringVar(value="Unknown")
        self.session_state_var = tk.StringVar(value="Unknown")
        self.session_duration_var = tk.StringVar(value="0s")
        self.server_id_var = tk.StringVar(value="-")
        self.endpoint_var = tk.StringVar(value="-")
        self.game_id_var = tk.StringVar(value="-")
        self.disconnect_var = tk.StringVar(value="None")
        self.perf_var = tk.StringVar(value="0 slow / 0 timeout")
        self.aura_history_var = tk.StringVar(value="No aura history yet")
        self.anti_afk_var = tk.StringVar(value="Off")
        self.anti_afk_interval_input_var = tk.StringVar(value=f"{ANTI_AFK_DEFAULT_INTERVAL_SECONDS:g}")

        self.current_biome_name: Optional[str] = None
        self._last_counted_biome: Optional[str] = None
        self.biome_counts: dict[str, int] = default_biome_counts()
        self._seen_presence_keys: set[str] = set()
        self._seen_runtime_keys: set[str] = set()
        self._glitch_tick = 0
        self.glitched_count_name_label: Optional[tk.Label] = None
        self.current_aura_name: Optional[str] = None
        self._last_aura_change_at: Optional[datetime] = None
        self.aura_counts: dict[str, int] = {}
        self.aura_total_seconds: dict[str, float] = {}
        self.session_started_at: Optional[datetime] = None
        self.session_active = False
        self.current_server_id: Optional[str] = None
        self.current_endpoint: Optional[str] = None
        self.current_game_id: Optional[str] = None
        self.last_disconnect_reason: Optional[str] = None
        self.perf_slow_count = 0
        self.perf_timeout_count = 0
        self.anti_afk = ViGEmAntiAfk()
        self._anti_afk_error_seen: Optional[str] = None

        self._configure_dark_theme()
        self._build_ui()
        self.root.after(GLITCH_ANIMATION_MS, self._animate_glitch_text)
        self.follower = RobloxLogFollower(self.log_dirs, self.parser, start_from_end=True)
        self._bootstrap_tracker_from_latest_log()
        self._poll_once()

    def _configure_dark_theme(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            ".",
            background=UI_DARK_BG,
            foreground=UI_DARK_TEXT,
            fieldbackground=UI_DARK_SURFACE,
        )
        style.configure("TFrame", background=UI_DARK_BG)
        style.configure("TLabel", background=UI_DARK_BG, foreground=UI_DARK_TEXT)
        style.configure(
            "TButton",
            background=UI_DARK_SURFACE,
            foreground=UI_DARK_TEXT,
            bordercolor=UI_DARK_SURFACE_ALT,
            lightcolor=UI_DARK_SURFACE,
            darkcolor=UI_DARK_SURFACE,
            focusthickness=1,
            focuscolor=UI_DARK_ACCENT,
        )
        style.map(
            "TButton",
            background=[("active", UI_DARK_SURFACE_ALT), ("pressed", UI_DARK_SURFACE_ALT)],
            foreground=[("disabled", UI_DARK_MUTED)],
        )

        style.configure(
            "TCheckbutton",
            background=UI_DARK_BG,
            foreground=UI_DARK_TEXT,
            indicatorbackground=UI_DARK_SURFACE,
            indicatorforeground=UI_DARK_TEXT,
        )
        style.map(
            "TCheckbutton",
            background=[("active", UI_DARK_BG)],
            foreground=[("active", UI_DARK_TEXT)],
        )

        style.configure(
            "TEntry",
            fieldbackground=UI_DARK_SURFACE,
            foreground=UI_DARK_TEXT,
            bordercolor=UI_DARK_SURFACE_ALT,
            insertcolor=UI_DARK_TEXT,
        )

        style.configure(
            "Treeview",
            background=UI_DARK_SURFACE,
            fieldbackground=UI_DARK_SURFACE,
            foreground=UI_DARK_TEXT,
            bordercolor=UI_DARK_SURFACE_ALT,
            rowheight=24,
        )
        style.map("Treeview", background=[("selected", UI_DARK_ACCENT)], foreground=[("selected", "#FFFFFF")])
        style.configure(
            "Treeview.Heading",
            background=UI_DARK_SURFACE_ALT,
            foreground=UI_DARK_TEXT,
            bordercolor=UI_DARK_SURFACE_ALT,
        )
        style.map("Treeview.Heading", background=[("active", "#31405A")], foreground=[("active", UI_DARK_TEXT)])

    def _build_ui(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        top = ttk.Frame(root, padding=10)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)
        top.columnconfigure(5, weight=1)

        ttk.Label(top, text="Status:", width=10).grid(row=0, column=0, sticky="w")
        ttk.Label(top, textvariable=self.status_var).grid(row=0, column=1, sticky="w")
        ttk.Label(top, text="Biome:", width=8).grid(row=0, column=2, sticky="w", padx=(10, 0))
        self.biome_value_label = tk.Label(
            top,
            textvariable=self.current_biome_var,
            fg="#D8DEE9",
            bg=UI_DARK_BG,
            font=UI_FONT_BOLD,
            width=12,
            anchor="w",
        )
        self.biome_value_label.grid(row=0, column=3, sticky="w")
        ttk.Label(top, text="Aura:", width=6).grid(row=0, column=4, sticky="w", padx=(10, 0))
        self.aura_value_label = tk.Label(
            top, textvariable=self.current_aura_var, fg="#D8DEE9", bg=UI_DARK_BG, font=UI_FONT_BOLD
        )
        self.aura_value_label.grid(row=0, column=5, sticky="w")

        ttk.Label(top, text="Session:", width=10).grid(row=1, column=0, sticky="w")
        ttk.Label(top, textvariable=self.session_state_var).grid(row=1, column=1, sticky="w")
        ttk.Label(top, text="Uptime:", width=8).grid(row=1, column=2, sticky="w", padx=(10, 0))
        ttk.Label(top, textvariable=self.session_duration_var).grid(row=1, column=3, sticky="w")
        ttk.Label(top, text="Perf:", width=6).grid(row=1, column=4, sticky="w", padx=(10, 0))
        ttk.Label(top, textvariable=self.perf_var).grid(row=1, column=5, sticky="w")

        ttk.Label(top, text="Server ID:", width=10).grid(row=2, column=0, sticky="w")
        ttk.Label(top, textvariable=self.server_id_var).grid(row=2, column=1, sticky="w")
        ttk.Label(top, text="Endpoint:", width=8).grid(row=2, column=2, sticky="w", padx=(10, 0))
        ttk.Label(top, textvariable=self.endpoint_var).grid(row=2, column=3, sticky="w")
        ttk.Label(top, text="Game ID:", width=6).grid(row=2, column=4, sticky="w", padx=(10, 0))
        ttk.Label(top, textvariable=self.game_id_var).grid(row=2, column=5, sticky="w")

        ttk.Label(top, text="Log dirs:", width=10).grid(row=3, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.path_var).grid(row=3, column=1, columnspan=4, sticky="ew", padx=(0, 8))
        ttk.Button(top, text="Apply Paths", command=self.apply_paths).grid(row=3, column=5, sticky="ew")

        ttk.Label(top, text="Active log:", width=10).grid(row=4, column=0, sticky="w")
        ttk.Label(top, textvariable=self.active_file_var).grid(row=4, column=1, columnspan=5, sticky="w")

        ttk.Label(top, text="Merchant:", width=10).grid(row=5, column=0, sticky="w")
        ttk.Label(top, textvariable=self.last_event_var).grid(row=5, column=1, columnspan=5, sticky="w")

        ttk.Label(top, text="Disconnect:", width=10).grid(row=6, column=0, sticky="w")
        ttk.Label(top, textvariable=self.disconnect_var).grid(row=6, column=1, columnspan=5, sticky="w")

        ttk.Label(top, text="Biome counts:").grid(row=7, column=0, sticky="nw")
        self.biome_counts_container = tk.Frame(
            top,
            bg=UI_DARK_BG,
        )
        self.biome_counts_container.grid(row=7, column=1, columnspan=5, sticky="ew")

        ttk.Label(top, text="Aura stats:", width=10).grid(row=8, column=0, sticky="nw", pady=(3, 0))
        self.aura_history_label = tk.Label(
            top,
            textvariable=self.aura_history_var,
            fg=UI_DARK_TEXT,
            bg=UI_DARK_BG,
            font=UI_FONT,
            justify="left",
            anchor="w",
            wraplength=880,
        )
        self.aura_history_label.grid(row=8, column=1, columnspan=5, sticky="ew", pady=(3, 0))

        controls = ttk.Frame(top)
        controls.grid(row=9, column=0, columnspan=6, sticky="ew", pady=(8, 0))

        ttk.Button(controls, text="Start", command=self.start).pack(side="left")
        ttk.Button(controls, text="Stop", command=self.stop).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Scan Last Log", command=self.scan_last_log).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Setup FastFlags", command=self.setup_fastflags).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Check Ready", command=self.check_ready).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Anti-AFK On", command=self.start_anti_afk).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Anti-AFK Off", command=self.stop_anti_afk).pack(side="left", padx=(6, 0))
        ttk.Label(controls, text="AFK sec:").pack(side="left", padx=(10, 2))
        ttk.Entry(controls, textvariable=self.anti_afk_interval_input_var, width=8).pack(side="left")
        ttk.Button(controls, text="Apply AFK Time", command=self.apply_anti_afk_interval).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Open Logs Folder", command=self.open_logs_folder).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Clear", command=self.clear_events).pack(side="left", padx=(6, 0))

        ttk.Checkbutton(
            controls,
            text="Ignore historic lines when starting",
            variable=self.start_from_end_var,
        ).pack(side="left", padx=(12, 0))

        ttk.Label(top, text="Anti-AFK:", width=10).grid(row=10, column=0, sticky="w", pady=(4, 0))
        ttk.Label(top, textvariable=self.anti_afk_var).grid(row=10, column=1, columnspan=5, sticky="w", pady=(4, 0))

        table_wrap = ttk.Frame(root, padding=(10, 0, 10, 10))
        table_wrap.grid(row=1, column=0, sticky="nsew")
        table_wrap.columnconfigure(0, weight=1)
        table_wrap.rowconfigure(0, weight=1)

        self.table = ttk.Treeview(
            table_wrap,
            columns=("time", "merchant", "source", "file"),
            show="headings",
            height=20,
        )
        self.table.heading("time", text="Detected (UTC)")
        self.table.heading("merchant", text="Merchant")
        self.table.heading("source", text="Source")
        self.table.heading("file", text="Log File")

        self.table.column("time", width=180, anchor="w")
        self.table.column("merchant", width=120, anchor="w")
        self.table.column("source", width=180, anchor="w")
        self.table.column("file", width=460, anchor="w")

        y_scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=y_scroll.set)

        self.table.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")

        footer = ttk.Label(
            root,
            padding=(10, 0, 10, 10),
            text=(
                "Tip: This tracker uses Roblox Player logs. Keep FastFlags enabled in Bloxstrap/Fishstrap."
            ),
        )
        footer.grid(row=2, column=0, sticky="w")

    def apply_paths(self) -> None:
        raw = self.path_var.get().strip()
        if not raw:
            messagebox.showerror("Invalid path", "Please enter one or more log paths.")
            return

        parsed = [Path(piece.strip()) for piece in raw.split(";") if piece.strip()]
        if not parsed:
            messagebox.showerror("Invalid path", "No valid paths found.")
            return

        self.log_dirs = parsed
        # Reset follower when log path configuration changes.
        self.follower = RobloxLogFollower(self.log_dirs, self.parser, start_from_end=True)
        self._bootstrap_tracker_from_latest_log()
        self.status_var.set("Paths updated")

    def start(self) -> None:
        if self.running:
            return

        # Recreate follower so merchant detection start policy is respected.
        self.follower = RobloxLogFollower(
            self.log_dirs,
            self.parser,
            start_from_end=self.start_from_end_var.get(),
        )
        self.running = True
        self.status_var.set("Tracking")

    def stop(self) -> None:
        self.running = False
        self.status_var.set("Stopped")

    def _parse_anti_afk_interval(self) -> Optional[float]:
        raw = self.anti_afk_interval_input_var.get().strip()
        if not raw:
            messagebox.showerror("Invalid Anti-AFK time", "Enter interval seconds (example: 55 or 27.5).")
            return None
        try:
            value = float(raw)
        except ValueError:
            messagebox.showerror("Invalid Anti-AFK time", f"Not a number: {raw!r}")
            return None
        if value <= 0:
            messagebox.showerror("Invalid Anti-AFK time", "Interval must be greater than 0 seconds.")
            return None
        return value

    def start_anti_afk(self) -> None:
        interval_seconds = self._parse_anti_afk_interval()
        if interval_seconds is None:
            return
        ok, detail = self.anti_afk.start(interval_seconds=interval_seconds)
        self._refresh_anti_afk_status()
        if not ok:
            self.status_var.set("Anti-AFK unavailable")
            messagebox.showerror(
                "Anti-AFK unavailable",
                (
                    f"{detail}\n\n"
                    "No-focus anti-AFK requires Windows window-message backend.\n"
                    "ViGEmBus is optional but improves compatibility."
                ),
            )
            return
        self.status_var.set("Anti-AFK running")

    def apply_anti_afk_interval(self) -> None:
        interval_seconds = self._parse_anti_afk_interval()
        if interval_seconds is None:
            return
        self.anti_afk.set_interval_seconds(interval_seconds)
        self._refresh_anti_afk_status()
        if self.anti_afk.running:
            self.status_var.set(f"Anti-AFK interval set to {interval_seconds:g}s")
        else:
            self.status_var.set(f"Saved Anti-AFK interval: {interval_seconds:g}s")

    def stop_anti_afk(self) -> None:
        self.anti_afk.stop()
        self._refresh_anti_afk_status()
        self.status_var.set("Anti-AFK stopped")

    def _refresh_anti_afk_status(self) -> None:
        now = datetime.now(tz=timezone.utc)
        interval_display = f"{self.anti_afk.get_interval_seconds():g}s"
        if self.anti_afk.running:
            last_tick = self.anti_afk.last_tick_utc
            mode = self.anti_afk.mode_label
            if last_tick is None:
                self.anti_afk_var.set(
                    f"Running {mode} every {interval_display} (tick {self.anti_afk.tick_count})"
                )
            else:
                age = _format_age((now - last_tick).total_seconds())
                self.anti_afk_var.set(
                    f"Running {mode} every {interval_display} (tick {self.anti_afk.tick_count}, last {age} ago)"
                )
            return

        if self.anti_afk.last_error:
            self.anti_afk_var.set(f"Error ({interval_display}): {self.anti_afk.last_error}")
            if self.anti_afk.last_error != self._anti_afk_error_seen:
                self._anti_afk_error_seen = self.anti_afk.last_error
                messagebox.showwarning(
                    "Anti-AFK stopped with error",
                    f"Anti-AFK stopped due to an input error:\n{self.anti_afk.last_error}",
                )
            return

        self.anti_afk_var.set(f"Off (configured: {interval_display})")

    def _on_close(self) -> None:
        try:
            self.anti_afk.stop()
        finally:
            self.root.destroy()

    def _poll_once(self) -> None:
        if self.follower is None:
            self.follower = RobloxLogFollower(self.log_dirs, self.parser, start_from_end=True)

        events, presence_updates, runtime_updates = self.follower.poll()

        if self.follower.current_file is not None:
            self.active_file_var.set(str(self.follower.current_file))
        else:
            self.active_file_var.set("No log file detected yet")

        if self.running:
            for event in events:
                self._append_event(event)
        for presence in presence_updates:
            self._apply_presence_update(presence)
        for runtime in runtime_updates:
            self._apply_runtime_update(runtime)
        self._refresh_live_tracker_text()
        self._refresh_anti_afk_status()

        self.root.after(900, self._poll_once)

    def _bootstrap_tracker_from_latest_log(self, max_lines: int = 50000) -> None:
        self.current_biome_name = None
        self._last_counted_biome = None
        self.biome_counts = default_biome_counts()
        self._seen_presence_keys.clear()
        self._seen_runtime_keys.clear()
        self.current_biome_var.set("Unknown")
        self.current_aura_var.set("Unknown")
        self.current_aura_name = None
        self._last_aura_change_at = None
        self.aura_counts.clear()
        self.aura_total_seconds.clear()
        self.session_started_at = None
        self.session_active = False
        self.current_server_id = None
        self.current_endpoint = None
        self.current_game_id = None
        self.last_disconnect_reason = None
        self.perf_slow_count = 0
        self.perf_timeout_count = 0
        self._refresh_biome_counts_text()
        self._refresh_live_tracker_text()
        self._refresh_anti_afk_status()

        active = choose_latest_player_log(self.log_dirs)
        if active is None:
            self.active_file_var.set("No log file detected yet")
            return

        self.active_file_var.set(str(active))
        presence_updates = scan_presence_in_log(active, self.parser, max_lines=max_lines)
        runtime_updates = scan_runtime_in_log(active, self.parser, max_lines=max_lines)
        for item in presence_updates:
            self._apply_presence_update(item)
        for item in runtime_updates:
            self._apply_runtime_update(item)
        self._refresh_live_tracker_text()

    def _append_event(self, event: MerchantEvent) -> None:
        stamp = event.detected_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.table.insert("", "end", values=(stamp, event.merchant, event.source, event.log_file))
        if len(self.table.get_children()) > 500:
            oldest = self.table.get_children()[0]
            self.table.delete(oldest)

        self.table.yview_moveto(1.0)
        self.last_event_var.set(f"{stamp} UTC - {event.merchant} ({event.source})")

        if winsound is not None:
            try:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except Exception:
                pass

    def _apply_presence_update(self, event: PresenceEvent) -> None:
        if event.key in self._seen_presence_keys:
            return
        self._seen_presence_keys.add(event.key)

        if event.aura:
            aura = event.aura.strip()
            if aura:
                self._apply_aura_update(aura, event.detected_at)

        if event.biome:
            biome = event.biome.strip().upper()
            if biome:
                if biome in IGNORED_BIOMES:
                    return
                if biome not in self.biome_counts:
                    self.biome_counts[biome] = 0
                self.current_biome_name = biome
                self._render_biome_label()
                if self._last_counted_biome != biome:
                    self.biome_counts[biome] = self.biome_counts.get(biome, 0) + 1
                    self._last_counted_biome = biome
                    self._refresh_biome_counts_text()

    def _apply_aura_update(self, aura: str, detected_at: datetime) -> None:
        cleaned = aura.strip()
        if not cleaned:
            return

        self.current_aura_var.set(cleaned)
        if self.current_aura_name is None:
            self.current_aura_name = cleaned
            self._last_aura_change_at = detected_at
            self.aura_counts[cleaned] = self.aura_counts.get(cleaned, 0) + 1
            return

        if cleaned == self.current_aura_name:
            if self._last_aura_change_at is None:
                self._last_aura_change_at = detected_at
            return

        if self._last_aura_change_at is not None:
            elapsed = max(0.0, (detected_at - self._last_aura_change_at).total_seconds())
            previous = self.current_aura_name
            self.aura_total_seconds[previous] = self.aura_total_seconds.get(previous, 0.0) + elapsed

        self.current_aura_name = cleaned
        self._last_aura_change_at = detected_at
        self.aura_counts[cleaned] = self.aura_counts.get(cleaned, 0) + 1

    def _apply_runtime_update(self, event: RuntimeEvent) -> None:
        if event.key in self._seen_runtime_keys:
            return
        self._seen_runtime_keys.add(event.key)

        if event.kind == "join":
            self.session_active = True
            self.session_started_at = event.detected_at
            self.current_game_id = event.game_id
            self.current_endpoint = event.endpoint
            self.last_disconnect_reason = None
            return

        if event.kind == "server_id":
            self.current_server_id = event.server_id
            return

        if event.kind == "disconnect":
            self.session_active = False
            self.last_disconnect_reason = event.disconnect_reason or event.detail
            return

        if event.kind == "perf_slow":
            self.perf_slow_count += 1
            return

        if event.kind == "perf_timeout":
            self.perf_timeout_count += 1

    def _refresh_live_tracker_text(self) -> None:
        now = datetime.now(tz=timezone.utc)
        if self.session_active:
            self.session_state_var.set("In Session")
            if self.session_started_at is not None:
                elapsed = (now - self.session_started_at).total_seconds()
                self.session_duration_var.set(_format_age(elapsed))
            else:
                self.session_duration_var.set("0s")
        else:
            self.session_state_var.set("Idle")
            self.session_duration_var.set("0s")

        self.server_id_var.set(self.current_server_id or "-")
        self.endpoint_var.set(self.current_endpoint or "-")
        self.game_id_var.set(self.current_game_id or "-")
        self.disconnect_var.set(self.last_disconnect_reason or "None")
        self.perf_var.set(f"{self.perf_slow_count} slow / {self.perf_timeout_count} timeout")
        self.aura_history_var.set(self._build_aura_history_text(now))

    def _build_aura_history_text(self, now: datetime) -> str:
        if not self.aura_counts and not self.current_aura_name:
            return "No aura history yet"

        totals = {name: seconds for name, seconds in self.aura_total_seconds.items()}
        if self.current_aura_name is not None and self._last_aura_change_at is not None:
            live_elapsed = max(0.0, (now - self._last_aura_change_at).total_seconds())
            totals[self.current_aura_name] = totals.get(self.current_aura_name, 0.0) + live_elapsed

        ranked = sorted(self.aura_counts.keys(), key=lambda key: (-self.aura_counts.get(key, 0), key.lower()))
        parts: List[str] = []
        for name in ranked[:8]:
            count = self.aura_counts.get(name, 0)
            seconds = totals.get(name, 0.0)
            parts.append(f"{name}: {count}x ({_format_age(seconds)})")

        current_name = self.current_aura_name or "Unknown"
        current_duration = "0s"
        if self.current_aura_name is not None and self._last_aura_change_at is not None:
            current_duration = _format_age((now - self._last_aura_change_at).total_seconds())

        summary = " | ".join(parts) if parts else "No aura history yet"
        return f"Current {current_name} ({current_duration}) | {summary}"

    def _render_biome_label(self) -> None:
        biome = self.current_biome_name or "Unknown"
        if biome.upper() == "GLITCHED":
            self.current_biome_var.set(self._glitchify_text("GLITCHED"))
            color = self._glitch_text_color()
        else:
            self.current_biome_var.set(biome)
            color = BIOME_COLOR_MAP.get(biome.upper(), "#D8DEE9")
        self.biome_value_label.configure(fg=color)

    def _glitchify_text(self, source: str) -> str:
        palette = list("#!?@%&*~$+-=/\\|<>[]{}^:;_")
        out_chars = []
        for idx, ch in enumerate(source):
            if ch == " ":
                out_chars.append(ch)
                continue
            seed = (self._glitch_tick * 3 + idx * 7) % 17
            if seed in (2, 5, 9, 13):
                symbol_idx = (self._glitch_tick * 5 + idx * 11) % len(palette)
                out_chars.append(palette[symbol_idx])
            elif seed in (7, 11):
                out_chars.append(str((self._glitch_tick + idx) % 10))
            elif seed == 15:
                out_chars.append(ch.lower())
            else:
                out_chars.append(ch.upper())
        return "".join(out_chars)

    def _glitch_text_color(self) -> str:
        phase = (self._glitch_tick * 7) % 31
        if phase in (0, 1):
            return GLITCH_FLASH_RED
        return BIOME_COLOR_MAP["GLITCHED"]

    def _animate_glitch_text(self) -> None:
        self._glitch_tick += 1
        if (self.current_biome_name or "").upper() == "GLITCHED":
            self._render_biome_label()
        if self.glitched_count_name_label is not None and self.glitched_count_name_label.winfo_exists():
            self.glitched_count_name_label.configure(
                text=self._glitchify_text("GLITCHED"),
                fg=self._glitch_text_color(),
            )
        self.root.after(GLITCH_ANIMATION_MS, self._animate_glitch_text)

    def _refresh_biome_counts_text(self) -> None:
        for child in self.biome_counts_container.winfo_children():
            child.destroy()
        self.glitched_count_name_label = None

        if not self.biome_counts:
            tk.Label(
                self.biome_counts_container,
                text="No biome data yet",
                fg=UI_DARK_MUTED,
                bg=UI_DARK_BG,
                font=UI_FONT,
            ).pack(side="left")
            return

        ordered_keys = list(ALL_TRACKED_BIOMES)
        extras = sorted(key for key in self.biome_counts.keys() if key not in ALL_TRACKED_BIOMES)
        ordered_keys.extend(extras)

        chips_per_row = 4
        for idx, name in enumerate(ordered_keys):
            count = self.biome_counts.get(name, 0)
            biome_key = name.upper()
            color = BIOME_COLOR_MAP.get(biome_key, UI_DARK_TEXT)
            if biome_key == "GLITCHED":
                color = self._glitch_text_color()

            chip = tk.Frame(
                self.biome_counts_container,
                bg=UI_DARK_BG,
            )
            chip.grid(
                row=idx // chips_per_row,
                column=idx % chips_per_row,
                sticky="w",
                padx=(0, 12),
                pady=(0, 3),
            )

            name_display = self._glitchify_text(name) if biome_key == "GLITCHED" else name
            name_label = tk.Label(
                chip,
                text=name_display,
                fg=color,
                bg=UI_DARK_BG,
                font=UI_FONT_BOLD,
                width=len("GLITCHED") if biome_key == "GLITCHED" else 0,
                anchor="w",
            )
            name_label.pack(side="left")
            if biome_key == "GLITCHED":
                self.glitched_count_name_label = name_label
            tk.Label(
                chip,
                text=f": {count}",
                fg=UI_DARK_TEXT,
                bg=UI_DARK_BG,
                font=UI_FONT,
            ).pack(side="left")

    def scan_last_log(self) -> None:
        follower = RobloxLogFollower(self.log_dirs, self.parser, start_from_end=False)
        active = follower._choose_active_log_file()
        if active is None:
            messagebox.showwarning("No logs found", "No Roblox log files were found in the configured paths.")
            return

        events = scan_log_file(active, self.parser, max_lines=50000)
        presence = scan_presence_in_log(active, self.parser, max_lines=50000)
        runtime = scan_runtime_in_log(active, self.parser, max_lines=50000)
        self.active_file_var.set(str(active))

        for event in events:
            self._append_event(event)
        for item in presence:
            self._apply_presence_update(item)
        for item in runtime:
            self._apply_runtime_update(item)
        self._refresh_live_tracker_text()

        self.status_var.set(
            f"Scan complete ({len(events)} merchant, {len(presence)} presence, {len(runtime)} runtime event(s))"
        )

    def setup_fastflags(self) -> None:
        results = apply_fastflags()
        has_error = any(result.status == "error" for result in results)
        has_update = any(result.status == "updated" for result in results)
        only_missing = all(result.status == "missing" for result in results)

        lines = []
        for result in results:
            lines.append(f"[{result.status.upper()}] {result.target_name}")
            lines.append(f"Path: {result.path}")
            lines.append(f"Detail: {result.detail}")
            lines.append("")

        body = "\n".join(lines).strip()
        if has_update:
            body += "\n\nRestart Roblox for these log FastFlags to take effect."

        if has_error:
            messagebox.showerror("FastFlags setup completed with errors", body)
            self.status_var.set("FastFlags setup had errors")
            return

        if only_missing:
            messagebox.showwarning("FastFlags setup", body)
            self.status_var.set("No FastFlag targets found")
            return

        messagebox.showinfo("FastFlags setup complete", body)
        self.status_var.set("FastFlags configured")

    def check_ready(self) -> None:
        checks = evaluate_tracker_readiness(self.log_dirs)
        fail_count = sum(1 for item in checks if item.status == "FAIL")
        warn_count = sum(1 for item in checks if item.status == "WARN")
        pass_count = sum(1 for item in checks if item.status == "PASS")

        lines = [f"[{item.status}] {item.name}: {item.detail}" for item in checks]
        body = "\n\n".join(lines)
        summary = f"\n\nSummary: {pass_count} pass, {warn_count} warn, {fail_count} fail."
        body += summary

        if fail_count > 0:
            messagebox.showerror("Roblox not ready", body)
            self.status_var.set("Not ready for tracking")
            return

        if warn_count > 0:
            messagebox.showwarning("Roblox mostly ready", body)
            self.status_var.set("Ready with warnings")
            return

        messagebox.showinfo("Roblox ready", body)
        self.status_var.set("Ready for tracking")

    def open_logs_folder(self) -> None:
        for path in self.log_dirs:
            if path.exists() and path.is_dir():
                try:
                    os.startfile(path)  # type: ignore[attr-defined]
                    return
                except Exception:
                    continue
        messagebox.showerror("Open failed", "Could not open any configured log directory.")

    def clear_events(self) -> None:
        for item in self.table.get_children():
            self.table.delete(item)
        self.last_event_var.set("None")


def scan_log_file(log_path: Path, parser: MerchantLineParser, max_lines: int = 50000) -> List[MerchantEvent]:
    events: List[MerchantEvent] = []
    seen: set[str] = set()

    try:
        with log_path.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
    except OSError:
        return []

    for line in lines[-max_lines:]:
        event = parser.parse_line(line, str(log_path))
        if not event:
            continue
        if event.key in seen:
            continue
        seen.add(event.key)
        events.append(event)

    return events


def scan_presence_in_log(log_path: Path, parser: MerchantLineParser, max_lines: int = 50000) -> List[PresenceEvent]:
    updates: List[PresenceEvent] = []
    seen: set[str] = set()

    try:
        with log_path.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
    except OSError:
        return []

    for line in lines[-max_lines:]:
        event = parser.parse_presence_line(line, str(log_path))
        if not event:
            continue
        if event.key in seen:
            continue
        seen.add(event.key)
        updates.append(event)

    return updates


def scan_runtime_in_log(log_path: Path, parser: MerchantLineParser, max_lines: int = 50000) -> List[RuntimeEvent]:
    updates: List[RuntimeEvent] = []
    seen: set[str] = set()

    try:
        with log_path.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
    except OSError:
        return []

    for line in lines[-max_lines:]:
        event = parser.parse_runtime_line(line, str(log_path))
        if not event:
            continue
        if event.key in seen:
            continue
        seen.add(event.key)
        updates.append(event)

    return updates


def resolve_log_dirs(custom: Optional[str]) -> List[Path]:
    if not custom:
        return DEFAULT_LOG_DIRS

    parsed = [Path(chunk.strip()) for chunk in custom.split(";") if chunk.strip()]
    return parsed or DEFAULT_LOG_DIRS


def cli_scan(log_dirs: List[Path], max_lines: int) -> int:
    parser = MerchantLineParser()
    follower = RobloxLogFollower(log_dirs, parser, start_from_end=False)
    active = follower._choose_active_log_file()

    if active is None:
        print("No Roblox log files found in:")
        for entry in log_dirs:
            print(f"  - {entry}")
        return 1

    events = scan_log_file(active, parser, max_lines=max_lines)
    presence = scan_presence_in_log(active, parser, max_lines=max_lines)
    runtime = scan_runtime_in_log(active, parser, max_lines=max_lines)
    print(f"Active log: {active}")
    print(f"Detected merchant events: {len(events)}")
    print(f"Detected presence updates: {len(presence)}")
    print(f"Detected runtime updates: {len(runtime)}")
    for event in events[-30:]:
        stamp = event.detected_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        print(f"{stamp} UTC | {event.merchant:<7} | {event.source}")

    if runtime:
        latest_runtime = runtime[-1]
        stamp = latest_runtime.detected_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        print(f"Latest runtime: {stamp} UTC | {latest_runtime.kind} | {latest_runtime.detail}")

    if presence:
        latest_presence = presence[-1]
        stamp = latest_presence.detected_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        print(
            f"Latest presence: {stamp} UTC | biome={latest_presence.biome or '-'} | aura={latest_presence.aura or '-'}"
        )

    return 0


def cli_setup_fastflags() -> int:
    results = apply_fastflags()
    exit_code = 0
    for result in results:
        print(f"[{result.status.upper()}] {result.target_name}")
        print(f"Path: {result.path}")
        print(f"Detail: {result.detail}")
        print()
        if result.status == "error":
            exit_code = 1

    if any(result.status == "updated" for result in results):
        print("Restart Roblox for these log FastFlags to take effect.")
    return exit_code


def cli_check_ready(log_dirs: List[Path]) -> int:
    checks = evaluate_tracker_readiness(log_dirs)
    fail_count = 0
    warn_count = 0
    pass_count = 0

    for item in checks:
        print(f"[{item.status}] {item.name}: {item.detail}")
        if item.status == "FAIL":
            fail_count += 1
        elif item.status == "WARN":
            warn_count += 1
        else:
            pass_count += 1

    print()
    print(f"Summary: {pass_count} pass, {warn_count} warn, {fail_count} fail.")
    return 1 if fail_count > 0 else 0


def main() -> int:
    argp = argparse.ArgumentParser(description="Sol's RNG tracker (log-based)")
    argp.add_argument(
        "--scan",
        action="store_true",
        help="Scan the most recent Roblox log once and print detected tracker events.",
    )
    argp.add_argument(
        "--max-lines",
        type=int,
        default=50000,
        help="Max log lines to parse during --scan (default: 50000).",
    )
    argp.add_argument(
        "--log-dirs",
        type=str,
        default=None,
        help="Semicolon-separated Roblox log directories.",
    )
    argp.add_argument(
        "--setup-fastflags",
        action="store_true",
        help="Write required FastFlags to launcher/client settings for log-based tracking.",
    )
    argp.add_argument(
        "--check-ready",
        action="store_true",
        help="Check whether Roblox runtime/log state is ready for tracking.",
    )

    args = argp.parse_args()
    log_dirs = resolve_log_dirs(args.log_dirs)

    if args.setup_fastflags:
        return cli_setup_fastflags()

    if args.check_ready:
        return cli_check_ready(log_dirs)

    if args.scan:
        return cli_scan(log_dirs, args.max_lines)

    root = tk.Tk()
    app = SolsRngTrackerApp(root, log_dirs)
    _ = app
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
