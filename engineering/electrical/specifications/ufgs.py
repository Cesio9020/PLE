"""Inspect SpecsIntact source and assemble explicitly edited paragraphs."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


_BLOCKS = {"TTL", "TXT", "ITM", "OLI", "LST", "ORG", "RID", "RTL", "DTA"}
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _read_guide(source: bytes) -> tuple[ET.Element, list[dict]]:
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise InputError(f"invalid SpecsIntact XML: {exc}") from exc
    if root.tag != "SEC":
        raise InputError("guide root must be SEC")
    blocks = []

    def walk(node: ET.Element, path: str, ancestors: list[str], previous: str) -> None:
        if node.tag in _BLOCKS:
            fragment = deepcopy(node)
            fragment.tail = None
            blocks.append({
                "id": path, "tag": node.tag, "ancestors": ancestors,
                "text": " ".join("".join(node.itertext()).split()),
                "xml": ET.tostring(fragment, encoding="unicode"),
                "preceding_text": previous, "following_text": node.tail or "",
            })
            return
        prior = node.text or ""
        for index, child in enumerate(node):
            walk(child, f"{path}/{index}", [*ancestors, node.tag], prior)
            prior = child.tail or ""

    for index, child in enumerate(root):
        if child.tag == "PRT":
            walk(child, str(index), ["SEC"], "")
    return root, blocks


def inspect_ufgs(data: object, source: bytes) -> dict:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence"}
    check_keys(data, fields, fields, "input")
    root, blocks = _read_guide(source)
    return {
        "status": "partial",
        "source_path": text(data["source_path"], "source_path"),
        "source_evidence": text(data["source_evidence"], "source_evidence"),
        "sha256": sha256(source).hexdigest(),
        "section_number": root.findtext("SCN"),
        "section_title": root.findtext("STL"),
        "tags": sorted({element.tag for element in root.iter()}),
        "blocks": blocks,
        "limitations": (
            "Blocks are an index into the unmodified guide, not a tailored specification. "
            "Review the complete original XML, including notes, tables, adjacent text, brackets, "
            "tailoring and unit tags. A block can contain nested inline markup; the displayed "
            "text combines alternatives and is not an instruction to retain them."
        ),
    }


def review_ufgs_decisions(data: object, source: bytes) -> dict:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence", "source_sha256", "decisions"}
    check_keys(data, fields, fields, "input")
    path = text(data["source_path"], "source_path")
    evidence = text(data["source_evidence"], "source_evidence")
    digest = sha256(source).hexdigest()
    if text(data["source_sha256"], "source_sha256") != digest:
        raise InputError("source_sha256 does not match the guide")
    _, blocks = _read_guide(source)
    eligible = {block["id"]: block for block in blocks if "NTE" not in block["ancestors"]}
    reviewed = {}
    issues = []
    for index, raw in enumerate(sequence(data["decisions"], "decisions")):
        label = f"decisions[{index}]"
        row = mapping(raw, label)
        check_keys(row, {"source_id", "action", "evidence"}, {"source_id", "action", "evidence", "text"}, label)
        ident = text(row["source_id"], f"{label}.source_id")
        if ident not in eligible or ident in reviewed:
            raise InputError(f"{label}.source_id must uniquely identify a non-note guide block")
        action = text(row["action"], f"{label}.action")
        if action not in {"retain", "edit", "omit"}:
            raise InputError(f"{label}.action must be retain, edit or omit")
        decision_evidence = text(row["evidence"], f"{label}.evidence")
        if action == "edit":
            value = text(row.get("text"), f"{label}.text")
        else:
            if "text" in row:
                raise InputError(f"{label}.text is only allowed for edit decisions")
            value = eligible[ident]["text"] if action == "retain" else ""
        if action != "omit" and re.search(r"[\[\]]|_{3,}", value):
            issues.append(f"{ident}: retained text contains brackets or a blank")
        block = eligible[ident]
        if action == "retain" and (re.search(r"<(?:MET|ENG|TAI)\b", block["xml"])
                                   or re.search(r"\[\s*$", block["preceding_text"])
                                   or re.match(r"\s*\]", block["following_text"])):
            issues.append(f"{ident}: retained guide block has unit, tailoring or adjacent choice markup")
        reviewed[ident] = {"source_id": ident, "action": action, "evidence": decision_evidence,
                           "text": value if action != "omit" else None}
    missing = [ident for ident in eligible if ident not in reviewed]
    return {"status": "partial", "source_path": path, "source_evidence": evidence, "sha256": digest,
            "indexed_blocks": len(eligible), "decisions": list(reviewed.values()),
            "undecided_source_ids": missing, "issues": issues,
            "comparison": "decisions_incomplete_or_flagged" if missing or issues else "all_indexed_blocks_decided",
            "limitations": "Checks decisions on indexed non-note text blocks, not all XML semantics. "
            "It cannot establish that omitted provisions, cross-block alternatives, notes, tables, references, "
            "units, technical edits or project choices are correct. Evidence and completeness require review."}


def create_ufgs_docx(data: object, source: bytes) -> bytes:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence", "source_sha256", "paragraphs"}
    check_keys(data, fields, fields, "input")
    text(data["source_path"], "source_path")
    text(data["source_evidence"], "source_evidence")
    if text(data["source_sha256"], "source_sha256") != sha256(source).hexdigest():
        raise InputError("source_sha256 does not match the guide")
    root, blocks = _read_guide(source)
    by_id = {block["id"]: block for block in blocks}
    paragraphs = []
    retained = False
    for index, raw in enumerate(sequence(data["paragraphs"], "paragraphs")):
        label = f"paragraphs[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"text", "source_id", "evidence"}, {"text", "source_id", "evidence"}, label)
        value = text(item["text"], f"{label}.text")
        text(item["evidence"], f"{label}.evidence")
        source_id = item["source_id"]
        if source_id is not None:
            source_id = text(source_id, f"{label}.source_id")
            if source_id not in by_id:
                raise InputError(f"{label}.source_id is not in this guide")
            block = by_id[source_id]
            if "NTE" in block["ancestors"]:
                raise InputError(f"{label} cites a specifier note, not specification text")
            original = block["text"]
            if len(original) >= 30 and original in " ".join(value.split()):
                retained = True
        if re.search(r"[\[\]]|_{3,}", value):
            raise InputError(f"{label} contains an unresolved bracket or blank")
        paragraphs.append(value)
    if not retained:
        raise InputError("at least one substantive original guide paragraph must be retained")
    if len(paragraphs) < 7 or paragraphs[0] != (root.findtext("SCN") or "").strip():
        raise InputError("first paragraph must match the guide's literal section number")
    if paragraphs[-1] != "-- End of Section --":
        raise InputError("last paragraph must be -- End of Section --")
    for part in ("PART 1   GENERAL", "PART 2   PRODUCTS", "PART 3   EXECUTION"):
        if paragraphs.count(part) != 1:
            raise InputError(f"paragraphs must contain exactly one {part!r}")
    if not (paragraphs.index("PART 1   GENERAL") < paragraphs.index("PART 2   PRODUCTS")
            < paragraphs.index("PART 3   EXECUTION")):
        raise InputError("part headings must appear in order")
    document = (
        f'<w:document xmlns:w="{_WORD_NS}"><w:body>'
        + "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(value)}</w:t></w:r></w:p>'
                  for value in paragraphs)
        + "</w:body></w:document>"
    )
    try:
        ET.fromstring(document)
    except ET.ParseError as exc:
        raise InputError(f"paragraphs contain invalid XML characters: {exc}") from exc
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0" encoding="UTF-8"?>'
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                         '</Types>')
        archive.writestr("_rels/.rels",
                         '<?xml version="1.0" encoding="UTF-8"?>'
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                         '</Relationships>')
        archive.writestr("word/document.xml", document.encode("utf-8"))
    return output.getvalue()
