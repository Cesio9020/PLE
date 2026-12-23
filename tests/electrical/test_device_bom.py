"""Tests for attribution and purchase pricing from supplied assemblies."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.device_takeoff.device_bom import calculate_device_bom
from harness import Agent


def example():
    return {
        "evidence": "synthetic device counts and assemblies",
        "spare_fraction": 0.05, "spare_evidence": "synthetic stock requirement",
        "items": [{
            "line_item": "ACC-IG-CONDUCTOR", "description": "insulated grounding conductor",
            "unit": "EA", "carton": 10, "price_evidence": "project price list",
            "bands": [
                {"minimum": 1, "maximum": 2, "unit_price": 3.75},
                {"minimum": 3, "maximum": 23, "unit_price": 3.36},
                {"minimum": 24, "maximum": None, "unit_price": 3.10},
            ],
        }, {
            "line_item": "BOX", "description": "synthetic box", "unit": "EA",
            "carton": 1, "price_evidence": "synthetic price list",
            "bands": [{"minimum": 1, "maximum": None, "unit_price": 2.0}],
        }],
        "assemblies": [{
            "type_mark": "R4", "condition": "IG", "device_count": 2,
            "evidence": "synthetic assembly",
            "items": [{"line_item": "ACC-IG-CONDUCTOR", "per_device": 1},
                      {"line_item": "BOX", "per_device": 2}],
        }, {
            "type_mark": "R9", "condition": "IG", "device_count": 1,
            "evidence": "synthetic assembly",
            "items": [{"line_item": "ACC-IG-CONDUCTOR", "per_device": 1}],
        }],
    }


class DeviceBomTests(unittest.TestCase):
    def test_missing_assembly_criterion_evidence_preserves_pricing_and_withholds_review(self):
        data = example()
        data["items"][0].update(capabilities=["WIRE", "IG"], capability_evidence="listing")
        data["items"][1].update(capabilities=["BOX"], capability_evidence="listing")
        data["assemblies"][0]["review"] = {
            "requirements": [{"id": "wire", "all_of": ["WIRE"], "minimum_per_device": 1}],
            "forbidden": [{"token": "RESTRICTED", "evidence": None}],
        }
        report = calculate_device_bom(data)
        self.assertEqual(report["basket_total_usd"], "18.08")
        self.assertEqual(report["assembly_review_summary"]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(report["assembly_review_summary"]["inconclusive_checks"], 2)
        self.assertEqual(report["assembly_review_summary"]["issues"], 0)

    def test_missing_spares_or_carton_preserve_priced_installed_basket(self):
        data = example()
        del data["spare_fraction"]
        data["spare_evidence"] = None
        report = calculate_device_bom(data)
        self.assertEqual(report["basket_total_usd"], "18.08")
        self.assertIsNone(report["purchase_total_usd"])
        self.assertIsNone(report["item_totals"][0]["purchase_quantity"])
        self.assertEqual(report["missing_inputs"], ["spare_fraction", "spare_evidence"])
        data["spare_fraction"] = 0.05
        self.assertIsNone(calculate_device_bom(data)["purchase_total_usd"])
        data["spare_evidence"] = "stock"
        data["items"][0]["carton"] = None
        report = calculate_device_bom(data)
        self.assertEqual(report["basket_total_usd"], "18.08")
        self.assertIsNone(report["item_totals"][0]["purchase_quantity"])
        self.assertEqual(report["item_totals"][1]["purchase_quantity"], 5)
        self.assertIsNone(report["purchase_total_usd"])
        self.assertEqual(report["known_purchase_total_usd"], "10.00")
        data["items"][0]["carton"] = 10
        self.assertEqual(calculate_device_bom(data)["purchase_total_usd"], "43.60")
        data["items"][0]["carton"] = 0
        with self.assertRaises(InputError):
            calculate_device_bom(data)
        data["items"][0]["carton"] = 10
        data["spare_evidence"] = ""
        with self.assertRaises(InputError):
            calculate_device_bom(data)

    def test_missing_price_retains_quantities_and_other_priced_rows(self):
        data = example()
        del data["items"][0]["bands"][1]["unit_price"]
        report = calculate_device_bom(data)
        wire, box = report["item_totals"]
        self.assertEqual(wire["required_quantity"], 3)
        self.assertEqual(wire["purchase_quantity"], 10)
        self.assertIsNone(wire["unit_price"])
        self.assertEqual(box["unit_price"], "2.00")
        self.assertIsNone(report["basket_total_usd"])
        self.assertEqual(report["known_basket_total_usd"], "8.00")
        self.assertIsNone(report["purchase_total_usd"])
        self.assertEqual(report["known_purchase_total_usd"], "10.00")
        self.assertIn("items[0].bands[1].unit_price", report["missing_inputs"])
        data["items"][0]["bands"][1]["unit_price"] = 3.36
        data["items"][0]["bands"][0]["unit_price"] = None
        report = calculate_device_bom(data)
        self.assertEqual(report["basket_total_usd"], "18.08")
        self.assertEqual(report["purchase_total_usd"], "43.60")
        data["items"][0]["bands"][0]["unit_price"] = -1
        with self.assertRaises(InputError):
            calculate_device_bom(data)

    def test_aggregate_required_quantity_selects_band_and_separate_purchase(self):
        result = calculate_device_bom(example())
        rows = result["bom_rows"]
        wire = [r for r in rows if r["line_item"] == "ACC-IG-CONDUCTOR"]
        self.assertEqual([r["quantity"] for r in wire], [2, 1, 10])
        self.assertEqual([r["unit_price"] for r in wire], ["3.36"] * 3)
        self.assertEqual([r["extended_price"] for r in wire], ["6.72", "3.36", "33.60"])
        self.assertEqual(wire[-1]["for_type_mark"], "(PURCHASE)")
        self.assertEqual(wire[-1]["condition"], "(STOCK)")
        self.assertEqual(result["basket_total_usd"], "18.08")
        self.assertEqual(result["purchase_total_usd"], "43.60")
        self.assertEqual(result["item_totals"][0]["band_minimum"], 3)

    def test_price_bands_use_required_not_purchased_quantities(self):
        data = example()
        data["assemblies"][0]["device_count"] = 1
        result = calculate_device_bom(data)
        wire = result["item_totals"][0]
        self.assertEqual(wire["required_quantity"], 2)
        self.assertEqual(wire["purchase_quantity"], 10)
        self.assertEqual(wire["unit_price"], "3.75")

    def test_carton_boundary_and_positive_spares(self):
        data = example()
        data["assemblies"] = [data["assemblies"][0]]
        data["assemblies"][0]["device_count"] = 20
        data["spare_fraction"] = 0
        self.assertEqual(calculate_device_bom(data)["item_totals"][0]["purchase_quantity"], 20)
        data["spare_fraction"] = 1e-200
        self.assertEqual(calculate_device_bom(data)["item_totals"][0]["purchase_quantity"], 30)

    def test_selected_assembly_review_flags_missing_capability_without_changing_prices(self):
        data = example()
        data["items"][0].update(capabilities=["WIRE", "IG"], capability_evidence="wire listing")
        data["items"][1].update(capabilities=["BOX", "DRY"], capability_evidence="box listing")
        data["assemblies"][0]["review"] = {
            "requirements": [
                {"id": "wet-box", "all_of": ["BOX", "DAMP"], "minimum_per_device": 2,
                 "evidence": "synthetic damp-box requirement"},
                {"id": "ig-wire", "all_of": ["WIRE", "IG"], "minimum_per_device": 1,
                 "evidence": "synthetic IG requirement"},
            ],
            "forbidden": [],
        }
        result = calculate_device_bom(data)
        self.assertEqual(result["basket_total_usd"], "18.08")
        self.assertEqual(result["assembly_review_summary"],
                         {"reviewed_pairs": 1, "total_pairs": 2, "issues": 1,
                          "inconclusive_checks": 0, "reviews_with_missing_inputs": 0,
                          "comparison": "issues_found"})
        self.assertEqual([x["comparison"] for x in result["assembly_reviews"][0]["requirements"]],
                         ["not_demonstrated", "matched"])
        data["items"][1]["capabilities"].append("DAMP")
        self.assertEqual(calculate_device_bom(data)["assembly_review_summary"]["comparison"], "partially_reviewed")
        data["assemblies"].pop()
        self.assertEqual(calculate_device_bom(data)["assembly_review_summary"]["comparison"],
                         "selected_requirements_matched_unverified")
        data["assemblies"][0]["review"]["forbidden"] = [{"token": "DRY", "evidence": "synthetic restriction"}]
        self.assertEqual(calculate_device_bom(data)["assembly_review_summary"]["issues"], 1)
        del data["items"][1]["capabilities"]
        del data["items"][1]["capability_evidence"]
        result = calculate_device_bom(data)
        self.assertEqual(result["basket_total_usd"], "15.50")
        self.assertEqual(result["assembly_review_summary"]["comparison"], "inconclusive_missing_inputs")
        self.assertIn("items[1].capabilities", result["assembly_reviews"][0]["missing_inputs"])

    def test_incomplete_assembly_review_does_not_claim_a_match(self):
        data = example()
        data["items"][0].update(capabilities=["WIRE", "IG"], capability_evidence="wire listing")
        data["items"][1].update(capabilities=["BOX"], capability_evidence="box listing")
        data["assemblies"] = [data["assemblies"][0]]
        data["assemblies"][0]["review"] = {
            "requirements": [{"id": "wire", "all_of": None, "minimum_per_device": 1, "evidence": "synthetic"}],
            "forbidden": [],
        }
        result = calculate_device_bom(data)
        self.assertEqual(result["assembly_review_summary"]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(result["assembly_review_summary"]["inconclusive_checks"], 1)
        self.assertEqual(result["assembly_reviews"][0]["missing_inputs"], ["requirements[0].all_of"])
        data["assemblies"][0]["review"]["requirements"][0]["all_of"] = ["WIRE"]
        self.assertEqual(calculate_device_bom(data)["assembly_review_summary"]["comparison"],
                         "selected_requirements_matched_unverified")
        del data["items"][0]["capability_evidence"]
        result = calculate_device_bom(data)
        self.assertEqual(result["basket_total_usd"], "15.50")
        self.assertEqual(result["assembly_review_summary"]["comparison"], "inconclusive_missing_inputs")
        self.assertIn("items[0].evidence", result["assembly_reviews"][0]["missing_inputs"])
        data["items"][0]["capability_evidence"] = "wire listing"
        del data["assemblies"][0]["review"]["forbidden"]
        result = calculate_device_bom(data)
        self.assertEqual(result["assembly_review_summary"]["comparison"], "inconclusive_missing_inputs")
        self.assertIn("forbidden", result["assembly_reviews"][0]["missing_inputs"])

    def test_reject_ambiguous_or_invalid_input(self):
        data = example()
        data["items"][0]["bands"][1]["minimum"] = 4
        with self.assertRaisesRegex(InputError, "gaps or overlaps"):
            calculate_device_bom(data)
        data = example()
        data["assemblies"][0]["items"][0]["line_item"] = "missing"
        with self.assertRaisesRegex(InputError, "not in the supplied price inventory"):
            calculate_device_bom(data)
        data = example()
        data["items"][0]["bands"][0]["unit_price"] = 3.755
        with self.assertRaisesRegex(InputError, "whole cents"):
            calculate_device_bom(data)
        data = example()
        data["assemblies"].append(dict(data["assemblies"][0]))
        with self.assertRaisesRegex(InputError, "duplicates a type-mark"):
            calculate_device_bom(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_device_bom", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertIn("Assembly review: not_reviewed", message)
        self.assertEqual(json.loads(session.writes["out.json"])["basket_total_usd"], "18.08")
        session.data["spare_fraction"] = None
        asyncio.run(Agent(session).run_tool(
            "calculate_device_bom", {"input_path": "in.yaml", "output_path": "partial.json"},
        ))
        report = json.loads(session.writes["partial.json"])
        self.assertIn("spare_fraction", report["missing_inputs"])
        self.assertEqual(report["basket_total_usd"], "18.08")
        self.assertIsNone(report["purchase_total_usd"])


if __name__ == "__main__":
    unittest.main()
