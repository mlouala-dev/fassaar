"""Desktop settings and report file operations for the Fassaar engine."""

import json
import os
from pathlib import Path, PureWindowsPath
import re
import sqlite3
from tempfile import NamedTemporaryFile
from uuid import uuid4

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from fassaar_engine.report_v2.pipeline import translation_text
from fassaar_engine.report_v2.render import render_html
from fassaar_engine.report_v2.replay import load_html_report, revalidate_report


PROVIDERS = (("", "Configuration default"), ("ollama_local", "Ollama · local"),
             ("ollama_cloud", "Ollama Cloud"), ("openai", "OpenAI API"), ("codex", "Codex CLI"),
             ("ollama", "Ollama · legacy host"))
EFFORTS = (
    ("off", "Off"), ("on", "On"), ("none", "None"), ("minimal", "Minimal"),
    ("low", "Low"), ("medium", "Medium"), ("high", "High"),
    ("xhigh", "Very high"), ("max", "Maximum"),
)
OLLAMA_EFFORTS = {"off", "on", "none", "low", "medium", "high"}
OPENAI_EFFORTS = {"off", "none", "minimal", "low", "medium", "high", "xhigh", "max"}
HTML_SUFFIXES = {".html", ".htm"}


class FassaarOptionsDialog(QDialog):
    lexicons_requested = pyqtSignal(dict)

    def __init__(self, options, parent=None, *, lexicons=()):
        super().__init__(parent)
        from fassaar.fassaar_jobs import default_options

        self.setWindowTitle("Fassaar Options")
        self.resize(690, 530)
        self.initial = {**default_options(), **options}
        self.fields = {}
        self.lexicon_loader = lexicons if callable(lexicons) else None
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        self._execution_tab()
        self._provider_tab()
        self.tabs.setCurrentIndex(1)
        self._lexicon_tab()
        self._limits_tab()
        self._report_tab()
        if not callable(lexicons):
            self.set_lexicons(lexicons)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _tab(self, title):
        page = QWidget()
        form = QFormLayout(page)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.tabs.addTab(page, title)
        return form

    def _field(self, form, label, name, widget):
        widget.setObjectName(name)
        form.addRow(label, widget)
        self.fields[name] = widget
        return widget

    def _text(self, form, label, name, placeholder=""):
        value = self.initial[name]
        if isinstance(value, list):
            value = ", ".join(value)
        widget = QLineEdit(str(value) if value is not None else "")
        widget.setPlaceholderText(placeholder)
        return self._field(form, label, name, widget)

    def _combo(self, form, label, name, choices):
        widget = self._field(form, label, name, QComboBox())
        value = self.initial[name]
        self._set_choices(widget, choices, "openai" if value == "chatgpt" else value)
        return widget

    @staticmethod
    def _set_choices(widget, choices, value):
        was_blocked = widget.blockSignals(True)
        widget.clear()
        for key, label in choices:
            widget.addItem(label, key)
        widget.setCurrentIndex(max(0, widget.findData(value)))
        widget.blockSignals(was_blocked)

    def _check(self, form, label, name, description):
        widget = QCheckBox(description)
        widget.setChecked(self.initial[name])
        return self._field(form, label, name, widget)

    def _number(self, form, label, name, low, high, special=None):
        widget = QSpinBox()
        widget.setMinimumWidth(max(155, widget.fontMetrics().horizontalAdvance("0000000000") + 70))
        widget.setRange(low, high)
        if special:
            widget.setSpecialValueText(special)
        value = self.initial[name]
        widget.setValue(low if value is None else value)
        return self._field(form, label, name, widget)

    def _path(self, form, label, name, file_filter, *, destination=False):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        field = QLineEdit(str(self.initial[name] or ""))
        field.setObjectName(name)
        self.fields[name] = field
        browse = QPushButton("Browse…")
        picker = QFileDialog.getSaveFileName if destination else QFileDialog.getOpenFileName
        picker_options = QFileDialog.Option.DontConfirmOverwrite if destination else QFileDialog.Option(0)

        def choose():
            path, _ = picker(self, label, field.text(), file_filter, options=picker_options)
            if path:
                field.setText(path)

        browse.clicked.connect(choose)
        layout.addWidget(field)
        layout.addWidget(browse)
        form.addRow(label, row)

    def _execution_tab(self):
        form = self._tab("Processing")
        route = self._combo(form, "Definition screening", "screen_provider", (
            ("off", "Off · lexical ranking only"), ("ollama_local", "Ollama · local"),
            ("ollama_cloud", "Ollama Cloud"), ("openai", "OpenAI API")))
        model = self._text(form, "Screening model", "screen_model", "gemma4:31b")
        hint = QLabel()
        hint.setWordWrap(True)
        form.addRow(hint)

        def refresh():
            choice = route.currentData()
            model.setEnabled(choice != "off")
            hint.setText({
                "off": "Screening is off. Translation uses the provider on the Models tab.",
                "ollama_local": "Screening uses an installed model on 127.0.0.1:11434.",
                "ollama_cloud": "Ollama Cloud receives the passage and candidate definitions.",
                "openai": "OpenAI receives the passage and candidate definitions.",
            }[choice])
        route.currentIndexChanged.connect(refresh)
        refresh()
        self._combo(form, "Semantic deduplication", "semantic_mode", (
            ("off", "Off"), ("cache", "Existing local decisions only"),
            ("auto", "Local Nemotron on demand")))
        self._number(form, "Passages per request", "batch_size", 1, 64)
        self._number(form, "Batch character limit", "codex_batch_chars", 1, 2000000)
        self._text(form, "Codex executable", "codex_path", "codex")
        self._check(form, "Codex Fast", "codex_fast", "Request Fast mode (higher usage)")
        note = QLabel("Grouped requests require text output. Each passage keeps its own citations. "
                      "Choose one passage per request for JSON output.")
        note.setWordWrap(True)
        form.addRow(note)

    def _provider_tab(self):
        form = self._tab("Models")
        self._path(form, "YAML configuration", "config", "YAML Files (*.yml *.yaml)")
        self._text(form, "Target language", "lang", "Configuration default")
        provider = self._combo(form, "Provider", "provider", PROVIDERS)
        self._text(form, "Model", "model", "Configuration default")
        choices = (("", "Configuration default"), *EFFORTS)
        self._combo(form, "Reasoning", "thinking", choices)
        definitions = self._check(form, "Definitions", "translate_definitions", "Translate cited definitions")
        definition_provider = self._combo(
            form, "Definition provider", "definitions_provider",
            (("", "Translation provider"), *PROVIDERS[1:]),
        )
        self._text(form, "Definition model", "definitions_model", "Inherit model")
        self._combo(form, "Definition reasoning", "definitions_thinking", choices)
        provider.currentIndexChanged.connect(self._update_efforts)
        definition_provider.currentIndexChanged.connect(self._update_efforts)
        definitions.toggled.connect(self._update_efforts)
        self._update_efforts()

    def _update_efforts(self):
        provider = self.fields["provider"].currentData()
        definition_provider = self.fields["definitions_provider"].currentData() or provider
        for field, selected_provider, inherit_label in (
            ("thinking", provider, "Configuration default"),
            ("definitions_thinking", definition_provider, "Inherit reasoning"),
        ):
            widget = self.fields[field]
            allowed = {"ollama": OLLAMA_EFFORTS, "ollama_local": OLLAMA_EFFORTS,
                       "ollama_cloud": OLLAMA_EFFORTS, "openai": OPENAI_EFFORTS,
                       "codex": {"low", "medium", "high", "xhigh"}}.get(selected_provider)
            choices = [("", inherit_label)]
            choices.extend((key, label) for key, label in EFFORTS if allowed is None or key in allowed)
            self._set_choices(widget, choices, widget.currentData())
        enabled = self.fields["translate_definitions"].isChecked()
        for name in ("definitions_provider", "definitions_model", "definitions_thinking"):
            self.fields[name].setEnabled(enabled)
        for name in ("codex_path", "codex_fast"):
            self.fields[name].setEnabled(provider in ("", "codex") or
                                         (enabled and definition_provider == "codex"))
        if "context_size" in self.fields:
            self.fields["context_size"].setEnabled(provider not in ("openai", "codex"))

    def _lexicon_tab(self):
        form = self._tab("Lexicons")
        databases = "SQLite Databases (*.sqlite *.sqlite3 *.db);;All Files (*)"
        self._path(form, "Lexicon database", "lexicon_db", databases)
        self._path(form, "Search index", "lexicon_index", databases, destination=True)
        self._path(form, "Frequency list", "frequency_list", "Text Files (*.txt);;All Files (*)")
        field = self._text(form, "Selected sources", "lexicons", "All sources")
        field.setToolTip("Enter comma-separated source IDs or select sources from the list.")
        self.lexicon_list = QListWidget()
        self.lexicon_list.setMinimumHeight(78)
        self.lexicon_list.setMaximumHeight(135)
        self.lexicon_list.itemChanged.connect(self._lexicon_selection_changed)
        field.textChanged.connect(self._synchronize_lexicon_checks)
        form.addRow(self.lexicon_list)
        row = QWidget()
        actions = QHBoxLayout(row)
        actions.setContentsMargins(0, 0, 0, 0)
        self.load_lexicons_button = QPushButton("List Sources")
        self.load_lexicons_button.clicked.connect(self._request_lexicons)
        self.lexicon_status = QLabel()
        self.lexicon_status.setWordWrap(True)
        actions.addWidget(self.load_lexicons_button)
        actions.addWidget(self.lexicon_status, 1)
        form.addRow(row)
        self._text(form, "Additional lemmas", "lemma", "Comma-separated")
        self._check(form, "Stemming", "stem", "Add Farasa stem hints")

    @staticmethod
    def _comma_list(text):
        return list(dict.fromkeys(item.strip() for item in re.split(r"[,،\n]", text) if item.strip()))

    def _request_lexicons(self):
        self.load_lexicons_button.setEnabled(False)
        self.lexicon_status.setText("Reading sources…")
        options = self.options()
        if self.lexicon_loader is None:
            if self.receivers(self.lexicons_requested):
                self.lexicons_requested.emit(options)
            else:
                self.lexicon_error("The source catalogue is unavailable.")
            return
        try:
            self.set_lexicons(self.lexicon_loader(options))
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            self.lexicon_error(str(error))

    def set_lexicons(self, entries):
        """Populate the list on the Qt thread with the selected database's sources."""
        self.lexicon_list.blockSignals(True)
        self.lexicon_list.clear()
        for entry in entries:
            slug, name = (entry["slug"], entry["name"]) if isinstance(entry, dict) else entry
            item = QListWidgetItem(f"{name} ({slug})")
            item.setData(Qt.ItemDataRole.UserRole, slug)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            self.lexicon_list.addItem(item)
        self.lexicon_list.blockSignals(False)
        self._synchronize_lexicon_checks()
        self.load_lexicons_button.setEnabled(True)
        self.lexicon_status.clear()

    def lexicon_error(self, message):
        self.lexicon_status.setText(message)
        self.load_lexicons_button.setEnabled(True)

    def _synchronize_lexicon_checks(self):
        selected = set(self._comma_list(self.fields["lexicons"].text()))
        self.lexicon_list.blockSignals(True)
        for index in range(self.lexicon_list.count()):
            item = self.lexicon_list.item(index)
            checked = item.data(Qt.ItemDataRole.UserRole) in selected
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.lexicon_list.blockSignals(False)

    def _lexicon_selection_changed(self, item):
        slug = item.data(Qt.ItemDataRole.UserRole)
        selected = self._comma_list(self.fields["lexicons"].text())
        if item.checkState() == Qt.CheckState.Checked:
            if slug not in selected:
                selected.append(slug)
        elif slug in selected:
            selected.remove(slug)
        self.fields["lexicons"].setText(", ".join(selected))

    def _limits_tab(self):
        form = self._tab("Limits")
        maximum = 2_147_483_647
        self._number(form, "Cross-reference depth", "reference_depth", 0, maximum, "No cross-references")
        self._number(form, "Definitions per term", "meanings_per_term", 1, maximum)
        self._number(form, "Total definitions", "max_meanings", 0, maximum, "No additional limit")
        self._number(form, "Prompt characters", "max_prompt_chars", 1, maximum)
        self._number(form, "Max output tokens", "max_output_tokens", 1, maximum)
        self._number(form, "Ollama context size", "context_size", 0, maximum, "Configuration default")
        self._number(form, "HTTP timeout (seconds)", "timeout", 0, maximum, "Configuration default")
        self._number(form, "Parallel tasks", "workers", 1, 61)
        self._update_efforts()

    def _report_tab(self):
        form = self._tab("Reports")
        response = self._combo(
            form, "Model response", "output_format", (("text", "Text with citations"), ("json", "Structured JSON")),
        )
        json_mode = self._combo(
            form, "JSON mode", "json_mode", (("auto", "Automatic"), ("schema", "Provider schema"),
                                             ("prompt", "Prompt instructions")),
        )
        self._check(form, "Citations", "strict_citations", "Fail on invalid citations")
        self._check(form, "Definitions shown", "referenced_only", "Show only cited definitions")
        self._check(form, "HTML presentation", "showcase", "Use the compact showcase")

        def update_response_format():
            is_json = response.currentData() == "json"
            json_mode.setEnabled(is_json)
            if not is_json:
                json_mode.setCurrentIndex(json_mode.findData("auto"))

        response.currentIndexChanged.connect(update_response_format)
        update_response_format()

    def options(self):
        values = {}
        for name, widget in self.fields.items():
            if isinstance(widget, QComboBox):
                values[name] = widget.currentData()
            elif isinstance(widget, QCheckBox):
                values[name] = widget.isChecked()
            elif isinstance(widget, QSpinBox):
                value = widget.value()
                values[name] = (value or None) if name in {"context_size", "timeout"} else value
            else:
                text = widget.text().strip()
                values[name] = self._comma_list(text) if name in {"lexicons", "lemma"} else text
        return values

    def accept(self):
        from fassaar.fassaar_jobs import arguments

        try:
            arguments(self.options(), prepare_only=True)
        except ValueError as error:
            QMessageBox.warning(self, "Fassaar Options", str(error))
            return
        super().accept()


