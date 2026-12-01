"""Reusable lookups and calculations for federal life-cycle present-value factors.

The source is the caller-supplied Annual Supplement to NIST Handbook 135 workbook
(2025 release, data release DOI 10.18434/mds2-3848). Pass a filesystem path or
the workbook's bytes to ``FederalPresentValueFactors``; bytes are read in memory.
This module does not modify the workbook. It uses the DOE/FEMP real discount rate and
implied long-term inflation rate in ``DiscountRateMemo``; the cumulative DOE
energy factors in ``UPV - DOE (new Ba)``; and the non-fuel SPV, UPV, and UPV*
tables in ``Indices - Non-Energy (new A)``. It does not use OMB factors.
The caller must verify that the workbook edition is applicable; the workbook's
contents are not authenticated against a specific release.

The factor tables count years from the analysis base date and use end-of-year
cash flows. Thus an annual-cost factor for years ``start_year`` through
``end_year`` is the cumulative factor through the end year less the cumulative
factor through the preceding year; costs deferred until service begins must not
be shifted to year one. The DOE energy UPV row already incorporates its
location-, sector-, and fuel-specific energy-price projections. Non-fuel costs
use the published DOE UPV factor when real escalation is zero, the published
UPV* grid when the supplied real escalation matches a table heading, and the
equivalent annual geometric series otherwise. A nominal price escalation is
restated in constant dollars as ``(1 + nominal) / (1 + inflation) - 1``.

These are factor utilities, not a full BLCC implementation. They do not choose
the applicable workbook or table row, infer tariffs or consumption, select a
study period, or determine cost timing. Callers must supply the correct source
workbook, table selectors, base-date annual cost basis, and years from the base
date. Published table limits are enforced for annual factors; the single-cost
factor uses the workbook's DOE rate for non-tabulated times within the SPV
table's time horizon.
"""

from __future__ import annotations

from io import BytesIO
from itertools import islice
from math import fsum, isclose, isfinite, pow
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, LargeZipFile
from zlib import error as ZlibError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


class FactorSourceError(ValueError):
    """Raised when source workbook data or factor selectors are invalid."""


_RATE_MEMO_SHEET = "DiscountRateMemo"
_ENERGY_SHEET = "UPV - DOE (new Ba)"
_NONFUEL_SHEET = "Indices - Non-Energy (new A)"
_ENERGY_KEYS = ("Release Year", "Case", "Region", "Division", "Sector", "Fuel Type")
_RATE_LABELS = {
    "DOE Real Discount Rate:": "discount_rate",
    "Implied Long-term Inflation Rate": "inflation_rate",
}


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FactorSourceError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise FactorSourceError(f"{label} must be a finite number") from exc
    if not isfinite(result):
        raise FactorSourceError(f"{label} must be a finite number")
    return result


def _rate(value: object, label: str) -> float:
    result = _number(value, label)
    if result <= -1:
        raise FactorSourceError(f"{label} must be greater than -1")
    return result


