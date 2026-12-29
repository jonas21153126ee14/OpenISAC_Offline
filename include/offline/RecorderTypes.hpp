#pragma once

#include "power_control/AllocationPlan.hpp"

#include <complex>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace openisac::offline {

enum class CaptureRole {
    BsDownlinkTx,
    UeDownlinkRx,
    UeSyncSearchRx,
    UeRawStreamRx,
    UeUplinkTx,
    BsUplinkRx,
    BsMonostaticRx,
    UeBistatic,
};

inline const char* to_string(CaptureRole role) noexcept {
    switch (role) {
    case CaptureRole::BsDownlinkTx:
        return "bs_downlink_tx";
    case CaptureRole::UeDownlinkRx:
        return "ue_downlink_rx";
    case CaptureRole::UeSyncSearchRx:
        return "ue_sync_search_rx";
    case CaptureRole::UeRawStreamRx:
        return "ue_raw_stream_rx";
    case CaptureRole::UeUplinkTx:
        return "ue_uplink_tx";
    case CaptureRole::BsUplinkRx:
        return "bs_uplink_rx";
    case CaptureRole::BsMonostaticRx:
        return "bs_monostatic_rx";
    case CaptureRole::UeBistatic:
        return "ue_bistatic";
    }
    return "unknown";
}

enum class CaptureKind {
    CommunicationFrame,
    SyncSearchBatch,
    RawStreamBatch,
    PairedRadioFrame,
    SensingBatch,
};

inline const char* to_string(CaptureKind kind) noexcept {
    switch (kind) {
    case CaptureKind::CommunicationFrame:
        return "communication_frame";
    case CaptureKind::SyncSearchBatch:
        return "sync_search_batch";
    case CaptureKind::RawStreamBatch:
        return "raw_stream_batch";
    case CaptureKind::PairedRadioFrame:
        return "paired_radio_frame";
    case CaptureKind::SensingBatch:
        return "sensing_batch";
    }
    return "communication_frame";
}

struct FrameIdentity {
    std::uint64_t local_capture_index = 0;
    std::optional<std::uint64_t> air_frame_seq;
    std::optional<std::uint64_t> frame_start_symbol_index;
    std::optional<std::int64_t> radio_time_ns;
    std::optional<std::int64_t> first_sample_index;
    std::uint64_t generation = 0;
    std::int64_t host_time_ns = 0;
};

struct OfdmMetadata {
    std::size_t fft_size = 0;
    std::size_t cp_length = 0;
    std::size_t num_symbols = 0;
    std::size_t sync_pos = 0;
    double sample_rate_hz = 0.0;
    double bandwidth_hz = 0.0;
};

struct RfMetadata {
    double center_frequency_hz = 0.0;
    double tx_gain_db = 0.0;
    double rx_gain_db = 0.0;
    std::string clock_source;
    std::string time_source;
    std::string duplex_mode;
    std::string rx_antenna;
};

struct StreamChunkMetadata {
    std::size_t destination_sample_offset = 0;
    std::size_t requested_sample_count = 0;
    std::size_t transferred_sample_count = 0;
    std::int64_t radio_time_ns = -1;
    std::int64_t host_time_ns = 0;
    std::string error_code{"NONE"};
    bool has_time_spec = false;
    bool start_of_burst = false;
    bool end_of_burst = false;
    bool more_fragments = false;
    std::size_t fragment_offset = 0;
    bool out_of_sequence = false;
};

struct StreamCaptureMetadata {
    std::uint64_t source_stream_index = 0;
    std::size_t requested_sample_count = 0;
    std::size_t transferred_sample_count = 0;
    std::size_t call_count = 0;
    std::size_t metadata_entries_dropped = 0;
    bool complete = false;
    bool stale_generation = false;
    std::string state;
    std::vector<StreamChunkMetadata> chunks;
};

struct SyncSearchMetadata {
    bool evaluated = false;
    bool sync_found = false;
    bool secondary_sync_enabled = false;
    bool secondary_sync_used = false;
    bool cfo_training_enabled = false;
    bool cfo_valid = false;
    bool alignment_scheduled = false;
    int zc_root = 0;
    std::size_t cfo_training_period_samples = 0;
    std::int64_t zc_position_samples = -1;
    double zc_peak_power = 0.0;
    double zc_average_power = 0.0;
    double zc_peak_to_average = 0.0;
    double zc_peak_to_average_db = -300.0;
    double zc_threshold_ratio = 100.0;
    double secondary_sync_metric = 0.0;
    double cfo_training_metric = 0.0;
    double cfo_hz = 0.0;
    std::size_t available_symbols = 0;
    std::int64_t alignment_samples = 0;
};