def _report_html(report, showcase):
    if showcase is None:
        return render_html(report)
    settings = {**report.get("settings", {}), "showcase": showcase}
    return render_html({**report, "settings": settings})


def _destination(path, protected):
    target = Path(path).resolve()
    if target in protected or any(
        target.exists() and source.exists() and target.samefile(source) for source in protected
    ):
        raise ValueError(f"The report cannot overwrite an input file. {target}")
    if not target.parent.is_dir() or (target.exists() and not target.is_file()):
        raise ValueError(f"Invalid report destination. {target}")
    return target


def _write_text(path, contents, *, replace):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=".fassaar-", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(contents)
        if replace:
            os.replace(temp, path)
        elif os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _report_contents(report, suffix, showcase):
    if suffix in HTML_SUFFIXES:
        return _report_html(report, showcase)
    if suffix == ".json":
        return json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    raise ValueError("Choose an HTML or JSON file for the report export.")


def export_report(report, path, *, showcase=None, protected_paths=()):
    """Export one HTML or JSON report after the caller chooses its destination."""
    protected = {Path(source).resolve() for source in protected_paths if source}
    contents = _report_contents(report, Path(path).suffix.lower(), showcase)
    target = _destination(path, protected)
    _write_text(target, contents, replace=True)
    return target


