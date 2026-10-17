"""Fluent-Oberfläche (PySide6 + PySide6-Fluent-Widgets)."""
from __future__ import annotations

import copy
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Dict, Optional

from PySide6.QtCore import QIODevice, QObject, QSaveFile, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QTableWidgetItem, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, ComboBox, FlowLayout, FluentIcon, FluentWindow,
                            IconWidget, InfoBar, InfoBarPosition, LineEdit, MessageBox, MessageBoxBase,
                            NavigationItemPosition, PlainTextEdit, PrimaryPushButton, PushButton, PushSettingCard,
                            ScrollArea, SettingCard, SettingCardGroup, SimpleCardWidget, SpinBox, StrongBodyLabel,
                            SubtitleLabel, SwitchButton, TableWidget, Theme, TitleLabel, ToolTipFilter,
                            TransparentToolButton, setTheme)

from . import __version__, core
from .core import Client, ClientStatus, Config, TransferEvent, TransferSummary

THEMES = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}
GREEN = (QColor("#0F7B0F"), QColor("#6CCB5F"))
RED = (QColor("#C42B1C"), QColor("#FF99A4"))
ORANGE = (QColor("#9D5D00"), QColor("#FCE100"))
GREY = (QColor("#606060"), QColor("#A0A0A0"))


class Bridge(QObject):
    """Leitet Ergebnisse aus Worker-Threads per Queued Connection in den UI-Thread."""
    transfer_event = Signal(object)
    transfer_done = Signal(object)
    status_ready = Signal(str, object)
    test_done = Signal(str)


def _safe_emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:
        pass  # Empfänger wurde inzwischen geschlossen


