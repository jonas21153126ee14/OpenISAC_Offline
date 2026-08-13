#include "power_control/Phase2Optimizer.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <exception>
#include <iostream>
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

bool near(double left, double right, double tolerance) {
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

const std::vector<double>& case2_channel_gains() {
    static const std::vector<double> gains = {
        2.50676, 2.33784, 2.32432, 2.22297, 2.16216, 2.13176,
        2.10811, 2.07432, 2.06081, 1.98649, 1.93919, 1.81081,
        1.78378, 1.71622, 1.70946, 1.54730, 1.48649, 1.42568,
        1.40541, 1.31757, 1.18919, 1.18243, 1.14189, 1.09459,
        0.99324, 0.96622, 0.94595, 0.93243, 0.89189, 0.81757,
        0.80405, 0.77703, 0.77703, 0.74324, 0.71284, 0.66892,
        0.64189, 0.57432, 0.48649, 0.48649, 0.43919, 0.39865,
        0.39865, 0.39189, 0.37838, 0.37838, 0.37162, 0.35811,
        0.35811, 0.27703, 0.22973, 0.22973, 0.21622, 0.19595,
        0.17568, 0.14865, 0.13514, 0.11486, 0.10811, 0.08784,
        0.08108, 0.02300, 0.01350, 0.01310,
    };
    return gains;
}

void check_block(
    const pc::AllocationPlan& plan,
    std::size_t first,
    std::size_t last,
    pc::ConstellationId expected,
    const std::string& label)
{
    check(last < plan.constellation_ids.size(), label + " block is in range");
    if (last >= plan.constellation_ids.size()) return;
    for (std::size_t index = first; index <= last; ++index) {
        check(plan.constellation_ids[index] == expected, label);
    }
}

void check_constraints(
    const pc::Phase2OptimizationResult& result,
    const pc::Phase2OptimizerConfig& config,
    const std::string& label)
{
    const std::size_t count = result.plan.power_linear.size();
    check(count == case2_channel_gains().size(), label + " has 64 subcarriers");
    check(
        pc::validate_allocation_plan(result.plan, count, 1.0e-7).valid(),
        label + " AllocationPlan validates");
    check(
        near(result.total_power, count * config.average_power, 1.0e-7),
        label + " enforces exact total power");
    check(
        near(result.achieved_average_rate, config.minimum_average_rate, 1.0e-12),
        label + " meets the active minimum-rate boundary");
    check(
        result.maximum_power <= config.peak_power + 1.0e-8,
        label + " respects peak power");
    check(
        result.ber_minimum_power.size() == count,
        label + " exposes one selected BER lower bound per subcarrier");
    if (result.ber_minimum_power.size() == count) {
        for (std::size_t index = 0; index < count; ++index) {
            check(
                result.plan.power_linear[index] + 1.0e-8 >=
                    result.ber_minimum_power[index],
                label + " satisfies every BER lower bound");
        }
    }
    check(
        result.diagnostics.used_dual_refinement,
        label + " uses deterministic dual refinement");
    check(
        result.diagnostics.evaluated_candidates > 0,
        label + " evaluates feasible dual candidates");
    check(std::isfinite(result.objective), label + " objective is finite");
    check(std::isfinite(result.sensing_metric), label + " metric is finite");
}

void test_case2_reference() {
    pc::Phase2OptimizerConfig config;
    config.plan_id = 2002;
    const auto mf = pc::optimize_frequency_selective_allocation(
        case2_channel_gains(), pc::SensingFilterMode::MatchedFilter, config);
    config.plan_id = 2003;
    const auto rf = pc::optimize_frequency_selective_allocation(
        case2_channel_gains(), pc::SensingFilterMode::ReciprocalFilter, config);

    check_constraints(mf, config, "MF");
    check_constraints(rf, config, "RF");

    check_block(mf.plan, 0, 19, pc::ConstellationId::Qam256, "MF 256QAM block");
    check_block(mf.plan, 20, 46, pc::ConstellationId::Qam64, "MF 64QAM block");
    check_block(mf.plan, 47, 48, pc::ConstellationId::Apsk32, "MF 32APSK block");
    check_block(mf.plan, 49, 58, pc::ConstellationId::Apsk16, "MF 16APSK block");
    check_block(mf.plan, 59, 59, pc::ConstellationId::Qam16, "MF 16QAM block");
    check_block(mf.plan, 60, 63, pc::ConstellationId::Qpsk, "MF QPSK block");

    check_block(rf.plan, 0, 24, pc::ConstellationId::Qam256, "RF 256QAM block");
    check_block(rf.plan, 25, 43, pc::ConstellationId::Apsk32, "RF first 32APSK block");
    check_block(rf.plan, 44, 49, pc::ConstellationId::Qam64, "RF 64QAM block");
    check_block(rf.plan, 50, 52, pc::ConstellationId::Apsk32, "RF second 32APSK block");
    check_block(rf.plan, 53, 60, pc::ConstellationId::Apsk16, "RF 16APSK block");
    check_block(rf.plan, 61, 63, pc::ConstellationId::Qpsk, "RF QPSK block");

    check(
        near(mf.maximum_power, 9.92459435263027, 1.0e-7),
        "MF maximum power matches frozen MATLAB Case 2");
    check(
        near(rf.maximum_power, 9.98439251733359, 1.0e-7),
        "RF maximum power matches frozen MATLAB Case 2");
    check(
        near(mf.sensing_metric, 1670.9162, 1.0e-3),
        "MF sensing metric matches frozen MATLAB Case 2");
    check(
        near(rf.sensing_metric, 2627.984, 1.0e-3),
        "RF sensing metric matches frozen MATLAB Case 2");
    check(
        mf.plan.constellation_ids != rf.plan.constellation_ids,
        "MF and RF optimize separate allocations");

    const auto encoded = pc::serialize_allocation_plan(mf.plan);
    const auto decoded = pc::deserialize_allocation_plan(encoded);
    check(
        decoded.constellation_ids == mf.plan.constellation_ids,
        "Phase 2 output reuses the Phase 0 wire contract");
    check(
        decoded.power_linear == mf.plan.power_linear,
        "Phase 2 power survives wire round trip exactly");

    std::cout << "Phase2 MF: rate=" << mf.achieved_average_rate
              << " max_power=" << mf.maximum_power
              << " metric=" << mf.sensing_metric
              << " candidates=" << mf.diagnostics.evaluated_candidates
              << '\n';
    std::cout << "Phase2 RF: rate=" << rf.achieved_average_rate
              << " max_power=" << rf.maximum_power
              << " metric=" << rf.sensing_metric
              << " candidates=" << rf.diagnostics.evaluated_candidates
              << '\n';
}

void test_ber_thresholds_and_failures() {
    const double qpsk = pc::required_symbol_snr(
        pc::ConstellationId::Qpsk, 1.0e-4);
    const double qam16 = pc::required_symbol_snr(
        pc::ConstellationId::Qam16, 1.0e-4);
    const double qam64 = pc::required_symbol_snr(
        pc::ConstellationId::Qam64, 1.0e-4);
    const double qam256 = pc::required_symbol_snr(
        pc::ConstellationId::Qam256, 1.0e-4);
    check(qpsk > 0.0, "QPSK BER threshold is positive");
    check(qpsk < qam16 && qam16 < qam64 && qam64 < qam256,
          "square-QAM BER power increases with constellation order");
    check(
        near(
            pc::minimum_power_for_ber(
                pc::ConstellationId::Qpsk, 2.0, 1.0e-4, 0.0094),
            qpsk * 0.0094 / 2.0,
            1.0e-12),
        "minimum power follows gamma*noise/channel_gain");

    check_throws<std::invalid_argument>(
        [] {
            (void)pc::optimize_frequency_selective_allocation(
                {1.0, -1.0}, pc::SensingFilterMode::MatchedFilter);
        },
        "negative channel gain is rejected");
    check_throws<std::runtime_error>(
        [] {
            std::vector<double> gains(64, 0.0);
            (void)pc::optimize_frequency_selective_allocation(
                gains, pc::SensingFilterMode::MatchedFilter);
        },
        "BER-infeasible channel is rejected");
    check_throws<std::invalid_argument>(
        [] {
            pc::Phase2OptimizerConfig config;
            config.minimum_average_rate = 9.0;
            (void)pc::optimize_frequency_selective_allocation(
                std::vector<double>(64, 1.0),
                pc::SensingFilterMode::ReciprocalFilter,
                config);
        },
        "rate above the catalog maximum is rejected");
}

void test_openisac_fft_size() {
    pc::Phase2OptimizerConfig config;
    config.average_power = 1.0;
    config.peak_power = 2.0;
    config.minimum_average_rate = 2.0;
    config.bilevel_max_iterations = 100;
    config.dual_search_power_samples = 41;
    config.dual_search_rate_samples = 31;
    config.plan_id = 2102;
    const auto result = pc::optimize_frequency_selective_allocation(
        std::vector<double>(1024, 1.0),
        pc::SensingFilterMode::MatchedFilter,
        config);
    check(
        result.plan.constellation_ids.size() == 1024,
        "Phase 2 supports the OpenISAC 1024-subcarrier FFT size");
    check(
        std::all_of(
            result.plan.constellation_ids.begin(),
            result.plan.constellation_ids.end(),
            [](pc::ConstellationId id) {
                return id == pc::ConstellationId::Qpsk;
            }),
        "flat high-quality minimum-rate channel selects QPSK");
    check(
        near(result.total_power, 1024.0, 1.0e-7),
        "1024-subcarrier simulation preserves total power");
}

}  // namespace

int main() {
    test_case2_reference();
    test_ber_thresholds_and_failures();
    test_openisac_fft_size();
    std::cout << "Power_Control_Phase2: " << checks << " checks, "
              << failures << " failures\n";
    return failures == 0 ? 0 : 1;
}
