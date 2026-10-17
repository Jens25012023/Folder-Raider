"""Headless-Laufsteuerung für den optionalen Dienst, unabhängig von Qt und pywin32."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import time

from . import background, core


def run_service_loop(stop: threading.Event, directory: Path | None = None) -> None:
    directory = directory if directory is not None else background.service_data_dir()
    next_run = 0.0
    previous_payload = ""
    core.logger.info("Dienstbetrieb mit Konfiguration aus %s", directory)
    while not stop.is_set():
        try:
            payload = (directory / core.CONFIG_FILE_NAME).read_text(encoding="utf-8")
            config = core.config_from_dict(json.loads(payload))
            if payload != previous_payload:
                next_run = 0.0
                previous_payload = payload
            if config.settings.auto_run and time.monotonic() >= next_run and not stop.is_set():
                summary = background.run_locked_transfer(config, cancel=stop)
                core.logger.info("Dienstlauf: %s verschoben, %s Fehler", summary.moved, summary.errors)
                next_run = time.monotonic() + config.settings.interval_minutes * 60
        except (OSError, ValueError, TypeError, AttributeError):
            core.logger.exception("Dienstlauf nicht möglich; Konfiguration und Berechtigungen prüfen")
            stop.wait(10)
            continue
        stop.wait(2)
    core.logger.info("Dienstbetrieb beendet")
