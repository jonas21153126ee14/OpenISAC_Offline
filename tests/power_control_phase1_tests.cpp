#include "power_control/Phase1Modem.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <exception>
#include <iostream>
#include <limits>
#include <random>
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

pc::AllocationPlan make_plan(
    const std::vector<pc::ConstellationId>& ids,
    const std::vector<double>& powers,
    std::uint64_t plan_id = 0x1020304050607080ULL)
{
    pc::AllocationPlan plan;
    plan.plan_id = plan_id;
    plan.constellation_ids = ids;
    plan.power_linear = powers;
    plan.average_power = pc::allocation_average_power(plan);
    plan.peak_power = *std::max_element(powers.begin(), powers.end());
    plan.minimum_average_rate = 0.0;
    plan.ber_threshold = 1.0e-4;
    plan.coherent_symbols = 16;
    pc::require_valid_allocation_plan(plan, ids.size());
    return plan;
}

std::vector<std::uint8_t> random_bits(
    std::size_t count,
    std::mt19937& rng)
{
    std::vector<std::uint8_t> bits(count);
    std::uniform_int_distribution<int> bit(0, 1);
    for (auto& value : bits) value = static_cast<std::uint8_t>(bit(rng));
    return bits;
}

void test_mixed_bit_exact_loopback() {
    const std::vector<pc::ConstellationId> ids = {
        pc::ConstellationId::Qpsk,
        pc::ConstellationId::Qam16,
        pc::ConstellationId::Qam64,
        pc::ConstellationId::Qam256,
        pc::ConstellationId::Apsk8,
        pc::ConstellationId::Apsk16,
        pc::ConstellationId::Apsk32,
    };
    const std::vector<double> powers =
        {0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0};
    const auto plan = make_plan(ids, powers);
    std::vector<int> resources;
    for (int repeat = 0; repeat < 40; ++repeat) {
        for (int subcarrier = 0; subcarrier < 7; ++subcarrier) {
            resources.push_back(subcarrier);
        }
    }

    std::mt19937 rng(0x504831U);
    const std::size_t bit_count =
        pc::payload_capacity_bits(plan, resources) - 3U;
    const auto tx_bits = random_bits(bit_count, rng);
    const auto mapped = pc::map_payload_bits(plan, resources, 0, tx_bits);
    check(
        mapped.consumed_bits == tx_bits.size(),
        "mixed mapper consumes every requested bit");
    check(
        mapped.resource_elements == mapped.symbols.size(),
        "mixed mapper RE count matches symbol count");
    check(
        mapped.resource_elements == mapped.labels.size(),
        "mixed mapper label count matches symbol count");
    check(
        mapped.padded_bits == 3U,
        "mixed mapper zero-pads only the unused bits in its last RE");

    const auto hard = pc::hard_demodulate_payload_bits(
        plan, resources, 0, mapped.symbols, tx_bits.size());
    check(
        hard == tx_bits,
        "all seven Phase 0 constellations hard-loop back bit exactly");

    std::vector<float> llrs;
    pc::append_payload_max_log_llrs(
        plan,
        resources,
        0,
        mapped.symbols.data(),
        mapped.symbols.size(),
        tx_bits.size(),
        1.0e-3,
        llrs);
    check(
        llrs.size() == tx_bits.size(),
        "mixed demapper emits one LLR per coded bit");
    for (std::size_t bit = 0; bit < tx_bits.size(); ++bit) {
        check(std::isfinite(llrs[bit]), "noiseless mixed LLR is finite");
        check(
            (llrs[bit] < 0.0F) == (tx_bits[bit] != 0),
            "mixed max-log LLR sign follows OpenISAC decoder convention");
    }
}

