import math
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook

from engineering.common.economics import federal_present_value as factors


def _synthetic_workbook():
    workbook = Workbook()
    memo = workbook.active
    memo.title = "DiscountRateMemo"
    memo["A7"], memo["B7"] = "DOE Real Discount Rate:", 0.037
    memo["A9"], memo["B9"] = "Implied Long-term Inflation Rate", 0.012

    energy = workbook.create_sheet("UPV - DOE (new Ba)")
    energy.append(
        ["Release Year", "Case", "Region", "Division", "Sector", "Fuel Type", 1, 2, 3]
    )
    energy.append([2099, "case-a", "Region X", "Division X", "Sector X", "Fuel X", 0.9, 1.7, 2.4])
    energy.append([2099, "case-a", "Region Y", "Division Y", "Sector X", "Fuel X", 0.8, 1.5, 2.1])

    nonfuel = workbook.create_sheet("Indices - Non-Energy (new A)")
    nonfuel["B2"] = "Table 1. SPV factors for finding the present value of future single costs"
    nonfuel["C4"] = "DOE"
    nonfuel["C6"] = 0.037
    for row, year in enumerate((0.25, 0.5, 0.75, 1, 2, 3), start=8):
        nonfuel.cell(row, 2, year)
        nonfuel.cell(row, 3, (1.037) ** -year)

    nonfuel["H2"] = "Table 2. UPV factors for finding the present value of future costs"
    nonfuel["I4"] = "DOE"
    nonfuel["H5"] = "Number of years from base date"
    nonfuel["I6"] = 0.037
    uniform = [sum((1 / 1.037**year for year in range(1, count + 1))) for count in range(1, 4)]
    for row, (year, factor) in enumerate(zip((1, 2, 3), uniform), start=8):
        nonfuel.cell(row, 8, year)
        nonfuel.cell(row, 9, factor)

    nonfuel["N2"] = "Table 3a. UPV* factors for finding the present value of annually recurring costs"
    nonfuel["V3"] = 0.037
    nonfuel["N4"] = "Number of years from base date"
    nonfuel["O5"] = "Annual rate of price change"
    nonfuel["O6"], nonfuel["P6"] = 0.024, 0.0
    for year in range(1, 4):
        nonfuel.cell(6 + year, 14, year)
        for column, escalation in ((15, 0.024), (16, 0.0)):
            nonfuel.cell(
                6 + year,
                column,
                sum(
                    ((1 + escalation) / 1.037) ** period
                    for period in range(1, year + 1)
                ),
            )
    return workbook


class FederalPresentValueFactorTests(unittest.TestCase):
    def setUp(self):
        workbook = _synthetic_workbook()
        self.calls = []

        def fake_load_workbook(*, filename, read_only, data_only):
            self.calls.append((filename, read_only, data_only))
            return workbook

        patcher = patch.object(factors, "load_workbook", side_effect=fake_load_workbook)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.source = factors.FederalPresentValueFactors(Path(__file__))
        self.assertEqual(self.calls, [(Path(__file__), True, True)])

    def test_energy_factor_selects_row_and_subtracts_deferred_years(self):
        selectors = {
            "release_year": 2099,
            "case": "case-a",
            "region": "Region X",
            "division": "Division X",
            "sector": "Sector X",
            "fuel_type": "Fuel X",
        }

        self.assertAlmostEqual(
            self.source.energy_upv_factor(**selectors, start_year=1, end_year=3), 2.4
        )
        self.assertAlmostEqual(
            self.source.energy_upv_factor(**selectors, start_year=2, end_year=3), 1.5
        )
        with self.assertRaisesRegex(factors.FactorSourceError, "No DOE energy UPV row"):
            self.source.energy_upv_factor(
                **{**selectors, "region": "Unknown"}, start_year=1, end_year=2
            )
        with self.assertRaisesRegex(factors.FactorSourceError, "source table limit"):
            self.source.energy_upv_factor(**selectors, start_year=1, end_year=4)

    def test_nonfuel_factor_uses_uniform_and_escalated_source_tables(self):
        self.assertAlmostEqual(
            self.source.nonfuel_annual_factor(2, 3),
            sum(1 / 1.037**year for year in (2, 3)),
        )
        self.assertAlmostEqual(
            self.source.nonfuel_annual_factor(2, 3, real_escalation_rate=0.024),
            sum((1.024 / 1.037) ** year for year in (2, 3)),
        )

    def test_nonfuel_off_grid_escalation_and_single_cost_discounting(self):
        rate = 0.017
        self.assertAlmostEqual(
            self.source.nonfuel_annual_factor(2, 3, real_escalation_rate=rate),
            sum(((1 + rate) / 1.037) ** year for year in (2, 3)),
        )
        self.assertAlmostEqual(self.source.single_cost_factor(2), 1 / 1.037**2)
        self.assertAlmostEqual(self.source.single_cost_factor(1.5), 1 / 1.037**1.5)

    def test_nominal_escalation_is_rebased_by_source_inflation(self):
        real_rate = self.source.real_escalation_from_nominal(0.041)
        self.assertAlmostEqual(real_rate, 1.041 / 1.012 - 1)
        self.assertAlmostEqual(
            self.source.real_escalation_from_nominal(0.041, inflation_rate=0.01),
            1.041 / 1.01 - 1,
        )
        self.assertAlmostEqual(
            self.source.nonfuel_annual_factor(2, 3, real_escalation_rate=real_rate),
            sum(((1 + real_rate) / 1.037) ** year for year in (2, 3)),
        )

    def test_invalid_rates_years_and_event_horizon_are_rejected(self):
        with self.assertRaisesRegex(factors.FactorSourceError, "greater than -1"):
            self.source.real_escalation_from_nominal(-1)
        with self.assertRaisesRegex(factors.FactorSourceError, "positive integer"):
            self.source.nonfuel_annual_factor(0, 2)
        with self.assertRaisesRegex(factors.FactorSourceError, "end_year"):
            self.source.nonfuel_annual_factor(3, 2)
        with self.assertRaisesRegex(factors.FactorSourceError, "SPV horizon"):
            self.source.single_cost_factor(4)
        self.assertTrue(math.isfinite(self.source.nonfuel_annual_factor(1, 1)))


