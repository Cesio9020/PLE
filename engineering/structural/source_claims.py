"""Backward-compatible structural source-claim review."""

from typing import Any

from engineering.common.source_claims import review_source_claims
from engineering.common.validation import InputError as CommonInputError
from engineering.structural.steel_beams.beam_checks import InputError


def review_structural_source_claims(data: object) -> dict[str, Any]:
    try:
        return review_source_claims(data)
    except CommonInputError as exc:
        raise InputError(str(exc)) from exc