void test_qpsk_regression() {
    const auto plan = make_plan({pc::ConstellationId::Qpsk}, {1.0});
    const std::vector<int> resources = {0, 0, 0, 0};
    const float a = static_cast<float>(1.0 / std::sqrt(2.0));
    const std::vector<std::complex<float>> legacy = {
        {a, a}, {a, -a}, {-a, a}, {-a, -a}};
    for (std::uint16_t label = 0; label < 4; ++label) {
        const std::vector<std::uint8_t> bits = {
            static_cast<std::uint8_t>((label >> 1U) & 1U),
            static_cast<std::uint8_t>(label & 1U)};
        const auto mapped =
            pc::map_payload_bits(plan, resources, label, bits);
        check(mapped.symbols.size() == 1, "QPSK regression maps one RE");
        check(
            std::abs(mapped.symbols[0] - legacy[label]) < 1.0e-6F,
            "disabled-compatible QPSK label order is bit exact");
    }
}

void test_physical_re_offsets() {
    const std::vector<pc::ConstellationId> ids = {
        pc::ConstellationId::Qpsk,
        pc::ConstellationId::Qam16,
        pc::ConstellationId::Qam64,
        pc::ConstellationId::Qam256,
        pc::ConstellationId::Apsk8,
        pc::ConstellationId::Apsk16,
        pc::ConstellationId::Apsk32,
    };
    const auto plan =
        make_plan(ids, {1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6});
    std::vector<int> resources(1200);
    for (std::size_t index = 0; index < resources.size(); ++index) {
        resources[index] =
            static_cast<int>((index * 5U + 3U) % ids.size());
    }
    std::mt19937 rng(0x52454f46U);
    const auto packet1_bits = random_bits(1008, rng);
    const auto packet1 =
        pc::map_payload_bits(plan, resources, 128, packet1_bits);
    const std::size_t packet2_first =
        128 + packet1.resource_elements + 128;
    const auto packet2_bits = random_bits(2016, rng);
    const auto packet2 = pc::map_payload_bits(
        plan, resources, packet2_first, packet2_bits);
    check(
        pc::hard_demodulate_payload_bits(
            plan, resources, 128, packet1.symbols, packet1_bits.size()) ==
            packet1_bits,
        "first LDPC payload maps correctly after its 128 control RE");
    check(
        pc::hard_demodulate_payload_bits(
            plan,
            resources,
            packet2_first,
            packet2.symbols,
            packet2_bits.size()) == packet2_bits,
        "later packet uses its absolute physical-RE/subcarrier offset");
}

struct ErrorRates {
    double ber = 0.0;
    double ser = 0.0;
};

ErrorRates awgn_trial(
    pc::ConstellationId id,
    double snr_db,
    std::uint32_t seed,
    std::size_t symbol_count)
{
    const auto plan = make_plan({id}, {1.0}, seed);
    const auto& definition = pc::constellation_definition(id);
    std::vector<int> resources(symbol_count, 0);
    std::mt19937 rng(seed);
    const auto bits =
        random_bits(symbol_count * definition.bits_per_symbol, rng);
    const auto mapped = pc::map_payload_bits(plan, resources, 0, bits);
    const double noise_variance = std::pow(10.0, -snr_db / 10.0);
    std::normal_distribution<float> noise(
        0.0F,
        static_cast<float>(std::sqrt(noise_variance / 2.0)));
    std::vector<std::complex<float>> received = mapped.symbols;
    for (auto& sample : received) {
        sample += std::complex<float>(noise(rng), noise(rng));
    }
    const auto hard = pc::hard_demodulate_payload_bits(
        plan, resources, 0, received, bits.size());

    std::size_t bit_errors = 0;
    std::size_t symbol_errors = 0;
    for (std::size_t symbol = 0; symbol < symbol_count; ++symbol) {
        bool symbol_error = false;
        for (std::size_t bit = 0; bit < definition.bits_per_symbol; ++bit) {
            const std::size_t index =
                symbol * definition.bits_per_symbol + bit;
            if (hard[index] != bits[index]) {
                ++bit_errors;
                symbol_error = true;
            }
        }
        if (symbol_error) ++symbol_errors;
    }
    return {
        static_cast<double>(bit_errors) / static_cast<double>(bits.size()),
        static_cast<double>(symbol_errors) /
            static_cast<double>(symbol_count)};
}

