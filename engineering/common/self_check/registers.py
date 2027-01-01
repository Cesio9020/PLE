"""Audit requirements-register deliverables against scanned project documents."""

from __future__ import annotations

import csv
import io
import json
from pathlib import PurePosixPath
import re
from typing import Any, NamedTuple

from openpyxl import load_workbook

from engineering.common.register_review import LABELLED, SECTION, SPECIFIC, _plain, _references, _tokens
from engineering.common.self_check.current_documents import ROUTINE, STATUS
from engineering.common.self_check.documents import Document, Table

SHOWN = 5
MAX_SCAN_ROWS = 2000
REGISTER_NAME = re.compile(
    r"(?:req(?:uirement)?s?|compliance|verification|criteria|constraints?|design[-_ ]?basis)"
    r"[-_ ]?(?:reg(?:ister)?|matrix|log|table|list|sheet)\b"
    r"|\bregister\b|^(?:requirements?|constraints?|compliance)$",
    re.I,
)
REGISTER_REQUIRED_ASK = re.compile(
    r"\b(?:requirements?|compliance|constraints?|criteria)\s+(?:register|matrix)\b",
    re.I,
)
ID_COL = re.compile(r"^(?:req(?:uirement)?|item|criterion|constraint|entry|row)?[-_ ]?(?:id|no\.?|number|code|ref(?:erence)?)$", re.I)
SOURCE_COL = re.compile(r"\b(?:source|document|doc|file|reference|ref|basis|origin|authority|spec(?:ification)?|drawing|sheet)\b", re.I)
CLAUSE_COL = re.compile(r"\b(?:clause|section|sect|sec|article|paragraph|para|location|locator|citation|cite|page|table|item)\b", re.I)
REQ_COL = re.compile(r"\b(?:requirement|criterion|criteria|constraint|description|statement|parameter|limit|rule|disposition|family)\b", re.I)
VALUE_COL = re.compile(r"\b(?:value|limit|threshold|target|numeric|allowable|cap|max(?:imum)?|min(?:imum)?)\b", re.I)
NON_VALUE_COL = re.compile(r"\b(?:description|statement|requirement|note|comment|rationale|status|unit|units|clause|source|id)\b", re.I)
PLACEHOLDER = re.compile(r"^(?:tbd|todo|tba|n/?a|none|unknown|pending|\?+|-+)$|\{[A-Za-z_][A-Za-z0-9_]{1,40}\}", re.I)
EXTERNAL_STANDARD = re.compile(
    r"\b(?:ASCE|AISC|ACI|AISI|ASHRAE|ASME|ASTM|ANSI|AWS|API|AWWA|DOE|EPA|FM|IBC|IEC|IEEE|IFC|IMC|IPC|ISO|NEC|NEMA|NFPA|NIST|OSHA|SDI|SMACNA|TIA|UL)\b",
    re.I,
)
PROJECT_DOC_HINT = re.compile(
    r"\.(?:pdf|docx?|xlsx?|xlsm|csv|txt|md|eml|dxf|json)\b"
    r"|\b(?:rfi|addend(?:um|a)|memo(?:randum)?|letter|email|report|register|schedule|bod|basis of design|bulletin|submittal|correspondence|rev(?:ision)?\s*[a-z0-9])\b",
    re.I,
)
DOC_CODE = re.compile(r"\b[A-Z]{2,6}[-_ ]\d{2,4}(?:[-_ .][A-Z0-9]{1,6})*\b")
_LABEL_WORDS = "|".join(LABELLED.values())
_DOC_LABEL_REF = re.compile(
    rf"\b(?P<kind>{_LABEL_WORDS})s?\.?\s*(?P<id>(?:[A-Z]{{1,4}}[.\-]?)?\d+(?:[.\-]\d+)*[A-Z]?|[A-Z](?![a-z]))",
    re.I,
)
_DOC_SEC_REF = re.compile(
    rf"(?:\b(?:{SECTION.removesuffix('|§')})s?\.?|§)\s*(?P<id>(?:[A-Z]{{1,4}}[.\-]?)?\d+(?:[.\-]\d+)*[A-Z]?)",
    re.I,
)
_DOC_MULTI_ID = re.compile(r"(?<![\w.\-])(?P<id>(?:[A-Z]{1,4}[.\-])?\d+(?:[.\-]\d+)+[A-Z]?)(?!\w|[.\-]\d)", re.I)
_DOC_HEADING_NUM = re.compile(r"(?m)^[ \t]*(?P<id>\d{1,3}[A-Z]?)[.):]?[ \t]+[^\W\d_]")
_NUMBER_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:[eE][+-]\d{1,2}|(?<=\.\d)[eE]\d{1,2})?(?![A-Za-z0-9_.])"
)