def export_reports(reports, directory, *, html=True, json=True, showcase=None, protected_paths=()):
    """Write new, distinct report files for an iterable of ``(stem, report)`` pairs."""
    suffixes = [suffix for suffix, enabled in ((".html", html), (".json", json)) if enabled]
    if not suffixes:
        raise ValueError("Select at least one export format.")
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise ValueError(f"The export folder does not exist. {directory}")
    protected = {Path(source).resolve() for source in protected_paths if source}
    targets = []
    reserved = set(protected)
    for stem, report in reports:
        stem = str(stem)
        windows_name = PureWindowsPath(stem)
        if (not stem or stem != windows_name.name or stem.endswith((".", " "))
                or windows_name.is_reserved() or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem)):
            raise ValueError(f"Invalid report name. {stem}")
        candidates = [directory / f"{stem}{suffix}" for suffix in suffixes]
        index = 2
        while any(path.exists() or path.is_symlink() or path.resolve() in reserved for path in candidates):
            candidates = [directory / f"{stem}-{index}{suffix}" for suffix in suffixes]
            index += 1
        targets.extend((path, report) for path in candidates)
        reserved.update(path.resolve() for path in candidates)
    written = []
    for path, report in targets:
        contents = _report_contents(report, path.suffix, showcase)
        target = _destination(path, protected)
        _write_text(target, contents, replace=False)
        written.append(target)
    return tuple(written)


