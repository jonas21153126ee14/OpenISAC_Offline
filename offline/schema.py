"""Dataset v1.1 schema constants for OpenISAC offline artifacts."""

from __future__ import annotations

import re
from typing import Optional

DATASET_SCHEMA = "openisac-offline-dataset"
DATASET_VERSION = "1.1"

FRAME_SCHEMA = "openisac-offline-frame"
FRAME_VERSION = "1.1"

JSON_ENCODING = "utf-8"
BYTE_ORDER = "little"
COMPLEX_LAYOUT = "interleaved_iq"
GRID_AXIS_ORDER = ("subcarrier", "ofdm_symbol")
INTERNAL_GRID_AXIS_ORDER = ("ofdm_symbol", "subcarrier")
SENSING_CHANNEL_AXIS_ORDER = ("slow_time", "subcarrier_or_zero_pad")

RECORD_KIND_COMMUNICATION_FRAME = "communication_frame"
RECORD_KIND_SYNC_SEARCH_BATCH = "sync_search_batch"
RECORD_KIND_RAW_STREAM_BATCH = "raw_stream_batch"
RECORD_KIND_PAIRED_RADIO_FRAME = "paired_radio_frame"
RECORD_KIND_SENSING_BATCH = "sensing_batch"
RECORD_KINDS = (
    RECORD_KIND_COMMUNICATION_FRAME,
    RECORD_KIND_SYNC_SEARCH_BATCH,
    RECORD_KIND_RAW_STREAM_BATCH,
    RECORD_KIND_PAIRED_RADIO_FRAME,
    RECORD_KIND_SENSING_BATCH,
)

DATASET_STATUS_RECORDING = "recording"
DATASET_STATUS_COMPLETE = "complete"
DATASET_STATUS_COMPLETE_WITH_DROPS = "complete_with_drops"
DATASET_STATUS_FAILED = "failed"

DATASET_STATUSES = (
    DATASET_STATUS_RECORDING,
    DATASET_STATUS_COMPLETE,
    DATASET_STATUS_COMPLETE_WITH_DROPS,
    DATASET_STATUS_FAILED,
)

# Dataset_Format.md provides explicit frame examples with status "complete".
FRAME_STATUS_COMPLETE = "complete"
FRAME_STATUSES = (FRAME_STATUS_COMPLETE,)

ROLE_BS_DOWNLINK_TX = "bs_downlink_tx"
ROLE_UE_DOWNLINK_RX = "ue_downlink_rx"
ROLE_UE_SYNC_SEARCH_RX = "ue_sync_search_rx"
ROLE_UE_RAW_STREAM_RX = "ue_raw_stream_rx"
ROLE_UE_BISTATIC = "ue_bistatic"
ROLE_UE_UPLINK_TX = "ue_uplink_tx"
ROLE_BS_UPLINK_RX = "bs_uplink_rx"
ROLE_REPLAY = "replay"

_MONOSTATIC_ROLE_RE = re.compile(r"^bs_monostatic_rx_ch([0-9]+)$")

# Keep these values synchronized with include/LdpcPacketFlags.hpp.  The current
# wire protocol has exactly two ordinary user-payload encodings; all other
# known flag combinations are internal control traffic.
PACKET_FLAG_USER_PAYLOAD = 0x00
PACKET_FLAG_ARQ_FEEDBACK = 0x01
PACKET_FLAG_ERTM_TIMING = 0x02
PACKET_FLAG_POWER_CONTROL_MAPPING = 0x04
PACKET_FLAG_POWER_CONTROL_UPDATE = 0x08
USER_PAYLOAD_PACKET_FLAGS = frozenset(
    {PACKET_FLAG_USER_PAYLOAD, PACKET_FLAG_POWER_CONTROL_MAPPING}
)

LINK_DIRECTION_DOWNLINK = "downlink"
LINK_DIRECTION_UPLINK = "uplink"
LINK_DIRECTION_SENSING = "sensing"
LINK_DIRECTION_DERIVED = "derived"

LINK_DIRECTIONS = (
    LINK_DIRECTION_DOWNLINK,
    LINK_DIRECTION_UPLINK,
    LINK_DIRECTION_SENSING,
    LINK_DIRECTION_DERIVED,
)

