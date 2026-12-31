"""Tests for ISO 9613-2 8-octave-band acoustic propagation, Maekawa barriers & silencer IL."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.acoustics import analyze_acoustics_and_attenuation


class AcousticsAndAttenuationTests(unittest.TestCase):
    def test_property_line_chiller_yard_with_and_without_barrier_and_silencer(self):
        chiller_lw = [94, 96, 98, 97, 95, 92, 87, 80]
        base = analyze_acoustics_and_attenuation({
            "site_id": "CHILLER-YARD",
            "evidence": "ISO 9613-2 acoustic test",
            "sources": [{"id": "CH-1to8", "x_m": 0, "y_m": 0, "z_m": 3.0, "count": 8, "lw_octave_db": chiller_lw}],
            "receivers": [{"id": "PROP-NORTH", "x_m": 0, "y_m": 80.0, "z_m": 1.5, "limit_dba": 55.0}],
        })["receivers"][0]

        mitigated = analyze_acoustics_and_attenuation({
            "site_id": "CHILLER-YARD-MIT",
            "evidence": "ISO 9613-2 with screen & silencers",
            "sources": [{
                "id": "CH-1to8", "x_m": 0, "y_m": 0, "z_m": 3.0, "count": 8,
                "lw_octave_db": chiller_lw,
                "silencer_il_db": [4, 7, 10, 14, 16, 15, 12, 8],
                "barrier_height_m": 6.5, "barrier_distance_from_source_m": 8.0,
            }],
            "receivers": [{"id": "PROP-NORTH", "x_m": 0, "y_m": 80.0, "z_m": 1.5, "limit_dba": 55.0}],
        })["receivers"][0]

        self.assertEqual(base["status"], "fail")
        self.assertGreater(base["required_additional_attenuation_dB"], 5.0)
        self.assertLess(mitigated["total_dBA"], base["total_dBA"] - 15.0)
        self.assertEqual(mitigated["status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_acoustics_and_attenuation({
                "evidence": "bad bands",
                "sources": [{"id": "S1", "x_m": 0, "y_m": 0, "lw_octave_db": [90, 90]}],
                "receivers": [{"id": "R1", "x_m": 10, "y_m": 0}],
            })


if __name__ == "__main__":
    unittest.main()
