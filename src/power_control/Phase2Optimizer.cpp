#include "power_control/Phase2Optimizer.hpp"

#include "power_control/Constellation.hpp"
#include "power_control/ApskBerTable.hpp"

#include <algorithm>
#include <cmath>
#include <chrono>
#include <limits>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>

namespace openisac::power_control {
namespace {

constexpr double kFeasibilityTolerance = 1.0e-9;

class SolveBudget {
public:
    explicit SolveBudget(double milliseconds)
        : limit_ms_(milliseconds), deadline_(std::chrono::steady_clock::now() +
            std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                std::chrono::duration<double, std::milli>(milliseconds))) {}
    void check() const {
        if (limit_ms_ > 0 && std::chrono::steady_clock::now() >= deadline_)
            throw std::runtime_error("Phase 2 solve deadline exceeded, limit_ms=" +
                                     std::to_string(limit_ms_));
    }
private:
    double limit_ms_;
    std::chrono::steady_clock::time_point deadline_;
};

double coherent_variance(const Phase2OptimizerConfig& config) {
    return config.coherent_variance_factor > 0.0
        ? config.coherent_variance_factor : 1.0 / config.coherent_symbols;
}

struct CandidateSolution {
    std::vector<std::size_t> selection;
    std::vector<double> power;
    double rate = 0.0;
    double objective = std::numeric_limits<double>::infinity();
    bool feasible = false;
};

struct DualState {
    double power = 0.0;
    double rate = 0.0;
};

double q_function(double value) {
    return 0.5 * std::erfc(value / std::sqrt(2.0));
}

double inverse_q(double probability) {
    if (!(probability > 0.0 && probability < 0.5) ||
        !std::isfinite(probability)) {
        throw std::invalid_argument(
            "Q-function probability must be finite and between 0 and 0.5");
    }
    double lower = 0.0;
    double upper = 16.0;
    for (int iteration = 0; iteration < 120; ++iteration) {
        const double middle = 0.5 * (lower + upper);
        if (q_function(middle) > probability) {
            lower = middle;
        } else {
            upper = middle;
        }
    }
    return 0.5 * (lower + upper);
}

double constellation_minimum_distance_squared(
    const ConstellationDefinition& constellation)
{
    double minimum = std::numeric_limits<double>::infinity();
    for (std::size_t first = 0; first < constellation.points.size(); ++first) {
        for (std::size_t second = first + 1;
             second < constellation.points.size();
             ++second) {
            minimum = std::min(
                minimum,
                std::norm(
                    constellation.points[first].symbol -
                    constellation.points[second].symbol));
        }
    }
    if (!(minimum > 0.0) || !std::isfinite(minimum)) {
        throw std::logic_error("constellation minimum distance is invalid");
    }
    return minimum;
}

void validate_config(
    const Phase2OptimizerConfig& config,
    std::size_t subcarrier_count,
    SensingFilterMode mode)
{
    if (mode != SensingFilterMode::MatchedFilter &&
        mode != SensingFilterMode::ReciprocalFilter) {
        throw std::invalid_argument("Phase 2 sensing mode must be MF or RF");
    }
    if (subcarrier_count < 2) {
        throw std::invalid_argument(
            "Phase 2 optimizer requires at least two subcarriers");
    }
    if (!(config.average_power > 0.0) ||
        !std::isfinite(config.average_power)) {
        throw std::invalid_argument("average_power must be finite and positive");
    }
    if (!(config.peak_power >= config.average_power) ||
        !std::isfinite(config.peak_power)) {
        throw std::invalid_argument(
            "peak_power must be finite and not below average_power");
    }
    if (!(config.minimum_average_rate >= 0.0) ||
        !std::isfinite(config.minimum_average_rate)) {
        throw std::invalid_argument(
            "minimum_average_rate must be finite and non-negative");
    }
    if (!(config.ber_threshold > 0.0 && config.ber_threshold < 0.5) ||
        !std::isfinite(config.ber_threshold)) {
        throw std::invalid_argument(
            "ber_threshold must be finite and between 0 and 0.5");
    }
    if (!(config.communication_noise > 0.0) ||
        !std::isfinite(config.communication_noise)) {
        throw std::invalid_argument(
            "communication_noise must be finite and positive");
    }
    if (config.coherent_symbols == 0) {
        throw std::invalid_argument("coherent_symbols must be positive");
    }
    if (!(config.sensing_noise > 0.0) || !std::isfinite(config.sensing_noise) ||
        !std::isfinite(config.max_solve_time_ms) || config.max_solve_time_ms < 0.0 ||
        !std::isfinite(config.coherent_variance_factor) ||
        config.coherent_variance_factor < 0.0 || config.coherent_variance_factor > 1.0) {
        throw std::invalid_argument("invalid sensing noise, coherent weighting, or solve budget");
    }
    if (!(config.clutter_power_other > 0.0) ||
        !std::isfinite(config.clutter_power_other)) {
        throw std::invalid_argument(
            "clutter_power_other must be finite and positive");
    }
    if (config.bilevel_max_iterations == 0 ||
        !(config.bilevel_step_power > 0.0) ||
        !(config.bilevel_step_rate > 0.0) ||
        !std::isfinite(config.bilevel_step_power) ||
        !std::isfinite(config.bilevel_step_rate)) {
        throw std::invalid_argument("bilevel iteration settings are invalid");
    }
    if (config.dual_search_rate_samples < 2 ||
        config.dual_search_power_samples < 2 ||
        !(config.dual_search_mf_rate_max > 0.0) ||
        !(config.dual_search_rf_rate_max > 0.0) ||
        !std::isfinite(config.dual_search_mf_rate_max) ||
        !std::isfinite(config.dual_search_rf_rate_max)) {
        throw std::invalid_argument("dual refinement settings are invalid");
    }
    const auto& catalog = constellation_catalog();
    unsigned maximum_rate = 0;
    std::vector<ConstellationId> seen;
    for (const auto id : config.allowed_constellations) {
        if (!is_known_constellation_id(id) ||
            std::find(seen.begin(), seen.end(), id) != seen.end()) {
            throw std::invalid_argument("allowed_constellations contains unknown or duplicate IDs");
        }
        seen.push_back(id);
    }
    for (const auto& item : catalog) {
        if (seen.empty() || std::find(seen.begin(), seen.end(), item.id) != seen.end()) {
            maximum_rate = std::max(maximum_rate, unsigned(item.bits_per_symbol));
        }
    }
    if (config.minimum_average_rate >
        static_cast<double>(maximum_rate) + kFeasibilityTolerance) {
        throw std::invalid_argument(
            "minimum_average_rate exceeds the constellation catalog, target=" +
            std::to_string(config.minimum_average_rate) + ", max_allowed_bits=" +
            std::to_string(maximum_rate));
    }
}

// Failure-only diagnostic. Separate provable constraint violations from a
// search miss. All costs come from the same BER table as the solver.
[[noreturn]] void explain_allocation_failure(const Phase2OptimizerConfig& cfg,
                                            const std::vector<double>& lower) {
    const auto& catalog = constellation_catalog();
    const auto width = catalog.size();
    const auto n = lower.size() / width;
    const double cap = cfg.uniform_power ? cfg.average_power : cfg.peak_power;
    const double budget = n * cfg.average_power;
    const auto target = static_cast<std::size_t>(std::ceil(n * cfg.minimum_average_rate - 1e-9));
    std::size_t blocked = 0, worst = 0, max_bits = 0;
    double worst_power = 0, min_total = 0;
    for (std::size_t k = 0; k < n; ++k) {
        double cheapest = std::numeric_limits<double>::infinity();
        unsigned bits = 0;
        for (std::size_t j = 0; j < width; ++j) {
            const double p = lower[k * width + j];
            cheapest = std::min(cheapest, p);
            if (p <= cap + 1e-12)
                bits = std::max(bits, unsigned(catalog[j].bits_per_symbol));
        }
        if (!bits) ++blocked;
        if (cheapest > worst_power) { worst_power = cheapest; worst = k; }
        min_total += cheapest;
        max_bits += bits;
    }
    std::ostringstream out;
    out << "Phase 2: ";
    if (blocked) {
        out << "no BER-feasible constellation, reason="
            << (cfg.uniform_power ? "uniform_power_exceeded" : "peak_power_exceeded")
            << ", blocked_bins=" << blocked << "/" << n
            << ", worst allocation_index=" << worst << ", min_required_power=" << worst_power
            << ", peak_power=" << cfg.peak_power << ", power_limit=" << cap
            << ", ber_target=" << cfg.ber_threshold;
        throw Phase2BerFeasibilityError(worst, out.str());
    }
    out << "bins=" << n << ", ber_target=" << cfg.ber_threshold
        << ", power_limit=" << cap << ", total_power_budget=" << budget
        << ", min_total_before_rate=" << min_total << ", target_avg_bits=" << cfg.minimum_average_rate
        << ", max_avg_bits_under_cap=" << double(max_bits) / n;
    if (min_total > budget + kFeasibilityTolerance)
        throw std::runtime_error(out.str() + ", reason=BER_minimum_exceeds_total_power");
    if (max_bits < target)
        throw std::runtime_error(out.str() + ", reason=rate_unreachable_under_power_limit");

    // Exact minimum cost to reach at least target bits, using rolling rows.
    // Bound diagnostic work for unusually large FFTs.
    if (n > 0 && target + 1 <= 8000000 / n) {
        const double inf = std::numeric_limits<double>::infinity();
        std::vector<double> cost(target + 1, inf), next(target + 1, inf);
        cost[0] = 0;
        for (std::size_t k = 0; k < n; ++k) {
            std::fill(next.begin(), next.end(), inf);
            for (std::size_t j = 0; j < width; ++j) {
                const double p = lower[k * width + j];
                if (p > cap + 1e-12) continue;
                for (std::size_t b = 0; b <= target; ++b) {
                    const auto dest = std::min(target, b + catalog[j].bits_per_symbol);
                    next[dest] = std::min(next[dest], cost[b] + p);
                }
            }
            cost.swap(next);
        }
        out << ", min_total_at_target_rate=" << cost[target];
        if (cost[target] > budget + kFeasibilityTolerance)
            throw std::runtime_error(out.str() + ", reason=target_rate_exceeds_total_power");
        throw std::runtime_error(out.str() + ", reason=search_missed_feasible_allocation");
    }
    throw std::runtime_error(out.str() + ", reason=search_failed_exact_check_size_limit");
}

std::vector<double> make_minimum_power_matrix(
    const std::vector<double>& channel_power_gains,
    const Phase2OptimizerConfig& config)
{
    const auto& catalog = constellation_catalog();
    const std::size_t constellation_count = catalog.size();
    std::vector<double> result(
        channel_power_gains.size() * constellation_count);
    std::vector<double> thresholds(constellation_count);
    for (std::size_t constellation = 0;
         constellation < constellation_count;
         ++constellation) {
        thresholds[constellation] = config.enforce_communication_ber
            ? required_symbol_snr(catalog[constellation].id, config.ber_threshold) : 0.0;
    }
    for (std::size_t subcarrier = 0;
         subcarrier < channel_power_gains.size();
         ++subcarrier) {
        const double gain = channel_power_gains[subcarrier];
        if (!std::isfinite(gain) || gain < 0.0) {
            throw std::invalid_argument(
                "channel power gains must be finite and non-negative");
        }
        const double effective_gain = std::max(gain, 1.0e-12);
        for (std::size_t constellation = 0;
             constellation < constellation_count;
             ++constellation) {
            result[subcarrier * constellation_count + constellation] = config.enforce_communication_ber
                ? thresholds[constellation] * config.communication_noise / effective_gain : 0.0;
            if (!config.allowed_constellations.empty() &&
                std::find(config.allowed_constellations.begin(),
                          config.allowed_constellations.end(), catalog[constellation].id) ==
                    config.allowed_constellations.end()) {
                result[subcarrier * constellation_count + constellation] =
                    std::numeric_limits<double>::infinity();
            }
        }
    }
    return result;
}

const std::vector<double>& mf_coefficients(
    const Phase2OptimizerConfig& config,
    std::size_t subcarrier_count)
{
    // One tiny cache per optimizer worker; no locks or per-iteration allocations.
    thread_local std::vector<double> result;
    thread_local std::size_t cached_count = 0;
    thread_local double cached_variance = -1.0, cached_clutter = -1.0;
    const double variance = coherent_variance(config);
    if (cached_count == subcarrier_count && cached_variance == variance &&
        cached_clutter == config.clutter_power_other) return result;
    cached_count = subcarrier_count; cached_variance = variance;
    cached_clutter = config.clutter_power_other;
    result.clear(); result.reserve(constellation_catalog().size());
    const double count = static_cast<double>(subcarrier_count);
    for (const auto& constellation : constellation_catalog()) {
        result.push_back(
            config.clutter_power_other * count * variance *
                (constellation.fourth_moment - 1.0) +
            config.clutter_power_other * count * count / (count - 1.0));
    }
    return result;
}

std::vector<double> selected_lower_bounds(
    const std::vector<double>& minimum_power,
    std::size_t constellation_count,
    const std::vector<std::size_t>& selection)
{
    std::vector<double> result(selection.size());
    for (std::size_t subcarrier = 0;
         subcarrier < selection.size();
         ++subcarrier) {
        result[subcarrier] = minimum_power[
            subcarrier * constellation_count + selection[subcarrier]];
    }
    return result;
}

std::vector<double> allocate_with_lower_bounds(
    double total_power,
    const std::vector<double>& lower,
    const std::vector<double>& weights,
    double upper)
{
    if (lower.size() != weights.size()) {
        throw std::logic_error("power allocation vector sizes differ");
    }
    const std::size_t count = lower.size();
    if (std::any_of(lower.begin(), lower.end(), [upper](double value) {
            return value > upper + 1.0e-12;
        }) ||
        std::accumulate(lower.begin(), lower.end(), 0.0) >
            total_power + kFeasibilityTolerance ||
        upper * static_cast<double>(count) <
            total_power - kFeasibilityTolerance) {
        return {};
    }

    std::vector<double> power = lower;
    std::vector<bool> free(count, true);
    while (std::any_of(free.begin(), free.end(), [](bool value) {
        return value;
    })) {
        double fixed_power = 0.0;
        double free_weight = 0.0;
        for (std::size_t index = 0; index < count; ++index) {
            if (free[index]) {
                free_weight += std::max(
                    weights[index], std::numeric_limits<double>::epsilon());
            } else {
                fixed_power += power[index];
            }
        }
        const double remaining = total_power - fixed_power;
        // Evaluate the clipped total BEFORE locking either bound. If clipping
        // increases the sum, only lower-bound violations are permanent; if it
        // decreases it, only upper-bound violations are permanent. Locking both
        // sides simultaneously can discard a feasible solution. With zero lower
        // bounds this is the original fast upper-cap redistribution algorithm.
        double clipped_total = fixed_power;
        for (std::size_t index = 0; index < count; ++index) {
            if (!free[index]) continue;
            const double candidate = remaining * std::max(weights[index],
                std::numeric_limits<double>::epsilon()) / free_weight;
            power[index] = std::clamp(candidate, lower[index], upper);
            clipped_total += power[index];
        }
        if (std::abs(clipped_total - total_power) <= 1.0e-10) break;
        const bool lock_lower = clipped_total > total_power;
        bool clamped = false;
        for (std::size_t index = 0; index < count; ++index) {
            if (!free[index]) continue;
            const double candidate = remaining *
                std::max(
                    weights[index], std::numeric_limits<double>::epsilon()) /
                free_weight;
            if (lock_lower && candidate < lower[index]) {
                power[index] = lower[index];
                free[index] = false;
                clamped = true;
            } else if (!lock_lower && candidate > upper) {
                power[index] = upper;
                free[index] = false;
                clamped = true;
            }
        }
        if (!clamped) break;
    }
    return power;
}

double selection_rate(const std::vector<std::size_t>& selection) {
    double total = 0.0;
    const auto& catalog = constellation_catalog();
    for (const std::size_t item : selection) {
        total += catalog[item].bits_per_symbol;
    }
    return total / static_cast<double>(selection.size());
}

double candidate_objective(
    const Phase2OptimizerConfig& config,
    SensingFilterMode mode,
    const std::vector<std::size_t>& selection,
    const std::vector<double>& power,
    const std::vector<double>& sensing_power_gains)
{
    double objective = 0.0;
    if (mode == SensingFilterMode::MatchedFilter) {
        const auto& coefficients = mf_coefficients(config, selection.size());
        for (std::size_t index = 0; index < selection.size(); ++index) {
            objective += coefficients[selection[index]] /
                sensing_power_gains[index] *
                power[index] * power[index];
        }
    } else {
        const auto& catalog = constellation_catalog();
        for (std::size_t index = 0; index < selection.size(); ++index) {
            objective += catalog[selection[index]].inverse_second_moment /
                sensing_power_gains[index] /
                std::max(power[index], std::numeric_limits<double>::epsilon());
        }
    }
    return objective;
}

CandidateSolution project_selection(
    const Phase2OptimizerConfig& config,
    SensingFilterMode mode,
    const std::vector<double>& minimum_power,
    const std::vector<std::size_t>& selection,
    const std::vector<double>& sensing_power_gains)
{
    CandidateSolution result;
    result.selection = selection;
    const std::size_t constellation_count = constellation_catalog().size();
    const auto lower = selected_lower_bounds(
        minimum_power, constellation_count, selection);
    const double total_power =
        static_cast<double>(selection.size()) * config.average_power;
    result.rate = selection_rate(selection);
    if (result.rate <
            config.minimum_average_rate - kFeasibilityTolerance ||
        std::any_of(lower.begin(), lower.end(), [&](double value) {
            return value > config.peak_power + 1.0e-12;
        }) ||
        std::accumulate(lower.begin(), lower.end(), 0.0) >
            total_power + kFeasibilityTolerance) {
        return result;
    }

    std::vector<double> weights(selection.size());
    const auto& catalog = constellation_catalog();
    if (mode == SensingFilterMode::MatchedFilter) {
        const double count = static_cast<double>(selection.size());
        for (std::size_t index = 0; index < selection.size(); ++index) {
            const double coefficient =
                (catalog[selection[index]].fourth_moment - 1.0) *
                    coherent_variance(config) +
                count / (count - 1.0);
            weights[index] = sensing_power_gains[index] / coefficient;
        }
    } else {
        for (std::size_t index = 0; index < selection.size(); ++index) {
            weights[index] = std::sqrt(
                catalog[selection[index]].inverse_second_moment /
                sensing_power_gains[index]);
        }
    }
    result.power = allocate_with_lower_bounds(
        total_power, lower, weights, config.peak_power);
    if (result.power.empty()) return result;

    const double measured_total = std::accumulate(
        result.power.begin(), result.power.end(), 0.0);
    const bool valid = std::all_of(
        result.power.begin(), result.power.end(), [](double value) {
            return std::isfinite(value);
        }) &&
        std::abs(measured_total - total_power) <= 1.0e-7;
    if (!valid) {
        result.power.clear();
        return result;
    }
    for (std::size_t index = 0; index < result.power.size(); ++index) {
        if (result.power[index] < lower[index] - 1.0e-8 ||
            result.power[index] > config.peak_power + 1.0e-8) {
            result.power.clear();
            return result;
        }
    }
    result.objective = candidate_objective(
        config, mode, selection, result.power, sensing_power_gains);
    result.feasible = true;
    return result;
}

// Exact multiple-choice rate DP for the uniform-power ablation. Saturate rate
// at the requested integer bit budget; retain predecessors for all carriers.
CandidateSolution uniform_solution(
    const Phase2OptimizerConfig& config, SensingFilterMode mode,
    const std::vector<double>& minimum_power,
    const std::vector<double>& sensing_power_gains, const SolveBudget* budget = nullptr)
{
    const auto& catalog = constellation_catalog();
    const std::size_t count = sensing_power_gains.size();
    const std::size_t target = static_cast<std::size_t>(
        std::ceil(config.minimum_average_rate * count - 1.0e-9));
    const std::size_t width = target + 1;
    const double inf = std::numeric_limits<double>::infinity();
    std::vector<double> costs(width, inf), next(width, inf);
    std::vector<int> previous(count * width, -1), choice(count * width, -1);
    const auto& mf = mf_coefficients(config, count);
    costs[0] = 0.0;
    for (std::size_t n = 0; n < count; ++n) {
        if (budget) budget->check();
        std::fill(next.begin(), next.end(), inf);
        for (std::size_t rate = 0; rate <= target; ++rate) {
            if (!std::isfinite(costs[rate])) continue;
            for (std::size_t j = 0; j < catalog.size(); ++j) {
                if (minimum_power[n * catalog.size() + j] > config.average_power + 1.0e-12) continue;
                const std::size_t dest = std::min(target, rate + catalog[j].bits_per_symbol);
                const double term = mode == SensingFilterMode::MatchedFilter
                    ? mf[j] * config.average_power * config.average_power / sensing_power_gains[n]
                    : catalog[j].inverse_second_moment / (config.average_power * sensing_power_gains[n]);
                const double cost = costs[rate] + term;
                if (cost < next[dest]) {
                    next[dest] = cost;
                    previous[n * width + dest] = static_cast<int>(rate);
                    choice[n * width + dest] = static_cast<int>(j);
                }
            }
        }
        costs.swap(next);
    }
    CandidateSolution result;
    if (!std::isfinite(costs[target])) return result;
    result.selection.resize(count);
    std::size_t rate = target;
    for (std::size_t n = count; n-- > 0;) {
        result.selection[n] = static_cast<std::size_t>(choice[n * width + rate]);
        rate = static_cast<std::size_t>(previous[n * width + rate]);
    }
    result.power.assign(count, config.average_power);
    result.rate = selection_rate(result.selection);
    result.objective = costs[target];
    result.feasible = true;
    return result;
}

bool improves(
    const CandidateSolution& candidate,
    const CandidateSolution& best)
{
    if (!candidate.feasible) return false;
    if (!best.feasible) return true;
    const double tolerance =
        1.0e-10 * std::max(1.0, std::abs(best.objective));
    if (candidate.objective < best.objective - tolerance) return true;
    return std::abs(candidate.objective - best.objective) <= tolerance &&
        candidate.rate < best.rate;
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

std::vector<double> linear_grid(double first, double last, std::size_t count) {
    std::vector<double> result(count);
    const double denominator = static_cast<double>(count - 1);
    for (std::size_t index = 0; index < count; ++index) {
        result[index] = first + (last - first) *
            static_cast<double>(index) / denominator;
    }
    return result;
}

std::vector<double> logarithmic_grid(
    double first_exponent,
    double last_exponent,
    std::size_t count)
{
    auto exponents = linear_grid(first_exponent, last_exponent, count);
    for (auto& value : exponents) value = std::pow(10.0, value);
    return exponents;
}

std::pair<std::vector<std::size_t>, std::vector<double>> inner_update(
    const Phase2OptimizerConfig& config,
    SensingFilterMode mode,
    const std::vector<double>& minimum_power,
    const std::vector<double>& sensing_power_gains,
    const DualState& state,
    std::size_t subcarrier_count)
{
    const auto& catalog = constellation_catalog();
    const std::size_t constellation_count = catalog.size();
    const auto& mf = mf_coefficients(config, subcarrier_count);
    std::vector<std::size_t> selection(subcarrier_count);
    std::vector<double> power(subcarrier_count);
    struct Tie { std::size_t tone, id; double power; };
    std::vector<Tie> ties;
    for (std::size_t subcarrier = 0;
         subcarrier < subcarrier_count;
         ++subcarrier) {
        double best_cost = std::numeric_limits<double>::infinity();
        std::size_t high = 0;
        double high_power = 0;
        for (std::size_t constellation = 0;
             constellation < constellation_count;
             ++constellation) {
            const double lower = minimum_power[
                subcarrier * constellation_count + constellation];
            if (lower > config.peak_power + 1.0e-12) continue;
            double candidate_power = 0.0;
            double cost = 0.0;
            if (mode == SensingFilterMode::MatchedFilter) {
                const double coefficient =
                    mf[constellation] / sensing_power_gains[subcarrier];
                candidate_power = std::min(
                    config.peak_power,
                    std::max(lower, state.power / (2.0 * coefficient)));
                cost = coefficient * candidate_power * candidate_power -
                    state.power * candidate_power;
            } else {
                const double rho = std::max(state.power, 1.0e-12);
                const double coefficient =
                    catalog[constellation].inverse_second_moment /
                    sensing_power_gains[subcarrier];
                candidate_power = std::min(
                    config.peak_power,
                    std::max(
                        lower,
                        std::sqrt(coefficient / rho)));
                cost = coefficient /
                    std::max(
                        candidate_power,
                        std::numeric_limits<double>::epsilon()) +
                    rho * candidate_power;
            }
            cost -= state.rate /
                static_cast<double>(subcarrier_count) *
                catalog[constellation].bits_per_symbol;
            const double tolerance = config.paper_mf ? 1e-12 * std::max(1.0, std::abs(cost)) : 0;
            if (cost < best_cost - tolerance) {
                best_cost = cost;
                high = selection[subcarrier] = constellation;
                high_power = power[subcarrier] = candidate_power;
            } else if (config.paper_mf && std::abs(cost - best_cost) <= tolerance) {
                if (catalog[constellation].bits_per_symbol < catalog[selection[subcarrier]].bits_per_symbol) {
                    selection[subcarrier] = constellation;
                    power[subcarrier] = candidate_power;
                }
                if (catalog[constellation].bits_per_symbol > catalog[high].bits_per_symbol) {
                    high = constellation;
                    high_power = candidate_power;
                }
            }
        }
        if (!std::isfinite(best_cost)) {
            const auto first = minimum_power.begin() + subcarrier * constellation_count;
            const double required_power = *std::min_element(first, first + constellation_count);
            if (required_power > config.peak_power + 1.0e-12) {
                explain_allocation_failure(config, minimum_power);
            }
            throw std::runtime_error("subcarrier allocation cost is non-finite");
        }
        if (config.paper_mf && high != selection[subcarrier])
            ties.push_back({subcarrier, high, high_power});
    }
    // (55) permits any minimizing vertex. Split equal-cost tones at Rmin.
    if (!ties.empty()) {
        double missing = (config.minimum_average_rate - selection_rate(selection)) * subcarrier_count;
        for (const auto& t : ties) {
            if (missing <= 1e-9) break;
            missing -= catalog[t.id].bits_per_symbol - catalog[selection[t.tone]].bits_per_symbol;
            selection[t.tone] = t.id;
            power[t.tone] = t.power;
        }
    }
    return {std::move(selection), std::move(power)};
}

CandidateSolution run_projected_subgradient(
    const Phase2OptimizerConfig& config,
    SensingFilterMode mode,
    const std::vector<double>& minimum_power,
    const std::vector<double>& sensing_power_gains,
    std::size_t subcarrier_count, const SolveBudget* budget = nullptr)
{
    const auto& mf = mf_coefficients(config, subcarrier_count);
    std::vector<double> weighted_mf;
    std::vector<double> weighted_moment;
    weighted_mf.reserve(subcarrier_count * constellation_catalog().size());
    weighted_moment.reserve(weighted_mf.capacity());
    for (const double gain : sensing_power_gains) {
        for (std::size_t constellation = 0;
             constellation < constellation_catalog().size();
             ++constellation) {
            weighted_mf.push_back(mf[constellation] / gain);
            weighted_moment.push_back(
                constellation_catalog()[constellation].inverse_second_moment /
                gain);
        }
    }
    DualState state;
    state.rate = std::max(
        0.0, 0.5 * (config.minimum_average_rate - 2.0));
    state.power = mode == SensingFilterMode::MatchedFilter
        ? 2.0 * median(weighted_mf) * config.average_power
        : median(weighted_moment) /
            (config.average_power * config.average_power);

    if (config.paper_mf) {
        // Initialize the free dual prices near the first rate transition.
        // At fixed psi the rate selected by (55) is nondecreasing in lambda.
        state.power = 2 * *std::min_element(mf.begin(), mf.end()) * config.average_power;
        double lo = 0, hi = 0;
        for (int i = 0; i < 64; ++i) {
            if (budget) budget->check();
            const auto point = inner_update(config, mode, minimum_power,
                                            sensing_power_gains, {state.power, hi}, subcarrier_count);
            if (selection_rate(point.first) >= config.minimum_average_rate - 1e-12) break;
            lo = hi;
            hi = hi == 0 ? 1 : 2 * hi;
            if (i == 63) explain_allocation_failure(config, minimum_power);
        }
        for (int i = 0; hi > lo && i < 52; ++i) {
            if (budget) budget->check();
            const auto mid = (lo + hi) / 2;
            const auto point = inner_update(config, mode, minimum_power,
                                            sensing_power_gains, {state.power, mid}, subcarrier_count);
            if (selection_rate(point.first) >= config.minimum_average_rate - 1e-12) hi = mid;
            else lo = mid;
        }
        state.rate = hi;
    }
    CandidateSolution best;
    const double target_power =
        static_cast<double>(subcarrier_count) * config.average_power;
    for (std::size_t iteration = 1;
         iteration <= config.bilevel_max_iterations;
         ++iteration) {
        if (budget) budget->check();
        auto [selection, power] = inner_update(
            config,
            mode,
            minimum_power,
            sensing_power_gains,
            state,
            subcarrier_count);
        const auto projected = project_selection(
            config,
            mode,
            minimum_power,
            selection,
            sensing_power_gains);
        if (improves(projected, best)) best = projected;

        const double achieved_power = std::accumulate(
            power.begin(), power.end(), 0.0);
        const double achieved_rate = selection_rate(selection);
        const double step_power = config.bilevel_step_power /
            std::sqrt(static_cast<double>(iteration));
        const double step_rate = config.bilevel_step_rate /
            std::sqrt(static_cast<double>(iteration));
        const double power_error = target_power - achieved_power;
        if (mode == SensingFilterMode::MatchedFilter) {
            const auto updated = state.power + step_power * power_error;
            state.power = config.paper_mf ? updated : std::max(1.0e-12, updated);
        } else {
            state.power = std::max(
                1.0e-12,
                state.power - step_power * power_error / target_power);
        }
        state.rate = std::max(
            0.0,
            state.rate + (config.paper_mf ? step_power : step_rate) *
                (config.minimum_average_rate - achieved_rate));
    }
    return best;
}

CandidateSolution refine_dual_solution(
    const Phase2OptimizerConfig& config,
    SensingFilterMode mode,
    const std::vector<double>& minimum_power,
    const std::vector<double>& sensing_power_gains,
    std::size_t subcarrier_count,
    Phase2OptimizerDiagnostics& diagnostics, const SolveBudget* budget = nullptr)
{
    const auto& catalog = constellation_catalog();
    const std::size_t constellation_count = catalog.size();
    std::vector<double> power_grid;
    std::vector<double> rate_grid;
    const auto& mf = mf_coefficients(config, subcarrier_count);
    if (mode == SensingFilterMode::MatchedFilter) {
        std::vector<double> weighted_mf;
        weighted_mf.reserve(subcarrier_count * constellation_count);
        for (const double gain : sensing_power_gains) {
            for (const double coefficient : mf) {
                weighted_mf.push_back(coefficient / gain);
            }
        }
        const double center =
            2.0 * median(weighted_mf) * config.average_power;
        power_grid = linear_grid(
            0.25 * center,
            2.0 * center,
            config.dual_search_power_samples);
        rate_grid = linear_grid(
            0.0,
            config.dual_search_mf_rate_max,
            config.dual_search_rate_samples);
    } else {
        power_grid = logarithmic_grid(
            -4.0, 0.0, config.dual_search_power_samples);
        rate_grid = linear_grid(
            0.0,
            config.dual_search_rf_rate_max,
            config.dual_search_rate_samples);
    }

    CandidateSolution best;
    std::vector<double> base_cost(
        subcarrier_count * constellation_count);
    // A fixed rate price cannot distinguish alphabets with the same bit count:
    // retain their cheapest feasible base cost once per power price. This is
    // algebraically identical to scanning all 16 alphabets for every rate price.
    constexpr std::size_t rate_slots = 9;
    std::vector<double> rate_cost(subcarrier_count * rate_slots);
    std::vector<std::size_t> rate_choice(subcarrier_count * rate_slots);
    for (const double power_dual : power_grid) {
        if (budget) budget->check();
        std::fill(rate_cost.begin(), rate_cost.end(), std::numeric_limits<double>::infinity());
        for (std::size_t subcarrier = 0;
             subcarrier < subcarrier_count;
             ++subcarrier) {
            for (std::size_t constellation = 0;
                 constellation < constellation_count;
                 ++constellation) {
                const std::size_t offset =
                    subcarrier * constellation_count + constellation;
                const double lower = minimum_power[offset];
                if (lower > config.peak_power + 1.0e-12) {
                    base_cost[offset] =
                        std::numeric_limits<double>::infinity();
                    continue;
                }
                double power = 0.0;
                if (mode == SensingFilterMode::MatchedFilter) {
                    const double coefficient =
                        mf[constellation] /
                        sensing_power_gains[subcarrier];
                    power = std::min(
                        config.peak_power,
                        std::max(
                            lower,
                            power_dual / (2.0 * coefficient)));
                    base_cost[offset] =
                        coefficient * power * power -
                        power_dual * power;
                } else {
                    const double coefficient =
                        catalog[constellation].inverse_second_moment /
                        sensing_power_gains[subcarrier];
                    power = std::min(
                        config.peak_power,
                        std::max(
                            lower,
                            std::sqrt(coefficient / power_dual)));
                    base_cost[offset] =
                        coefficient /
                            std::max(
                                power,
                                std::numeric_limits<double>::epsilon()) +
                        power_dual * power;
                }
                const auto rate_offset = subcarrier * rate_slots + catalog[constellation].bits_per_symbol;
                if (base_cost[offset] < rate_cost[rate_offset]) {
                    rate_cost[rate_offset] = base_cost[offset];
                    rate_choice[rate_offset] = constellation;
                }
            }
        }

        std::vector<std::size_t> last_selection;
        std::vector<std::size_t> selection(subcarrier_count);
        for (const double rate_dual : rate_grid) {
            if (budget) budget->check();
            std::fill(selection.begin(), selection.end(), 0);
            bool valid = true;
            for (std::size_t subcarrier = 0;
                 subcarrier < subcarrier_count;
                 ++subcarrier) {
                double best_cost = std::numeric_limits<double>::infinity();
                for (std::size_t bits = 2; bits < rate_slots; ++bits) {
                    const auto offset = subcarrier * rate_slots + bits;
                    const double cost = rate_cost[offset] - rate_dual * bits;
                    const auto constellation = rate_choice[offset];
                    if (cost < best_cost || (std::isfinite(cost) && cost == best_cost &&
                                            constellation < selection[subcarrier])) {
                        best_cost = cost;
                        selection[subcarrier] = constellation;
                    }
                }
                if (!std::isfinite(best_cost)) {
                    valid = false;
                    break;
                }
            }
            if (!valid || selection == last_selection) continue;
            last_selection = selection;
            if (selection_rate(selection) <
                config.minimum_average_rate - 1.0e-12) {
                continue;
            }
            const auto candidate = project_selection(
                config,
                mode,
                minimum_power,
                selection,
                sensing_power_gains);
            if (!candidate.feasible) continue;
            ++diagnostics.evaluated_candidates;
            if (improves(candidate, best)) {
                best = candidate;
                diagnostics.best_power_dual = power_dual;
                diagnostics.best_rate_dual = rate_dual;
            }
        }
    }
    diagnostics.used_dual_refinement = best.feasible;
    return best;
}

}  // namespace

double required_symbol_snr(
    ConstellationId constellation,
    double ber_threshold)
{
    if (!(ber_threshold > 0.0 && ber_threshold < 0.5) ||
        !std::isfinite(ber_threshold)) {
        throw std::invalid_argument(
            "ber_threshold must be finite and between 0 and 0.5");
    }
    const auto& definition = constellation_definition(constellation);
    const double point_count =
        static_cast<double>(definition.points.size());
    const double bits = definition.bits_per_symbol;
    switch (definition.family) {
    case ConstellationFamily::Psk:
        if (definition.points.size() == 4U) {
            const double value = inverse_q(ber_threshold);
            return value * value;
        }
        break;
    case ConstellationFamily::Qam: {
        const double coefficient =
            4.0 / bits * (1.0 - 1.0 / std::sqrt(point_count));
        const double value = inverse_q(ber_threshold / coefficient);
        return (point_count - 1.0) / 3.0 * value * value;
    }
    case ConstellationFamily::Apsk: {
        // Offline inversion of the full pairwise, Hamming-weighted AWGN bound.
        // Round toward a STRICTER BER table row; no runtime BER integration.
        const double exponent = -std::log10(ber_threshold);
        if (exponent <= 9.0) {
            const auto row = static_cast<std::size_t>(constellation) -
                static_cast<std::size_t>(ConstellationId::Apsk8);
            const auto column = static_cast<std::size_t>(std::max(0.0,
                std::ceil((exponent - 1.0) * 25.0 - 1.0e-12)));
            return detail::kApskBerSnr.at(row).at(column);
        }
        // Outside the table, a looser but valid all-pairs minimum-distance
        // bound: sum Hamming/(M*bits) = M/2 for a complete binary alphabet.
        const double value = inverse_q(ber_threshold / (point_count / 2.0));
        return 2.0 * value * value / constellation_minimum_distance_squared(definition);
    }
    }
    throw std::invalid_argument("unsupported Phase 2 constellation family");
}

double minimum_power_for_ber(
    ConstellationId constellation,
    double channel_power_gain,
    double ber_threshold,
    double communication_noise)
{
    if (!std::isfinite(channel_power_gain) || channel_power_gain < 0.0) {
        throw std::invalid_argument(
            "channel_power_gain must be finite and non-negative");
    }
    if (!(communication_noise > 0.0) ||
        !std::isfinite(communication_noise)) {
        throw std::invalid_argument(
            "communication_noise must be finite and positive");
    }
    return required_symbol_snr(constellation, ber_threshold) *
        communication_noise / std::max(channel_power_gain, 1.0e-12);
}

double evaluate_phase2_sensing_metric(
    const Phase2OptimizerConfig& config,
    const AllocationPlan& plan)
{
    require_valid_allocation_plan(plan);
    const double count = static_cast<double>(plan.power_linear.size());
    const double variance_factor = coherent_variance(config);
    double power_sum = 0.0;
    double power_square_sum = 0.0;
    double moment_square_sum = 0.0;
    double inverse_sum = 0.0;
    for (std::size_t index = 0;
         index < plan.power_linear.size();
         ++index) {
        const double power = plan.power_linear[index];
        const auto& constellation =
            constellation_definition(plan.constellation_ids[index]);
        power_sum += power;
        power_square_sum += power * power;
        moment_square_sum += power * power *
            (constellation.fourth_moment - 1.0);
        inverse_sum += constellation.inverse_second_moment / power;
    }
    if (plan.sensing_mode == SensingFilterMode::MatchedFilter) {
        const double peak = power_sum * power_sum +
            moment_square_sum * variance_factor;
        const double sidelobe_sum =
            (count - 1.0) * variance_factor * moment_square_sum +
            count * power_square_sum - power_sum * power_sum;
        const double denominator = config.clutter_power_other * sidelobe_sum / (count - 1.0) +
            config.sensing_noise * variance_factor * power_sum;
        return peak /
            std::max(denominator, std::numeric_limits<double>::epsilon());
    }
    return count * count /
        std::max(
            config.sensing_noise * variance_factor * inverse_sum,
            std::numeric_limits<double>::epsilon());
}

double evaluate_phase2_channel_weighted_sensing_metric(
    const Phase2OptimizerConfig& config,
    const AllocationPlan& plan,
    const std::vector<double>& sensing_power_gains)
{
    require_valid_allocation_plan(plan);
    if (sensing_power_gains.size() != plan.power_linear.size()) {
        throw std::invalid_argument(
            "sensing power gain length must match the allocation plan");
    }
    for (const double gain : sensing_power_gains) {
        if (!(gain > 0.0) || !std::isfinite(gain)) {
            throw std::invalid_argument(
                "sensing power gains must be finite and positive");
        }
    }
    std::vector<std::size_t> selection;
    selection.reserve(plan.constellation_ids.size());
    const auto& catalog = constellation_catalog();
    for (const auto id : plan.constellation_ids) {
        const auto found = std::find_if(
            catalog.begin(), catalog.end(), [id](const auto& item) {
                return item.id == id;
            });
        if (found == catalog.end()) {
            throw std::invalid_argument("unknown constellation in allocation plan");
        }
        selection.push_back(static_cast<std::size_t>(
            std::distance(catalog.begin(), found)));
    }
    const double objective = candidate_objective(
        config,
        plan.sensing_mode,
        selection,
        plan.power_linear,
        sensing_power_gains);
    return 1.0 / std::max(
        objective, std::numeric_limits<double>::epsilon());
}

Phase2OptimizationResult optimize_frequency_selective_joint_allocation(
    const std::vector<double>& communication_power_gains,
    const std::vector<double>& sensing_power_gains,
    SensingFilterMode mode,
    const Phase2OptimizerConfig& config)
{
    validate_config(config, communication_power_gains.size(), mode);
    const SolveBudget budget(config.max_solve_time_ms);
    if (sensing_power_gains.size() != communication_power_gains.size()) {
        throw std::invalid_argument(
            "communication and sensing CSI lengths must match");
    }
    for (const double gain : sensing_power_gains) {
        if (!(gain > 0.0) || !std::isfinite(gain)) {
            throw std::invalid_argument(
                "sensing power gains must be finite and positive");
        }
    }
    const auto minimum_power = make_minimum_power_matrix(
        communication_power_gains, config);
    CandidateSolution best;
    Phase2OptimizerDiagnostics diagnostics;
    if (config.paper_mf && (mode != SensingFilterMode::MatchedFilter ||
        coherent_variance(config) != 1.0 / config.coherent_symbols ||
        std::any_of(sensing_power_gains.begin(), sensing_power_gains.end(),
                    [](double v) { return v != 1.0; })))
        throw std::invalid_argument("paper MF requires 1/M and unweighted payload carriers");
    if (config.paper_mf && !config.uniform_power) {
        best = run_projected_subgradient(config, mode, minimum_power, sensing_power_gains,
                                         communication_power_gains.size(), &budget);
    } else if (config.uniform_power) {
        best = uniform_solution(config, mode, minimum_power, sensing_power_gains, &budget);
    } else {
        best = run_projected_subgradient(
            config, mode, minimum_power, sensing_power_gains,
            communication_power_gains.size(), &budget);
        // Cheap feasible incumbents: a changed BER table must not make an
        // available single-alphabet plan disappear between dual grid points.
        for (std::size_t j = 0; j < constellation_catalog().size(); ++j) {
            budget.check();
            if (constellation_catalog()[j].bits_per_symbol < config.minimum_average_rate) continue;
            const auto constant = project_selection(config, mode, minimum_power,
                std::vector<std::size_t>(communication_power_gains.size(), j), sensing_power_gains);
            if (improves(constant, best)) best = constant;
        }
        const auto refined = refine_dual_solution(
            config, mode, minimum_power, sensing_power_gains,
            communication_power_gains.size(), diagnostics, &budget);
        if (improves(refined, best)) {
            best = refined;
        }
        // Restricted experiments must never lose a feasible uniform reference
        // solely because the dual search failed to recover it.
        if (!config.allowed_constellations.empty()) {
            const auto uniform = uniform_solution(config, mode, minimum_power, sensing_power_gains, &budget);
            if (uniform.feasible) {
                const auto projected = project_selection(config, mode, minimum_power,
                    uniform.selection, sensing_power_gains);
                if (improves(projected, best)) best = projected;
                if (improves(uniform, best)) best = uniform;
            }
        }
    }
    if (!best.feasible) {
        explain_allocation_failure(config, minimum_power);
    }

    Phase2OptimizationResult result;
    budget.check();
    result.communication_ber_enforced = config.enforce_communication_ber;
    result.plan.plan_id = config.plan_id;
    result.plan.activation_frame = 0;
    result.plan.sensing_mode = mode;
    result.plan.average_power = config.average_power;
    result.plan.peak_power = config.peak_power;
    result.plan.minimum_average_rate = config.minimum_average_rate;
    result.plan.ber_threshold = config.ber_threshold;
    result.plan.coherent_symbols = config.coherent_symbols;
    result.plan.power_linear = best.power;
    result.plan.constellation_ids.reserve(best.selection.size());
    for (const std::size_t selection : best.selection) {
        result.plan.constellation_ids.push_back(
            constellation_catalog()[selection].id);
    }
    require_valid_allocation_plan(
        result.plan, communication_power_gains.size(), 1.0e-7);

    result.ber_minimum_power = selected_lower_bounds(
        minimum_power,
        constellation_catalog().size(),
        best.selection);
    result.achieved_average_rate = best.rate;
    result.total_power = std::accumulate(
        best.power.begin(), best.power.end(), 0.0);
    result.maximum_power = *std::max_element(
        best.power.begin(), best.power.end());
    result.objective = best.objective;
    result.sensing_metric = evaluate_phase2_sensing_metric(
        config, result.plan);
    result.diagnostics = diagnostics;
    return result;
}

Phase2OptimizationResult optimize_frequency_selective_allocation(
    const std::vector<double>& channel_power_gains,
    SensingFilterMode mode,
    const Phase2OptimizerConfig& config)
{
    return optimize_frequency_selective_joint_allocation(
        channel_power_gains,
        std::vector<double>(channel_power_gains.size(), 1.0),
        mode,
        config);
}

Phase2OptimizationResult optimize_reciprocal_receiver_allocation(
    const std::vector<double>& communication_power_gains,
    const std::vector<double>& noise_weights,
    const Phase2OptimizerConfig& config) {
    std::vector<double> inverse_weights;
    inverse_weights.reserve(noise_weights.size());
    for (double weight : noise_weights) {
        if (!std::isfinite(weight) || weight <= 0.0)
            throw std::invalid_argument("RF receiver noise weights must be finite and positive");
        inverse_weights.push_back(1.0 / weight);
    }
    return optimize_frequency_selective_joint_allocation(communication_power_gains,
        inverse_weights, SensingFilterMode::ReciprocalFilter, config);
}

}  // namespace openisac::power_control
