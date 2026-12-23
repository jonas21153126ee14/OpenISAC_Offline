#include "power_control/Phase3BsController.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace openisac::power_control {
namespace {

Phase2OptimizationResult solve_candidate(
    const std::vector<double>& communication, const std::vector<double>& sensing,
    const Phase3BsConfig& config, const Phase2OptimizerConfig& optimizer) {
    if (config.allocation_subcarriers.empty() && config.receiver_noise_weights.empty())
        return optimize_frequency_selective_joint_allocation(communication, sensing,
            config.sensing_mode, optimizer);
    const auto size = communication.size();
    if (!config.receiver_noise_weights.empty() && config.receiver_noise_weights.size() != size)
        throw std::invalid_argument("receiver weights must match CSI FFT size");
    std::vector<std::size_t> indices = config.allocation_subcarriers;
    if (indices.empty()) { indices.resize(size); std::iota(indices.begin(), indices.end(), 0); }
    std::vector<bool> used(size, false);
    std::vector<double> comm, weights;
    for (auto index : indices) {
        if (index >= size || used[index]) throw std::invalid_argument("invalid payload carrier map");
        used[index] = true;
        comm.push_back(communication[index]);
        // Existing low-level optimizer represents a cost weight as 1/gain.
        const double weight = config.receiver_noise_weights.empty() ? 1.0 : config.receiver_noise_weights[index];
        if (!(weight > 0.0) || !std::isfinite(weight)) throw std::invalid_argument("invalid receiver window weight");
        weights.push_back(1.0 / weight);
    }
    auto result = [&] {
        try {
            return optimize_frequency_selective_joint_allocation(
                comm, weights, config.sensing_mode, optimizer);
        } catch (const Phase2BerFeasibilityError& error) {
            const auto bin = indices[error.subcarrier_index];
            const auto signed_bin = bin <= (size - 1) / 2
                ? static_cast<std::ptrdiff_t>(bin)
                : static_cast<std::ptrdiff_t>(bin) - static_cast<std::ptrdiff_t>(size);
            std::ostringstream detail;
            detail << error.what() << ", fft_bin=" << bin << ", signed_bin=" << signed_bin;
            if (config.communication_csi.source == CommunicationCsiSource::DownlinkFeedback &&
                config.communication_csi.group_size > 0) {
                detail << ", csi_group=" << bin / config.communication_csi.group_size
                       << ", effective_snr_per_unit_power=" << communication[bin];
            }
            throw std::runtime_error(detail.str());
        }
    }();
    if (indices.size() == size && std::is_sorted(indices.begin(), indices.end())) return result;
    const auto subset = result.plan;
    // Non-payload entries are wire-compatible placeholders only. They are never
    // modulated from the allocation, and are excluded from runtime TX backoff.
    const auto placeholder = *std::max_element(subset.constellation_ids.begin(), subset.constellation_ids.end(),
        [](auto a, auto b) { return constellation_definition(a).bits_per_symbol < constellation_definition(b).bits_per_symbol; });
    result.plan.constellation_ids.assign(size, placeholder);
    result.plan.power_linear.assign(size, optimizer.average_power);
    const auto bounds = result.ber_minimum_power;
    result.ber_minimum_power.assign(size, 0.0);
    for (std::size_t i=0; i<indices.size(); ++i) {
        result.plan.constellation_ids[indices[i]] = subset.constellation_ids[i];
        result.plan.power_linear[indices[i]] = subset.power_linear[i];
        result.ber_minimum_power[indices[i]] = bounds[i];
    }
    result.total_power = optimizer.average_power * size;
    require_valid_allocation_plan(result.plan, size, 1e-7);
    return result;
}

void set_candidate_metrics(Phase3PlanCandidate& candidate, const Phase3BsConfig& config,
                           const Phase2OptimizerConfig& optimizer) {
    auto plan = candidate.optimization.plan;
    if (!config.allocation_subcarriers.empty()) {
        const auto full = plan;
        plan.constellation_ids.clear(); plan.power_linear.clear();
        for (auto index : config.allocation_subcarriers) {
            plan.constellation_ids.push_back(full.constellation_ids[index]);
            plan.power_linear.push_back(full.power_linear[index]);
        }
    }
    plan.sensing_mode = SensingFilterMode::MatchedFilter;
    candidate.matched_filter_metric = evaluate_phase2_sensing_metric(optimizer, plan);
    plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    candidate.reciprocal_filter_metric = evaluate_phase2_sensing_metric(optimizer, plan);
    candidate.channel_weighted_sensing_metric = 1.0 / candidate.optimization.objective;
    if (optimizer.paper_mf) {
        candidate.objective_model = "paper_mf_eq51";
        candidate.channel_weighted_sensing_metric = candidate.matched_filter_metric;
        candidate.optimization.sensing_metric = candidate.matched_filter_metric;
    } else if (!config.receiver_noise_weights.empty()) candidate.objective_model = "receiver_window_payload_proxy";
}

} // namespace