ARTIFACT_METADATA_JSON = "metadata.json"
ARTIFACT_CONFIG_BS_YAML = "BS.yaml"
ARTIFACT_CONFIG_UE_YAML = "UE.yaml"
ARTIFACT_TX_PAYLOAD_BIN = "tx_payload.bin"
ARTIFACT_TX_BITS_BIN = "tx_bits.bin"
ARTIFACT_TX_CODED_BITS_BIN = "tx_coded_bits.bin"
ARTIFACT_TX_QPSK_INDICES_NPY = "tx_qpsk_indices.npy"
ARTIFACT_TX_SYMBOL_GRID_NPY = "tx_symbol_grid.npy"
ARTIFACT_TX_RESOURCE_TYPE_NPY = "tx_resource_type.npy"
ARTIFACT_TX_RAW_IQ_BIN = "tx_raw_iq.bin"
ARTIFACT_RX_RAW_IQ_BIN = "rx_raw_iq.bin"
ARTIFACT_RX_SYMBOL_GRID_NPY = "rx_symbol_grid.npy"
ARTIFACT_RX_EQUALIZED_GRID_NPY = "rx_equalized_grid.npy"
ARTIFACT_CHANNEL_EST_NPY = "channel_est.npy"
ARTIFACT_CHANNEL_ANCHOR_SYMBOLS_NPY = "channel_anchor_symbols.npy"
ARTIFACT_LLR_NPY = "llr.npy"
ARTIFACT_LLR_I16_NPY = "llr_i16.npy"
ARTIFACT_DECODED_PAYLOAD_BIN = "decoded_payload.bin"
ARTIFACT_RX_HARD_BITS_BIN = "rx_hard_bits.bin"
ARTIFACT_SENSING_CHANNEL_PRE_MTI_NPY = "sensing_channel_pre_mti.npy"
ARTIFACT_SENSING_CHANNEL_POST_MTI_NPY = "sensing_channel_post_mti.npy"
ARTIFACT_RD_COMPLEX_NPY = "rd_complex.npy"
ARTIFACT_RD_MAGNITUDE_DB_NPY = "rd_magnitude_db.npy"
ARTIFACT_RANGE_AXIS_M_NPY = "range_axis_m.npy"
ARTIFACT_VELOCITY_AXIS_MPS_NPY = "velocity_axis_mps.npy"

FLOAT32_LE = "<f4"
FLOAT64_LE = "<f8"
COMPLEX64_LE = "<c8"
INT16_LE = "<i2"
INT32_LE = "<i4"
UINT8 = "|u1"

RESOURCE_TYPE_UNUSED_ZERO = 0
RESOURCE_TYPE_PAYLOAD = 1
RESOURCE_TYPE_COMB_PILOT = 2
RESOURCE_TYPE_MAIN_ZC_SYNC = 3
RESOURCE_TYPE_SECOND_ZC_SYNC = 4
RESOURCE_TYPE_CFO_TRAINING = 5
RESOURCE_TYPE_MIDFRAME_FULL_BAND_PILOT = 6
RESOURCE_TYPE_SENSING_PILOT = 7
RESOURCE_TYPE_TDD_GUARD = 8
RESOURCE_TYPE_OPPOSITE_LINK_WINDOW = 9
RESOURCE_TYPE_UNKNOWN_FUTURE = 255

RESOURCE_TYPE_LABELS = {
    RESOURCE_TYPE_UNUSED_ZERO: "unused/zero",
    RESOURCE_TYPE_PAYLOAD: "payload",
    RESOURCE_TYPE_COMB_PILOT: "comb_pilot",
    RESOURCE_TYPE_MAIN_ZC_SYNC: "main_zc_sync",
    RESOURCE_TYPE_SECOND_ZC_SYNC: "second_zc_sync",
    RESOURCE_TYPE_CFO_TRAINING: "cfo_training",
    RESOURCE_TYPE_MIDFRAME_FULL_BAND_PILOT: "midframe_full_band_pilot",
    RESOURCE_TYPE_SENSING_PILOT: "sensing_pilot",
    RESOURCE_TYPE_TDD_GUARD: "tdd_guard",
    RESOURCE_TYPE_OPPOSITE_LINK_WINDOW: "opposite_link_window",
    RESOURCE_TYPE_UNKNOWN_FUTURE: "unknown/future",
}
RESOURCE_TYPE_VALUES = frozenset(RESOURCE_TYPE_LABELS.keys())