def _is_hyphenated_code_number(text: str, start: int) -> bool:
    """Return True when a number is preceded by an identifier/date hyphen (e.g. P-101, 7-16), False for unary minus (e.g. (-0.0000362)."""
    return start >= 2 and text[start - 1] == "-" and text[start - 2].isalnum()
_XML_COMBINED_SUBCLAUSE_RE = re.compile(r"\b\d+(?:\.\d+)+(?:\([A-Za-z0-9ivxIVX]+\))+")
_IFC_SCHEMA_CLAUSE_RE = re.compile(r"\b(?:pset_\w+|qto_\w+|ifc[a-z]\w+)\b", re.I)
_XLSX_LOCATOR_WORD_RE = re.compile(
    r"\b(?:sheet\d*|tab\d*|table\d*|tbl\d*|note|sec|section|clause|row|col|column|cell|header|schedule|summary|part|appendix|annex|item|line|page)\b",
    re.I,
)
_PART_MARK_CLAUSE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./xX\-]{1,18}$")
_NEG_SMALL_CONST_RE = re.compile(r"^\s*-\s*(?:0\.0{3,}\d+|\d+(?:\.\d+)?[eE]-0*(?:[4-9]|\d{2,}))\b")
_PAREN_CONVERSION = re.compile(r"\d[^()\n]{0,24}\(\s*[-+]?(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)")
_BARE_SUBCLAUSE_RE = re.compile(r"^\s*\([A-Za-z0-9ivxIVX]+\)(?:\s*\([A-Za-z0-9ivxIVX]+\))*\s*$")
_BOOLEAN_VALUE_RE = re.compile(
    r"^(?:yes|no|true|false|ok|pass|passed|applied|compliant|included|checked|verified|required)$",
    re.I,
)
_INDIRECT_REPLACES = re.compile(
    r"\b(?:supersed\w*|replac(?:es|ed\s+by)|cancels?|cancell?ed|withdraws?|withdrawn|rescind\w*|no\s+longer\s+(?:valid|current|applicable|in\s+effect))\b",
    re.I,
)
_PASSIVE_REPLACES = re.compile(
    r"^(?:superseded|replaced\s+by|withdrawn|cancell?ed|rescinded|no\s+longer\s+(?:valid|current|applicable|in\s+effect))$",
    re.I,
)
_SECTION_QUALIFIER = re.compile(
    r"\b(?:section|clause|article|table|figure|paragraph|para|item|part|sec\.?|note)\s+[A-Z0-9.\-]+\s+of\b",
    re.I,
)
_GOVERNING_PROSE_EXTS = frozenset({".pdf", ".docx", ".md", ".txt", ".eml", ".html", ".htm"})
_GOVERNING_NAME_HINT = re.compile(
    r"addend|rfi|amend|memo|email|spec|criteria|bod|basis|bulletin|notice|schedule|letter|correspond|contract|req|design|report|verif|register",
    re.I,
)
MAX_INDEXED_NUMBERS = 4000


class SourceDocIndex(NamedTuple):
    name: str
    aliases: frozenset[str]
    status_flag: str  # empty when no superseded/draft/cancelled status word found
    text_chars: int
    clause_ids: frozenset[str]
    superseded_by: str = ""  # another current project doc explicitly declaring this doc superseded/withdrawn
    numbers: frozenset[str] = frozenset()  # canonical significant numeric strings found in doc text
    sheet_names: frozenset[str] = frozenset()  # normalized worksheet titles for .xlsx/.xlsm sources
    xml_text: str = ""  # lowercased plain text for .xml sources to check contiguous section(sub) strings


def _norm_id(identifier: str) -> str:
    base = re.sub(r"\(.*", "", _plain(identifier).strip()).lower()
    if base.isdigit():
        return str(int(base))
    return base


def _extract_clause_ids(text: str) -> frozenset[str]:
    """Extract normalized clause, section, table, figure and item IDs from document text."""
    plain = _plain(text)
    found: set[str] = set()
    for match in _DOC_LABEL_REF.finditer(plain):
        kind_raw = match.group("kind")
        ident = _norm_id(match.group("id"))
        label = next((name for name, pat in LABELLED.items() if re.fullmatch(pat, kind_raw, re.I)), None)
        if label and ident:
            found.add(f"{label}:{ident}")
            if SPECIFIC.search(ident):
                found.add(ident)
    for match in _DOC_SEC_REF.finditer(plain):
        ident = _norm_id(match.group("id"))
        if ident:
            found.add(f"section:{ident}")
            found.add(ident)
    for match in _DOC_MULTI_ID.finditer(plain):
        ident = _norm_id(match.group("id"))
        if ident:
            found.add(ident)
    has_notes_block = bool(re.search(r"\bnotes?\b", plain, re.I))
    for match in _DOC_HEADING_NUM.finditer(plain):
        ident = _norm_id(match.group("id"))
        if ident:
            found.add(f"section:{ident}")
            found.add(ident)
            if has_notes_block:
                found.add(f"note:{ident}")
    return frozenset(found)