bool check_one_shot_backoff(Phase3PlanCandidate& candidate,
    const Phase3BsConfig& config, double scale) {
    auto& csi = candidate.csi;
    auto& result = candidate.optimization;
    const auto& plan = result.plan;
    const auto n = plan.power_linear.size();
    if (!(scale > 0) || !std::isfinite(scale) || !n ||
        csi.unit_scale_snr.size() != n || csi.channel_power_gains.size() != n ||
        plan.constellation_ids.size() != n || result.ber_minimum_power.size() != n)
        throw std::invalid_argument("invalid one-shot TX scale or CSI dimensions");
    csi.candidate_scale_floor = scale;
    for (std::size_t k = 0; k < n; ++k)
        csi.channel_power_gains[k] = csi.unit_scale_snr[k] * scale * scale;
    const auto& bins = config.allocation_subcarriers;
    const auto count = bins.empty() ? n : bins.size();
    bool passed = true;
    double sum = 0;
    csi.minimum_gain = std::numeric_limits<double>::infinity();
    csi.maximum_gain = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const auto k = bins.empty() ? i : bins[i];
        const double snr = csi.channel_power_gains.at(k);
        const double required = minimum_power_for_ber(
            plan.constellation_ids[k], snr, plan.ber_threshold, 1.0);
        result.ber_minimum_power[k] = required;
        if (!(plan.power_linear[k] + 1e-8 >= required)) passed = false;
        sum += snr;
        csi.minimum_gain = std::min(csi.minimum_gain, snr);
        csi.maximum_gain = std::max(csi.maximum_gain, snr);
    }
    csi.normalized_mean_gain = sum / count;
    return passed;
}

void apply_phase3_tx_reference_scale(Phase3PlanCandidate& candidate,
    const Phase3BsConfig& config, double reference_scale) {
    if (!(reference_scale > 0.0) || !std::isfinite(reference_scale))
        throw std::invalid_argument("invalid TX reference scale for sensing metrics");
    auto optimizer = config.optimizer;
    optimizer.sensing_noise /= reference_scale * reference_scale;
    set_candidate_metrics(candidate, config, optimizer);
    candidate.metric_tx_reference_scale = reference_scale;
}

void configure_phase3_feedback_mode(Phase3BsConfig& config, bool uplink_enabled) {
    if (!config.enabled) return;
    if (uplink_enabled && config.standalone_monostatic)
        throw std::invalid_argument("standalone_monostatic cannot enable uplink");
    if (!uplink_enabled && !config.use_monostatic_csi)
        throw std::invalid_argument("no uplink requires monostatic sensing CSI");
    config.monostatic_only = !uplink_enabled && !config.standalone_monostatic;
    config.optimizer.enforce_communication_ber = uplink_enabled;
}