void test_awgn_sweeps() {
    const std::vector<pc::ConstellationId> ids = {
        pc::ConstellationId::Qpsk,
        pc::ConstellationId::Qam16,
        pc::ConstellationId::Qam64,
        pc::ConstellationId::Qam256,
        pc::ConstellationId::Apsk8,
        pc::ConstellationId::Apsk16,
        pc::ConstellationId::Apsk32,
    };
    std::uint32_t seed = 100;
    for (const auto id : ids) {
        const auto low = awgn_trial(id, 3.0, seed++, 12000);
        const auto high = awgn_trial(id, 35.0, seed++, 12000);
        check(
            high.ber < low.ber,
            std::string(pc::to_string(id)) + " AWGN BER improves with SNR");
        check(
            high.ser < low.ser,
            std::string(pc::to_string(id)) + " AWGN SER improves with SNR");
        check(
            high.ber < 1.0e-3,
            std::string(pc::to_string(id)) + " high-SNR BER converges");
    }
}

void test_256qam_llr_limits() {
    const auto plan =
        make_plan({pc::ConstellationId::Qam256}, {2.5});
    std::vector<int> resources(4096, 0);
    std::mt19937 rng(256);
    const auto bits = random_bits(resources.size() * 8U, rng);
    const auto mapped = pc::map_payload_bits(plan, resources, 0, bits);
    std::normal_distribution<float> noise(0.0F, 10.0F);
    auto received = mapped.symbols;
    for (auto& value : received) {
        value += std::complex<float>(noise(rng), noise(rng));
    }
    std::vector<float> llrs;
    pc::append_payload_max_log_llrs(
        plan,
        resources,
        0,
        received.data(),
        received.size(),
        bits.size(),
        100.0,
        llrs);
    check(
        llrs.size() == bits.size(),
        "256QAM low-SNR path emits complete LLR vector");
    check(
        std::all_of(llrs.begin(), llrs.end(), [](float value) {
            return std::isfinite(value) && std::abs(value) <= 1.0e6F;
        }),
        "256QAM low-SNR LLRs contain no NaN/Inf/overflow");
}

void test_capacity_and_contract_failures() {
    const auto plan = make_plan(
        {pc::ConstellationId::Qpsk, pc::ConstellationId::Qam256},
        {1.0, 1.0});
    const std::vector<int> resources = {0, 1, 0, 1};
    check(
        pc::payload_capacity_bits(plan, resources) == 20U,
        "payload capacity sums per-RE bits_per_symbol");
    check(
        pc::payload_resource_elements_for_bits(
            plan, resources, 0, 10U) == 2U,
        "mixed packet sizing stops at exact capacity");
    check(
        pc::payload_resource_elements_for_bits(
            plan, resources, 1, 9U) == 2U,
        "mixed packet sizing accounts for final-RE padding");
    check_throws<std::length_error>(
        [&] {
            (void)pc::payload_resource_elements_for_bits(
                plan, resources, 3, 9U);
        },
        "oversized payload is rejected before grid mapping");
    check_throws<std::out_of_range>(
        [&] {
            const std::vector<int> bad = {2};
            (void)pc::payload_capacity_bits(plan, bad);
        },
        "missing plan subcarrier is rejected");
    check_throws<std::invalid_argument>(
        [&] {
            std::vector<float> llrs;
            const std::complex<float> sample{};
            pc::append_payload_max_log_llrs(
                plan, resources, 0, &sample, 1, 2, 0.0, llrs);
        },
        "non-positive noise variance is rejected");

    auto changed = plan;
    changed.power_linear[1] = 1.25;
    changed.average_power = pc::allocation_average_power(changed);
    changed.peak_power = 1.25;
    check(
        pc::allocation_plan_tag(plan) == pc::allocation_plan_tag(plan),
        "plan tag is deterministic");
    check(
        pc::allocation_plan_tag(plan) != pc::allocation_plan_tag(changed),
        "plan tag detects allocation mismatch");
}

}  // namespace

int main() {
    test_mixed_bit_exact_loopback();
    test_qpsk_regression();
    test_physical_re_offsets();
    test_awgn_sweeps();
    test_256qam_llr_limits();
    test_capacity_and_contract_failures();
    std::cout << "Power_Control_Phase1: " << checks << " checks, "
              << failures << " failures\n";
    return failures == 0 ? 0 : 1;
}
