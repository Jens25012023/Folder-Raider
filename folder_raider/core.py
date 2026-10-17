"""Qt-freie Kernlogik: Konfiguration, Netzwerkprüfungen und sicheres Verschieben von Dateien."""
from __future__ import annotations

import json
import fnmatch
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Iterator, List, Optional, Tuple

APP_NAME = "Folder Raider"
DATA_DIR_NAME = "Tackis Folder Raider"  # Bestehende Einstellungen und Logs weiterverwenden.
CONFIG_FILE_NAME = "settings.json"
LEGACY_CONFIG_FILE_NAME = "clients.json"
PART_SUFFIX = ".fr-part"
TEST_FILE_PREFIX = ".tackis_test_"

UNC_PATTERN = re.compile(r"^\\\\[^\\]+\\[^\\]+(?:\\.*)?$")
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

logger = logging.getLogger("FolderRaider")


# --- Pfade & Logging ---------------------------------------------------------

def data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / DATA_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging(log_dir: Optional[Path] = None) -> Path:
    log_dir = log_dir or (data_dir() / "logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "folder_raider.log"
    if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        handler = RotatingFileHandler(log_file, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return log_file


# --- Datenmodell -------------------------------------------------------------

@dataclass
class Client:
    name: str
    host: str = ""
    folders: List[str] = field(default_factory=list)
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    file_patterns: List[str] = field(default_factory=list)

    @property
    def effective_host(self) -> str:
        """Host aus dem Feld oder – falls leer – aus dem ersten UNC-Pfad."""
        if self.host.strip():
            return self.host.strip()
        for folder in self.folders:
            host = unc_host(folder)
            if host:
                return host
        return ""

    @property
    def is_local(self) -> bool:
        return bool(self.folders) and not self.host.strip() and not any(validate_unc(f) for f in self.folders)


@dataclass
class Settings:
    target_dir: str = ""
    interval_minutes: int = 5
    auto_run: bool = True
    min_file_age_seconds: int = 30
    subfolder_per_client: bool = True
    include_subdirs: bool = False
    theme: str = "auto"
    logo_path: str = ""
    close_to_tray: bool = True
    notifications: bool = True


@dataclass
class Config:
    settings: Settings = field(default_factory=Settings)
    clients: List[Client] = field(default_factory=list)


def _filter_known(cls, data: dict) -> dict:
    known = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in known}


def config_from_dict(raw: dict) -> Config:
    settings = Settings(**_filter_known(Settings, raw.get("settings", {})))
    settings.interval_minutes = max(1, int(settings.interval_minutes))
    settings.min_file_age_seconds = max(0, int(settings.min_file_age_seconds))
    if settings.theme not in ("auto", "light", "dark"):
        settings.theme = "auto"
    clients = []
    for item in raw.get("clients", []):
        data = _filter_known(Client, item)
        data.setdefault("name", "Unbenannt")
        data["folders"] = [str(f) for f in data.get("folders", [])]
        data["file_patterns"] = validate_file_patterns(data.get("file_patterns", []))
        clients.append(Client(**data))
    return Config(settings=settings, clients=clients)


def config_to_dict(config: Config) -> dict:
    return {"settings": asdict(config.settings), "clients": [asdict(c) for c in config.clients]}


def _migrate_legacy(raw: dict) -> Config:
    clients = [
        Client(name=c.get("name", "Unbenannt"), host=c.get("ip", ""), folders=list(c.get("folders", [])))
        for c in raw.get("clients", [])
    ]
    theme = str(raw.get("theme", "auto")).lower()
    return Config(settings=Settings(theme=theme if theme in ("auto", "light", "dark") else "auto"), clients=clients)


def load_config(directory: Optional[Path] = None) -> Config:
    directory = directory or data_dir()
    path = directory / CONFIG_FILE_NAME
    legacy = directory / LEGACY_CONFIG_FILE_NAME
    try:
        if path.exists():
            return config_from_dict(json.loads(path.read_text(encoding="utf-8")))
        if legacy.exists():
            logger.info("Übernehme alte Konfiguration aus %s", legacy)
            return _migrate_legacy(json.loads(legacy.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        logger.exception("Konfiguration konnte nicht gelesen werden, verwende Standardwerte")
    return Config()


def save_config(config: Config, directory: Optional[Path] = None) -> None:
    directory = directory or data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / CONFIG_FILE_NAME
    payload = json.dumps(config_to_dict(config), indent=2, ensure_ascii=False)
    # Atomar schreiben, damit ein Absturz die Konfiguration nicht beschädigt.
    fd, tmp = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


# --- Validierung -------------------------------------------------------------

def validate_unc(path: str) -> bool:
    return bool(UNC_PATTERN.match(path.strip()))


def is_valid_folder(path: str) -> bool:
    """UNC-Pfad oder absoluter lokaler Pfad."""
    path = path.strip()
    if path.startswith("\\\\"):
        return validate_unc(path)
    return bool(path) and os.path.isabs(path)


def unc_host(path: str) -> str:
    path = path.strip()
    if not validate_unc(path):
        return ""
    return path[2:].split("\\", 1)[0]


def safe_folder_name(name: str) -> str:
    cleaned = _INVALID_NAME_CHARS.sub("_", name).strip().rstrip(". ")
    return cleaned or "Client"


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def is_same_or_inside(path: str | Path, parent: str | Path) -> bool:
    p, base = _norm(path), _norm(parent)
    return p == base or p.startswith(base + os.sep)


def destination_root(client: Client, settings: Settings) -> Path:
    target = Path(settings.target_dir.strip())
    return target / safe_folder_name(client.name) if settings.subfolder_per_client else target


# --- Netzwerk ----------------------------------------------------------------

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ping_host(host: str, timeout_ms: int = 1500) -> Tuple[bool, str]:
    host = host.strip()
    if not host:
        return False, "-"
    if sys.platform.startswith("win"):
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), host]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, timeout_ms // 1000)), host]
    try:
        # ping.exe schreibt in der OEM-Codepage (z. B. „Zeitüberschreitung“ auf deutschem Windows).
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout_ms / 1000 + 2, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Ping %s fehlgeschlagen: %s", host, exc)
        return False, "-"
    encoding = "oem" if sys.platform.startswith("win") else "utf-8"
    output = (proc.stdout + proc.stderr).decode(encoding, errors="replace")
    if proc.returncode != 0 or "ttl=" not in output.lower():
        return False, "-"
    match = re.search(r"(?:time|zeit)\s*([=<])\s*([\d,.]+)\s*ms", output, re.IGNORECASE)
    if match:
        return True, f"{'<' if match.group(1) == '<' else ''}{match.group(2)} ms"
    return True, "<1 ms"


def smb_reachable(host: str, timeout: float = 2.0) -> bool:
    if not host.strip():
        return False
    for port in (445, 139):
        try:
            with socket.create_connection((host.strip(), port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def format_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def free_space(path: str) -> str:
    try:
        return format_bytes(shutil.disk_usage(path).free) + " frei"
    except OSError:
        return "-"


class ReachabilityCache:
    """Prüft UNC-Hosts vorab per SMB-Port, weil Windows bei Offline-PCs sonst sehr lange blockiert."""

    def __init__(self, check: Callable[[str], bool] = smb_reachable):
        self._check = check
        self._results: dict[str, bool] = {}

    def remember(self, host: str, reachable: bool) -> None:
        self._results[host.lower()] = reachable

    def folder_reachable(self, folder: str) -> bool:
        host = unc_host(folder)
        if not host:
            return True
        key = host.lower()
        if key not in self._results:
            self._results[key] = self._check(host)
        return self._results[key]


# --- Dateien finden & verschieben -------------------------------------------

def unique_destination(path: Path) -> Path:
    """Liefert einen freien Dateinamen nach dem Muster 'Datei (1).pdf'."""
    if not path.exists():
        return path
    counter = 1
    while True:
        candidate = path.with_name(f"{path.stem} ({counter}){path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def _is_internal_file(name: str) -> bool:
    return name.endswith(PART_SUFFIX) or name.startswith(TEST_FILE_PREFIX)


def validate_file_patterns(patterns: List[str]) -> List[str]:
    if not isinstance(patterns, list) or any(not isinstance(p, str) for p in patterns):
        raise ValueError("Dateifilter müssen eine Liste von Mustern sein.")
    result = [p.strip() for p in patterns if p.strip()]
    if any(any(c in p for c in '\\/:;') for p in result):
        raise ValueError("Dateifilter dürfen keine Pfade oder Semikolons enthalten.")
    return result


def matches_file_patterns(name: str, patterns: List[str]) -> bool:
    return not patterns or any(fnmatch.fnmatchcase(name.casefold(), p.casefold()) for p in patterns)


def iter_ready_files(folder: str, include_subdirs: bool, min_age_seconds: int,
                     exclude: Optional[str | Path] = None, now: Optional[float] = None,
                     file_patterns: Optional[List[str]] = None) -> Iterator[Tuple[Path, Path]]:
    """Liefert (Datei, relativer Unterordner) für Dateien, die seit min_age_seconds nicht geändert wurden."""
    now = time.time() if now is None else now
    root = Path(folder)
    for current, dirs, files in os.walk(root):
        if not include_subdirs:
            dirs.clear()
        elif exclude:
            dirs[:] = [d for d in dirs if not is_same_or_inside(Path(current) / d, exclude)]
        for name in sorted(files):
            if _is_internal_file(name) or not matches_file_patterns(name, file_patterns or []):
                continue
            path = Path(current) / name
            try:
                if now - path.stat().st_mtime < min_age_seconds:
                    continue
            except OSError:
                continue
            yield path, Path(current).relative_to(root)


def move_file(src: Path, dest_dir: Path) -> Path:
    """Kopiert über eine temporäre Datei, prüft die Größe und löscht erst dann die Quelle."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    temp = dest_dir / f".{src.name}.{uuid.uuid4().hex[:8]}{PART_SUFFIX}"
    final: Optional[Path] = None
    try:
        shutil.copy2(src, temp)
        if temp.stat().st_size != src.stat().st_size:
            raise OSError("Größenprüfung nach dem Kopieren fehlgeschlagen")
        for _ in range(100):
            candidate = unique_destination(dest_dir / src.name)
            try:
                os.rename(temp, candidate)  # Windows: schlägt fehl, statt zu überschreiben
                final = candidate
                break
            except FileExistsError:
                continue
        if final is None:
            raise OSError("Kein freier Zieldateiname gefunden")
    finally:
        if temp.exists():
            temp.unlink(missing_ok=True)
    try:
        src.unlink()
    except OSError:
        # Quelle gesperrt: Kopie zurücknehmen, damit keine Duplikate entstehen; der nächste Lauf versucht es erneut.
        final.unlink(missing_ok=True)
        raise
    return final


@dataclass
class TransferEvent:
    client: str
    level: str  # "ok" | "warning" | "error" | "info"
    message: str
    source: str = ""
    destination: str = ""
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class TransferSummary:
    moved: int = 0
    errors: int = 0
    events: List[TransferEvent] = field(default_factory=list)


def run_transfer(config: Config, on_event: Optional[Callable[[TransferEvent], None]] = None,
                 cancel: Optional[threading.Event] = None, now: Optional[float] = None,
                 reachability: Optional[ReachabilityCache] = None) -> TransferSummary:
    summary = TransferSummary()
    settings = config.settings
    reachability = reachability or ReachabilityCache()

    def emit(event: TransferEvent) -> None:
        summary.events.append(event)
        if event.level == "error":
            summary.errors += 1
        log = logger.error if event.level == "error" else logger.info
        log("[%s] %s %s -> %s", event.client, event.message, event.source, event.destination)
        if on_event:
            on_event(event)

    target = settings.target_dir.strip()
    if not is_valid_folder(target):
        emit(TransferEvent("System", "error", "Kein gültiger Zielordner eingestellt"))
        return summary
    if not reachability.folder_reachable(target) or not os.path.isdir(target):
        emit(TransferEvent("System", "error", "Zielordner nicht erreichbar", destination=target))
        return summary

    for client in config.clients:
        if not client.enabled:
            continue
        dest_root = destination_root(client, settings)
        for folder in client.folders:
            if cancel and cancel.is_set():
                return summary
            if _norm(folder) == _norm(dest_root):
                emit(TransferEvent(client.name, "error", "Quelle und Ziel sind identisch", folder, str(dest_root)))
                continue
            if not reachability.folder_reachable(folder):
                emit(TransferEvent(client.name, "warning", "PC nicht erreichbar (SMB)", folder))
                continue
            if not os.path.isdir(folder):
                emit(TransferEvent(client.name, "warning", "Ordner nicht erreichbar", folder))
                continue
            try:
                for path, rel in iter_ready_files(folder, settings.include_subdirs, settings.min_file_age_seconds,
                                                  exclude=dest_root, now=now, file_patterns=client.file_patterns):
                    if cancel and cancel.is_set():
                        return summary
                    try:
                        final = move_file(path, dest_root / rel)
                        summary.moved += 1
                        emit(TransferEvent(client.name, "ok", "Verschoben", str(path), str(final)))
                    except OSError as exc:
                        emit(TransferEvent(client.name, "error", f"Fehler: {exc}", str(path)))
            except OSError as exc:
                emit(TransferEvent(client.name, "error", f"Ordner nicht lesbar: {exc}", folder))
    return summary


# --- Status & Verbindungstest ------------------------------------------------

@dataclass
class ClientStatus:
    online: bool = False
    ping: str = "-"
    smb: bool = False
    free: str = "-"
    pending: int = 0
    reachable_folders: int = 0
    local: bool = False


def check_client(client: Client, settings: Settings, reachability: Optional[ReachabilityCache] = None) -> ClientStatus:
    status = ClientStatus(local=client.is_local)
    reachability = reachability or ReachabilityCache()
    host = client.effective_host
    if host:
        status.online, status.ping = ping_host(host)
        status.smb = smb_reachable(host)
        reachability.remember(host, status.smb)
    exclude = destination_root(client, settings) if settings.target_dir.strip() else None
    for folder in client.folders:
        if not reachability.folder_reachable(folder) or not os.path.isdir(folder):
            continue
        status.reachable_folders += 1
        if status.free == "-":
            status.free = free_space(folder)
        try:
            status.pending += sum(1 for _ in iter_ready_files(folder, settings.include_subdirs, 0, exclude=exclude,
                                                             file_patterns=client.file_patterns))
        except OSError:
            pass
    if status.reachable_folders:
        status.online = True  # Ping kann per Firewall blockiert sein, die Freigabe ist trotzdem erreichbar.
    return status


def connection_test(client: Client) -> str:
    lines: List[str] = []
    host = client.effective_host
    reachability = ReachabilityCache()
    if client.is_local:
        lines.append("ℹ Lokale Ordner – keine Netzwerkprüfung nötig.")
    elif not host:
        lines.append("✖ Kein Host angegeben und keiner aus den UNC-Pfaden ableitbar.")
    else:
        ok, ping = ping_host(host)
        lines.append(f"✔ Host {host} antwortet ({ping})" if ok else f"⚠ Host {host} antwortet nicht auf Ping")
        lines.append("✔ SMB erreichbar (Port 445/139)" if smb_reachable(host) else "✖ SMB nicht erreichbar (Port 445/139)")
    if not client.folders:
        lines.append("ℹ Keine Ordner konfiguriert.")
    for folder in client.folders:
        if not is_valid_folder(folder):
            lines.append(f"✖ Ungültiger Pfad: {folder}")
            continue
        if not reachability.folder_reachable(folder):
            lines.append(f"✖ PC von {folder} nicht erreichbar (SMB)")
            continue
        try:
            os.listdir(folder)
        except OSError as exc:
            lines.append(f"✖ Kein Lesezugriff: {folder} – {exc.strerror or exc}")
            continue
        try:
            fd, test_file = tempfile.mkstemp(prefix=TEST_FILE_PREFIX, dir=folder)
            os.close(fd)
            os.remove(test_file)
            lines.append(f"✔ Lesen/Schreiben/Löschen ok: {folder}")
        except OSError as exc:
            lines.append(f"⚠ Nur Lesezugriff (Verschieben nicht möglich): {folder} – {exc.strerror or exc}")
    return "\n".join(lines)