def _doc_aliases(name: str, head: str) -> frozenset[str]:
    path = PurePosixPath(name)
    raw = {path.name, path.stem, name}
    for match in DOC_CODE.findall(head):
        raw.add(match)
    aliases = set()
    for item in raw:
        tok = _tokens(item)
        if len(tok) >= 3:
            aliases.add(tok)
    return frozenset(aliases)


def _canonical_num_keys(val: float) -> tuple[str, str]:
    """Return exact-ish (6 sig figs) and rounded (3 sig figs) canonical keys for a positive float."""
    return (f"{val:.6g}", f"{val:.3g}")


def _extract_significant_numbers(text: str) -> frozenset[str]:
    """Extract normalized significant numeric values from source text (skipping years and tiny integers)."""
    found: set[str] = set()
    for match in _NUMBER_TOKEN.finditer(text):
        if _is_hyphenated_code_number(text, match.start()):
            continue
        raw = match.group(0).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        if val <= 0:
            continue
        # Skip calendar years and small single-digit integers (high noise).
        if val == int(val) and (val < 10 or 1900 <= val <= 2100):
            continue
        k6, k3 = _canonical_num_keys(val)
        found.add(k6)
        found.add(k3)
        if len(found) >= MAX_INDEXED_NUMBERS:
            break
    return frozenset(found)


def _number_grounded(val: float, doc_numbers: frozenset[str]) -> bool:
    """Check whether a numeric limit (or common decimal/kilo/percent scaling) appears in doc_numbers."""
    for factor in (1.0, 100.0, 0.01, 1000.0, 0.001):
        k6, k3 = _canonical_num_keys(val * factor)
        if k6 in doc_numbers or k3 in doc_numbers:
            return True
    return False


def _sentence_target_span(text: str, start: int, end: int, phrase: str) -> str:
    """Return the portion of a replacement sentence naming the document being replaced."""
    sent_start = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start)) + 1
    sent_start = max(sent_start, start - 180)
    next_nl = text.find("\n", end)
    next_dot = text.find(". ", end)
    sent_end = min(p for p in (next_nl, next_dot, end + 180, len(text)) if p >= 0)
    if _PASSIVE_REPLACES.match(phrase.strip()):
        return text[sent_start:start]
    return re.split(r"[;]", text[end:sent_end], maxsplit=1)[0]


def _mentions_other_doc(target_span: str, self_name: str, all_aliases: list[tuple[str, frozenset[str]]]) -> list[str]:
    """Return names of other indexed documents whose alias (>=5 chars) appears in target_span."""
    padded = f" {_tokens(target_span)} "
    if len(padded) < 7:
        return []
    return [
        name for name, aliases in all_aliases
        if name != self_name and any(len(alias) >= 5 and f" {alias} " in padded for alias in aliases)
    ]


def _head_self_status(doc: Document, all_aliases: list[tuple[str, frozenset[str]]]) -> str:
    """Return a non-current status word from doc's header only when it applies to doc itself (not another cited doc)."""
    head_text = doc.text[:600]
    for match in STATUS.finditer(head_text):
        phrase = match.group(1)
        if _INDIRECT_REPLACES.match(phrase):
            target_span = _sentence_target_span(doc.text, match.start(), match.end(), phrase)
            if _mentions_other_doc(target_span, doc.name, all_aliases):
                continue
        return phrase.lower()
    return ""


def _detect_indirect_supersession(
    documents: list[Document],
    indexed: list[SourceDocIndex],
    all_aliases: list[tuple[str, frozenset[str]]],
) -> dict[str, str]:
    """Detect documents explicitly declared superseded/withdrawn/cancelled by another current project document."""
    by_name = {doc.name: idx for doc, idx in zip(documents, indexed)}
    superseded_by: dict[str, str] = {}
    for author_doc in documents:
        author_idx = by_name[author_doc.name]
        if author_idx.status_flag:
            continue
        text = author_doc.text
        for match in _INDIRECT_REPLACES.finditer(text):
            if ROUTINE.match(text, match.start()):
                continue
            target_span = _sentence_target_span(text, match.start(), match.end(), match.group(0))
            if not target_span or _SECTION_QUALIFIER.search(target_span):
                continue
            for target_name in _mentions_other_doc(target_span, author_doc.name, all_aliases):
                cand = by_name[target_name]
                if not cand.status_flag and target_name not in superseded_by:
                    superseded_by[target_name] = PurePosixPath(author_doc.name).name
    return superseded_by