class WorkbookInputTests(unittest.TestCase):
    def test_duplicate_energy_year_is_rejected(self):
        workbook = _synthetic_workbook()
        workbook["UPV - DOE (new Ba)"]["H1"] = 1
        buffer = BytesIO()
        workbook.save(buffer)
        workbook.close()
        with self.assertRaisesRegex(factors.FactorSourceError, "Duplicate year heading"):
            factors.FederalPresentValueFactors(buffer.getvalue())

    def test_bytes_load_without_path_or_mutation(self):
        workbook = _synthetic_workbook()
        buffer = BytesIO()
        workbook.save(buffer)
        workbook.close()
        contents = buffer.getvalue()
        source = factors.FederalPresentValueFactors(contents)

        self.assertIsNone(source.workbook_path)
        self.assertEqual(source.discount_rate, 0.037)
        self.assertAlmostEqual(source.nonfuel_annual_factor(2, 3), 1 / 1.037**2 + 1 / 1.037**3)
        self.assertAlmostEqual(
            source.energy_upv_factor(
                release_year=2099, case="case-a", region="Region X",
                division="Division X", sector="Sector X", fuel_type="Fuel X",
                start_year=2, end_year=3,
            ),
            1.5,
        )
        self.assertEqual(buffer.getvalue(), contents)

    def test_malformed_bytes_and_missing_worksheet_raise_source_error(self):
        for contents in (b"not a workbook", b""):
            with self.subTest(contents=contents):
                with self.assertRaisesRegex(factors.FactorSourceError, "<workbook bytes>"):
                    factors.FederalPresentValueFactors(contents)

        workbook = Workbook()
        buffer = BytesIO()
        workbook.save(buffer)
        workbook.close()
        with self.assertRaisesRegex(factors.FactorSourceError, "worksheet is missing"):
            factors.FederalPresentValueFactors(buffer.getvalue())

    def test_corrupt_workbook_xml_raises_source_error(self):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("[Content_Types].xml", b"<Types")
        with self.assertRaises(factors.FactorSourceError):
            factors.FederalPresentValueFactors(buffer.getvalue())

    def test_corrupt_streamed_worksheet_raises_source_error(self):
        workbook = _synthetic_workbook()
        original = BytesIO()
        workbook.save(original)
        workbook.close()
        damaged = BytesIO()
        with ZipFile(original) as source, ZipFile(damaged, "w") as target:
            for name in source.namelist():
                target.writestr(
                    name,
                    b"<worksheet" if name == "xl/worksheets/sheet3.xml" else source.read(name),
                )
        with self.assertRaises(factors.FactorSourceError):
            factors.FederalPresentValueFactors(damaged.getvalue())

    def test_unexpected_runtime_error_is_not_swallowed(self):
        with patch.object(factors, "load_workbook", side_effect=RuntimeError("unexpected")):
            with self.assertRaisesRegex(RuntimeError, "unexpected"):
                factors.FederalPresentValueFactors(b"input")
