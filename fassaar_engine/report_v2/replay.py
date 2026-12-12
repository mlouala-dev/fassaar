"""Recover generated HTML reports as data and revalidate them without a model.

Only named disclosures emitted by our renderer are read. HTML, scripts, source
passages and saved model text are never executed or treated as instructions.
Derived annotations are rebuilt from the unchanged original model response.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from .pipeline import TEXT_OUTPUT_VERSION, validate_response, validate_text_response


_BLOCK_TITLE = "Complete original catalogue record and archived source HTML"
_RAW_TITLE = "Original model response (before citation checks)"


class _ReportParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.details, self.records = [], []
        self.prompts, self.messages = [], []
        self.asides, self.notices = [], []
        self.div_depth = 0
        self.title, self.heading = [], []
        self.in_title = self.in_heading = False
        self.meta_field, self.meta_text, self.meta_key = None, [], None
        self.metadata = {}
        self.catalogue_present = False
        self.coverage_capture, self.coverage = False, []
        self.translation_depth = None
        self.translation_parts, self.translation_segments = [], []
        self.marker = None
        self.notes = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = attrs.get("class", "").split()
        if tag == "title":
            self.in_title = True
        elif tag == "h1" and attrs.get("id") == "translation":
            self.in_heading = True
        if tag == "div":
            self.div_depth += 1
            if "prompt-message" in classes:
                self.prompts.append({"depth": self.div_depth, "role": [], "content": [], "capture": None})
            if "translation" in classes:
                self.translation_depth = self.div_depth
        if tag == "section" and attrs.get("id") == "catalogue":
            self.catalogue_present = True
        if tag == "p" and "coverage" in classes and self.catalogue_present and not self.coverage:
            self.coverage_capture = True
        if tag == "details":
            self.details.append({"summary": [], "pre": [], "capture": None})
        elif tag in ("summary", "pre") and self.details:
            self.details[-1]["capture"] = tag
        elif self.prompts and tag in ("h3", "pre"):
            self.prompts[-1]["capture"] = "role" if tag == "h3" else "content"
        if tag in ("dt", "dd"):
            self.meta_field, self.meta_text = tag, []
        if tag == "aside":
            self.asides.append({"heading": [], "items": [], "capture": None})
        elif self.asides and tag == "strong":
            self.asides[-1]["capture"] = "heading"
        elif self.asides and tag == "li":
            self.asides[-1]["items"].append([])
            self.asides[-1]["capture"] = "item"
        if tag == "a" and self.translation_depth is not None and "note-link" in classes:
            match = re.fullmatch(r"note-(\d+)(?:-\d+)?", attrs.get("id", ""))
            if match:
                number = int(match.group(1))
                self.marker = number
                label = attrs.get("aria-label", "")
                source_word = label.partition(": ")[2]
                reference = attrs.get("href", "").removeprefix("#")
                self.notes.setdefault(number, {"id": number, "source_word": source_word,
                                               "explanation": "", "citations": []})
                if reference.startswith("m-"):
                    citations = self.notes[number]["citations"]
                    if {"reference": reference} not in citations:
                        citations.append({"reference": reference})
                text = "".join(self.translation_parts)
                if self.translation_segments and not text:
                    self.translation_segments[-1]["note_ids"].append(number)
                else:
                    self.translation_segments.append({"text": text, "note_ids": [number]})
                self.translation_parts = []

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "h1":
            self.in_heading = False
        if tag == "details" and self.details:
            item = self.details.pop()
            self.records.append({"summary": "".join(item["summary"]), "pre": "".join(item["pre"])})
        elif tag in ("summary", "pre") and self.details:
            self.details[-1]["capture"] = None
        elif self.prompts and tag in ("h3", "pre"):
            self.prompts[-1]["capture"] = None
        if tag in ("dt", "dd") and self.meta_field:
            value = "".join(self.meta_text)
            if self.meta_field == "dt":
                self.meta_key = value
            elif self.meta_key:
                self.metadata.setdefault(self.meta_key, value)
            self.meta_field, self.meta_text = None, []
        if tag == "aside" and self.asides:
            item = self.asides.pop()
            self.notices.append({"heading": "".join(item["heading"]),
                                 "items": ["".join(parts) for parts in item["items"]]})
        elif self.asides and tag in ("strong", "li"):
            self.asides[-1]["capture"] = None
        if tag == "p":
            self.coverage_capture = False
        if tag == "a":
            self.marker = None
        if tag == "div":
            if self.prompts and self.prompts[-1]["depth"] == self.div_depth:
                item = self.prompts.pop()
                self.messages.append({"role": "".join(item["role"]).strip(),
                                      "content": "".join(item["content"])})
            if self.translation_depth == self.div_depth:
                text = "".join(self.translation_parts)
                if text or not self.translation_segments:
                    self.translation_segments.append({"text": text, "note_ids": []})
                self.translation_parts = []
                self.translation_depth = None
            self.div_depth -= 1

    def handle_data(self, value):
        if self.in_title:
            self.title.append(value)
        if self.in_heading:
            self.heading.append(value)
        if self.details and self.details[-1]["capture"]:
            self.details[-1][self.details[-1]["capture"]].append(value)
        elif self.prompts and self.prompts[-1]["capture"]:
            self.prompts[-1][self.prompts[-1]["capture"]].append(value)
        if self.meta_field:
            self.meta_text.append(value)
        if self.asides and self.asides[-1]["capture"]:
            item = self.asides[-1]
            (item["heading"] if item["capture"] == "heading" else item["items"][-1]).append(value)
        if self.coverage_capture:
            self.coverage.append(value)
        if self.translation_depth is not None and self.marker is None:
            self.translation_parts.append(value)


def _validation_warning(message):
    return isinstance(message, str) and message.startswith((
        "Annotation ", "Unexpected response fields were ignored:",
        "uncertainties must be an array", "An invalid uncertainty was excluded"))


def load_html_report(path) -> dict:
    """Recover our generated report's disclosed data without database access.

    The original prompt, model response, source and archive strings are kept
    exactly. Existing visible anchors are retained for replay diagnostics; call
    ``revalidate_report`` before rendering to rebuild complete annotation data.
    """
    parser = _ReportParser()
    parser.feed(Path(path).read_text(encoding="utf-8-sig"))
    parser.close()
    if "".join(parser.title) != "Fassaar · Translation report" or not parser.catalogue_present:
        raise ValueError("Cannot replay this file: it is not a generated Fassaar HTML report")
    disclosures = {}
    for record in parser.records:
        disclosures.setdefault(record["summary"], []).append(record["pre"])

    def text(title, required=False):
        values = disclosures.get(title, [])
        if not values and not required:
            return None
        if len(values) != 1:
            raise ValueError(f"Cannot replay Fassaar report: missing or duplicate {title}")
        return values[0]

    def data(title, default=None, required=False):
        value = text(title, required)
        if value is None:
            return deepcopy(default)
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(f"Cannot replay Fassaar report: invalid JSON in {title}") from exc

    source = text("Original Arabic text", required=True)
    if not source.strip():
        raise ValueError("Cannot replay Fassaar report: the original source text is empty")
    prepared = "".join(parser.heading) == "Catalogue and prompt preview"
    model_text = text(_RAW_TITLE, required=not prepared)
    matches = data("Lookup matches and candidate provenance", required=True)
    if not isinstance(matches, list):
        raise ValueError("Cannot replay Fassaar report: lookup matches must be an array")
    blocks = []
    for value in disclosures.get(_BLOCK_TITLE, []):
        try:
            block = json.loads(value)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("Cannot replay Fassaar report: invalid original catalogue record") from exc
        if not isinstance(block, dict) or not isinstance(block.get("reference"), str) or not isinstance(block.get("definition"), str):
            raise ValueError("Cannot replay Fassaar report: invalid original catalogue record")
        blocks.append(block)
    count = re.search(r"(\d+) meaning blocks (?:prepared|supplied) (?:for|to) the model", "".join(parser.coverage))
    if count is None or int(count.group(1)) != len(blocks):
        raise ValueError("Cannot replay Fassaar report: original catalogue blocks are missing or incomplete")
    if len({block["reference"] for block in blocks}) != len(blocks):
        raise ValueError("Cannot replay Fassaar report: duplicate meaning references")
    manifests = data("Retrieved, supplied and cited meaning references", {})
    if isinstance(manifests, dict) and isinstance(manifests.get("supplied"), list):
        order = {reference: index for index, reference in enumerate(manifests["supplied"])}
        blocks.sort(key=lambda block: order.get(block["reference"], len(order)))
    catalogue = {
        "blocks": blocks, "matches": matches,
        "sources": data("Lexicon sources and book metadata", []),
        "database": data("Lexicon database identity", {}),
    }
    for title, key in (("Full word priority and catalogue omissions", "selection"),
                       ("Local index and retrieval diagnostics", "retrieval_manifest")):
        value = data(title)
        if value is not None:
            catalogue[key] = value
    if isinstance(manifests, dict) and "supplied" in manifests:
        catalogue["supplied_references"] = deepcopy(manifests["supplied"])
    elif catalogue.get("retrieval_manifest", {}).get("supplied_references") is not None:
        catalogue["supplied_references"] = deepcopy(catalogue["retrieval_manifest"]["supplied_references"])
    # Every full record in generated HTML is a supplied record, including older
    # reports that predate explicit supplied-reference manifests.
    else:
        catalogue["supplied_references"] = [block["reference"] for block in blocks]
    notices = {item["heading"]: item["items"] for item in parser.notices}
    warnings = notices.get("Report warnings", [])
    catalogue["warnings"] = [warning for warning in warnings if not _validation_warning(warning)]
    prompt = {"messages": parser.messages}
    schema = data("Structured response schema")
    if schema is not None:
        prompt["response_schema"] = schema
    request = data("Exact provider request (credentials excluded)")
    if request is not None:
        prompt["request"] = request
    settings = {key: parser.metadata[label] for key, label in
                (("provider", "Provider"), ("model", "Model")) if label in parser.metadata}
    if "Output format" in parser.metadata:
        output_format = parser.metadata["Output format"].strip().lower()
        if output_format not in ("text", "json"):
            raise ValueError("Cannot replay Fassaar report: unknown output format")
        settings["output_format"] = output_format
        if output_format == "text" and "response_schema" not in prompt:
            prompt["response_schema"] = None
    report = {
        "format_version": 2, "status": "prepared" if prepared else
        "completed_with_warnings" if any(_validation_warning(warning) for warning in warnings) else "completed",
        "source_text": source, "target_language": parser.metadata.get("Target language", ""),
        "generated_at": parser.metadata.get("Generated", ""), "settings": settings,
        "catalogue": catalogue, "warnings": warnings, "prompt": prompt,
        "segments": parser.translation_segments, "notes": list(parser.notes.values()),
        "annotations": [], "unplaced_annotations": data("Unresolved annotations and validation reasons", []),
        "uncertainties": notices.get("Translation uncertainties", []), "summary": "",
        "timings": data("Processing timings (seconds)", {}), "manifests": manifests,
        "validation_warnings": [warning for warning in warnings if _validation_warning(warning)],
        "recovered_from_html": str(Path(path).resolve()),
    }
    if model_text is not None:
        report["model_response"] = {"text": model_text}
    if settings.get("output_format") == "text":
        report["contracts"] = {"output": TEXT_OUTPUT_VERSION}
    presentation = data("Report presentation and definition translations")
    if isinstance(presentation, dict):
        report["settings"].update(presentation.get("settings", {}))
        report["definition_translations"] = presentation.get("definition_translations", [])
        report["definition_translation_settings"] = presentation.get("definition_translation_settings", {})
    return report


def revalidate_report(report: dict, strict=False) -> dict:
    """Rebuild annotations from saved data; preserve prose, request and archive."""
    if report.get("status") == "prepared":
        raise ValueError("Cannot revalidate a preview: no original model response was generated")
    model_response = report.get("model_response")
    if not isinstance(model_response, dict) or not isinstance(model_response.get("text"), str) or not model_response["text"].strip():
        raise ValueError("Cannot revalidate this report: the original model response is missing")
    if not isinstance(report.get("catalogue"), dict) or not isinstance(report.get("source_text"), str):
        raise ValueError("Cannot revalidate this report: original source and catalogue data are required")
    result = deepcopy(report)
    previous_validation = list(result.get("validation_warnings", []))
    previous_unplaced = len(result.get("unplaced_annotations", []))
    previous_notes = len(result.get("notes", []))
    text_output = (result.get("settings", {}).get("output_format") == "text"
                   or result.get("contracts", {}).get("output") == TEXT_OUTPUT_VERSION)
    validate = validate_text_response if text_output else validate_response
    validated = validate(model_response["text"], result["catalogue"], result["source_text"],
                         strict_citations=strict)
    previous = set(previous_validation)
    warnings = [warning for warning in result.get("warnings", [])
                if warning not in previous and not _validation_warning(warning)]
    result["catalogue"]["warnings"] = [warning for warning in result["catalogue"].get("warnings", [])
                                         if warning not in previous and not _validation_warning(warning)]
    result.pop("validation_warnings", None)
    result.update(validated)
    result["warnings"] = list(dict.fromkeys(warnings + validated.get("validation_warnings", [])))
    result["status"] = "completed_with_warnings" if validated.get("validation_warnings") else "completed"
    result.setdefault("manifests", {})["cited"] = list(validated["cited_references"])
    result["revalidation"] = {
        "performed_at": datetime.now(timezone.utc).isoformat(), "offline": True,
        "output_format": "text" if text_output else "json",
        "previous_status": report.get("status"),
        "previous_validation_warning_count": len(previous_validation),
        "previous_unplaced_annotation_count": previous_unplaced,
        "placed_annotation_count": len(validated["annotations"]),
        "restored_annotation_count": max(0, len(validated["notes"]) - previous_notes),
    }
    return result