def index_source_documents(documents: list[Document]) -> list[SourceDocIndex]:
    """Build a compact, memory-lean index of project source files for register auditing."""
    all_aliases = [(doc.name, _doc_aliases(doc.name, doc.text[:1200])) for doc in documents]
    indexed: list[SourceDocIndex] = []
    for doc, (_, aliases) in zip(documents, all_aliases):
        path_words = " ".join(re.sub(r"[_]+", " ", part) for part in PurePosixPath(doc.name).parts)
        path_match = STATUS.search(path_words)
        status_flag = path_match.group(1).lower() if path_match else _head_self_status(doc, all_aliases)
        stripped_len = len(doc.text.strip())
        suffix_lower = PurePosixPath(doc.name).suffix.lower()
        sheets = (
            frozenset(_tokens(t.place) for t in doc.tables if t.place and _tokens(t.place))
            if suffix_lower in {".xlsx", ".xlsm"} else frozenset()
        )
        xml_plain = _plain(doc.text[:300_000]).casefold() if suffix_lower == ".xml" else ""
        indexed.append(SourceDocIndex(
            name=doc.name,
            aliases=aliases,
            status_flag=status_flag,
            text_chars=stripped_len,
            clause_ids=_extract_clause_ids(doc.text) if stripped_len >= 100 else frozenset(),
            numbers=_extract_significant_numbers(doc.text) if stripped_len >= 100 else frozenset(),
            sheet_names=sheets,
            xml_text=xml_plain,
        ))
    indirect = _detect_indirect_supersession(documents, indexed, all_aliases)
    if indirect:
        indexed = [
            item._replace(superseded_by=indirect[item.name]) if item.name in indirect else item
            for item in indexed
        ]
    return indexed


def _is_register_table(doc_name: str, place: str, header: list[str]) -> bool:
    cols = [c.strip() for c in header if isinstance(c, str) and c.strip()]
    if not cols:
        return False
    has_source = any(SOURCE_COL.search(c) for c in cols)
    has_clause = any(CLAUSE_COL.search(c) for c in cols)
    has_req = any(REQ_COL.search(c) for c in cols)
    has_id = any(ID_COL.search(c) for c in cols)
    if (has_source or has_clause) and (has_req or has_id):
        return True
    name_hit = bool(REGISTER_NAME.search(PurePosixPath(doc_name).stem) or REGISTER_NAME.search(place))
    return name_hit and (has_source or has_clause or has_req or has_id)


def _headers_only_rows(base: str, place: str, non_empty: list[list[str]]) -> bool:
    """Return True if non_empty holds only a register header row (optionally preceded by 1-2 single-cell title banners)."""
    if len(non_empty) == 1:
        return _is_register_table(base, place, non_empty[0])
    if 2 <= len(non_empty) <= 3:
        prior_banners = all(sum(1 for c in r if str(c).strip()) == 1 for r in non_empty[:-1])
        return prior_banners and _is_register_table(base, place, non_empty[-1])
    return False


def _empty_register_issues(files: list[tuple[str, bytes, Any]]) -> list[str]:
    """Detect deliverable CSV/XLSX/JSON registers that exist with headers/keys but 0 data rows."""
    issues: list[str] = []
    for path, payload, _ in files:
        if payload is None:
            continue
        base = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        name_hit = bool(REGISTER_NAME.search(PurePosixPath(path).stem))
        try:
            if suffix == ".csv":
                rows = list(csv.reader(io.StringIO(payload.decode("utf-8-sig", errors="replace"))))
                non_empty = [r for r in rows if any(str(c).strip() for c in r)]
                if len(non_empty) == 0 and name_hit:
                    issues.append(f"{base}: requirements register file is empty (0 rows)")
                elif _headers_only_rows(base, "csv", non_empty):
                    issues.append(f"{base}: requirements register has headers only and 0 data rows")
            elif suffix in {".xlsx", ".xlsm"}:
                wb = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
                try:
                    for sheet in wb.worksheets:
                        sheet.reset_dimensions()
                        non_empty = [
                            ["" if c is None else str(c).strip() for c in row]
                            for _, row in zip(range(30), sheet.iter_rows(values_only=True))
                            if any(c not in (None, "") for c in row)
                        ]
                        sheet_hit = name_hit or bool(REGISTER_NAME.search(sheet.title))
                        if len(non_empty) == 0 and sheet_hit:
                            issues.append(f"{base} ({sheet.title}): requirements register sheet is empty (0 rows)")
                        elif _headers_only_rows(base, sheet.title, non_empty):
                            issues.append(f"{base} ({sheet.title}): requirements register has headers only and 0 data rows")
                finally:
                    wb.close()
            elif suffix == ".json":
                obj = json.loads(payload.decode("utf-8-sig", errors="replace"))
                if isinstance(obj, list) and len(obj) == 0 and name_hit:
                    issues.append(f"{base}: requirements register JSON list is empty (0 rows)")
                elif isinstance(obj, dict):
                    for key, val in obj.items():
                        if isinstance(val, list) and len(val) == 0 and (
                            REGISTER_NAME.search(str(key)) or (name_hit and str(key).lower() in {"rows", "items", "requirements", "entries"})
                        ):
                            issues.append(f"{base} ({key}): requirements register list is empty (0 rows)")
        except Exception:  # pylint: disable=broad-exception-caught
            continue
    return issues


