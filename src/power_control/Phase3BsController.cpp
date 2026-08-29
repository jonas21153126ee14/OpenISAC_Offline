#include "power_control/Phase3BsController.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <utility>

namespace openisac::power_control {

void require_valid_phase3_bs_config(
    const Phase3BsConfig& config,
    std::size_t fft_size)
{
    if (fft_size < 2) {
        throw std::invalid_argument(
            "Power_Control_Phase3 requires fft_size >= 2");
    }
    if (config.sensing_mode != SensingFilterMode::MatchedFilter &&
        config.sensing_mode != SensingFilterMode::ReciprocalFilter) {
        throw std::invalid_argument(
            "Power_Control_Phase3 sensing mode must be MF or RF");
    }
    if (!(config.csi_ewma_alpha > 0.0 && config.csi_ewma_alpha <= 1.0) ||
        !std::isfinite(config.csi_ewma_alpha)) {
        throw std::invalid_argument(
            "Power_Control_Phase3 csi_ewma_alpha must be in (0, 1]");
    }
    if (config.csi_min_observations == 0 ||
        config.update_interval_frames == 0) {
        throw std::invalid_argument(
            "Power_Control_Phase3 CSI observation counts must be positive");
    }
    if (!(config.target_mean_gain > 0.0) ||
        !std::isfinite(config.target_mean_gain)) {
        throw std::invalid_argument(
            "Power_Control_Phase3 target_mean_gain must be finite and positive");
    }
    if (!(config.channel_gain_floor > 0.0) ||
        !std::isfinite(config.channel_gain_floor)) {
        throw std::invalid_argument(
            "Power_Control_Phase3 channel_gain_floor must be finite and positive");
    }
    if (config.plan_id_base == 0) {
        throw std::invalid_argument(
            "Power_Control_Phase3 plan_id_base must be positive");
    }
    if (config.use_monostatic_csi && config.joint_csi_max_age_frames == 0) {
        throw std::invalid_argument(
            "Power_Control_Phase3 joint CSI maximum age must be positive");
    }
    if (config.standalone_monostatic && !config.use_monostatic_csi) {
        throw std::invalid_argument(
            "Power_Control_Phase3 standalone mode requires monostatic CSI");
    }
    if (config.standalone_monostatic &&
        config.optimizer.minimum_average_rate != 0.0) {
        throw std::invalid_argument(
            "standalone monostatic Power Control requires optimizer_minimum_average_rate=0");
    }
    // The Phase 2 optimizer performs its remaining parameter validation when
    // a candidate is generated. Validate the constraints needed by the CSI
    // front end here so configuration errors fail before the BS starts.
    if (!(config.optimizer.average_power > 0.0) ||
        !(config.optimizer.peak_power >= config.optimizer.average_power) ||
        !(config.optimizer.communication_noise > 0.0) ||
        config.optimizer.coherent_symbols == 0) {
        throw std::invalid_argument(
            "Power_Control_Phase3 optimizer power/noise/coherent settings are invalid");
    }
}

Phase3CsiAccumulator::Phase3CsiAccumulator(
    Phase3BsConfig config,
    std::size_t fft_size)
    : config_(std::move(config)),
      fft_size_(fft_size),
      smoothed_power_gains_(fft_size, 0.0)
{
    require_valid_phase3_bs_config(config_, fft_size_);
}

std::optional<Phase3CsiSnapshot>
Phase3CsiAccumulator::ingest_channel_estimate(
    const std::complex<float>* channel_estimate,
    std::size_t count,
    std::uint64_t source_air_frame)
{
    if (channel_estimate == nullptr || count != fft_size_) {
        throw std::invalid_argument(
            "Power_Control_Phase3 channel estimate length must equal fft_size");
    }
    std::vector<double> measured(fft_size_);
    for (std::size_t index = 0; index < fft_size_; ++index) {
        const double gain = std::norm(channel_estimate[index]);
        if (!std::isfinite(gain)) {
            throw std::invalid_argument(
                "Power_Control_Phase3 channel estimate contains NaN/Inf");
        }
        measured[index] = gain;
    }

    return ingest_power_gains(
        measured.data(), measured.size(), source_air_frame);
}

std::optional<Phase3CsiSnapshot>
Phase3CsiAccumulator::ingest_power_gains(
    const double* power_gains,
    std::size_t count,
    std::uint64_t source_air_frame)
{
    if (power_gains == nullptr || count != fft_size_) {
        throw std::invalid_argument(
            "Power_Control_Phase3 power gain length must equal fft_size");
    }
    std::vector<double> measured(power_gains, power_gains + count);
    for (const double gain : measured) {
        if (!std::isfinite(gain) || gain < 0.0) {
            throw std::invalid_argument(
                "Power_Control_Phase3 power gains must be finite and non-negative");
        }
    }

    ++observation_count_;
    if (observation_count_ == 1) {
        smoothed_power_gains_ = std::move(measured);
    } else {
        const double alpha = config_.csi_ewma_alpha;
        for (std::size_t index = 0; index < fft_size_; ++index) {
            smoothed_power_gains_[index] =
                alpha * measured[index] +
                (1.0 - alpha) * smoothed_power_gains_[index];
        }
    }

    const bool warmed_up =
        observation_count_ >= config_.csi_min_observations;
    const bool due = last_emitted_observation_ == 0
        ? warmed_up
        : observation_count_ >=
            last_emitted_observation_ + config_.update_interval_frames;
    if (!due) return std::nullopt;

    Phase3CsiSnapshot snapshot;
    snapshot.source_air_frame = source_air_frame;
    snapshot.observation_count = observation_count_;
    snapshot.update_sequence = update_sequence_++;
    snapshot.raw_mean_gain = std::accumulate(
        smoothed_power_gains_.begin(),
        smoothed_power_gains_.end(),
        0.0) / static_cast<double>(fft_size_);
    if (!(snapshot.raw_mean_gain > 0.0) ||
        !std::isfinite(snapshot.raw_mean_gain)) {
        throw std::runtime_error(
            "Power_Control_Phase3 CSI mean gain is invalid");
    }
    const auto raw_extrema = std::minmax_element(
        smoothed_power_gains_.begin(),
        smoothed_power_gains_.end());
    snapshot.raw_minimum_gain = *raw_extrema.first;
    snapshot.raw_maximum_gain = *raw_extrema.second;
    snapshot.channel_power_gains = smoothed_power_gains_;
    for (auto& gain : snapshot.channel_power_gains) {
        gain = std::max(gain, config_.channel_gain_floor);
    }
    if (config_.normalize_mean_gain) {
        const double optimizer_input_mean = std::accumulate(
            snapshot.channel_power_gains.begin(),
            snapshot.channel_power_gains.end(),
            0.0) / static_cast<double>(fft_size_);
        const double scale =
            config_.target_mean_gain / optimizer_input_mean;
        for (auto& gain : snapshot.channel_power_gains) gain *= scale;
    }
    snapshot.normalized_mean_gain = std::accumulate(
        snapshot.channel_power_gains.begin(),
        snapshot.channel_power_gains.end(),
        0.0) / static_cast<double>(fft_size_);
    const auto extrema = std::minmax_element(
        snapshot.channel_power_gains.begin(),
        snapshot.channel_power_gains.end());
    snapshot.minimum_gain = *extrema.first;
    snapshot.maximum_gain = *extrema.second;
    last_emitted_observation_ = observation_count_;
    return snapshot;
}

void Phase3CsiAccumulator::reset() {
    std::fill(
        smoothed_power_gains_.begin(),
        smoothed_power_gains_.end(),
        0.0);
    observation_count_ = 0;
    last_emitted_observation_ = 0;
    update_sequence_ = 0;
}

Phase3PlanCandidate generate_phase3_plan_candidate(
    const Phase3CsiSnapshot& csi,
    const Phase3BsConfig& config)
{
    require_valid_phase3_bs_config(
        config, csi.channel_power_gains.size());
    if (csi.channel_power_gains.empty()) {
        throw std::invalid_argument(
            "Power_Control_Phase3 CSI snapshot is empty");
    }
    if (csi.update_sequence >
        std::numeric_limits<std::uint64_t>::max() - config.plan_id_base) {
        throw std::overflow_error("Power_Control_Phase3 plan_id overflow");
    }
    if (csi.source_air_frame >
        std::numeric_limits<std::uint64_t>::max() -
            config.activation_lead_frames) {
        throw std::overflow_error(
            "Power_Control_Phase3 activation frame overflow");
    }

    auto optimizer = config.optimizer;
    optimizer.plan_id = config.plan_id_base + csi.update_sequence;
    Phase3PlanCandidate candidate;
    candidate.csi = csi;
    candidate.optimization = optimize_frequency_selective_allocation(
        csi.channel_power_gains, config.sensing_mode, optimizer);
    candidate.optimization.plan.activation_frame =
        csi.source_air_frame + config.activation_lead_frames;

    auto metric_plan = candidate.optimization.plan;
    metric_plan.sensing_mode = SensingFilterMode::MatchedFilter;
    candidate.matched_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    metric_plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    candidate.reciprocal_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    return candidate;
}

Phase3PlanCandidate generate_phase3_plan_candidate(
    const Phase3JointCsiSnapshot& csi,
    const Phase3BsConfig& config)
{
    const std::size_t fft_size = csi.communication.channel_power_gains.size();
    require_valid_phase3_bs_config(config, fft_size);
    if (!config.use_monostatic_csi) {
        throw std::invalid_argument(
            "Power_Control_Phase3 joint CSI input requires monostatic mode");
    }
    if (csi.monostatic.channel_power_gains.size() != fft_size) {
        throw std::invalid_argument(
            "Power_Control_Phase3 communication and monostatic CSI lengths differ");
    }
    const auto older = std::min(
        csi.communication.source_air_frame,
        csi.monostatic.source_air_frame);
    const auto newer = std::max(
        csi.communication.source_air_frame,
        csi.monostatic.source_air_frame);
    if (newer - older > config.joint_csi_max_age_frames) {
        throw std::invalid_argument(
            "Power_Control_Phase3 joint CSI snapshots are too far apart");
    }
    if (csi.communication.update_sequence >
        std::numeric_limits<std::uint64_t>::max() - config.plan_id_base) {
        throw std::overflow_error("Power_Control_Phase3 plan_id overflow");
    }
    if (newer > std::numeric_limits<std::uint64_t>::max() -
            config.activation_lead_frames) {
        throw std::overflow_error(
            "Power_Control_Phase3 activation frame overflow");
    }

    auto optimizer = config.optimizer;
    optimizer.plan_id =
        config.plan_id_base + csi.communication.update_sequence;
    Phase3PlanCandidate candidate;
    candidate.csi = csi.communication;
    candidate.sensing_csi = csi.monostatic;
    candidate.optimization = optimize_frequency_selective_joint_allocation(
        csi.communication.channel_power_gains,
        csi.monostatic.channel_power_gains,
        config.sensing_mode,
        optimizer);
    candidate.optimization.plan.activation_frame =
        newer + config.activation_lead_frames;

    auto metric_plan = candidate.optimization.plan;
    metric_plan.sensing_mode = SensingFilterMode::MatchedFilter;
    candidate.matched_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    metric_plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    candidate.reciprocal_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    candidate.channel_weighted_sensing_metric =
        evaluate_phase2_channel_weighted_sensing_metric(
            optimizer,
            candidate.optimization.plan,
            csi.monostatic.channel_power_gains);
    return candidate;
}

Phase3PlanCandidate generate_phase3_standalone_monostatic_plan_candidate(
    const Phase3CsiSnapshot& monostatic_csi,
    const Phase3BsConfig& config)
{
    const std::size_t fft_size =
        monostatic_csi.channel_power_gains.size();
    require_valid_phase3_bs_config(config, fft_size);
    if (!config.standalone_monostatic || !config.use_monostatic_csi) {
        throw std::invalid_argument(
            "standalone monostatic candidate requires standalone mode");
    }
    if (fft_size == 0) {
        throw std::invalid_argument(
            "standalone monostatic CSI snapshot is empty");
    }
    if (monostatic_csi.update_sequence >
        std::numeric_limits<std::uint64_t>::max() - config.plan_id_base) {
        throw std::overflow_error("Power_Control_Phase3 plan_id overflow");
    }
    if (monostatic_csi.source_air_frame >
        std::numeric_limits<std::uint64_t>::max() -
            config.activation_lead_frames) {
        throw std::overflow_error(
            "Power_Control_Phase3 activation frame overflow");
    }

    auto optimizer = config.optimizer;
    optimizer.plan_id =
        config.plan_id_base + monostatic_csi.update_sequence;
    // No UE exists in this mode.  Use a deliberately non-binding synthetic
    // communication model and expose zero minimum rate in the resulting plan;
    // the monostatic CSI is used only by the sensing objective.
    optimizer.minimum_average_rate = 0.0;
    optimizer.communication_noise = 1.0e-12;
    const std::vector<double> unconstrained_communication_gains(
        fft_size, 1.0);

    Phase3PlanCandidate candidate;
    candidate.csi = monostatic_csi;
    candidate.sensing_csi = monostatic_csi;
    candidate.standalone_monostatic = true;
    candidate.status = "standalone_local_pending";
    candidate.optimization = optimize_frequency_selective_joint_allocation(
        unconstrained_communication_gains,
        monostatic_csi.channel_power_gains,
        config.sensing_mode,
        optimizer);
    candidate.optimization.plan.activation_frame =
        monostatic_csi.source_air_frame + config.activation_lead_frames;

    auto metric_plan = candidate.optimization.plan;
    metric_plan.sensing_mode = SensingFilterMode::MatchedFilter;
    candidate.matched_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    metric_plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    candidate.reciprocal_filter_metric = evaluate_phase2_sensing_metric(
        optimizer, metric_plan);
    candidate.channel_weighted_sensing_metric =
        evaluate_phase2_channel_weighted_sensing_metric(
            optimizer,
            candidate.optimization.plan,
            monostatic_csi.channel_power_gains);
    return candidate;
}

}  // namespace openisac::power_control
