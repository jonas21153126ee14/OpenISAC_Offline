#pragma once

#include "power_control/Phase2Optimizer.hpp"
#include "power_control/CsiFeedback.hpp"

#include <complex>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace openisac::power_control {

inline constexpr const char* kPowerControlPhase3Contract =
    "Power_Control_Phase3";

struct Phase3BsConfig {
    bool enabled = false;
    SensingFilterMode sensing_mode = SensingFilterMode::MatchedFilter;
    Phase2OptimizerConfig optimizer;
    CsiFeedbackConfig communication_csi;
    double csi_ewma_alpha = 0.25;
    std::size_t csi_min_observations = 8;
    std::size_t update_interval_frames = 128;
    bool normalize_mean_gain = true;
    double target_mean_gain = 1.0;
    double channel_gain_floor = 1.0e-12;
    bool use_monostatic_csi = false;
    bool standalone_monostatic = false;
    bool monostatic_only = false; // BS sensing optimization with a receive-only UE
    std::uint32_t monostatic_channel = 0;
    std::uint64_t joint_csi_max_age_frames = 128;
    std::uint64_t activation_lead_frames = 32;
    std::uint64_t plan_id_base = 3000;
    // Runtime resource map: optimize payload carriers only, in native FFT order.
    // Empty preserves the standalone library's full-grid contract.
    std::vector<std::size_t> allocation_subcarriers;
    // Squared receiver frequency-window weights, full FFT length. These are
    // noise/window weights, not inverse target-channel gains.
    std::vector<double> receiver_noise_weights;
};

// Uplink is authoritative for communication CSI/BER. A local no-UE transmitter
// is incompatible with uplink; a receive-only UE uses announcements instead.
void configure_phase3_feedback_mode(Phase3BsConfig& config, bool uplink_enabled);
void configure_phase3_receiver_window(Phase3BsConfig& config, std::size_t fft_size,
                                     std::size_t coherent_symbols);

inline bool uses_only_monostatic_csi(const Phase3BsConfig& config) {
    return config.standalone_monostatic || config.monostatic_only;
}

void require_valid_phase3_bs_config(
    const Phase3BsConfig& config,
    std::size_t fft_size);

struct Phase3CsiSnapshot {
    std::vector<double> channel_power_gains;
    std::uint64_t source_air_frame = 0;
    std::uint64_t observation_count = 0;
    std::uint64_t update_sequence = 0;
    double raw_mean_gain = 0.0;
    double raw_minimum_gain = 0.0;
    double raw_maximum_gain = 0.0;
    double normalized_mean_gain = 0.0;
    double minimum_gain = 0.0;
    double maximum_gain = 0.0;
    CommunicationCsiSource communication_source = CommunicationCsiSource::UplinkReciprocity;
    std::uint64_t measured_plan_id = 0;
    std::uint64_t measurement_frame = 0;
    std::uint64_t feedback_token = 0;
    double received_steady_ms = 0.0;
    double measured_steady_ms = 0.0;
    double measurement_noise = 0.0;
    double measurement_rx_gain_db = 0.0;
    double measurement_tx_gain_db = 0.0;
    double candidate_scale_floor = 1.0;
    // One-shot DL only. Remove each probe's own amplitude before aggregating.
    std::vector<double> unit_scale_snr;
    // Latest feedback, before noise normalization and TX scaling.
    double feedback_gain_min = 0, feedback_gain_mean = 0, feedback_gain_max = 0;
};

/**
 * Low-cost, single-writer CSI front end for the BS uplink estimator.
 *
 * It keeps an EWMA of |H[k]|^2 and only emits a full snapshot after the
 * configured warm-up and update interval.  The expensive Phase 2 optimizer
 * is intentionally not called here so the BS can run it on a background
 * worker instead of the uplink signal-processing thread.
 */
class Phase3CsiAccumulator {
public:
    Phase3CsiAccumulator(Phase3BsConfig config, std::size_t fft_size);

    std::optional<Phase3CsiSnapshot> ingest_channel_estimate(
        const std::complex<float>* channel_estimate,
        std::size_t count,
        std::uint64_t source_air_frame);

    std::optional<Phase3CsiSnapshot> ingest_power_gains(
        const double* power_gains,
        std::size_t count,
        std::uint64_t source_air_frame);

    void reset();
    std::uint64_t observation_count() const noexcept {
        return observation_count_;
    }

private:
    Phase3BsConfig config_;
    std::size_t fft_size_ = 0;
    std::vector<double> smoothed_power_gains_;
    std::uint64_t observation_count_ = 0;
    std::uint64_t last_emitted_observation_ = 0;
    std::uint64_t update_sequence_ = 0;
};

struct Phase3PlanCandidate {
    Phase2OptimizationResult optimization;
    Phase3CsiSnapshot csi;
    std::optional<Phase3CsiSnapshot> sensing_csi;
    double matched_filter_metric = 0.0;
    double reciprocal_filter_metric = 0.0;
    double channel_weighted_sensing_metric = 0.0;
    bool standalone_monostatic = false;
    std::string status{"candidate_not_applied"};
    std::string objective_model{"legacy_inverse_channel_proxy"};
    double metric_tx_reference_scale = 1.0;
};

// Refresh per-bin BER bounds for the prepared waveform. On failure the
// returned CSI in candidate is the input for the next solve.
bool check_one_shot_backoff(Phase3PlanCandidate& candidate,
    const Phase3BsConfig& config, double scale);

void apply_phase3_tx_reference_scale(Phase3PlanCandidate& candidate,
    const Phase3BsConfig& config, double reference_scale);

struct Phase3JointCsiSnapshot {
    Phase3CsiSnapshot communication;
    Phase3CsiSnapshot monostatic;
};

Phase3PlanCandidate generate_phase3_plan_candidate(
    const Phase3CsiSnapshot& csi,
    const Phase3BsConfig& config);

Phase3PlanCandidate generate_phase3_plan_candidate(
    const Phase3JointCsiSnapshot& csi,
    const Phase3BsConfig& config);

Phase3PlanCandidate generate_phase3_standalone_monostatic_plan_candidate(
    const Phase3CsiSnapshot& monostatic_csi,
    const Phase3BsConfig& config);

}  // namespace openisac::power_control