void configure_phase3_receiver_window(Phase3BsConfig& config, std::size_t fft_size,
                                     std::size_t coherent_symbols) {
    if (fft_size < 2 || coherent_symbols == 0 ||
        coherent_symbols > std::numeric_limits<std::uint32_t>::max())
        throw std::invalid_argument("invalid receiver window dimensions");
    constexpr double pi = 3.14159265358979323846;
    const auto hamming = [](std::size_t k, std::size_t size) {
        return size == 1 ? 1.0 : .54 - .46 * std::cos(2.0 * pi * k / (size - 1));
    };
    double sum=0.0, square=0.0;
    for (std::size_t m=0; m<coherent_symbols; ++m) {
        const auto w=hamming(m, coherent_symbols); sum+=w; square+=w*w;
    }
    config.optimizer.coherent_symbols = static_cast<std::uint32_t>(coherent_symbols);
    config.optimizer.coherent_variance_factor = square/(sum*sum);
    config.receiver_noise_weights.resize(fft_size);
    for (std::size_t k=0; k<fft_size; ++k) {
        // The receiver FFT-shifts native bins before applying its range window.
        const auto w=hamming((k + fft_size/2) % fft_size, fft_size);
        config.receiver_noise_weights[k]=w*w;
    }
}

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
    if (uses_only_monostatic_csi(config) && !config.use_monostatic_csi) {
        throw std::invalid_argument(
            "Power_Control_Phase3 standalone mode requires monostatic CSI");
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
    // Communication entry points must never inherit a sensing-only switch.
    if (csi.communication_source != config.communication_csi.source)
        throw std::invalid_argument("csi_unselected_source");
    if (csi.communication_source == CommunicationCsiSource::DownlinkFeedback)
        optimizer.communication_noise = 1.0;
    optimizer.enforce_communication_ber = true;
    optimizer.plan_id = config.plan_id_base + csi.update_sequence;
    Phase3PlanCandidate candidate;
    candidate.csi = csi;
    candidate.optimization = solve_candidate(csi.channel_power_gains,
        std::vector<double>(csi.channel_power_gains.size(), 1.0), config, optimizer);
    candidate.optimization.plan.activation_frame =
        csi.source_air_frame + config.activation_lead_frames;

    set_candidate_metrics(candidate, config, optimizer);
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
    optimizer.enforce_communication_ber = true;
    if (csi.communication.communication_source != config.communication_csi.source)
        throw std::invalid_argument("csi_unselected_source");
    if (csi.communication.communication_source == CommunicationCsiSource::DownlinkFeedback)
        optimizer.communication_noise = 1.0;
    optimizer.plan_id =
        config.plan_id_base + csi.communication.update_sequence;
    Phase3PlanCandidate candidate;
    candidate.csi = csi.communication;
    candidate.sensing_csi = csi.monostatic;
    candidate.optimization = solve_candidate(
        csi.communication.channel_power_gains,
        csi.monostatic.channel_power_gains,
        config,
        optimizer);
    candidate.optimization.plan.activation_frame =
        newer + config.activation_lead_frames;

    set_candidate_metrics(candidate, config, optimizer);
    return candidate;
}

Phase3PlanCandidate generate_phase3_standalone_monostatic_plan_candidate(
    const Phase3CsiSnapshot& monostatic_csi,
    const Phase3BsConfig& config)
{
    const std::size_t fft_size =
        monostatic_csi.channel_power_gains.size();
    require_valid_phase3_bs_config(config, fft_size);
    if (!uses_only_monostatic_csi(config) || !config.use_monostatic_csi) {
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
    // Explicitly remove communication BER constraints. No invented SNR/noise,
    // no BER table lookup, and no positive BER power floor in this mode.
    // The configured rate remains a waveform-design constraint, not UE goodput.
    optimizer.enforce_communication_ber = false;
    const std::vector<double> unused_communication_gains(fft_size, 0.0);

    Phase3PlanCandidate candidate;
    candidate.csi = monostatic_csi;
    candidate.sensing_csi = monostatic_csi;
    candidate.standalone_monostatic = true;
    candidate.status = config.monostatic_only ? "monostatic_announcement_pending" : "standalone_local_pending";
    candidate.optimization = solve_candidate(
        unused_communication_gains,
        monostatic_csi.channel_power_gains,
        config,
        optimizer);
    candidate.optimization.plan.activation_frame =
        monostatic_csi.source_air_frame + config.activation_lead_frames;

    set_candidate_metrics(candidate, config, optimizer);
    return candidate;
}

}  // namespace openisac::power_control
