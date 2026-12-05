"""Tests for guarded editing of Word templates."""

import asyncio
from io import BytesIO
import unittest
from zipfile import ZipFile

import yaml

from engineering.common.template_document import fill_review_template
from engineering.common.validation import InputError
from engineering.common.word_document import create_word_package
from harness import Agent


def data():
    return {
        "template_path": "template.docx",
        "preserve_paragraphs": ["1. PURPOSE"],
        "replacements": [{"paragraph": "Placeholder", "text": "Draft & evidence."}],
    }


def package(body=None):
    body = body or '<w:p><w:r><w:t>1. PURPOSE</w:t></w:r></w:p><w:p><w:r><w:t>Placeholder</w:t><w:tab/></w:r></w:p>'
    return create_word_package(
        ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
         'xmlns:unused="urn:retained"><w:body>' + body + '</w:body></w:document>').encode()
    )


class TemplateDocumentTests(unittest.TestCase):
    def test_keeps_other_parts_namespaces_and_tabs(self):
        source = package()
        output = fill_review_template(data(), source)
        with ZipFile(BytesIO(source)) as before, ZipFile(BytesIO(output)) as after:
            self.assertIsNone(after.testzip())
            self.assertEqual(before.namelist(), after.namelist())
            for name in before.namelist():
                if name != "word/document.xml":
                    self.assertEqual(before.read(name), after.read(name))
            xml = after.read("word/document.xml")
        for item in (b"1. PURPOSE", b"Draft &amp; evidence.", b"w:tab", b'xmlns:unused="urn:retained"'):
            self.assertIn(item, xml)

    def test_rejects_missing_ambiguous_complex_and_invalid(self):
        for body in (
            '<w:p><w:r><w:t>1. PURPOSE</w:t></w:r></w:p>',
            '<w:p><w:r><w:t>1. PURPOSE</w:t></w:r></w:p><w:p><w:r><w:t>Placeholder</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Placeholder</w:t></w:r></w:p>',
            '<w:p><w:r><w:t>1. PURPOSE</w:t></w:r></w:p><w:p><w:r><w:t>Place</w:t></w:r>'
            '<w:r><w:t>holder</w:t></w:r></w:p>',
        ):
            with self.subTest(body=body), self.assertRaises(InputError):
                fill_review_template(data(), package(body))
        with self.assertRaises(InputError):
            fill_review_template(data(), b"not a zip")
        invalid = data()
        invalid["replacements"][0]["text"] = "multiple\nparagraphs"
        with self.assertRaises(InputError):
            fill_review_template(invalid, package())

    def test_dispatch_protects_input_and_template(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.files = {"input.yaml": yaml.safe_dump(data()).encode(), "template.docx": package()}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, contents):
                self.files[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("fill_review_template", {"input_path": "input.yaml", "output_path": "out.docx"}))
        self.assertIn("template SHA-256", result)
        for output in ("./input.yaml", "./template.docx"):
            result = asyncio.run(agent.run_tool("fill_review_template", {"input_path": "input.yaml", "output_path": output}))
            self.assertIn("must differ", result)


if __name__ == "__main__":
    unittest.main()
