"""Inspect SpecsIntact source and assemble explicitly edited paragraphs."""

from __future__ import annotations

from copy import deepcopy
from difflib import SequenceMatcher
from hashlib import sha256
from io import BytesIO
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from engineering.common.package_review import _bounded_zip
from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.common.word_document import create_word_package


_BLOCKS = {"TTL", "TXT", "ITM", "OLI", "LST", "ORG", "RID", "RTL", "DTA"}
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{_WORD_NS}}}"


def _read_docx(content: bytes) -> list[str]:
    with zipfile.ZipFile(BytesIO(content)) as archive:
        members = _bounded_zip(archive)
        names = [entry.filename for entry in members]
        if len(set(names)) != len(names):
            raise ValueError("DOCX has duplicate members")
        root = ET.fromstring(archive.read("word/document.xml"))
        body = root.find(_W + "body")
        if body is None:
            raise ValueError("DOCX has no document body")
        return ["".join(node.text or "" for node in paragraph.iter(_W + "t"))
                for paragraph in body.iter(_W + "p")]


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
    check_keys(data, {"source_path"}, fields, "input")
    root, blocks = _read_guide(source)
    evidence = text(data["source_evidence"], "source_evidence") if data.get("source_evidence") is not None else None
    return {
        "status": "partial",
        "source_path": text(data["source_path"], "source_path"),
        "source_evidence": evidence,
        "missing_inputs": ["source_evidence"] if evidence is None else [],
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


def review_ufgs_flags(data: object, source: bytes, draft: bytes) -> dict:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence", "draft_path", "draft_evidence"}
    check_keys(data, {"source_path", "draft_path"}, fields, "input")
    source_path = text(data["source_path"], "source_path")
    source_evidence = text(data["source_evidence"], "source_evidence") if data.get("source_evidence") is not None else None
    draft_path = text(data["draft_path"], "draft_path")
    draft_evidence = text(data["draft_evidence"], "draft_evidence") if data.get("draft_evidence") is not None else None
    missing_inputs = [key for key in ("source_evidence", "draft_evidence") if data.get(key) is None]
    root, indexed = _read_guide(source)
    blocks = [block for block in indexed if "NTE" not in block["ancestors"]]
    if len(blocks) > 20000:
        raise InputError("guide contains more than 20000 indexed non-note blocks")
    try:
        paragraphs = _read_docx(draft)
    except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InputError(f"unreadable draft DOCX: {exc}") from exc
    expected = " ".join((root.findtext("SCN") or "").upper().split())
    first = next((" ".join(p.upper().split()) for p in paragraphs if p.strip()), "")
    if not expected or first != expected:
        raise InputError("draft first paragraph does not match the guide section number")

    def tokens(value: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]{3,}", value.lower()[:4000]))

    block_tokens = [tokens(block["text"]) for block in blocks]
    flagged = []
    for index, paragraph in enumerate(paragraphs):
        reasons = []
        if re.search(r"[\[\]]|_{3,}", paragraph):
            reasons.append("bracket_or_blank")
        if re.search(r"\bNOTE\s*:", paragraph, re.I):
            reasons.append("note_marker")
        if reasons:
            flagged.append((index, paragraph, reasons))
    results = []
    for index, paragraph, reasons in flagged[:200]:
        words = tokens(paragraph)
        shortlist = []
        for block_index, candidate_words in enumerate(block_tokens):
            shared = len(words & candidate_words)
            if shared >= 2:
                shortlist.append((shared / max(1, len(words | candidate_words)), block_index))
        shortlist.sort(key=lambda item: (-item[0], item[1]))
        matches = []
        for _, block_index in shortlist[:30]:
            block = blocks[block_index]
            score = SequenceMatcher(None, paragraph.lower()[:4000], block["text"].lower()[:4000],
                                    autojunk=False).ratio()
            if score >= 0.3:
                matches.append((score, block_index))
        matches.sort(key=lambda item: (-item[0], item[1]))
        candidates = []
        for score, block_index in matches[:3]:
            block = blocks[block_index]
            candidates.append({
                "similarity": round(score, 4), "source_id": block["id"], "tag": block["tag"],
                "ancestors": block["ancestors"], "text": block["text"], "xml": block["xml"],
                "preceding_text": block["preceding_text"], "following_text": block["following_text"],
                "previous_block": blocks[block_index - 1] if block_index else None,
                "next_block": blocks[block_index + 1] if block_index + 1 < len(blocks) else None,
            })
        results.append({"paragraph_number": index + 1, "text": paragraph, "reasons": reasons,
                        "previous_paragraph": paragraphs[index - 1] if index else None,
                        "next_paragraph": paragraphs[index + 1] if index + 1 < len(paragraphs) else None,
                        "guide_candidates": candidates})
    return {
        "status": "partial", "source_path": source_path, "source_evidence": source_evidence,
        "source_sha256": sha256(source).hexdigest(), "draft_path": draft_path,
        "draft_evidence": draft_evidence, "draft_sha256": sha256(draft).hexdigest(),
        "section_number": expected, "flagged_count": len(flagged), "truncated": len(flagged) > 200,
        "flags": results, "missing_inputs": missing_inputs,
        "limitations": (
            "Flags bracket, underscore-blank and NOTE: markers only. Similarity-ranked guide blocks "
            "are candidates, not verified provenance; no match does not mean text is new. Neighboring "
            "blocks may not be alternative choices. Review the original guide, adjacent markup, project "
            "criteria and all unflagged text. This does not select or edit options, detect every damaged "
            "choice, verify source currency, or establish completeness or compliance."
        ),
    }


def review_ufgs_decisions(data: object, source: bytes) -> dict:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence", "source_sha256", "decisions"}
    check_keys(data, {"source_path", "source_sha256"}, fields, "input")
    path = text(data["source_path"], "source_path")
    evidence = text(data["source_evidence"], "source_evidence") if data.get("source_evidence") is not None else None
    missing_inputs = [key for key in ("source_evidence", "decisions") if data.get(key) is None]
    digest = sha256(source).hexdigest()
    if text(data["source_sha256"], "source_sha256") != digest:
        raise InputError("source_sha256 does not match the guide")
    _, blocks = _read_guide(source)
    eligible = {block["id"]: block for block in blocks if "NTE" not in block["ancestors"]}
    reviewed = {}
    issues = []
    decisions_known = data.get("decisions") is not None
    raw_decisions = sequence(data["decisions"], "decisions") if decisions_known else []
    for index, raw in enumerate(raw_decisions):
        label = f"decisions[{index}]"
        row = mapping(raw, label)
        check_keys(row, {"source_id"}, {"source_id", "action", "evidence", "text"}, label)
        ident = text(row["source_id"], f"{label}.source_id")
        if ident not in eligible or ident in reviewed:
            raise InputError(f"{label}.source_id must uniquely identify a non-note guide block")
        action = text(row["action"], f"{label}.action") if row.get("action") is not None else None
        if action is not None and action not in {"retain", "edit", "omit"}:
            raise InputError(f"{label}.action must be retain, edit or omit")
        decision_evidence = text(row["evidence"], f"{label}.evidence") if row.get("evidence") is not None else None
        row_missing = [key for key in ("action", "evidence") if row.get(key) is None]
        if action == "edit":
            value = text(row["text"], f"{label}.text") if row.get("text") is not None else None
            if value is None:
                row_missing.append("text")
        elif action in {"retain", "omit"}:
            if "text" in row:
                raise InputError(f"{label}.text is only allowed for edit decisions")
            value = eligible[ident]["text"] if action == "retain" else ""
        else:
            value = text(row["text"], f"{label}.text") if row.get("text") is not None else None
        missing_inputs.extend(f"{label}.{key}" for key in row_missing)
        if action in {"retain", "edit"} and value is not None and re.search(r"[\[\]]|_{3,}", value):
            issues.append(f"{ident}: retained text contains brackets or a blank")
        block = eligible[ident]
        if action == "retain" and (re.search(r"<(?:MET|ENG|TAI)\b", block["xml"])
                                   or re.search(r"\[\s*$", block["preceding_text"])
                                   or re.match(r"\s*\]", block["following_text"])):
            issues.append(f"{ident}: retained guide block has unit, tailoring or adjacent choice markup")
        reviewed[ident] = {"source_id": ident, "action": action, "evidence": decision_evidence,
                           "text": value if action != "omit" else None, "missing_inputs": row_missing}
    missing = [ident for ident in eligible if ident not in reviewed or reviewed[ident]["missing_inputs"]]
    return {"status": "partial", "source_path": path, "source_evidence": evidence, "sha256": digest,
            "indexed_blocks": len(eligible), "decisions": list(reviewed.values()) if decisions_known else None,
            "undecided_source_ids": missing, "issues": issues, "missing_inputs": missing_inputs,
            "comparison": "decisions_incomplete_or_flagged" if missing or issues or missing_inputs else "all_indexed_blocks_decided",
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
    return create_word_package(document.encode("utf-8"))
