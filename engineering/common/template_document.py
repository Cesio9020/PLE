"""Make explicit paragraph substitutions in a supplied Word template."""

from __future__ import annotations

from io import BytesIO
import zipfile
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_XML = "http://www.w3.org/XML/1998/namespace"


def _parse_xml(xml: bytes):
    decoded = xml.decode("utf-8")
    if "\x00" in decoded or "<!DOCTYPE" in decoded.upper() or "<!ENTITY" in decoded.upper():
        raise InputError("template XML must not contain DTDs or entities")
    return minidom.parseString(xml)


def fill_review_template(data: object, template: bytes) -> bytes:
    """Replace uniquely identified simple paragraphs while retaining the template package."""
    data = mapping(data, "input")
    keys = {"template_path", "preserve_paragraphs", "replacements"}
    check_keys(data, keys, keys | {"allow_multi_run"}, "input")
    allow_multi_run = data.get("allow_multi_run", False)
    if not isinstance(allow_multi_run, bool):
        raise InputError("allow_multi_run must be a boolean")
    text(data["template_path"], "template_path")
    preserved = [text(value, "preserve_paragraphs item")
                 for value in sequence(data["preserve_paragraphs"], "preserve_paragraphs")]
    if not preserved or len(set(preserved)) != len(preserved):
        raise InputError("preserve_paragraphs must contain distinct section headings")
    replacements = {}
    items = sequence(data["replacements"], "replacements")
    if not 1 <= len(items) <= 100:
        raise InputError("replacements must contain 1 to 100 entries")
    for index, raw in enumerate(items):
        label = f"replacements[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"paragraph", "text"}, {"paragraph", "text"}, label)
        original = text(item["paragraph"], f"{label}.paragraph")
        replacement = text(item["text"], f"{label}.text")
        if "\n" in replacement or "\r" in replacement or "\t" in replacement:
            raise InputError(f"{label}.text must be a single paragraph without tabs or newlines")
        if original in replacements or original in preserved:
            raise InputError(f"{label}.paragraph must be unique and not a preserved heading")
        replacements[original] = replacement
    try:
        with zipfile.ZipFile(BytesIO(template)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)) or len(names) > 10000:
                raise InputError("template must have distinct entries and at most 10000 entries")
            if sum(entry.file_size for entry in entries) > 128 * 1024 * 1024:
                raise InputError("template exceeds the uncompressed size limit")
            if any(name.startswith("_xmlsignatures/") or name == "word/vbaProject.bin" for name in names):
                raise InputError("signed or macro-enabled templates are not supported")
            for name in ("[Content_Types].xml", "_rels/.rels", "word/document.xml"):
                if name not in names:
                    raise InputError(f"template is missing {name}")
            types = _parse_xml(archive.read("[Content_Types].xml"))
            relations = _parse_xml(archive.read("_rels/.rels"))
            if not any(item.getAttribute("PartName") == "/word/document.xml" and
                       item.getAttribute("ContentType") == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                       for item in types.getElementsByTagNameNS(
                           "http://schemas.openxmlformats.org/package/2006/content-types", "Override")):
                raise InputError("template lacks the Word document content type")
            if not any(item.getAttribute("Type") == "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" and
                       item.getAttribute("Target").lstrip("/") == "word/document.xml"
                       for item in relations.getElementsByTagNameNS(
                           "http://schemas.openxmlformats.org/package/2006/relationships", "Relationship")):
                raise InputError("template lacks the Word document relationship")
            info = archive.getinfo("word/document.xml")
            if info.file_size > 16 * 1024 * 1024:
                raise InputError("template document XML exceeds the size limit")
            xml = archive.read(info)
            document = _parse_xml(xml)
            if document.documentElement.namespaceURI != _WORD or document.documentElement.localName != "document":
                raise InputError("template document XML has an invalid root")
            paragraphs = {}
            for paragraph in document.getElementsByTagNameNS(_WORD, "p"):
                nodes = paragraph.getElementsByTagNameNS(_WORD, "t")
                value = "".join(child.data for node in nodes for child in node.childNodes if child.nodeType == Node.TEXT_NODE)
                paragraphs.setdefault(value, []).append((paragraph, nodes))
            for heading in preserved:
                if len(paragraphs.get(heading, [])) != 1:
                    raise InputError(f"preserved paragraph must occur exactly once: {heading}")
            for original, replacement in replacements.items():
                matches = paragraphs.get(original, [])
                if len(matches) != 1:
                    raise InputError(f"replacement paragraph must occur exactly once: {original}")
                paragraph, nodes = matches[0]
                allowed_children = {"pPr", "r", "proofErr", "bookmarkStart", "bookmarkEnd"} if allow_multi_run else {"pPr", "r"}
                if (
                    not nodes
                    or (not allow_multi_run and len(nodes) != 1)
                    or any(
                        child.nodeType == Node.ELEMENT_NODE and child.localName not in allowed_children
                        for child in paragraph.childNodes
                    )
                ):
                    raise InputError(f"replacement paragraph is not a simple single-text paragraph: {original}")
                for node in nodes:
                    if any(child.nodeType != Node.TEXT_NODE for child in node.childNodes):
                        raise InputError(f"replacement text node contains markup: {original}")
                first_node = nodes[0]
                for child in list(first_node.childNodes):
                    first_node.removeChild(child)
                first_node.appendChild(document.createTextNode(replacement))
                first_node.setAttributeNS(_XML, "xml:space", "preserve")
                for extra_node in nodes[1:]:
                    for child in list(extra_node.childNodes):
                        extra_node.removeChild(child)
            updated = document.toxml(encoding="utf-8")
            _parse_xml(updated)
            output = BytesIO()
            with zipfile.ZipFile(output, "w") as result:
                for entry in entries:
                    result.writestr(entry, updated if entry.filename == "word/document.xml" else archive.read(entry))
            return output.getvalue()
    except (zipfile.BadZipFile, KeyError, ExpatError, UnicodeDecodeError, RuntimeError) as exc:
        raise InputError(f"invalid or unsupported Word template: {exc}") from exc
