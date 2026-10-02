"""Regression coverage for power audits of experiments with UL disabled."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from scripts import analyze_power_control_safety as audit


class PowerAuditTopologyTests(unittest.TestCase):
    def report(self, amplitudes, *, require_uplink=True):
        def frames(role):
            if role not in amplitudes:
                return []
            values = np.full(16, amplitudes[role], dtype=np.complex64)
            return [SimpleNamespace(path=Path(role), metadata={"role": role},
                                    load_iq=lambda *args, **kwargs: values)]

        loader = SimpleNamespace(validate=lambda: SimpleNamespace(errors=[]), list_frames=frames)
        with patch.object(audit, "_dataset_roots", return_value=[Path("dataset")]), \
                patch.object(audit, "DatasetLoader", return_value=loader):
            return audit.analyze(Path("recording"), require_uplink=require_uplink)

    def test_default_still_requires_uplink(self):
        report = self.report({audit.schema.ROLE_BS_DOWNLINK_TX: .05})
        self.assertFalse(report["compliant"])
        self.assertIn("missing TX waveform role ue_uplink_tx", report["errors"])

    def test_downlink_only_accepts_valid_bs_waveform(self):
        report = self.report({audit.schema.ROLE_BS_DOWNLINK_TX: .05}, require_uplink=False)
        self.assertTrue(report["compliant"])
        self.assertEqual(report["required_tx_roles"], [audit.schema.ROLE_BS_DOWNLINK_TX])

    def test_downlink_only_still_rejects_missing_bs_waveform(self):
        report = self.report({}, require_uplink=False)
        self.assertFalse(report["compliant"])
        self.assertIn("missing TX waveform role bs_downlink_tx", report["errors"])

    def test_optional_recorded_uplink_is_still_audited(self):
        report = self.report({audit.schema.ROLE_BS_DOWNLINK_TX: .05,
                              audit.schema.ROLE_UE_UPLINK_TX: 2.}, require_uplink=False)
        self.assertFalse(report["compliant"])
        self.assertTrue(any("peak" in error for error in report["errors"]))


if __name__ == "__main__":
    unittest.main()
