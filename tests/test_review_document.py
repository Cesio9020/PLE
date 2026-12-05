"""Tests for source-referenced Word review drafts."""

import asyncio
import hashlib
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import yaml

from engineering.common.review_document import create_review_document
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "title": "Synthetic review",
        "sources": [
            {"id": "permit", "path": "permit.pdf", "locator": "page 1"},
            {"id": "schedule", "path": "schedule.xlsx", "locator": "Sheet1 row 2"},
        ],
        "sections": [{
            "heading": "Disposition",
            "paragraphs": [
                {"text": "The condition & the schedule need review.", "source_ids": ["permit", "schedule"]},
                {"text": "The decision remains pending.", "source_ids": []},
            ],
        }],
    }


class ReviewDocumentTests(unittest.TestCase):
    def test_source_hashes_citations_and_authored_text_in_docx(self):
        source = {"permit.pdf": b"synthetic permit", "schedule.xlsx": b"synthetic schedule"}
        output = create_review_document(example(), source)
        with ZipFile(BytesIO(output)) as archive:
            self.assertIsNone(archive.testzip())
            root = ET.fromstring(archive.read("word/document.xml"))
        text = " ".join(root.itertext())
        self.assertIn("DRAFT FOR REVIEW - UNSIGNED", text)
        self.assertIn("The condition & the schedule need review. [permit, schedule]", text)
        self.assertIn("permit.pdf - page 1; SHA-256 " + hashlib.sha256(source["permit.pdf"]).hexdigest(), text)
        self.assertIn("schedule.xlsx - Sheet1 row 2; SHA-256 " + hashlib.sha256(source["schedule.xlsx"]).hexdigest(), text)

    def test_missing_or_ambiguous_evidence_is_rejected(self):
        data = example()
        with self.assertRaisesRegex(InputError, "source bytes are missing"):
            create_review_document(data, {})
        data["sections"][0]["paragraphs"][0]["source_ids"] = ["unknown"]
        with self.assertRaisesRegex(InputError, "source_ids"):
            create_review_document(data, {"permit.pdf": b"", "schedule.xlsx": b""})
        data = example()
        data["sources"][1]["id"] = "PERMIT"
        with self.assertRaisesRegex(InputError, "unique"):
            create_review_document(data, {"permit.pdf": b"", "schedule.xlsx": b""})

    def test_dispatch_writes_docx_and_protects_sources(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.files = {
                    "input.yaml": yaml.safe_dump(example()).encode(),
                    "permit.pdf": b"permit",
                    "schedule.xlsx": b"schedule",
                }

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, contents):
                self.files[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("create_review_document", {
            "input_path": "input.yaml", "output_path": "review.docx",
        }))
        self.assertIn("Unsigned draft", result)
        with ZipFile(BytesIO(session.files["review.docx"])) as archive:
            self.assertIsNone(archive.testzip())
        result = asyncio.run(agent.run_tool("create_review_document", {
            "input_path": "input.yaml", "output_path": "./permit.pdf",
        }))
        self.assertIn("must differ", result)
        self.assertEqual(session.files["permit.pdf"], b"permit")


if __name__ == "__main__":
    unittest.main()
