"""Assemble a source-referenced Word review from caller-authored text."""

from __future__ import annotations

from hashlib import sha256
import re
from xml.etree import ElementTree as ET

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.common.word_document import create_word_package


_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def review_document_source_paths(data: object) -> list[str]:
    data = mapping(data, "input")
    check_keys(data, {"title", "sources", "sections"}, {"title", "sources", "sections"}, "input")
    sources = sequence(data["sources"], "sources")
    if not 1 <= len(sources) <= 100:
        raise InputError("sources must contain 1 to 100 entries")
    paths = []
    for index, raw in enumerate(sources):
        source = mapping(raw, f"sources[{index}]")
        check_keys(source, {"id", "path", "locator"}, {"id", "path", "locator"}, f"sources[{index}]")
        paths.append(text(source["path"], f"sources[{index}].path"))
    return list(dict.fromkeys(paths))


def create_review_document(data: object, source_bytes: dict[str, bytes]) -> bytes:
    """Create an unsigned draft; citations and engineering conclusions are unverified."""
    paths = review_document_source_paths(data)
    if any(path not in source_bytes for path in paths):
        raise InputError("source bytes are missing for at least one source path")
    data = mapping(data, "input")
    title = text(data["title"], "title")
    sources = {}
    for index, raw in enumerate(sequence(data["sources"], "sources")):
        source = mapping(raw, f"sources[{index}]")
        ident = text(source["id"], f"sources[{index}].id")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", ident) or ident.casefold() in {key.casefold() for key in sources}:
            raise InputError(f"sources[{index}].id must be a unique alphanumeric, hyphen or underscore identifier")
        path = text(source["path"], f"sources[{index}].path")
        locator = text(source["locator"], f"sources[{index}].locator")
        sources[ident] = (path, locator, sha256(source_bytes[path]).hexdigest())

    sections = sequence(data["sections"], "sections")
    if not 1 <= len(sections) <= 100:
        raise InputError("sections must contain 1 to 100 entries")
    paragraphs = [("title", title), ("notice", "DRAFT FOR REVIEW - UNSIGNED")]
    for index, raw in enumerate(sections):
        label = f"sections[{index}]"
        section = mapping(raw, label)
        check_keys(section, {"heading", "paragraphs"}, {"heading", "paragraphs"}, label)
        paragraphs.append(("heading", text(section["heading"], f"{label}.heading")))
        items = sequence(section["paragraphs"], f"{label}.paragraphs")
        if not 1 <= len(items) <= 100:
            raise InputError(f"{label}.paragraphs must contain 1 to 100 entries")
        for item_index, raw_item in enumerate(items):
            item_label = f"{label}.paragraphs[{item_index}]"
            item = mapping(raw_item, item_label)
            check_keys(item, {"text", "source_ids"}, {"text", "source_ids"}, item_label)
            value = text(item["text"], f"{item_label}.text")
            ids = [text(ident, f"{item_label}.source_ids") for ident in sequence(item["source_ids"], f"{item_label}.source_ids")]
            if len(ids) != len(set(ids)) or any(ident not in sources for ident in ids):
                raise InputError(f"{item_label}.source_ids must refer to distinct listed sources")
            paragraphs.append(("normal", value + (" [" + ", ".join(ids) + "]" if ids else "")))
    paragraphs.append(("heading", "Source register"))
    for ident, (path, locator, digest) in sources.items():
        paragraphs.append(("normal", f"[{ident}] {path} - {locator}; SHA-256 {digest}"))
    paragraphs.append(("normal", "Source references and authored conclusions require independent review. "
                       "This document does not establish approval or completion of any external action."))

    ET.register_namespace("w", _WORD)
    document = ET.Element(f"{{{_WORD}}}document")
    body = ET.SubElement(document, f"{{{_WORD}}}body")
    for role, value in paragraphs:
        paragraph = ET.SubElement(body, f"{{{_WORD}}}p")
        if role in {"title", "heading", "notice"}:
            properties = ET.SubElement(paragraph, f"{{{_WORD}}}pPr")
            ET.SubElement(properties, f"{{{_WORD}}}keepNext")
        run = ET.SubElement(paragraph, f"{{{_WORD}}}r")
        if role in {"title", "heading", "notice"}:
            properties = ET.SubElement(run, f"{{{_WORD}}}rPr")
            ET.SubElement(properties, f"{{{_WORD}}}b")
        ET.SubElement(run, f"{{{_WORD}}}t", {_XML_SPACE: "preserve"}).text = value
    ET.SubElement(body, f"{{{_WORD}}}sectPr")
    xml = ET.tostring(document, encoding="utf-8", xml_declaration=True)
    try:
        ET.fromstring(xml)
    except ET.ParseError as exc:
        raise InputError(f"document text contains invalid XML characters: {exc}") from exc
    return create_word_package(xml)