def load_report(path, *, strict=False):
    """Read an archived report and validate its original output without a provider call."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix in HTML_SUFFIXES:
            try:
                report = load_html_report(path)
            except ValueError as error:
                raise ValueError(
                    "This HTML file does not contain a complete Fassaar archive. "
                    "Use the matching JSON report to revalidate a compact showcase."
                    f"\n{error}"
                ) from error
        elif suffix == ".json":
            with path.open(encoding="utf-8-sig") as handle:
                report = json.load(handle)
        else:
            raise ValueError("Choose an HTML or JSON Fassaar report.")
        if (not isinstance(report, dict) or report.get("format_version") != 2
                or not isinstance(report.get("catalogue"), dict)
                or not isinstance(report.get("source_text"), str)
                or not isinstance(report.get("settings", {}), dict)):
            raise ValueError("This file does not contain a Fassaar V2 report.")
        if report.get("status") == "prepared":
            return report
        report = revalidate_report(report, strict=strict)
        report["translation"] = translation_text(report)
        return report
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("The Fassaar report data is incomplete or invalid.") from error


def open_saved_html(path, opener=None):
    """Open an existing HTML view, including the compact form without replay data."""
    path = Path(path).resolve()
    if path.suffix.lower() not in HTML_SUFFIXES or not path.is_file():
        raise ValueError("The report HTML file could not be found.")
    if opener is None:
        result = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    else:
        result = opener(path)
    if result is False:
        raise OSError(f"The report could not be opened in the browser. {path}")
    return path


def open_report(report, directory, *, showcase=None, opener=None):
    """Write a preview into the caller's temporary directory and open it."""
    path = Path(directory) / f"fassaar-{uuid4().hex}.html"
    export_report(report, path, showcase=showcase)
    return open_saved_html(path, opener=opener)
