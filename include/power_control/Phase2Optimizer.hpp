#pragma once

#include "power_control/AllocationPlan.hpp"

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace openisac::power_control {

inline constexpr const char* kPowerControlPhase2Contract =
    "Power_Control_Phase2";

struct Phase2OptimizerConfig {
    double average_power = 6.0;
    double peak_power = 10.0;
    double minimum_average_rate = 6.0;
    double ber_threshold = 1.0e-4;
    double communication_noise = 0.0094;
    // Disabled only for sensing-only designs; never substitute fictitious CSI/noise.
    bool enforce_communication_ber = true;
    double sensing_noise = 0.0094;
    // Zero disables the wall-clock budget for offline/reproducible experiments.
    double max_solve_time_ms = 0.0;
    std::uint32_t coherent_symbols = 16;
    // sum(w_m^2)/sum(w_m)^2; zero uses 1/coherent_symbols (rectangular window).
    double coherent_variance_factor = 0.0;
    double clutter_power_other = 1.0;
    std::size_t bilevel_max_iterations = 5000;
    double bilevel_step_power = 0.02;
    double bilevel_step_rate = 8.0;
    std::size_t dual_search_rate_samples = 201;
    std::size_t dual_search_power_samples = 301;
    double dual_search_mf_rate_max = 100.0;
    double dual_search_rf_rate_max = 1.5;
    std::uint64_t plan_id = 2002;
    // Empty preserves the complete, existing catalog. IDs retain wire numbering.
    std::vector<ConstellationId> allowed_constellations;
    bool uniform_power = false;
    bool paper_mf = false; // Frequency-selective MF (51)-(58), no receiver window.
};

struct Phase2OptimizerDiagnostics {
    std::size_t evaluated_candidates = 0;
    double best_power_dual = 0.0;
    double best_rate_dual = 0.0;
    bool used_dual_refinement = false;
};

struct Phase2OptimizationResult {
    AllocationPlan plan;
    std::vector<double> ber_minimum_power;
    double achieved_average_rate = 0.0;
    double total_power = 0.0;
    double maximum_power = 0.0;
    double objective = 0.0;
    double sensing_metric = 0.0;
    Phase2OptimizerDiagnostics diagnostics;
    bool communication_ber_enforced = true;
};

class Phase2BerFeasibilityError : public std::runtime_error {
public:
    Phase2BerFeasibilityError(std::size_t index, const std::string& message)
        : std::runtime_error(message), subcarrier_index(index) {}

    const std::size_t subcarrier_index;
};

double required_symbol_snr(
    ConstellationId constellation,
    double ber_threshold);

double minimum_power_for_ber(
    ConstellationId constellation,
    double channel_power_gain,
    double ber_threshold,
    double communication_noise);

double evaluate_phase2_sensing_metric(
    const Phase2OptimizerConfig& config,
    const AllocationPlan& plan);

double evaluate_phase2_channel_weighted_sensing_metric(
    const Phase2OptimizerConfig& config,
    const AllocationPlan& plan,
    const std::vector<double>& sensing_power_gains);

/**
 * Optimize the paper's frequency-selective Case 2 problem.
 *
 * channel_power_gains contains |H_n|^2 in native subcarrier order.  The
 * returned AllocationPlan keeps that same order and satisfies the exact
 * average-power equality, BER lower bounds, per-subcarrier peak power, and
 * minimum average-rate constraint.
 */
Phase2OptimizationResult optimize_frequency_selective_allocation(
    const std::vector<double>& channel_power_gains,
    SensingFilterMode mode,
    const Phase2OptimizerConfig& config = {});

/**
 * Joint-CSI optimizer. Communication gains enforce BER/rate feasibility;
 * monostatic sensing gains weight the sensing objective.
 */
Phase2OptimizationResult optimize_frequency_selective_joint_allocation(
    const std::vector<double>& communication_power_gains,
    const std::vector<double>& sensing_power_gains,
    SensingFilterMode mode,
    const Phase2OptimizerConfig& config = {});

// Receiver-matched RF cost: sum(noise_weights[n] * nu[n] / power[n]).
// For the windowed reciprocal receiver, noise_weights = abs(window)^2.
// These are receiver weights, not target-channel power gains.
Phase2OptimizationResult optimize_reciprocal_receiver_allocation(
    const std::vector<double>& communication_power_gains,
    const std::vector<double>& noise_weights,
    const Phase2OptimizerConfig& config = {});

}  // namespace openisac::power_control
