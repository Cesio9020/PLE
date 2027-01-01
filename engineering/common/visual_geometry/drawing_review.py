"""Extract drawing review evidence and trace explicitly reviewed references."""

from __future__ import annotations

from collections import deque
import hashlib
import io
import math
import re
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


_SHEET_LABEL = re.compile(r"[A-Z]{1,3}-[0-9]{3}[A-Z]?")
_VIEW_LABEL = re.compile(r"[A-Z0-9]{1,3}")


def _point(values: object, label: str) -> list[float]:
    items = sequence(values, label)
    if len(items) != 4:
        raise InputError(f"{label} must contain four coordinates")
    result = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise InputError(f"{label} coordinates must be finite numbers")
        try:
            value = float(item)
        except OverflowError as exc:
            raise InputError(f"{label} coordinates must be finite numbers") from exc
        if not math.isfinite(value):
            raise InputError(f"{label} coordinates must be finite numbers")
        result.append(value)
    if result[0] >= result[2] or result[1] >= result[3]:
        raise InputError(f"{label} must have increasing bounds")
    return result


def _page_number(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InputError(f"{label} must be a positive integer")
    return value


def _overlap(a: list[float], b: list[float]) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def extract_review_markups(data: object, log_bytes: bytes, pdf_bytes: dict[str, bytes]) -> dict:
    """Reconcile an XML markup log with selected PDF annotations and text candidates."""
    data = mapping(data, "input")
    check_keys(data, {"review_log_path", "drawings"}, {"review_log_path", "drawings"}, "input")
    log_path = text(data["review_log_path"], "review_log_path")
    if not isinstance(log_bytes, bytes) or b"<!DOCTYPE" in log_bytes.upper() or b"<!ENTITY" in log_bytes.upper():
        raise InputError("review log must be XML bytes without a DTD or entities")
    try:
        root = ElementTree.fromstring(log_bytes)
    except ElementTree.ParseError as exc:
        raise InputError(f"review log XML is invalid: {exc}") from exc
    if root.tag != "markup_log":
        raise InputError("review log root must be markup_log")
    package = text(root.get("package"), "markup_log package")
    comments = []
    ids = set()
    references = set()
    for item in root.findall("comment"):
        comment_id = text(item.get("id"), "comment id")
        ref = text(item.get("markup_ref"), f"{comment_id} markup_ref")
        if comment_id in ids or ref in references:
            raise InputError("comment IDs and markup references must each be unique")
        ids.add(comment_id)
        references.add(ref)
        fields = {}
        for child in item:
            if child.tag in fields or len(child):
                raise InputError(f"{comment_id} has duplicate or nested fields")
            fields[child.tag] = (child.text or "").strip()
        comments.append({"comment_id": comment_id, "markup_ref": ref, "attributes": dict(item.attrib),
                         "fields": fields, "annotations": []})
    if not comments:
        raise InputError("review log has no comments")
    by_ref = {item["markup_ref"]: item for item in comments}
    drawings = sequence(data["drawings"], "drawings")
    if not drawings:
        raise InputError("drawings must not be empty")
    sheet_ids = set()
    paths = set()
    annotations = []
    callouts = []
    sources = []
    for raw in drawings:
        drawing = mapping(raw, "drawing")
        check_keys(drawing, {"sheet", "pdf_path"}, {"sheet", "pdf_path", "views"}, "drawing")
        sheet = text(drawing["sheet"], "drawing.sheet")
        path = text(drawing["pdf_path"], "drawing.pdf_path")
        if sheet in sheet_ids or path in paths:
            raise InputError("drawing sheets and PDF paths must each be unique")
        sheet_ids.add(sheet)
        paths.add(path)
        views = []
        seen_views = set()
        for raw_view in sequence(drawing.get("views", []), f"{sheet}.views"):
            view = mapping(raw_view, "view")
            check_keys(view, {"id", "page", "bounds", "evidence"}, {"id", "page", "bounds", "evidence"}, "view")
            view_id = text(view["id"], "view.id")
            if view_id in seen_views:
                raise InputError(f"{sheet} has duplicate view IDs")
            seen_views.add(view_id)
            views.append({"id": view_id, "page": _page_number(view["page"], "view.page"),
                          "bounds": _point(view["bounds"], "view.bounds"),
                          "evidence": text(view["evidence"], "view.evidence")})
        if path not in pdf_bytes or not isinstance(pdf_bytes[path], bytes):
            raise InputError(f"PDF bytes missing for {path}")
        source = pdf_bytes[path]
        try:
            reader = PdfReader(io.BytesIO(source), strict=True)
            if reader.is_encrypted:
                raise InputError(f"{path}: encrypted PDF is not supported")
            page_count = len(reader.pages)
            if not page_count:
                raise InputError(f"{path}: PDF has no pages")
            if any(view["page"] > page_count for view in views):
                raise InputError(f"{sheet}: view page is outside the PDF")
            sources.append({"sheet": sheet, "path": path, "sha256": hashlib.sha256(source).hexdigest(),
                            "pages": page_count, "views": views})
            for page_no, page in enumerate(reader.pages, 1):
                page_views = [v for v in views if v["page"] == page_no]
                raw_annots = page.get("/Annots") or []
                annot_list = raw_annots.get_object() if hasattr(raw_annots, "get_object") else raw_annots
                for ref in annot_list or []:
                    annot = ref.get_object() if hasattr(ref, "get_object") else ref
                    if not isinstance(annot, dict):
                        continue
                    rect = _point(list(annot.get("/Rect", [])), f"{path} annotation rectangle")
                    color = annot.get("/C")
                    raw_contents = str(annot.get("/Contents", "") or "")
                    if not raw_contents.strip() and annot.get("/RC"):
                        raw_contents = " ".join(re.sub(r"<[^>]+>", " ", str(annot.get("/RC") or "")).split())
                    entry = {
                        "sheet": sheet, "pdf_path": path, "page": page_no,
                        "id": str(annot.get("/NM", "")), "subtype": str(annot.get("/Subtype", "")),
                        "author": str(annot.get("/T", "")), "contents": raw_contents,
                        "modified": str(annot.get("/M", "")),
                        "color": [float(x) for x in color] if color is not None else None,
                        "rect": rect,
                        "view_candidates": [v["id"] for v in page_views if _overlap(rect, v["bounds"])],
                    }
                    annotations.append(entry)
                    if entry["id"] in by_ref:
                        by_ref[entry["id"]]["annotations"].append(entry)

                fragments = []

                def visit(fragment, cm, tm, _font, size):
                    value = fragment.strip()
                    if not value:
                        return
                    x = float(tm[4] * cm[0] + tm[5] * cm[2] + cm[4])
                    y = float(tm[4] * cm[1] + tm[5] * cm[3] + cm[5])
                    if not all(math.isfinite(v) for v in (x, y, float(size))):
                        raise InputError(f"{path}: non-finite text position")
                    fragments.append({"text": value, "x": x, "y": y, "font_size": float(size)})

                page.extract_text(visitor_text=visit)
                for fragment in fragments:
                    if not _SHEET_LABEL.fullmatch(fragment["text"]):
                        continue
                    x, y = fragment["x"], fragment["y"]
                    nearby = [f for f in fragments if _VIEW_LABEL.fullmatch(f["text"])
                              and abs(f["x"] - x) <= 25 and 0 < f["y"] - y <= 30]
                    callouts.append({
                        "sheet": sheet, "pdf_path": path, "page": page_no,
                        "target_sheet_text": fragment["text"], "position": [x, y],
                        "source_view_candidates": [v["id"] for v in page_views
                                                   if v["bounds"][0] <= x <= v["bounds"][2]
                                                   and v["bounds"][1] <= y <= v["bounds"][3]],
                        "nearby_view_label_candidates": [
                            {"text": f["text"], "position": [f["x"], f["y"]]} for f in nearby
                        ],
                    })
        except (PdfReadError, OSError, EOFError) as exc:
            raise InputError(f"{path}: PDF could not be read: {exc}") from exc
    for comment in comments:
        matches = comment["annotations"]
        comment["match_status"] = "missing" if not matches else "unique" if len(matches) == 1 else "multiple"
        author = comment["fields"].get("author", "").strip()
        for match in matches:
            match["author_matches_log"] = (
                author.casefold() == match["author"].strip().casefold()
                if author and match["author"].strip() else None
            )
    return {
        "status": "partial", "package": package,
        "log": {"path": log_path, "sha256": hashlib.sha256(log_bytes).hexdigest(),
                "attributes": dict(root.attrib)},
        "drawings": sources, "comments": comments,
        "unmatched_annotations": [a for a in annotations if a["id"] not in by_ref],
        "callout_text_candidates": callouts,
        "limitations": (
            "Exact annotation IDs are reconciled only against supplied PDFs. View bounds are caller-supplied. "
            "Sheet-like text and nearby labels are candidates, not verified callouts; text extraction can miss "
            "graphics, fonts or embedded images. This does not establish comment validity, view ownership, "
            "reference completeness, design decisions or approval."
        ),
    }


def trace_drawing_impacts(data: object) -> dict:
    """Trace changed views through caller-reviewed references, preserving view granularity."""
    data = mapping(data, "input")
    keys = {"package", "views", "references", "changed_views", "coverage_evidence"}
    check_keys(data, keys, keys, "input")
    package = text(data["package"], "package")
    evidence = text(data["coverage_evidence"], "coverage_evidence")

    def node(raw: object, label: str) -> tuple[str, str]:
        value = mapping(raw, label)
        check_keys(value, {"sheet", "view"}, {"sheet", "view"}, label)
        return text(value["sheet"], f"{label}.sheet"), text(value["view"], f"{label}.view")

    views = [node(item, "view") for item in sequence(data["views"], "views")]
    if not views or len(views) != len(set(views)):
        raise InputError("views must be nonempty and unique")
    nodes = set(views)
    changes = [node(item, "changed_view") for item in sequence(data["changed_views"], "changed_views")]
    if not changes or len(changes) != len(set(changes)) or not set(changes) <= nodes:
        raise InputError("changed_views must be nonempty, unique, and listed in views")
    reverse = {view: [] for view in views}
    edges = set()
    for raw in sequence(data["references"], "references"):
        ref = mapping(raw, "reference")
        check_keys(ref, {"from", "to", "evidence"}, {"from", "to", "evidence"}, "reference")
        source, target = node(ref["from"], "reference.from"), node(ref["to"], "reference.to")
        locator = text(ref["evidence"], "reference.evidence")
        if source not in nodes or target not in nodes:
            raise InputError("reference endpoints must be listed in views")
        if (source, target) in edges:
            raise InputError("duplicate reference")
        edges.add((source, target))
        reverse[target].append((source, locator))
    queue = deque(changes)
    paths = {change: [] for change in changes}
    while queue:
        target = queue.popleft()
        for source, locator in reverse[target]:
            if source not in paths:
                paths[source] = [{"from": {"sheet": source[0], "view": source[1]},
                                  "to": {"sheet": target[0], "view": target[1]},
                                  "evidence": locator}] + paths[target]
                queue.append(source)
    changed_sheets = {sheet for sheet, _ in changes}
    return {
        "status": "partial", "package": package, "coverage_evidence": evidence,
        "changed_views": [{"sheet": s, "view": v} for s, v in changes],
        "affected_views": [{"sheet": s, "view": v, "reference_path_to_change": paths[(s, v)]}
                           for s, v in sorted(paths)],
        "changed_sheets": sorted(changed_sheets),
        "impacted_sheets": sorted({s for s, _ in paths} - changed_sheets),
        "limitations": (
            "Only supplied views and reviewed references are traced. Evidence and completeness are not "
            "verified; this does not decide which comments are valid or require changes."
        ),
    }