def _year(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise FactorSourceError(f"{label} must be a positive integer year from the base date")
    return value


def _year_interval(start_year: object, end_year: object) -> tuple[int, int]:
    start = _year(start_year, "start_year")
    end = _year(end_year, "end_year")
    if end < start:
        raise FactorSourceError("end_year must be greater than or equal to start_year")
    return start, end


def _numeric_cell(value: object, label: str) -> float:
    return _number(value, label)


def _check_discount_rate(table_rate: object, memo_rate: float, label: str) -> None:
    rate = _number(table_rate, label)
    if not isclose(rate, memo_rate, rel_tol=0.0, abs_tol=1e-10):
        raise FactorSourceError(
            f"{label} ({rate}) does not match the DOE rate in DiscountRateMemo ({memo_rate})"
        )


class FederalPresentValueFactors:
    """Load factors from a caller-selected NIST workbook path or workbook bytes."""

    def __init__(self, workbook_path: str | Path | bytes) -> None:
        stream = BytesIO(workbook_path) if isinstance(workbook_path, bytes) else None
        self.workbook_path = None if stream is not None else Path(workbook_path)
        source = "<workbook bytes>" if stream is not None else str(self.workbook_path)
        try:
            try:
                workbook = load_workbook(
                    filename=stream if stream is not None else self.workbook_path,
                    read_only=True,
                    data_only=True,
                )
            except (
                OSError, BadZipFile, LargeZipFile, InvalidFileException, EOFError,
                ParseError, ZlibError, KeyError, TypeError, ValueError, IndexError,
            ) as exc:
                raise FactorSourceError(f"Unable to read factor workbook {source}") from exc

            try:
                self.discount_rate, self.implied_inflation_rate = self._read_rate_memo(workbook)
                self._energy_rows, self._energy_max_year = self._read_energy_table(workbook)
                (
                    self._single_cost_factors,
                    self._single_cost_max_year,
                    self._uniform_nonfuel_factors,
                    self._uniform_nonfuel_max_year,
                    self._escalated_nonfuel_factors,
                    self._escalated_nonfuel_max_year,
                ) = self._read_nonfuel_tables(workbook, self.discount_rate)
            except (
                OSError, BadZipFile, LargeZipFile, EOFError, ParseError, ZlibError,
                KeyError, TypeError, ValueError, IndexError,
            ) as exc:
                if isinstance(exc, FactorSourceError):
                    raise
                raise FactorSourceError(f"Invalid NIST factor workbook {source}: {exc}") from exc
            finally:
                workbook.close()
        finally:
            if stream is not None:
                stream.close()

    @staticmethod
    def _required_sheet(workbook: Any, title: str) -> Any:
        try:
            return workbook[title]
        except KeyError as exc:
            raise FactorSourceError(f"Required source worksheet is missing: {title}") from exc

    @classmethod
    def _read_rate_memo(cls, workbook: Any) -> tuple[float, float]:
        sheet = cls._required_sheet(workbook, _RATE_MEMO_SHEET)
        found: dict[str, float] = {}
        for row in sheet.iter_rows(min_col=1, max_col=2, values_only=True):
            label, value = row
            if label in _RATE_LABELS:
                key = _RATE_LABELS[label]
                if key in found:
                    raise FactorSourceError(f"Duplicate {label!r} in {_RATE_MEMO_SHEET}")
                found[key] = _rate(value, label)
        missing = {"discount_rate", "inflation_rate"} - found.keys()
        if missing:
            raise FactorSourceError(f"Missing FEMP rates in {_RATE_MEMO_SHEET}: {sorted(missing)}")
        return found["discount_rate"], found["inflation_rate"]

    @classmethod
    def _read_energy_table(cls, workbook: Any) -> tuple[dict[tuple[object, ...], dict[int, float]], int]:
        sheet = cls._required_sheet(workbook, _ENERGY_SHEET)
        headers = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
        if tuple(headers[:len(_ENERGY_KEYS)]) != _ENERGY_KEYS:
            raise FactorSourceError(f"Unexpected selector columns in {_ENERGY_SHEET}")
        year_columns: dict[int, int] = {}
        for column, header in enumerate(headers[len(_ENERGY_KEYS):], start=len(_ENERGY_KEYS) + 1):
            if header is None:
                break
            if isinstance(header, bool) or not isinstance(header, int) or header < 1:
                raise FactorSourceError(f"Unexpected year heading in {_ENERGY_SHEET}: {header!r}")
            if header in year_columns:
                raise FactorSourceError(f"Duplicate year heading in {_ENERGY_SHEET}: {header}")
            year_columns[header] = column
        if not year_columns or sorted(year_columns) != list(range(1, max(year_columns) + 1)):
            raise FactorSourceError(f"Missing or non-contiguous year headings in {_ENERGY_SHEET}")

        rows: dict[tuple[object, ...], dict[int, float]] = {}
        for values in sheet.iter_rows(min_row=2, values_only=True):
            key = tuple(values[:len(_ENERGY_KEYS)])
            if not any(value is not None for value in key):
                continue
            if key in rows:
                raise FactorSourceError(f"Duplicate energy table selectors: {key!r}")
            factors = {
                year: _numeric_cell(values[column - 1], f"{_ENERGY_SHEET} year {year}")
                for year, column in year_columns.items()
            }
            rows[key] = factors
        if not rows:
            raise FactorSourceError(f"No data rows in {_ENERGY_SHEET}")
        return rows, max(year_columns)

    @classmethod
    def _read_nonfuel_tables(
        cls, workbook: Any, memo_rate: float
    ) -> tuple[
        dict[float, float],
        float,
        dict[int, float],
        int,
        dict[float, dict[int, float]],
        int,
    ]:
        sheet = cls._required_sheet(workbook, _NONFUEL_SHEET)
        rows = sheet.iter_rows(
            min_row=1, max_row=sheet.max_row, min_col=1, max_col=28, values_only=True
        )
        header = list(islice(rows, 6))
        if len(header) < 6:
            raise FactorSourceError(f"Missing table headers in {_NONFUEL_SHEET}")
        if not str(header[1][1] or "").startswith("Table 1. SPV"):
            raise FactorSourceError(f"Unexpected SPV table heading in {_NONFUEL_SHEET}")
        if not str(header[1][7] or "").startswith("Table 2. UPV"):
            raise FactorSourceError(f"Unexpected UPV table heading in {_NONFUEL_SHEET}")
        if not str(header[1][13] or "").startswith("Table 3a. UPV*"):
            raise FactorSourceError(f"Unexpected UPV* table heading in {_NONFUEL_SHEET}")

        _check_discount_rate(header[5][2], memo_rate, "Table 1 DOE discount rate")
        _check_discount_rate(header[5][8], memo_rate, "Table 2 DOE discount rate")
        _check_discount_rate(header[2][21], memo_rate, "Table 3a DOE discount rate")

        rates: dict[float, int] = {}
        for column, heading in enumerate(header[5][14:28], start=14):
            if heading is None:
                break
            escalation = _rate(heading, "Table 3a annual rate of price change")
            if escalation in rates:
                raise FactorSourceError(f"Duplicate Table 3a escalation rate: {escalation}")
            rates[escalation] = column
        if not rates:
            raise FactorSourceError("No DOE escalation rates in Table 3a")
        if len(rates) == 14:
            raise FactorSourceError("Table 3a escalation columns exceed the supported layout")

        single: dict[float, float] = {}
        uniform: dict[int, float] = {}
        escalated: dict[float, dict[int, float]] = {rate: {} for rate in rates}
        single_done = uniform_done = escalated_done = False
        for row_number, row in enumerate(rows, start=7):
            if row_number >= 8 and not single_done:
                year, factor = row[1], row[2]
                if not isinstance(year, (int, float)) or isinstance(year, bool):
                    single_done = True
                else:
                    time = _number(year, "SPV time")
                    value = _numeric_cell(factor, "Table 1 DOE SPV factor")
                    if time <= 0 or time in single:
                        raise FactorSourceError(f"Invalid or duplicate SPV time: {time}")
                    single[time] = value
            if row_number >= 8 and not uniform_done:
                year, factor = row[7], row[8]
                if not isinstance(year, int) or isinstance(year, bool):
                    uniform_done = True
                else:
                    if year != len(uniform) + 1:
                        raise FactorSourceError("Table 2 UPV years must be contiguous from year one")
                    uniform[year] = _numeric_cell(factor, f"Table 2 DOE UPV factor for year {year}")
            if not escalated_done:
                year = row[13]
                if not isinstance(year, int) or isinstance(year, bool):
                    escalated_done = True
                else:
                    if year != row_number - 6:
                        raise FactorSourceError("Table 3a UPV* years must be contiguous from year one")
                    for rate, column in rates.items():
                        escalated[rate][year] = _numeric_cell(
                            row[column],
                            f"Table 3a UPV* factor for rate {rate} and year {year}",
                        )
            if single_done and uniform_done and escalated_done:
                break
        if not single:
            raise FactorSourceError("No DOE single-cost factors in Table 1")
        single_max_year = max(single)
        if not uniform:
            raise FactorSourceError("No DOE uniform annual factors in Table 2")
        uniform_max_year = max(uniform)
        if not escalated or not next(iter(escalated.values())):
            raise FactorSourceError("No DOE annual escalation factors in Table 3a")
        escalated_max_year = min(len(values) for values in escalated.values())
        if any(len(values) != escalated_max_year for values in escalated.values()):
            raise FactorSourceError("Table 3a UPV* columns have inconsistent durations")

        return single, single_max_year, uniform, uniform_max_year, escalated, escalated_max_year

    def energy_upv_factor(
        self,
        *,
        release_year: int,
        case: str,
        region: str,
        division: str,
        sector: str,
        fuel_type: str,
        start_year: int,
        end_year: int,
    ) -> float:
        """Return the DOE UPV factor for an annual energy cost over a year range."""
        key = (release_year, case, region, division, sector, fuel_type)
        try:
            cumulative = self._energy_rows[key]
        except KeyError as exc:
            raise FactorSourceError(f"No DOE energy UPV row matches selectors {key!r}") from exc
        start, end = _year_interval(start_year, end_year)
        if end > self._energy_max_year:
            raise FactorSourceError(
                f"Energy UPV year {end} exceeds the source table limit {self._energy_max_year}"
            )
        return cumulative[end] - (cumulative[start - 1] if start > 1 else 0.0)

    def real_escalation_from_nominal(
        self,
        nominal_escalation_rate: float,
        *,
        inflation_rate: float | None = None,
    ) -> float:
        """Restate nominal escalation in real terms using the supplement's inflation rate."""
        nominal = _rate(nominal_escalation_rate, "nominal_escalation_rate")
        inflation = (
            self.implied_inflation_rate
            if inflation_rate is None
            else _rate(inflation_rate, "inflation_rate")
        )
        real_rate = (1.0 + nominal) / (1.0 + inflation) - 1.0
        if not isfinite(real_rate):
            raise FactorSourceError("Restated real escalation rate is not finite")
        return real_rate

    def nonfuel_annual_factor(
        self,
        start_year: int,
        end_year: int,
        *,
        real_escalation_rate: float = 0.0,
    ) -> float:
        """Return a DOE present-value factor for annual non-fuel costs.

        ``real_escalation_rate`` is the annual real price change from the base
        date. For a cost forecast, restate its nominal escalation first with
        :meth:`real_escalation_from_nominal`.
        """
        start, end = _year_interval(start_year, end_year)
        escalation = _rate(real_escalation_rate, "real_escalation_rate")
        if isclose(escalation, 0.0, rel_tol=0.0, abs_tol=1e-12):
            if end > self._uniform_nonfuel_max_year:
                raise FactorSourceError(
                    f"Non-fuel UPV year {end} exceeds the source table limit "
                    f"{self._uniform_nonfuel_max_year}"
                )
            return self._interval_factor(self._uniform_nonfuel_factors, start, end)

        table_rate = next(
            (
                rate
                for rate in self._escalated_nonfuel_factors
                if isclose(escalation, rate, rel_tol=0.0, abs_tol=1e-12)
            ),
            None,
        )
        if end > self._escalated_nonfuel_max_year:
            raise FactorSourceError(
                f"Non-fuel UPV* year {end} exceeds the source table limit "
                f"{self._escalated_nonfuel_max_year}"
            )
        if table_rate is not None:
            factors = self._escalated_nonfuel_factors[table_rate]
            return self._interval_factor(factors, start, end)

        ratio = (1.0 + escalation) / (1.0 + self.discount_rate)
        try:
            factor = fsum(pow(ratio, year) for year in range(start, end + 1))
        except OverflowError as exc:
            raise FactorSourceError("Escalated non-fuel factor is not finite") from exc
        if not isfinite(factor):
            raise FactorSourceError("Escalated non-fuel factor is not finite")
        return factor

    @staticmethod
    def _interval_factor(cumulative: dict[int, float], start: int, end: int) -> float:
        return cumulative[end] - (cumulative[start - 1] if start > 1 else 0.0)

    def single_cost_factor(self, year: int | float) -> float:
        """Return the DOE SPV factor for a one-time cost ``year`` years from base date."""
        when = _number(year, "year")
        if when <= 0 or when > self._single_cost_max_year:
            raise FactorSourceError(
                f"year must be greater than zero and no more than the source SPV horizon "
                f"({self._single_cost_max_year})"
            )
        for published_year, factor in self._single_cost_factors.items():
            if isclose(when, published_year, rel_tol=0.0, abs_tol=1e-12):
                return factor
        try:
            factor = pow(1.0 + self.discount_rate, -when)
        except OverflowError as exc:
            raise FactorSourceError("Single-cost factor is not finite") from exc
        if not isfinite(factor):
            raise FactorSourceError("Single-cost factor is not finite")
        return factor
