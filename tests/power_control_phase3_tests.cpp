#include "power_control/Phase3BsController.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <exception>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace pc = openisac::power_control;

namespace {

int failures = 0;
std::size_t checks = 0;

void check(bool condition, const std::string& message) {
    ++checks;
    if (!condition) {
        ++failures;
        std::cerr << "FAIL: " << message << '\n';
    }
}

bool near(double left, double right, double tolerance = 1.0e-10) {
    return std::abs(left - right) <= tolerance;
}

template <typename Exception, typename Function>
void check_throws(Function&& function, const std::string& message) {
    ++checks;
    try {
        function();
    } catch (const Exception&) {
        return;
    } catch (const std::exception& error) {
        ++failures;
        std::cerr << "FAIL: " << message
                  << " (wrong exception: " << error.what() << ")\n";
        return;
    }
    ++failures;
    std::cerr << "FAIL: " << message << " (no exception)\n";
}

std::vector<std::complex<float>> channel_from_power(
    const std::vector<double>& power)
{
    std::vector<std::complex<float>> result;
    result.reserve(power.size());
    for (const double value : power) {
        result.emplace_back(static_cast<float>(std::sqrt(value)), 0.0F);
    }
    return result;
}

pc::Phase3BsConfig fast_config() {
    pc::Phase3BsConfig config;
    config.csi_ewma_alpha = 0.5;
    config.csi_min_observations = 2;
    config.update_interval_frames = 3;
    config.target_mean_gain = 2.0;
    config.channel_gain_floor = 1.0e-9;
    config.activation_lead_frames = 32;
    config.plan_id_base = 3000;
    config.optimizer.average_power = 1.0;
    config.optimizer.peak_power = 2.0;
    config.optimizer.minimum_average_rate = 2.0;
    config.optimizer.communication_noise = 0.001;
    config.optimizer.bilevel_max_iterations = 100;
    config.optimizer.dual_search_rate_samples = 31;
    config.optimizer.dual_search_power_samples = 41;
    return config;
}

void test_csi_accumulator() {
    auto config = fast_config();
    pc::Phase3CsiAccumulator accumulator(config, 4);
    const auto first = channel_from_power({1.0, 2.0, 3.0, 4.0});
    const auto second = channel_from_power({3.0, 4.0, 5.0, 6.0});

    check(
        !accumulator.ingest_channel_estimate(
            first.data(), first.size(), 10).has_value(),
        "CSI warm-up suppresses the first estimate");
    const auto snapshot = accumulator.ingest_channel_estimate(
        second.data(), second.size(), 11);
    check(snapshot.has_value(), "CSI emits after the configured warm-up");
    if (snapshot.has_value()) {
        check(snapshot->source_air_frame == 11, "CSI keeps its source frame");
        check(snapshot->observation_count == 2, "CSI counts observations");
        check(snapshot->update_sequence == 0, "first CSI update sequence is zero");
        check(near(snapshot->raw_mean_gain, 3.5, 1.0e-6), "CSI EWMA mean is correct");
        check(near(snapshot->normalized_mean_gain, 2.0, 1.0e-12), "CSI mean normalization is exact");
        check(near(snapshot->minimum_gain, 8.0 / 7.0, 1.0e-6), "CSI minimum is recorded");
        check(near(snapshot->maximum_gain, 20.0 / 7.0, 1.0e-6), "CSI maximum is recorded");
    }

    check(
        !accumulator.ingest_channel_estimate(
            second.data(), second.size(), 12).has_value(),
        "CSI update interval suppresses observation 3");
    check(
        !accumulator.ingest_channel_estimate(
            second.data(), second.size(), 13).has_value(),
        "CSI update interval suppresses observation 4");
    const auto next = accumulator.ingest_channel_estimate(
        second.data(), second.size(), 14);
    check(next.has_value(), "CSI emits again at the update interval");
    if (next.has_value()) {
        check(next->update_sequence == 1, "CSI sequence increments");
    }

    check_throws<std::invalid_argument>(
        [&] {
            (void)accumulator.ingest_channel_estimate(
                first.data(), first.size() - 1, 15);
        },
        "CSI length mismatch is rejected");
    auto invalid = first;
    invalid[0] = {std::numeric_limits<float>::quiet_NaN(), 0.0F};
    check_throws<std::invalid_argument>(
        [&] {
            (void)accumulator.ingest_channel_estimate(
                invalid.data(), invalid.size(), 15);
        },
        "non-finite CSI is rejected");

    accumulator.reset();
    check(accumulator.observation_count() == 0, "CSI reset clears observations");
}

void test_candidate_generation() {
    auto config = fast_config();
    pc::Phase3CsiSnapshot snapshot;
    snapshot.channel_power_gains.assign(64, 1.0);
    snapshot.source_air_frame = 100;
    snapshot.observation_count = 8;
    snapshot.update_sequence = 7;
    snapshot.raw_mean_gain = 1.0;
    snapshot.normalized_mean_gain = 1.0;
    snapshot.minimum_gain = 1.0;
    snapshot.maximum_gain = 1.0;

    const auto candidate = pc::generate_phase3_plan_candidate(snapshot, config);
    const auto& plan = candidate.optimization.plan;
    check(plan.plan_id == 3007, "candidate plan id uses update sequence");
    check(plan.activation_frame == 132, "candidate activation includes lead frames");
    check(plan.sensing_mode == pc::SensingFilterMode::MatchedFilter, "candidate keeps MF mode");
    check(plan.constellation_ids.size() == 64, "candidate covers every subcarrier");
    check(
        std::all_of(
            plan.constellation_ids.begin(),
            plan.constellation_ids.end(),
            [](pc::ConstellationId id) {
                return id == pc::ConstellationId::Qpsk;
            }),
        "flat minimum-rate CSI selects QPSK");
    check(near(candidate.optimization.total_power, 64.0, 1.0e-8), "candidate preserves total power");
    check(std::isfinite(candidate.matched_filter_metric), "MF metric is finite");
    check(std::isfinite(candidate.reciprocal_filter_metric), "RF metric is finite");
    check(candidate.status == "candidate_not_applied", "candidate remains diagnostic-only");

    config.sensing_mode = pc::SensingFilterMode::ReciprocalFilter;
    const auto rf = pc::generate_phase3_plan_candidate(snapshot, config);
    check(rf.optimization.plan.sensing_mode == pc::SensingFilterMode::ReciprocalFilter, "RF mode reaches optimizer");
}

void test_configuration_failures() {
    auto invalid = fast_config();
    invalid.csi_ewma_alpha = 0.0;
    check_throws<std::invalid_argument>(
        [&] { pc::require_valid_phase3_bs_config(invalid, 64); },
        "zero CSI EWMA alpha is rejected");

    invalid = fast_config();
    invalid.optimizer.peak_power = 0.5;
    check_throws<std::invalid_argument>(
        [&] { pc::require_valid_phase3_bs_config(invalid, 64); },
        "optimizer peak below average is rejected");

    check_throws<std::invalid_argument>(
        [&] { pc::require_valid_phase3_bs_config(fast_config(), 1); },
        "single-subcarrier Phase 3 config is rejected");
}

}  // namespace

int main() {
    test_csi_accumulator();
    test_candidate_generation();
    test_configuration_failures();
    std::cout << "Power_Control_Phase3: " << checks
              << " checks, " << failures << " failures\n";
    return failures == 0 ? 0 : 1;
}