POWER_CONTROL_CONTRACT_PHASE0 = "Power_Control_Phase0"
POWER_CONTROL_CONTRACT_PHASE3 = "Power_Control_Phase3"
POWER_CONTROL_PHASE3_CANDIDATE_STATUS = "candidate_not_applied"
POWER_CONTROL_PHASE3_STANDALONE_STATUS = "standalone_local_pending"
POWER_CONTROL_PHASE3_ANNOUNCEMENT_STATUS = "monostatic_announcement_pending"
POWER_CONTROL_PHASE3_CANDIDATE_STATUSES = frozenset(
    {
        POWER_CONTROL_PHASE3_CANDIDATE_STATUS,
        POWER_CONTROL_PHASE3_STANDALONE_STATUS,
        POWER_CONTROL_PHASE3_ANNOUNCEMENT_STATUS,
    }
)
POWER_CONTROL_PHASE3_CSI_SOURCE = "bs_uplink_reciprocal_csi"
POWER_CONTROL_PHASE3_JOINT_CSI_SOURCE = (
    "bs_uplink_communication_plus_monostatic_csi"
)
POWER_CONTROL_PHASE3_STANDALONE_CSI_SOURCE = "bs_monostatic_csi_standalone"
POWER_CONTROL_PHASE3_ANNOUNCEMENT_CSI_SOURCE = "bs_monostatic_csi_downlink_announcement"
POWER_CONTROL_PHASE3_DOWNLINK_CSI_SOURCE = "ue_downlink_feedback"
POWER_CONTROL_PHASE3_DOWNLINK_JOINT_CSI_SOURCE = "ue_downlink_feedback_plus_monostatic_csi"
POWER_CONTROL_PHASE3_CSI_SOURCES = frozenset(
    {
        POWER_CONTROL_PHASE3_CSI_SOURCE,
        POWER_CONTROL_PHASE3_JOINT_CSI_SOURCE,
        POWER_CONTROL_PHASE3_STANDALONE_CSI_SOURCE,
        POWER_CONTROL_PHASE3_ANNOUNCEMENT_CSI_SOURCE,
        POWER_CONTROL_PHASE3_DOWNLINK_CSI_SOURCE,
        POWER_CONTROL_PHASE3_DOWNLINK_JOINT_CSI_SOURCE,
    }
)
POWER_CONTROL_WIRE_VERSION = 1
POWER_CONTROL_ALLOCATION_AXIS = "native_subcarrier_index"
POWER_CONTROL_SENSING_MODE_MF = "MF"
POWER_CONTROL_SENSING_MODE_RF = "RF"
POWER_CONTROL_SENSING_MODES = (
    POWER_CONTROL_SENSING_MODE_MF,
    POWER_CONTROL_SENSING_MODE_RF,
)

CONSTELLATION_ID_QPSK = 1
CONSTELLATION_ID_16QAM = 2
CONSTELLATION_ID_64QAM = 3
CONSTELLATION_ID_256QAM = 4
CONSTELLATION_ID_8APSK = 5
CONSTELLATION_ID_16APSK = 6
CONSTELLATION_ID_32APSK = 7
CONSTELLATION_ID_A_64APSK = 8
CONSTELLATION_ID_B_64APSK = 9
CONSTELLATION_ID_C_64APSK = 10
CONSTELLATION_ID_D_16APSK = 11
CONSTELLATION_ID_E_16APSK = 12
CONSTELLATION_ID_F_16APSK = 13
CONSTELLATION_ID_B_64APSK_OFFSET = 14
CONSTELLATION_ID_C_64APSK_OFFSET = 15
CONSTELLATION_ID_D_16APSK_OFFSET = 16