class FluentSpinBox(SpinBox):
    """Umgeht einen Layoutfehler von qfluentwidgets 1.11 mit PySide6 6.12 (Eingabefeld nur 1 px breit)."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_editor)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_editor)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)  # Theme-Wechsel (StyleChange) setzt die Geometrie sonst zurück
        QTimer.singleShot(0, self._fit_editor)

    def _fit_editor(self) -> None:
        buttons = [c for c in self.children() if isinstance(c, QWidget) and c is not self.lineEdit()]
        right = min((b.x() for b in buttons), default=self.width())
        self.lineEdit().setGeometry(0, 1, max(20, right - 4), self.height() - 2)


def _page_scroll(object_name: str) -> tuple[ScrollArea, QWidget, QVBoxLayout]:
    area = ScrollArea()
    area.setObjectName(object_name)
    area.setWidgetResizable(True)
    view = QWidget()
    view.setObjectName(object_name + "View")
    # Transparent, damit der Mica-Hintergrund statt der (evtl. dunklen) System-Palette sichtbar ist.
    area.setStyleSheet(f"QScrollArea{{border:none;background:transparent}}"
                       f"QWidget#{view.objectName()}{{background:transparent}}")
    area.viewport().setAutoFillBackground(False)
    layout = QVBoxLayout(view)
    layout.setContentsMargins(36, 28, 36, 28)
    layout.setSpacing(16)
    area.setWidget(view)
    return area, view, layout


# --- Übersicht ---------------------------------------------------------------

class StatTile(SimpleCardWidget):
    def __init__(self, icon: FluentIcon, title: str, parent=None):
        super().__init__(parent)
        self.setFixedHeight(84)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(14)
        icon_widget = IconWidget(icon, self)
        icon_widget.setFixedSize(26, 26)
        layout.addWidget(icon_widget)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.caption = CaptionLabel(title, self)
        self.value = SubtitleLabel("-", self)
        text.addWidget(self.caption)
        text.addWidget(self.value)
        layout.addLayout(text, 1)

    def set_value(self, value: str, tooltip: str = "") -> None:
        self.value.setText(value)
        self.setToolTip(tooltip)


class ClientCard(CardWidget):
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    enabled_changed = Signal(str, bool)

    def __init__(self, client: Client, parent=None):
        super().__init__(parent)
        self.client_id = client.id
        self.setFixedSize(340, 200)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 12, 12)
        root.setSpacing(6)

        top = QHBoxLayout()
        icon = IconWidget(FluentIcon.IOT, self)
        icon.setFixedSize(22, 22)
        top.addWidget(icon)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name_label = StrongBodyLabel(self)
        self.host_label = CaptionLabel(self)
        names.addWidget(self.name_label)
        names.addWidget(self.host_label)
        top.addLayout(names, 1)
        self.state_label = CaptionLabel(self)
        top.addWidget(self.state_label, 0, Qt.AlignTop)
        root.addLayout(top)

        self.metrics_label = BodyLabel(self)
        self.pending_label = BodyLabel(self)
        self.folders_label = CaptionLabel(self)
        self.folders_label.setWordWrap(True)
        root.addWidget(self.metrics_label)
        root.addWidget(self.pending_label)
        root.addWidget(self.folders_label, 1)

        bottom = QHBoxLayout()
        self.switch = SwitchButton(self)
        self.switch.setOnText("Aktiv")
        self.switch.setOffText("Pausiert")
        self.switch.checkedChanged.connect(lambda on: self.enabled_changed.emit(self.client_id, on))
        bottom.addWidget(self.switch)
        bottom.addStretch(1)
        edit = TransparentToolButton(FluentIcon.EDIT, self)
        edit.setToolTip("Bearbeiten")
        edit.installEventFilter(ToolTipFilter(edit))
        edit.clicked.connect(lambda: self.edit_requested.emit(self.client_id))
        delete = TransparentToolButton(FluentIcon.DELETE, self)
        delete.setToolTip("Löschen")
        delete.installEventFilter(ToolTipFilter(delete))
        delete.clicked.connect(lambda: self.delete_requested.emit(self.client_id))
        bottom.addWidget(edit)
        bottom.addWidget(delete)
        root.addLayout(bottom)
        self.clicked.connect(lambda: self.edit_requested.emit(self.client_id))

        self.update_client(client)
        self.set_checking()

    def update_client(self, client: Client) -> None:
        self.is_local = client.is_local
        self.name_label.setText(client.name)
        self.host_label.setText("Lokaler Ordner" if client.is_local else (client.effective_host or "Kein Host"))
        folders = client.folders or ["Keine Ordner konfiguriert"]
        metrics = self.folders_label.fontMetrics()
        lines = [metrics.elidedText(f, Qt.ElideMiddle, 300) for f in folders[:2]]
        if len(folders) > 2:
            lines.append(f"+ {len(folders) - 2} weitere")
        self.folders_label.setText("\n".join(lines))
        self.folders_label.setToolTip("\n".join(client.folders))
        self.switch.blockSignals(True)
        self.switch.setChecked(client.enabled)
        self.switch.blockSignals(False)

    def set_checking(self) -> None:
        self.state_label.setText("● Prüfe…")
        self.state_label.setTextColor(*GREY)
        self.metrics_label.setText("Ping – · Speicher –")
        self.pending_label.setText("Wartende Dateien: –")

    def set_status(self, status: ClientStatus) -> None:
        if status.reachable_folders:
            self.state_label.setText("● Online")
            self.state_label.setTextColor(*GREEN)
        elif status.online:
            self.state_label.setText("● Kein Zugriff")
            self.state_label.setTextColor(*ORANGE)
        else:
            self.state_label.setText("● Offline")
            self.state_label.setTextColor(*RED)
        if status.local:
            self.metrics_label.setText(f"Lokal · {status.free}")
        else:
            parts = [f"Ping {status.ping}", "SMB ✔" if status.smb else "SMB ✖"]
            if status.free != "-":
                parts.append(status.free)
            self.metrics_label.setText(" · ".join(parts))
        self.pending_label.setText(f"Wartende Dateien: {status.pending}")


class DashboardPage(QWidget):
    run_requested = Signal()
    refresh_requested = Signal()
    add_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dashboard")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, _, layout = _page_scroll("dashboardScroll")
        outer.addWidget(area)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(TitleLabel("Übersicht", self))
        self.status_label = CaptionLabel(self)
        titles.addWidget(self.status_label)
        header.addLayout(titles, 1)
        add = PushButton(FluentIcon.ADD, "Client hinzufügen", self)
        add.clicked.connect(self.add_requested)
        refresh = PushButton(FluentIcon.UPDATE, "Status prüfen", self)
        refresh.clicked.connect(self.refresh_requested)
        self.run_button = PrimaryPushButton(FluentIcon.SYNC, "Jetzt ausführen", self)
        self.run_button.clicked.connect(self.run_requested)
        for button in (add, refresh, self.run_button):
            header.addWidget(button, 0, Qt.AlignBottom)
        layout.addLayout(header)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.online_tile = StatTile(FluentIcon.WIFI, "Clients online")
        self.pending_tile = StatTile(FluentIcon.DOCUMENT, "Wartende Dateien")
        self.moved_tile = StatTile(FluentIcon.ACCEPT, "Heute verschoben")
        self.target_tile = StatTile(FluentIcon.FOLDER, "Zielordner")
        for tile in (self.online_tile, self.pending_tile, self.moved_tile, self.target_tile):
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)

        layout.addWidget(SubtitleLabel("Clients", self))
        self.empty_label = BodyLabel("Noch keine Clients. Lege mit „Client hinzufügen“ den ersten PC an.", self)
        layout.addWidget(self.empty_label)
        self.cards_host = QWidget(self)
        self.flow = FlowLayout(self.cards_host, needAni=False)
        self.flow.setContentsMargins(0, 0, 0, 0)
        self.flow.setHorizontalSpacing(12)
        self.flow.setVerticalSpacing(12)
        layout.addWidget(self.cards_host)
        layout.addStretch(1)
        self.cards: Dict[str, ClientCard] = {}

    def set_running(self, running: bool) -> None:
        self.run_button.setEnabled(not running)
        self.run_button.setText("Läuft…" if running else "Jetzt ausführen")


# --- Verlauf -----------------------------------------------------------------

class ActivityPage(QWidget):
    MAX_ROWS = 1000
    LEVELS = {"ok": ("✔ Verschoben", GREEN), "warning": ("⚠ Warnung", ORANGE),
              "error": ("✖ Fehler", RED), "info": ("ℹ Info", GREY)}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("activity")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 28, 36, 28)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(TitleLabel("Verlauf", self), 1)
        clear = PushButton(FluentIcon.BROOM, "Leeren", self)
        clear.clicked.connect(lambda: self.table.setRowCount(0))
        header.addWidget(clear)
        layout.addLayout(header)
        self.table = TableWidget(self)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Zeit", "Client", "Status", "Datei / Ordner", "Ziel / Meldung"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header_view = self.table.horizontalHeader()
        for col, mode in enumerate([QHeaderView.ResizeToContents] * 3 + [QHeaderView.Stretch] * 2):
            header_view.setSectionResizeMode(col, mode)
        layout.addWidget(self.table)

    def add_event(self, event: TransferEvent) -> None:
        status, _ = self.LEVELS.get(event.level, self.LEVELS["info"])
        detail = event.destination if event.level == "ok" else (event.message if not event.destination
                                                                 else f"{event.message}: {event.destination}")
        values = [event.timestamp.strftime("%d.%m. %H:%M:%S"), event.client, status, event.source, detail]
        self.table.insertRow(0)
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            self.table.setItem(0, col, item)
        if self.table.rowCount() > self.MAX_ROWS:
            self.table.setRowCount(self.MAX_ROWS)


# --- Einstellungen -----------------------------------------------------------

class SettingsPage(QWidget):
    changed = Signal()
    theme_changed = Signal(str)
    logo_changed = Signal(str)

    def __init__(self, settings: core.Settings, log_dir: str, parent=None):
        super().__init__(parent)
        self.setObjectName("settings")
        self.settings = settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, view, layout = _page_scroll("settingsScroll")
        outer.addWidget(area)
        layout.addWidget(TitleLabel("Einstellungen", self))

        transfer = SettingCardGroup("Übertragung", view)
        target_card = SettingCard(FluentIcon.FOLDER, "Zielordner",
                                  "Hierhin werden alle Dateien verschoben (UNC-Pfad oder lokaler Ordner)", transfer)
        self.target_edit = LineEdit(target_card)
        self.target_edit.setPlaceholderText(r"\\NAS\Eingang")
        self.target_edit.setMinimumWidth(280)
        self.target_edit.setClearButtonEnabled(True)
        self.target_edit.setText(settings.target_dir)
        self.target_edit.editingFinished.connect(self._target_edited)
        browse = PushButton("Durchsuchen", target_card)
        browse.clicked.connect(self._browse)
        self._add_widgets(target_card, self.target_edit, browse)

        auto_card = self._switch_card(transfer, FluentIcon.SYNC, "Automatisch verschieben",
                                      "Führt die Übertragung im eingestellten Intervall aus", "auto_run")
        interval_card = SettingCard(FluentIcon.STOP_WATCH, "Intervall", "Abstand zwischen zwei Läufen", transfer)
        self._spin(interval_card, 1, 1440, " min", "interval_minutes")
        age_card = SettingCard(FluentIcon.DATE_TIME, "Mindestalter einer Datei",
                               "Dateien, die gerade noch geschrieben werden (z. B. Scans), werden übersprungen",
                               transfer)
        self._spin(age_card, 0, 3600, " s", "min_file_age_seconds")
        per_client_card = self._switch_card(transfer, FluentIcon.FOLDER_ADD, "Unterordner pro Client",
                                            r"Legt im Ziel je Client einen Ordner an, z. B. Ziel\Desktop-PC",
                                            "subfolder_per_client")
        subdirs_card = self._switch_card(transfer, FluentIcon.TILES, "Unterordner einbeziehen",
                                         "Verschiebt auch Dateien aus Unterordnern und übernimmt deren Struktur",
                                         "include_subdirs")
        for card in (target_card, auto_card, interval_card, age_card, per_client_card, subdirs_card):
            transfer.addSettingCard(card)
        layout.addWidget(transfer)

        appearance = SettingCardGroup("Darstellung", view)
        theme_card = SettingCard(FluentIcon.PALETTE, "Farbschema", "Hell, Dunkel oder wie Windows", appearance)
        self.theme_combo = ComboBox(theme_card)
        self._theme_keys = ["auto", "light", "dark"]
        self.theme_combo.addItems(["Wie Windows", "Hell", "Dunkel"])
        self.theme_combo.setCurrentIndex(self._theme_keys.index(settings.theme))
        self.theme_combo.currentIndexChanged.connect(self._theme_selected)
        self._add_widgets(theme_card, self.theme_combo)
        appearance.addSettingCard(theme_card)
        self.logo_card = SettingCard(FluentIcon.PHOTO, "Eigenes Logo (optional)",
                                      "Ohne eigenes Logo wird das Ordnersymbol verwendet", appearance)
        self.logo_preview = QLabel(self.logo_card)
        self.logo_preview.setFixedSize(48, 48)
        self.logo_preview.setAlignment(Qt.AlignCenter)
        self.logo_preview.setAccessibleName("Logo-Vorschau")
        self.logo_select = PushButton("Logo auswählen", self.logo_card)
        self.logo_select.clicked.connect(self._select_logo)
        self.logo_remove = PushButton("Entfernen", self.logo_card)
        self.logo_remove.clicked.connect(self._remove_logo)
        self._add_widgets(self.logo_card, self.logo_preview, self.logo_select, self.logo_remove)
        self._refresh_logo()
        appearance.addSettingCard(self.logo_card)
        layout.addWidget(appearance)

        about = SettingCardGroup("Info", view)
        logs = PushSettingCard("Öffnen", FluentIcon.DOCUMENT, "Protokolle", log_dir, about)
        logs.clicked.connect(lambda: os.startfile(log_dir) if hasattr(os, "startfile") else None)
        about.addSettingCard(logs)
        about.addSettingCard(SettingCard(FluentIcon.INFO, core.APP_NAME, f"Version {__version__}", about))
        layout.addWidget(about)
        layout.addStretch(1)

    @staticmethod
    def _add_widgets(card: SettingCard, *widgets: QWidget) -> None:
        for widget in widgets:
            card.hBoxLayout.addWidget(widget, 0, Qt.AlignRight)
            card.hBoxLayout.addSpacing(8)
        card.hBoxLayout.addSpacing(8)

    def _switch_card(self, group: SettingCardGroup, icon, title: str, content: str, attr: str) -> SettingCard:
        card = SettingCard(icon, title, content, group)
        switch = SwitchButton(card)
        switch.setOnText("Ein")
        switch.setOffText("Aus")
        switch.setChecked(getattr(self.settings, attr))
        switch.checkedChanged.connect(lambda on: self._set(attr, on))
        self._add_widgets(card, switch)
        return card

    def _spin(self, card: SettingCard, low: int, high: int, suffix: str, attr: str) -> SpinBox:
        spin = FluentSpinBox(card)
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        spin.setValue(getattr(self.settings, attr))
        spin.setMinimumWidth(150)
        spin.valueChanged.connect(lambda value: self._set(attr, int(value)))
        self._add_widgets(card, spin)
        return spin

    def _set(self, attr: str, value) -> None:
        setattr(self.settings, attr, value)
        self.changed.emit()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.target_edit.text())
        if folder:
            self.target_edit.setText(os.path.normpath(folder))
            self._target_edited()

    def _target_edited(self) -> None:
        value = self.target_edit.text().strip()
        if value == self.settings.target_dir:
            return
        if value and not core.is_valid_folder(value):
            InfoBar.warning("Ungültiger Zielordner", r"Bitte einen UNC-Pfad (\\Server\Freigabe) oder absoluten Pfad "
                            "angeben.", parent=self.window(), position=InfoBarPosition.TOP_RIGHT, duration=4000)
            return
        self._set("target_dir", value)

    def _theme_selected(self, index: int) -> None:
        self.settings.theme = self._theme_keys[index]
        self.theme_changed.emit(self.settings.theme)
        self.changed.emit()

    def _refresh_logo(self) -> None:
        pixmap = QPixmap(self.settings.logo_path) if self.settings.logo_path else QPixmap()
        if pixmap.isNull():
            self.logo_preview.clear()
        else:
            self.logo_preview.setPixmap(pixmap.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.logo_remove.setEnabled(bool(self.settings.logo_path))

    def _select_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Logo auswählen", "",
                                              "Bilder (*.png *.jpg *.jpeg *.bmp *.ico)")
        if path:
            self._import_logo(path)

    def _import_logo(self, path: str) -> None:
        pixmap = QPixmap(path)
        if pixmap.isNull():
            core.logger.warning("Logo konnte nicht gelesen werden: %s", path)
            InfoBar.error("Ungültiges Logo", "Die Datei konnte nicht als Bild geladen werden.",
                          parent=self.window(), position=InfoBarPosition.TOP_RIGHT)
            return
        try:
            logo_path = str(core.data_dir() / "logo.png")
            output = QSaveFile(logo_path)
            if not output.open(QIODevice.WriteOnly):
                raise OSError(output.errorString())
            if not pixmap.save(output, "PNG"):
                output.cancelWriting()
                raise OSError("Das Logo konnte nicht als PNG gespeichert werden.")
            if not output.commit():
                raise OSError(output.errorString())
        except OSError as exc:
            core.logger.exception("Logo konnte nicht gespeichert werden")
            InfoBar.error("Logo nicht gespeichert", str(exc), parent=self.window(),
                          position=InfoBarPosition.TOP_RIGHT)
            return
        self.settings.logo_path = logo_path
        self._refresh_logo()
        self.logo_changed.emit(logo_path)
        self.changed.emit()

    def _remove_logo(self) -> None:
        self.settings.logo_path = ""
        self._refresh_logo()
        self.logo_changed.emit("")
        self.changed.emit()


# --- Client-Dialog -----------------------------------------------------------

class ClientDialog(MessageBoxBase):
    def __init__(self, client: Client, is_new: bool, parent=None):
        super().__init__(parent)
        self.client = client
        self.bridge = Bridge(self)
        self.bridge.test_done.connect(self._show_test_result)
        self.viewLayout.setSpacing(8)
        self.viewLayout.addWidget(SubtitleLabel("Client hinzufügen" if is_new else "Client bearbeiten", self))

        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText("z. B. Scanner-PC Büro")
        self.name_edit.setText(client.name)
        self.host_edit = LineEdit(self)
        self.host_edit.setPlaceholderText("Optional – sonst aus dem ersten UNC-Pfad")
        self.host_edit.setText(client.host)
        self.folders_edit = PlainTextEdit(self)
        self.folders_edit.setPlaceholderText("Ein Pfad pro Zeile, z. B.\n\\\\Desktop-PC\\ScannerInbox")
        self.folders_edit.setPlainText("\n".join(client.folders))
        self.folders_edit.setFixedHeight(100)
        for label, widget in (("Name", self.name_edit), ("Hostname / IP-Adresse", self.host_edit),
                              ("Quellordner", self.folders_edit)):
            self.viewLayout.addWidget(BodyLabel(label, self))
            self.viewLayout.addWidget(widget)

        test_row = QHBoxLayout()
        self.test_button = PushButton(FluentIcon.CONNECT, "Verbindung testen", self)
        self.test_button.clicked.connect(self._run_test)
        test_row.addWidget(self.test_button)
        test_row.addStretch(1)
        self.viewLayout.addLayout(test_row)
        self.result_edit = PlainTextEdit(self)
        self.result_edit.setReadOnly(True)
        self.result_edit.setFixedHeight(110)
        self.result_edit.hide()
        self.viewLayout.addWidget(self.result_edit)
        self.error_label = CaptionLabel(self)
        self.error_label.setTextColor(*RED)
        self.error_label.hide()
        self.viewLayout.addWidget(self.error_label)

        self.yesButton.setText("Speichern")
        self.cancelButton.setText("Abbrechen")
        self.widget.setMinimumWidth(540)

    def _folders(self) -> list[str]:
        return [line.strip() for line in self.folders_edit.toPlainText().splitlines() if line.strip()]

    def _draft(self) -> Client:
        return Client(name=self.name_edit.text().strip(), host=self.host_edit.text().strip(),
                      folders=self._folders(), enabled=self.client.enabled, id=self.client.id)

    def _run_test(self) -> None:
        self.test_button.setEnabled(False)
        self.result_edit.show()
        self.result_edit.setPlainText("Prüfe Verbindung …")
        draft = self._draft()
        threading.Thread(target=lambda: _safe_emit(self.bridge.test_done, core.connection_test(draft)),
                         daemon=True).start()

    def _show_test_result(self, text: str) -> None:
        self.test_button.setEnabled(True)
        self.result_edit.setPlainText(text)

    def _error(self, text: str) -> bool:
        self.error_label.setText(text)
        self.error_label.show()
        return False

    def validate(self) -> bool:
        draft = self._draft()
        if not draft.name:
            return self._error("Bitte einen Namen eingeben.")
        if not draft.folders:
            return self._error("Bitte mindestens einen Quellordner eingeben.")
        invalid = [f for f in draft.folders if not core.is_valid_folder(f)]
        if invalid:
            return self._error(f"Ungültiger Pfad: {invalid[0]}")
        self.client.name, self.client.host, self.client.folders = draft.name, draft.host, draft.folders
        return True


# --- Hauptfenster ------------------------------------------------------------

class MainWindow(FluentWindow):
    STATUS_REFRESH_SECONDS = 60

    def __init__(self):
        super().__init__()
        self.log_file = core.setup_logging()
        self.config: Config = core.load_config()
        setTheme(THEMES[self.config.settings.theme])
        self.bridge = Bridge(self)
        self.bridge.transfer_event.connect(self._on_transfer_event)
        self.bridge.transfer_done.connect(self._on_transfer_done)
        self.bridge.status_ready.connect(self._on_status)
        self.status_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="status")
        self.transfer_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="transfer")
        self.cancel_event = threading.Event()
        self.running = False
        self.manual_run = False
        self.checking: set[str] = set()
        self.statuses: Dict[str, ClientStatus] = {}
        self.moved_today = (date.today(), 0)
        self.next_run = time.monotonic() + 10
        self.next_status = 0.0

        self.dashboard = DashboardPage(self)
        self.activity = ActivityPage(self)
        self.settings_page = SettingsPage(self.config.settings, str(self.log_file.parent), self)
        self.addSubInterface(self.dashboard, FluentIcon.HOME, "Übersicht")
        self.addSubInterface(self.activity, FluentIcon.HISTORY, "Verlauf")
        self.addSubInterface(self.settings_page, FluentIcon.SETTING, "Einstellungen", NavigationItemPosition.BOTTOM)

        self.dashboard.add_requested.connect(self._add_client)
        self.dashboard.refresh_requested.connect(self.refresh_status)
        self.dashboard.run_requested.connect(lambda: self.start_transfer(manual=True))
        self.settings_page.changed.connect(self._settings_changed)
        self.settings_page.theme_changed.connect(lambda key: setTheme(THEMES[key]))
        self.settings_page.logo_changed.connect(self._apply_logo)

        self.setWindowTitle(core.APP_NAME)
        self._apply_logo(self.config.settings.logo_path)
        self.resize(1180, 780)
        self.setMinimumSize(900, 600)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center() - self.rect().center())

        for client in self.config.clients:
            self._add_card(client)
        self._update_overview()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._tick()

    # Clients
    def _apply_logo(self, path: str) -> None:
        pixmap = QPixmap(path) if path else QPixmap()
        icon = QIcon(pixmap) if not pixmap.isNull() else FluentIcon.FOLDER.icon()
        self.setWindowIcon(icon)
        QApplication.instance().setWindowIcon(icon)
        if path and pixmap.isNull():
            core.logger.warning("Gespeichertes Logo nicht lesbar: %s", path)
            QTimer.singleShot(0, lambda: InfoBar.warning(
                "Logo nicht verfügbar", "Bitte in den Einstellungen erneut auswählen oder entfernen.",
                parent=self, position=InfoBarPosition.TOP_RIGHT))

    def _add_card(self, client: Client) -> None:
        card = ClientCard(client, self.dashboard.cards_host)
        card.edit_requested.connect(self._edit_client)
        card.delete_requested.connect(self._delete_client)
        card.enabled_changed.connect(self._toggle_client)
        self.dashboard.flow.addWidget(card)
        self.dashboard.cards[client.id] = card

    def _client(self, client_id: str) -> Optional[Client]:
        return next((c for c in self.config.clients if c.id == client_id), None)

    def _add_client(self) -> None:
        client = Client(name="")
        dialog = ClientDialog(client, True, self)
        if dialog.exec():
            self.config.clients.append(client)
            self._add_card(client)
            self._save()
            self.refresh_status([client])

    def _edit_client(self, client_id: str) -> None:
        client = self._client(client_id)
        if client is None:
            return
        if ClientDialog(client, False, self).exec():
            self.dashboard.cards[client_id].update_client(client)
            self._save()
            self.refresh_status([client])

    def _delete_client(self, client_id: str) -> None:
        client = self._client(client_id)
        if client is None:
            return
        box = MessageBox("Client löschen?", f"„{client.name}“ wird aus der Liste entfernt. "
                         "Dateien werden dabei nicht gelöscht.", self)
        box.yesButton.setText("Löschen")
        box.cancelButton.setText("Abbrechen")
        if box.exec():
            self.config.clients.remove(client)
            card = self.dashboard.cards.pop(client_id)
            self.dashboard.flow.removeWidget(card)
            card.deleteLater()
            self.statuses.pop(client_id, None)
            self._save()

    def _toggle_client(self, client_id: str, enabled: bool) -> None:
        client = self._client(client_id)
        if client:
            client.enabled = enabled
            self._save()
            self._update_overview()

    # Status
    def refresh_status(self, clients=None) -> None:
        settings = copy.deepcopy(self.config.settings)
        for client in clients or self.config.clients:
            if client.id in self.checking:
                continue
            self.checking.add(client.id)
            card = self.dashboard.cards.get(client.id)
            if card and client.id not in self.statuses:
                card.set_checking()
            snapshot = copy.deepcopy(client)
            self.status_pool.submit(lambda c=snapshot: _safe_emit(self.bridge.status_ready, c.id,
                                                                 core.check_client(c, settings)))
        self.next_status = time.monotonic() + self.STATUS_REFRESH_SECONDS

    def _on_status(self, client_id: str, status: ClientStatus) -> None:
        self.checking.discard(client_id)
        card = self.dashboard.cards.get(client_id)
        if card:
            self.statuses[client_id] = status
            card.set_status(status)
        self._update_overview()

    def _update_overview(self) -> None:
        clients = self.config.clients
        known = [self.statuses[c.id] for c in clients if c.id in self.statuses]
        online = sum(1 for s in known if s.reachable_folders)
        self.dashboard.online_tile.set_value(f"{online} / {len(clients)}")
        self.dashboard.pending_tile.set_value(str(sum(s.pending for s in known)))
        day, moved = self.moved_today
        self.dashboard.moved_tile.set_value(str(moved if day == date.today() else 0))
        target = self.config.settings.target_dir
        self.dashboard.target_tile.set_value(os.path.basename(target.rstrip("\\/")) or target or "Nicht gesetzt",
                                             target)
        self.dashboard.empty_label.setVisible(not clients)

    # Übertragung
    def _tick(self) -> None:
        now = time.monotonic()
        settings = self.config.settings
        if now >= self.next_status:
            self.refresh_status()
        if self.running:
            text = "Übertragung läuft …"
        elif not settings.target_dir:
            text = "Kein Zielordner eingestellt – bitte unter Einstellungen festlegen."
        elif not settings.auto_run:
            text = "Automatik ist ausgeschaltet."
        else:
            remaining = max(0, int(self.next_run - now))
            text = f"Automatik aktiv · nächster Lauf in {remaining // 60:02d}:{remaining % 60:02d}"
            if remaining == 0:
                self.start_transfer()
        self.dashboard.status_label.setText(text)

    def start_transfer(self, manual: bool = False) -> None:
        if self.running:
            return
        if not self.config.settings.target_dir:
            if manual:
                InfoBar.warning("Kein Zielordner", "Bitte zuerst unter Einstellungen einen Zielordner festlegen.",
                                parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)
            self.next_run = time.monotonic() + self.config.settings.interval_minutes * 60
            return
        self.running = True
        self.manual_run = manual
        self.dashboard.set_running(True)
        snapshot = copy.deepcopy(self.config)
        self.transfer_pool.submit(self._transfer_worker, snapshot)

    def _transfer_worker(self, snapshot: Config) -> None:
        try:
            summary = core.run_transfer(snapshot, lambda e: _safe_emit(self.bridge.transfer_event, e),
                                        self.cancel_event)
        except Exception as exc:  # Unerwartete Fehler dürfen den Timer nicht dauerhaft blockieren.
            core.logger.exception("Übertragung abgebrochen")
            summary = TransferSummary(errors=1, events=[TransferEvent("System", "error", f"Abbruch: {exc}")])
        _safe_emit(self.bridge.transfer_done, summary)

    def _on_transfer_event(self, event: TransferEvent) -> None:
        self.activity.add_event(event)
        if event.level == "ok":
            day, moved = self.moved_today
            self.moved_today = (date.today(), (moved if day == date.today() else 0) + 1)
            self._update_overview()

    def _on_transfer_done(self, summary: TransferSummary) -> None:
        self.running = False
        self.dashboard.set_running(False)
        self.next_run = time.monotonic() + self.config.settings.interval_minutes * 60
        if summary.errors:
            InfoBar.error("Übertragung mit Fehlern", f"{summary.moved} verschoben, {summary.errors} Fehler – "
                          "Details im Verlauf.", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=6000)
        elif summary.moved or self.manual_run:
            InfoBar.success("Übertragung abgeschlossen", f"{summary.moved} Datei(en) verschoben.",
                            parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        self.refresh_status()

    # Persistenz
    def _settings_changed(self) -> None:
        self.next_run = min(self.next_run, time.monotonic() + self.config.settings.interval_minutes * 60)
        self._save()
        self._update_overview()

    def _save(self) -> None:
        try:
            core.save_config(self.config)
        except OSError as exc:
            core.logger.exception("Speichern fehlgeschlagen")
            InfoBar.error("Speichern fehlgeschlagen", str(exc), parent=self, position=InfoBarPosition.TOP_RIGHT)

    def closeEvent(self, event) -> None:
        self.cancel_event.set()
        self.timer.stop()
        self.status_pool.shutdown(wait=False, cancel_futures=True)
        self.transfer_pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(core.APP_NAME)
    window = MainWindow()
    window.show()
    return app.exec()