struct TxPacketGroundTruth {
    std::uint16_t packet_sequence = 0;
    std::uint8_t flags = 0;
    std::size_t payload_offset = 0;
    std::size_t payload_size = 0;
    std::size_t information_bit_offset = 0;
    std::size_t information_bit_count = 0;
    std::size_t coded_bit_offset = 0;
    std::size_t coded_bit_count = 0;
    std::size_t qpsk_offset = 0;
    std::size_t qpsk_count = 0;
};

struct RxPacketDecodeResult {
    std::uint16_t packet_sequence = 0;
    std::uint8_t flags = 0;
    std::size_t payload_offset = 0;
    std::size_t payload_size = 0;
};

struct CaptureArtifacts {
    // Grids use OpenISAC internal contiguous [symbol][subcarrier] order.
    std::vector<std::complex<float>> raw_iq;
    std::vector<std::complex<float>> tx_symbol_grid;
    std::vector<std::complex<float>> rx_symbol_grid;
    std::vector<std::complex<float>> rx_equalized_grid;
    std::vector<std::complex<float>> channel_est;
    std::size_t channel_anchor_count = 0;
    std::vector<std::int32_t> channel_anchor_symbols;

    std::vector<std::uint8_t> tx_payload;
    std::vector<std::uint8_t> tx_information_bits;
    std::vector<std::uint8_t> tx_coded_bits;
    std::vector<std::uint8_t> tx_qpsk_indices;
    std::vector<std::uint8_t> tx_resource_type;
    std::vector<TxPacketGroundTruth> tx_packets;

    // Successfully decoded receive packets, concatenated in decoder order.
    // rx_packets maps protocol sequence numbers back to byte ranges so an
    // analyzer can join TX/RX ground truth without relying on local frame
    // counters or directory order.
    std::vector<std::uint8_t> decoded_payload;
    std::vector<RxPacketDecodeResult> rx_packets;

    std::vector<float> llr;
    std::vector<std::int16_t> llr_i16;

    // Sensing matrices use contiguous [slow_time][subcarrier_or_range_bin]
    // order. The writer preserves this as Dataset (K, N) C-order.
    std::vector<std::complex<float>> sensing_channel_pre_mti;
    // Same channel matrix immediately after the stateful runtime MTI and
    // before range/Doppler windows or FFTs. Recording this state makes an
    // exact RD replay possible even when capture begins after MTI has already
    // accumulated history.
    bool post_mti_is_pre = false;
    std::vector<std::complex<float>> sensing_channel_post_mti;
    // Optional runtime range-Doppler matrix, contiguous
    // [doppler_bin][range_bin]. It is captured after the same MTI/window/FFT
    // pipeline that feeds the live backend and permits an exact offline replay
    // comparison without replacing the pre-MTI source artifact.
    std::vector<std::complex<float>> rd_complex;
};

struct SensingMetadata {
    std::string receiver{"RF"}; // Actual sensing filter, independent of plan objective.
    // Paired frames retain the logical pre-IFFT TX grid; this multiplier
    // reproduces its frame-wide amplitude relative to the baseline waveform.
    double tx_reference_scale = 1.0;
    // True only for monostatic RF batches; MF retains TX amplitude weighting.
    bool tx_backoff_compensated = false;
    std::string mti_initialization{"zero"};
    std::size_t symbol_count = 0;
    std::size_t range_fft_size = 0;
    std::size_t doppler_fft_size = 0;
    std::size_t symbol_stride = 1;
    std::vector<std::uint64_t> selected_symbol_indices;
    std::vector<std::int32_t> selected_subcarrier_indices;
    std::string range_window{"hamming_symmetric"};
    std::string doppler_window{"hamming_symmetric"};
    std::string fft_shift_convention{"range_input_fftshift_doppler_native"};
    std::string mode;
    // Range bin treated as zero distance by offline analysis. Monostatic data
    // uses bin 0; bistatic LOS tracking deliberately aligns the direct path to
    // sync_tracking.desired_peak_pos and reports excess path range from there.
    std::size_t range_reference_bin = 0;
    std::string range_reference{"absolute_delay"};
    bool mti_enabled = false;
    bool calibration_applied = false;
    std::string calibration_file;
    std::string calibration_sha256;
};