CONSTELLATION_NAMES = {
    CONSTELLATION_ID_QPSK: "QPSK",
    CONSTELLATION_ID_16QAM: "16QAM",
    CONSTELLATION_ID_64QAM: "64QAM",
    CONSTELLATION_ID_256QAM: "256QAM",
    CONSTELLATION_ID_8APSK: "8APSK",
    CONSTELLATION_ID_16APSK: "16APSK",
    CONSTELLATION_ID_32APSK: "32APSK",
    CONSTELLATION_ID_A_64APSK: "A-64APSK",
    CONSTELLATION_ID_B_64APSK: "B-64APSK",
    CONSTELLATION_ID_C_64APSK: "C-64APSK",
    CONSTELLATION_ID_D_16APSK: "D-16APSK",
    CONSTELLATION_ID_E_16APSK: "E-16APSK",
    CONSTELLATION_ID_F_16APSK: "F-16APSK",
    CONSTELLATION_ID_B_64APSK_OFFSET: "B-64APSK-offset",
    CONSTELLATION_ID_C_64APSK_OFFSET: "C-64APSK-offset",
    CONSTELLATION_ID_D_16APSK_OFFSET: "D-16APSK-offset",
}
CONSTELLATION_BITS_PER_SYMBOL = {
    CONSTELLATION_ID_QPSK: 2,
    CONSTELLATION_ID_16QAM: 4,
    CONSTELLATION_ID_64QAM: 6,
    CONSTELLATION_ID_256QAM: 8,
    CONSTELLATION_ID_8APSK: 3,
    CONSTELLATION_ID_16APSK: 4,
    CONSTELLATION_ID_32APSK: 5,
    CONSTELLATION_ID_A_64APSK: 6,
    CONSTELLATION_ID_B_64APSK: 6,
    CONSTELLATION_ID_C_64APSK: 6,
    CONSTELLATION_ID_D_16APSK: 4,
    CONSTELLATION_ID_E_16APSK: 4,
    CONSTELLATION_ID_F_16APSK: 4,
    CONSTELLATION_ID_B_64APSK_OFFSET: 6,
    CONSTELLATION_ID_C_64APSK_OFFSET: 6,
    CONSTELLATION_ID_D_16APSK_OFFSET: 4,
}
CONSTELLATION_IDS = frozenset(CONSTELLATION_NAMES)


def parse_monostatic_channel(role: str) -> Optional[int]:
    """Parse bs_monostatic_rx_ch<N> role into channel index."""
    if not isinstance(role, str):
        raise ValueError("role must be a string")
    match = _MONOSTATIC_ROLE_RE.fullmatch(role)
    if match is None:
        return None
    channel = int(match.group(1))
    if channel < 0:
        raise ValueError("monostatic channel index must be non-negative")
    return channel


def is_monostatic_role(role: str) -> bool:
    """Return True when role is exactly bs_monostatic_rx_ch<N>."""
    return parse_monostatic_channel(role) is not None


def is_user_payload_packet_flags(flags: object) -> bool:
    """Return True only for ordinary payload encodings in the wire protocol."""
    return isinstance(flags, int) and flags in USER_PAYLOAD_PACKET_FLAGS


def is_standard_role(role: str) -> bool:
    """Return True for standard fixed roles or monostatic role family."""
    if not isinstance(role, str):
        raise ValueError("role must be a string")
    if role in {
        ROLE_BS_DOWNLINK_TX,
        ROLE_UE_DOWNLINK_RX,
        ROLE_UE_SYNC_SEARCH_RX,
        ROLE_UE_RAW_STREAM_RX,
        ROLE_UE_BISTATIC,
        ROLE_UE_UPLINK_TX,
        ROLE_BS_UPLINK_RX,
        ROLE_REPLAY,
    }:
        return True
    return is_monostatic_role(role)


def expected_link_direction(role: str) -> str:
    """Return the only valid link direction for a standard capture role."""
    if role in {
        ROLE_BS_DOWNLINK_TX,
        ROLE_UE_DOWNLINK_RX,
        ROLE_UE_SYNC_SEARCH_RX,
        ROLE_UE_RAW_STREAM_RX,
    }:
        return LINK_DIRECTION_DOWNLINK
    if role in {ROLE_UE_UPLINK_TX, ROLE_BS_UPLINK_RX}:
        return LINK_DIRECTION_UPLINK
    if role == ROLE_UE_BISTATIC or is_monostatic_role(role):
        return LINK_DIRECTION_SENSING
    if role == ROLE_REPLAY:
        return LINK_DIRECTION_DERIVED
    raise ValueError(f"non-standard role: {role!r}")


def major_version(version: str) -> int:
    """Return major version from a strict dotted version string."""
    if not isinstance(version, str):
        raise ValueError("version must be a string")
    m = re.fullmatch(r"([0-9]+)\.([0-9]+)", version)
    if m is None:
        raise ValueError(f"invalid version string: {version!r}")
    return int(m.group(1))