def _match_sources(cell: str, sources: list[SourceDocIndex]) -> list[SourceDocIndex]:
    cited = _tokens(cell)
    if not cited:
        return []
    best, matches = 0, []
    padded = f" {cited} "
    for doc in sources:
        score = max((len(alias) for alias in doc.aliases if f" {alias} " in padded), default=0)
        if score > best:
            best, matches = score, [doc]
        elif score and score == best:
            matches.append(doc)
    if not matches and len(cited) >= 4:
        matches = [doc for doc in sources if any(padded in f" {alias} " for alias in doc.aliases)]
    return matches


def _clause_present(doc: SourceDocIndex, label: str | None, identifier: str) -> bool:
    norm = _norm_id(identifier)
    if not norm:
        return True
    if label:
        return f"{label}:{norm}" in doc.clause_ids or (SPECIFIC.search(norm) is not None and norm in doc.clause_ids)
    return norm in doc.clause_ids or f"section:{norm}" in doc.clause_ids


def _pick_col(header: list[str], pattern: re.Pattern[str], exclude: set[int] | None = None) -> int | None:
    skip = exclude or set()
    for idx, col in enumerate(header):
        if idx not in skip and isinstance(col, str) and pattern.search(col.strip()):
            return idx
    return None


def _summarize(items: list[str]) -> str:
    return ", ".join(items[:SHOWN]) + (f" and {len(items) - SHOWN} more" if len(items) > SHOWN else "")


def _pick_value_col(header: list[str], exclude: set[int]) -> int | None:
    for idx, col in enumerate(header):
        if idx in exclude or not isinstance(col, str):
            continue
        cleaned = col.strip()
        if VALUE_COL.search(cleaned) and not NON_VALUE_COL.search(cleaned):
            return idx
    return None


def _is_governing_doc(doc: SourceDocIndex) -> bool:
    if doc.status_flag or doc.superseded_by or doc.text_chars < 200:
        return False
    suffix = PurePosixPath(doc.name).suffix.lower()
    if suffix in _GOVERNING_PROSE_EXTS:
        return True
    return suffix in {".xlsx", ".xlsm"} and bool(_GOVERNING_NAME_HINT.search(doc.name))


