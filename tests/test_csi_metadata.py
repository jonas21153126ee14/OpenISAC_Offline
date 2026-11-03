"""CSI provenance must survive recording and reject misleading metadata."""
import copy
from pathlib import Path
import unittest

from offline import schema
from offline.DatasetLoader import DatasetLoader, DatasetFormatError


class CsiMetadataTests(unittest.TestCase):
    def fixture(self):
        candidate = dict(contract=schema.POWER_CONTROL_CONTRACT_PHASE0,
            phase_contract=schema.POWER_CONTROL_CONTRACT_PHASE3,
            status=schema.POWER_CONTROL_PHASE3_CANDIDATE_STATUS,
            wire_version=1, plan_id=5, activation_frame=20, sensing_mode="MF",
            coherent_symbols=100, allocation_axis=schema.POWER_CONTROL_ALLOCATION_AXIS,
            constraints=dict(average_power=1, peak_power=4, minimum_average_rate=2, ber_threshold=1e-4),
            constellation_ids=[1, 1], constellation_names=["QPSK", "QPSK"],
            bits_per_symbol=[2, 2], power_linear=[1, 1],
            source=schema.POWER_CONTROL_PHASE3_DOWNLINK_CSI_SOURCE,
            source_air_frame=10, csi_observations=1, csi_raw_mean_gain=1,
            csi_normalized_mean_gain=1, matched_filter_metric=1, reciprocal_filter_metric=1,
            communication_csi_source="downlink_feedback", communication_ber_enforced=True,
            communication_measurement_frame=12, communication_measured_plan_id=0,
            communication_feedback_token=77, communication_measurement_noise=.01,
            communication_candidate_scale_floor=.25, communication_rx_gain_db=20,
            communication_tx_gain_db=10)
        return dict(ofdm=dict(fft_size=2), power_control_candidate=candidate)

    def validate(self, data):
        loader = object.__new__(DatasetLoader)
        loader._validate_power_control_metadata(data, Path("fixture/metadata.json"))

    def test_feedback_and_legacy(self):
        self.validate(self.fixture())
        old = self.fixture()
        old["power_control_candidate"]["source"] = schema.POWER_CONTROL_PHASE3_CSI_SOURCE
        for k in list(old["power_control_candidate"]):
            if k.startswith("communication_"):
                del old["power_control_candidate"][k]
        self.validate(old)

    def test_invalid_provenance(self):
        for key, value in (("communication_csi_source", "uplink_reciprocity"),
                           ("communication_ber_enforced", False),
                           ("communication_feedback_token", 0),
                           ("communication_measurement_noise", 0),
                           ("communication_measurement_noise", float("nan")),
                           ("communication_rx_gain_db", float("inf")),
                           ("communication_candidate_scale_floor", -1)):
            with self.subTest(key=key, value=value):
                data = copy.deepcopy(self.fixture())
                data["power_control_candidate"][key] = value
                with self.assertRaises(DatasetFormatError):
                    self.validate(data)


if __name__ == "__main__":
    unittest.main()