struct PowerControlCandidateMetadata {
    power_control::AllocationPlan plan;
    std::string source{"bs_uplink_reciprocal_csi"};
    std::uint64_t source_air_frame = 0;
    std::uint64_t csi_observations = 0;
    double csi_raw_mean_gain = 0.0;
    double csi_raw_minimum_gain = 0.0;
    double csi_raw_maximum_gain = 0.0;
    double csi_normalized_mean_gain = 0.0;
    double matched_filter_metric = 0.0;
    double reciprocal_filter_metric = 0.0;
    bool communication_ber_enforced = true;
    std::string communication_csi_source{"uplink_reciprocity"};
    std::uint64_t communication_measurement_frame = 0;
    std::uint64_t communication_measured_plan_id = 0;
    std::uint64_t communication_feedback_token = 0;
    double communication_measurement_noise = 0.0;
    double communication_rx_gain_db = 0.0;
    double communication_tx_gain_db = 0.0;
    double communication_candidate_scale_floor = 1.0;
    std::string objective_model{"legacy_inverse_channel_proxy"};
    std::size_t allocated_subcarrier_count = 0;
    double coherent_variance_factor = 0.0;
    double sensing_noise = 0.0094;
    double metric_tx_reference_scale = 1.0;
    std::vector<double> communication_power_gains;
    std::optional<std::uint64_t> monostatic_source_air_frame;
    std::uint64_t monostatic_csi_observations = 0;
    double monostatic_csi_raw_mean_gain = 0.0;
    double monostatic_csi_raw_minimum_gain = 0.0;
    double monostatic_csi_raw_maximum_gain = 0.0;
    double monostatic_csi_normalized_mean_gain = 0.0;
    std::vector<double> monostatic_power_gains;
    std::uint64_t joint_csi_age_frames = 0;
    double channel_weighted_sensing_metric = 0.0;
    std::string status{"candidate_not_applied"};
};

struct CaptureRecord {
    // Optional assembly from owned, immutable buffers on the recorder thread.
    std::function<void(CaptureArtifacts&)> prepare_artifacts;
    CaptureRole role = CaptureRole::BsDownlinkTx;
    CaptureKind kind = CaptureKind::CommunicationFrame;
    std::optional<std::uint32_t> logical_channel_id;
    FrameIdentity identity;
    OfdmMetadata ofdm;
    RfMetadata rf;
    CaptureArtifacts artifacts;
    SensingMetadata sensing;
    StreamCaptureMetadata stream;
    SyncSearchMetadata sync_search;

    // Optional per-subcarrier constellation/power contract shared by the
    // Phase 0 recorder schema and the Phase 1 runtime modem.
    std::optional<power_control::AllocationPlan> power_control_plan;

    // Phase 3 BS optimizer output. This is diagnostic metadata only: the
    // candidate is not applied to the transmitted waveform until Phase 4.
    std::optional<PowerControlCandidateMetadata> power_control_candidate;

    std::string rx_grid_stage;
    std::string channel_estimator;
    std::string channel_stage;
    std::string raw_iq_stage;
    bool clock_tracking_enabled = false;
    double clock_cfo_removed_hz = 0.0;
    double clock_sro_ppm = 0.0;
    double clock_advance_samples = 0.0;
    bool channel_calibration_applied = false;
    bool contains_cp = true;
    bool contains_full_frame = true;
    bool contains_full_duplex_period = true;
    float digital_scale = 1.0F;
    // Actual post-normalization digital samples, not RF connector power.
    std::optional<double> tx_mean_sample_power;
    std::optional<double> tx_peak_sample_power;
    float llr_scale = 1.0F;
    double llr_noise_variance = 0.0;
    bool tx_send_complete = true;

    // A TDD uplink capture stores the complete duplex period while the active
    // uplink waveform occupies only this window. FDD uses offset 0 and a count
    // equal to the period length.
    std::size_t active_window_offset_samples = 0;
    std::size_t active_window_sample_count = 0;
    std::optional<std::int64_t> timing_advance_samples;
    std::optional<std::int64_t> rx_alignment_shift_samples;
    std::optional<bool> waveform_enabled;
    std::string idle_waveform;
};

struct RecorderSessionInfo {
    std::string application;
    std::string radio_backend;
    std::string device_args_redacted;
    std::string clock_source;
    std::string time_source;
    double sample_rate_hz = 0.0;
    std::string git_commit{"unknown"};
    std::optional<bool> git_dirty;
    std::string build_type{"unknown"};
    std::string compiler{"unknown"};
};

struct RecorderEvent {
    std::string event;
    std::string detail;
    std::optional<std::uint64_t> local_capture_index;
    std::optional<std::uint64_t> air_frame_seq;
    std::uint64_t generation = 0;
    std::int64_t host_time_ns = 0;
};

struct RecorderStats {
    std::uint64_t frames_considered = 0;
    std::uint64_t frames_selected = 0;
    std::uint64_t frames_accepted = 0;
    std::uint64_t frames_not_submitted = 0;
    std::uint64_t frames_committed = 0;
    std::uint64_t frames_dropped_queue_full = 0;
    std::uint64_t frames_rejected_filter = 0;
    std::uint64_t pre_sync_batches_considered = 0;
    std::uint64_t pre_sync_batches_selected = 0;
    std::uint64_t writer_failures = 0;
    std::uint64_t events_dropped_queue_full = 0;
    std::uint64_t bytes_written = 0;
    std::uint64_t max_queue_depth = 0;
    double average_write_latency_ms = 0.0;
    double maximum_write_latency_ms = 0.0;
};

}  // namespace openisac::offline