def register_issues(
    documents: list[Document],
    source_docs: list[SourceDocIndex],
    files: list[tuple[str, bytes, Any]] | None = None,
    instruction: str = "",
) -> list[str]:
    """Audit requirements-register deliverables for empty rows, duplicates, recall and bad/superseded citations."""
    issues: list[str] = []
    if files:
        issues.extend(_empty_register_issues(files))

    current_source_count = sum(1 for doc in source_docs if not doc.status_flag and not doc.superseded_by)
    governing_docs = [doc for doc in source_docs if _is_governing_doc(doc)]
    found_register_table = False
    for document in documents:
        for table in document.tables:
            if not _is_register_table(document.name, table.place, table.header):
                continue
            found_register_table = True
            where = f"{PurePosixPath(document.name).name} ({table.place})"
            data_rows = [row for row in table.rows[:MAX_SCAN_ROWS] if any(cell not in (None, "") for cell in row)]
            if not data_rows:
                issues.append(f"{where}: requirements register has 0 data rows")
                continue

            id_col = _pick_col(table.header, ID_COL)
            src_col = _pick_col(table.header, SOURCE_COL, {id_col} if id_col is not None else set())
            clause_col = _pick_col(table.header, CLAUSE_COL, {i for i in (id_col, src_col) if i is not None})
            val_col = _pick_value_col(table.header, {i for i in (id_col, src_col, clause_col) if i is not None})

            # 1) Duplicate requirement IDs
            if id_col is not None:
                seen_ids: set[str] = set()
                dup_ids: list[str] = []
                for row in data_rows:
                    val = str(row[id_col]).strip() if id_col < len(row) and row[id_col] is not None else ""
                    if not val:
                        continue
                    key = val.casefold()
                    if key in seen_ids and val not in dup_ids:
                        dup_ids.append(val)
                    seen_ids.add(key)
                if dup_ids:
                    issues.append(f"{where}: duplicate requirement IDs: {_summarize(dup_ids)}")

            # 2) Blank/placeholder source citations, superseded docs (direct & indirect),
            #    unknown project docs, missing clauses, unmatched numeric values & coverage
            missing_src: list[str] = []
            superseded_hits: list[str] = []
            indirect_superseded_hits: list[str] = []
            unknown_docs: list[str] = []
            missing_clauses: list[str] = []
            bare_clauses: list[str] = []
            bad_ifc_clauses: list[str] = []
            bad_xlsx_clauses: list[str] = []
            bad_xml_clauses: list[str] = []
            signed_constant_values: list[str] = []
            unmatched_values: list[str] = []
            bundled_values: list[str] = []
            boolean_values: list[str] = []
            populated_value_rows = 0
            cited_governing: set[str] = set()

            for row_num, row in enumerate(data_rows, 1):
                row_tag = (
                    str(row[id_col]).strip()
                    if id_col is not None and id_col < len(row) and row[id_col] not in (None, "")
                    else f"row {row_num}"
                )
                src_text = str(row[src_col]).strip() if src_col is not None and src_col < len(row) and row[src_col] is not None else ""
                clause_text = str(row[clause_col]).strip() if clause_col is not None and clause_col < len(row) and row[clause_col] is not None else ""
                val_text = str(row[val_col]).strip() if val_col is not None and val_col < len(row) and row[val_col] is not None else ""
                if clause_text and _BARE_SUBCLAUSE_RE.match(clause_text):
                    bare_clauses.append(f"{row_tag} ({clause_text})")
                if (
                    clause_text
                    and src_text
                    and not PLACEHOLDER.search(clause_text)
                    and (
                        re.search(r"\.ifc\b", src_text, re.I)
                        or (
                            re.search(r"\bfederated[_ ]model\b", src_text, re.I)
                            and not _XLSX_LOCATOR_WORD_RE.search(clause_text)
                            and not re.fullmatch(r"\d+(?:\.\d+)+", clause_text.strip())
                        )
                    )
                ):
                    if not _IFC_SCHEMA_CLAUSE_RE.search(clause_text):
                        bad_ifc_clauses.append(f"{row_tag} ({clause_text})")
                if val_text:
                    populated_value_rows += 1
                    if _BOOLEAN_VALUE_RE.match(val_text):
                        boolean_values.append(f"{row_tag} ({val_text})")
                    if _NEG_SMALL_CONST_RE.match(_plain(val_text)):
                        signed_constant_values.append(f"{row_tag} ({val_text[:32]})")
                    val_nums = [
                        m.group(0) for m in _NUMBER_TOKEN.finditer(val_text)
                        if not _is_hyphenated_code_number(val_text, m.start())
                    ]
                    if (
                        (";" in val_text and len(val_nums) >= 2)
                        or len(val_nums) >= 3
                        or (len(val_nums) >= 2 and _PAREN_CONVERSION.search(val_text) is not None)
                        or (
                            len(val_nums) >= 2
                            and (EXTERNAL_STANDARD.search(val_text) is not None or CLAUSE_COL.search(val_text) is not None)
                        )
                    ):
                        bundled_values.append(f"{row_tag} ({val_text[:48]})")

                if src_col is not None:
                    if not src_text or PLACEHOLDER.search(src_text):
                        missing_src.append(row_tag)
                        continue
                    if source_docs:
                        matched = _match_sources(src_text, source_docs)
                        if not matched:
                            if PROJECT_DOC_HINT.search(src_text) and not EXTERNAL_STANDARD.search(src_text):
                                unknown_docs.append(f"{row_tag} ({src_text[:45]})")
                        else:
                            current = [d for d in matched if not d.status_flag and not d.superseded_by]
                            if not current:
                                flagged = matched[0]
                                if flagged.status_flag:
                                    superseded_hits.append(f"{row_tag} -> {flagged.name} [{flagged.status_flag}]")
                                else:
                                    indirect_superseded_hits.append(
                                        f"{row_tag} -> {flagged.name} [superseded per {flagged.superseded_by}]"
                                    )
                            else:
                                for d in current:
                                    cited_governing.add(d.name)
                                if len(current) == 1:
                                    doc_ext = PurePosixPath(current[0].name).suffix.lower()
                                    if clause_text and doc_ext == ".ifc" and not _IFC_SCHEMA_CLAUSE_RE.search(clause_text):
                                        entry = f"{row_tag} ({clause_text})"
                                        if entry not in bad_ifc_clauses:
                                            bad_ifc_clauses.append(entry)
                                    elif clause_text and doc_ext in {".xlsx", ".xlsm"}:
                                        c_clean = clause_text.strip()
                                        c_tok = _tokens(c_clean)
                                        matches_sheet = any(
                                            sn and (sn in c_tok or c_tok in sn) for sn in current[0].sheet_names
                                        )
                                        if (
                                            _PART_MARK_CLAUSE_RE.match(c_clean)
                                            and any(ch.isalpha() for ch in c_clean)
                                            and any(ch.isdigit() for ch in c_clean)
                                            and not _XLSX_LOCATOR_WORD_RE.search(c_clean)
                                            and not matches_sheet
                                        ):
                                            bad_xlsx_clauses.append(
                                                f"{row_tag} ({c_clean} in {PurePosixPath(current[0].name).name})"
                                            )
                                    elif clause_text and doc_ext == ".xml" and current[0].xml_text:
                                        for comb in _XML_COMBINED_SUBCLAUSE_RE.findall(_plain(clause_text)):
                                            if comb.casefold() not in current[0].xml_text:
                                                bad_xml_clauses.append(
                                                    f"{row_tag} ({comb} not contiguous in {PurePosixPath(current[0].name).name})"
                                                )
                                if len(current) == 1 and current[0].text_chars >= 100:
                                    doc_ext = PurePosixPath(current[0].name).suffix.lower()
                                    if clause_text and current[0].clause_ids and doc_ext not in {".xlsx", ".xlsm"}:
                                        refs = _references(clause_text)
                                        absent = [
                                            (f"{lbl} {ident}" if lbl else ident)
                                            for lbl, ident in refs
                                            if (lbl is not None or SPECIFIC.search(ident))
                                            and not _clause_present(current[0], lbl, ident)
                                        ]
                                        if absent:
                                            missing_clauses.append(
                                                f"{row_tag} ({', '.join(absent[:2])} not found in {PurePosixPath(current[0].name).name})"
                                            )
                                    if val_text and current[0].numbers:
                                        missing_nums: list[str] = []
                                        for m in _NUMBER_TOKEN.finditer(val_text):
                                            if _is_hyphenated_code_number(val_text, m.start()):
                                                continue
                                            raw_num = m.group(0).replace(",", "")
                                            try:
                                                num = float(raw_num)
                                            except ValueError:
                                                continue
                                            if num <= 0 or (num == int(num) and (num < 10 or 1900 <= num <= 2100)):
                                                continue
                                            if not _number_grounded(num, current[0].numbers):
                                                missing_nums.append(m.group(0))
                                        if missing_nums:
                                            unmatched_values.append(
                                                f"{row_tag} ({', '.join(missing_nums[:2])} not in {PurePosixPath(current[0].name).name})"
                                            )
                if clause_col is not None and clause_text and PLACEHOLDER.search(clause_text) and src_col is None:
                    missing_src.append(row_tag)

            if missing_src:
                issues.append(f"{where}: missing or placeholder source citation on {_summarize(missing_src)}")
            if superseded_hits:
                issues.append(
                    f"{where}: cites document(s) carrying a non-current status word ({_summarize(superseded_hits)}) — "
                    "confirm whether a newer document governs"
                )
            if indirect_superseded_hits:
                issues.append(
                    f"{where}: cites document(s) declared superseded/withdrawn by another project document "
                    f"({_summarize(indirect_superseded_hits)}) — confirm whether a newer document governs"
                )
            if unknown_docs:
                issues.append(
                    f"{where}: cited project file(s) not matched in scanned sources ({_summarize(unknown_docs)})"
                )
            if missing_clauses:
                issues.append(
                    f"{where}: cited clause(s) not found in the matched source text ({_summarize(missing_clauses)})"
                )
            if bare_clauses:
                issues.append(
                    f"{where}: bare parenthetical sub-paragraph in clause column on {_summarize(bare_clauses)} — "
                    "include the full section or article number (e.g. '1926.451(a)(1)' or '3.2(a)', not bare '(a)(1)') "
                    "so section-level clause matching succeeds"
                )
            if bad_ifc_clauses:
                issues.append(
                    f"{where}: IFC citation(s) put element instance tag(s) in the clause column on {_summarize(bad_ifc_clauses)} — "
                    "cite the IFC property set or entity class in 'clause' (e.g. 'Pset_RoofCommon', 'Pset_PrecastPanel', "
                    "'IfcOpeningElement') and put element tags in 'items'/'applies_to'"
                )
            if bad_xlsx_clauses:
                issues.append(
                    f"{where}: spreadsheet citation(s) put catalog/part mark(s) in the clause column on {_summarize(bad_xlsx_clauses)} — "
                    "cite the worksheet name or note/table heading (e.g. 'Sheet Notes, Note 2' or worksheet title) in 'clause' "
                    "and put part marks in 'items'/'value'"
                )
            if bad_xml_clauses:
                issues.append(
                    f"{where}: XML citation(s) use combined parenthetical section string(s) not present verbatim in stripped XML text "
                    f"({_summarize(bad_xml_clauses)}) — eCFR/XML files store the section number in <HEAD> and '(a)' in separate <P> tags, "
                    "so cite the adopting project criteria clause (or only the verbatim section heading printed in the XML)"
                )
            if signed_constant_values:
                col_label = table.header[val_col] if val_col is not None else "value"
                issues.append(
                    f"{where}: leading minus sign on small constant/exponent in '{col_label}' column on "
                    f"{_summarize(signed_constant_values)} — when a formula prints exp(-c * x) or 1 - c * x, record the "
                    "positive printed constant magnitude (e.g. '0.0000362' or '3.62e-05') unless the limit itself is negative"
                )
            if unmatched_values:
                col_label = table.header[val_col] if val_col is not None else "value"
                issues.append(
                    f"{where}: numeric value(s) in '{col_label}' column not found in the matched source "
                    f"({_summarize(unmatched_values)}) — confirm unit conversions or verify against the governing clause"
                )
            if bundled_values:
                col_label = table.header[val_col] if val_col is not None else "value"
                issues.append(
                    f"{where}: multi-limit or conversion-bundled '{col_label}' cell(s) on {_summarize(bundled_values)} — "
                    "split multi-limit clauses into separate 1-limit rows and keep each value cell to the single verbatim "
                    "number + unit printed in the clause (no semicolon lists, parenthetical conversions or derived values)"
                )
            if len(boolean_values) >= 3 and populated_value_rows and len(boolean_values) >= 0.25 * populated_value_rows:
                col_label = table.header[val_col] if val_col is not None else "value"
                issues.append(
                    f"{where}: {len(boolean_values)} '{col_label}' cell(s) hold generic status words "
                    f"({_summarize(boolean_values)}) instead of the clause's actual limit, parameter or governing "
                    f"designation — record each clause's verbatim numeric threshold or specific rule value in '{col_label}'"
                )
            if 1 <= len(data_rows) <= 3 and current_source_count >= 8:
                issues.append(
                    f"{where}: only {len(data_rows)} requirement row(s) filed across {current_source_count} project "
                    "documents — verify no hard requirements from specs, addenda, RFIs or correspondence were missed"
                )
            elif src_col is not None and len(governing_docs) >= 6 and (
                len([d for d in governing_docs if d.name in cited_governing]) / len(governing_docs) < 0.40
                and len([d for d in governing_docs if d.name not in cited_governing]) >= 4
            ):
                cited_in_gov = [d.name for d in governing_docs if d.name in cited_governing]
                uncited = [d.name for d in governing_docs if d.name not in cited_governing]
                prioritized = sorted(
                    uncited,
                    key=lambda n: (0 if _GOVERNING_NAME_HINT.search(n) else 1, n),
                )
                issues.append(
                    f"{where}: register cites only {len(cited_in_gov)} of {len(governing_docs)} current project "
                    f"documents (uncited include {_summarize(prioritized)}) — verify no hard requirements in uncited "
                    "specs, addenda, RFIs or correspondence were missed"
                )
            else:
                distinct_clauses = len({
                    cid.split(":", 1)[-1] for d in governing_docs for cid in d.clause_ids
                })
                if distinct_clauses >= 25 and len(data_rows) < max(8, int(distinct_clauses * 0.15)):
                    issues.append(
                        f"{where}: only {len(data_rows)} requirement row(s) filed across {distinct_clauses} numbered "
                        "sections/tables in the governing documents — ensure every distinct quantitative rule, limit, "
                        "load factor and constraint family used in your design has its own atomic register row"
                    )
    if instruction and REGISTER_REQUIRED_ASK.search(instruction) and not found_register_table and not issues:
        issues.append(
            "The task asks for a requirements register, but no requirements-register table was detected in the "
            "finished files — confirm the register is saved and populated."
        )
    return issues
