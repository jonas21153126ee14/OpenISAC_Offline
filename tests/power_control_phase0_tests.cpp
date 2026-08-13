#include "power_control/AllocationPlan.hpp"
#include "power_control/Constellation.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using openisac::power_control::AllocationPlan;
using openisac::power_control::ConstellationDefinition;
using openisac::power_control::ConstellationId;
using openisac::power_control::SensingFilterMode;

class TestContext final {
public:
    void check(bool condition, const std::string& message) {
        ++checks_;
        if (!condition) {
            ++failures_;
            std::cerr << "FAIL: " << message << '\n';
        }
    }

    template <typename Callable>
    void expect_throw(Callable&& callable, const std::string& message) {
        ++checks_;
        try {
            callable();
            ++failures_;
            std::cerr << "FAIL: expected exception: " << message << '\n';
        } catch (const std::exception&) {
        }
    }

    int result() const {
        if (failures_ == 0) {
            std::cout << "PowerControlPhase0Tests: " << checks_ << " checks passed\n";
            return 0;
        }
        std::cerr << "PowerControlPhase0Tests: " << failures_ << " of " << checks_
                  << " checks failed\n";
        return 1;
    }

private:
    std::size_t checks_ = 0;
    std::size_t failures_ = 0;
};

bool near(double lhs, double rhs, double tolerance = 1.0e-12) {
    return std::abs(lhs - rhs) <= tolerance * std::max({1.0, std::abs(lhs), std::abs(rhs)});
}

unsigned int hamming_distance(std::uint16_t lhs, std::uint16_t rhs) {
    unsigned int count = 0;
    std::uint16_t value = lhs ^ rhs;
    while (value != 0U) {
        count += value & 1U;
        value >>= 1U;
    }
    return count;
}

void test_catalog(TestContext& test) {
    struct Expected {
        ConstellationId id;
        const char* name;
        std::size_t points;
        std::uint8_t bits;
        double fourth_moment;
        double inverse_second_moment;
    };
    const std::vector<Expected> expected{
        {ConstellationId::Qpsk, "QPSK", 4, 2, 1.0, 1.0},
        {ConstellationId::Qam16, "16QAM", 16, 4, 1.32, 1.8888888888888886},
        {ConstellationId::Qam64, "64QAM", 64, 6, 1.3809523809523816, 2.685417076573263},
        {ConstellationId::Qam256, "256QAM", 256, 8, 1.3952941176470584, 3.43713004025605},
        {ConstellationId::Apsk8, "8APSK", 8, 3, 1.6095890704165865, 2.5614037011388127},
        {ConstellationId::Apsk16, "16APSK", 16, 4, 1.146026871236573, 1.353814058171745},
        {ConstellationId::Apsk32, "32APSK", 32, 5, 1.2029629629629635, 1.3671875},
    };

    const auto& catalog = openisac::power_control::constellation_catalog();
    test.check(catalog.size() == expected.size(), "catalog contains all seven paper candidates");
    for (const auto& item : expected) {
        const auto& definition = openisac::power_control::constellation_definition(item.id);
        test.check(definition.name == item.name, std::string(item.name) + " name is stable");
        test.check(definition.points.size() == item.points, std::string(item.name) + " order is correct");
        test.check(definition.bits_per_symbol == item.bits, std::string(item.name) + " bit width is correct");
        test.check(
            near(definition.fourth_moment, item.fourth_moment),
            std::string(item.name) + " fourth moment matches MATLAB golden value");
        test.check(
            near(definition.inverse_second_moment, item.inverse_second_moment),
            std::string(item.name) + " inverse-energy moment matches MATLAB golden value");

        std::complex<double> mean{};
        double energy = 0.0;
        for (std::size_t label = 0; label < definition.points.size(); ++label) {
            const auto& point = openisac::power_control::point_for_label(
                definition, static_cast<std::uint16_t>(label));
            mean += point.symbol;
            energy += std::norm(point.symbol);
            test.check(
                openisac::power_control::nearest_bit_label(definition, point.symbol) == label,
                std::string(item.name) + " exact mapper/demapper round trip");
        }
        mean /= static_cast<double>(definition.points.size());
        energy /= static_cast<double>(definition.points.size());
        test.check(std::abs(mean) < 1.0e-12, std::string(item.name) + " is zero mean");
        test.check(near(energy, 1.0), std::string(item.name) + " has unit average energy");
        test.check(
            openisac::power_control::constellation_id_from_name(item.name) == item.id,
            std::string(item.name) + " name lookup round trip");
    }
    test.check(
        !openisac::power_control::constellation_id_from_name("1024QAM").has_value(),
        "unsupported name is rejected");
    test.check(
        !openisac::power_control::is_known_constellation_id(
            static_cast<ConstellationId>(999)),
        "unsupported numeric id is rejected");

    const auto& qam256 =
        openisac::power_control::constellation_definition(ConstellationId::Qam256);
    test.check(qam256.points.size() == 256, "256QAM is available for later runtime phases");

    const auto& qpsk =
        openisac::power_control::constellation_definition(ConstellationId::Qpsk);
    const double amplitude = std::sqrt(0.5);
    const std::vector<std::complex<double>> legacy_qpsk{
        {amplitude, amplitude},
        {amplitude, -amplitude},
        {-amplitude, amplitude},
        {-amplitude, -amplitude},
    };
    for (std::size_t label = 0; label < legacy_qpsk.size(); ++label) {
        test.check(
            std::abs(qpsk.points[label].symbol - legacy_qpsk[label]) < 1.0e-12,
            "QPSK labels match the existing OpenISAC QPSKModulator");
    }
}

void check_qam_gray_neighbors(
    TestContext& test,
    const ConstellationDefinition& definition)
{
    for (const auto& point : definition.points) {
        double horizontal_distance = 1.0e100;
        double vertical_distance = 1.0e100;
        const openisac::power_control::ConstellationPoint* horizontal = nullptr;
        const openisac::power_control::ConstellationPoint* vertical = nullptr;
        for (const auto& candidate : definition.points) {
            if (candidate.bit_label == point.bit_label) continue;
            if (near(candidate.symbol.imag(), point.symbol.imag())) {
                const double distance = std::abs(candidate.symbol.real() - point.symbol.real());
                if (distance < horizontal_distance) {
                    horizontal_distance = distance;
                    horizontal = &candidate;
                }
            }
            if (near(candidate.symbol.real(), point.symbol.real())) {
                const double distance = std::abs(candidate.symbol.imag() - point.symbol.imag());
                if (distance < vertical_distance) {
                    vertical_distance = distance;
                    vertical = &candidate;
                }
            }
        }
        test.check(
            horizontal != nullptr && hamming_distance(point.bit_label, horizontal->bit_label) == 1,
            definition.name + " nearest horizontal neighbor is Gray labeled");
        test.check(
            vertical != nullptr && hamming_distance(point.bit_label, vertical->bit_label) == 1,
            definition.name + " nearest vertical neighbor is Gray labeled");
    }
}

void test_qam_gray_labels(TestContext& test) {
    check_qam_gray_neighbors(
        test, openisac::power_control::constellation_definition(ConstellationId::Qpsk));
    check_qam_gray_neighbors(
        test, openisac::power_control::constellation_definition(ConstellationId::Qam16));
    check_qam_gray_neighbors(
        test, openisac::power_control::constellation_definition(ConstellationId::Qam64));
    check_qam_gray_neighbors(
        test, openisac::power_control::constellation_definition(ConstellationId::Qam256));
}

AllocationPlan valid_plan() {
    AllocationPlan plan;
    plan.plan_id = 42;
    plan.activation_frame = 1000;
    plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    plan.constellation_ids = {
        ConstellationId::Qam64,
        ConstellationId::Qam256,
        ConstellationId::Apsk32,
        ConstellationId::Qam256,
        ConstellationId::Qam64,
        ConstellationId::Apsk16,
        ConstellationId::Qam256,
        ConstellationId::Apsk32,
    };
    plan.power_linear = {4.0, 5.0, 6.0, 7.0, 8.0, 7.0, 6.0, 5.0};
    plan.average_power = 6.0;
    plan.peak_power = 10.0;
    plan.minimum_average_rate = 6.0;
    plan.ber_threshold = 1.0e-4;
    plan.coherent_symbols = 16;
    return plan;
}

void test_plan_validation(TestContext& test) {
    const auto baseline = valid_plan();
    test.check(
        openisac::power_control::validate_allocation_plan(baseline, 8).valid(),
        "paper-like allocation plan validates");
    test.check(
        near(openisac::power_control::allocation_average_power(baseline), 6.0),
        "allocation average power is computed");
    test.check(
        near(openisac::power_control::allocation_average_rate(baseline), 6.25),
        "allocation average rate is computed from constellation catalog");

    auto invalid = baseline;
    invalid.power_linear.pop_back();
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "mismatched allocation vectors are rejected");
    invalid = baseline;
    invalid.constellation_ids[0] = static_cast<ConstellationId>(999);
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "unknown constellation id is rejected");
    invalid = baseline;
    invalid.power_linear[0] = 0.0;
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "zero selected-subcarrier power is rejected");
    invalid = baseline;
    invalid.power_linear[0] = 11.0;
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "peak-power violation is rejected");
    invalid = baseline;
    invalid.average_power = 5.0;
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "average-power mismatch is rejected");
    invalid = baseline;
    invalid.minimum_average_rate = 7.0;
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "minimum-rate violation is rejected");
    invalid = baseline;
    invalid.ber_threshold = 0.5;
    test.check(
        !openisac::power_control::validate_allocation_plan(invalid).valid(),
        "invalid BER threshold is rejected");
    test.check(
        !openisac::power_control::validate_allocation_plan(baseline, 64).valid(),
        "OFDM fft-size mismatch is rejected");
}

void test_wire_round_trip(TestContext& test) {
    const auto plan = valid_plan();
    const auto bytes = openisac::power_control::serialize_allocation_plan(plan);
    test.check(bytes.size() == 64U + 12U * 8U, "wire payload has stable v1 size");
    test.check(
        bytes[0] == 'P' && bytes[1] == 'C' && bytes[2] == 'P' && bytes[3] == '0',
        "wire payload has Power_Control_Phase0 magic");
    const auto decoded = openisac::power_control::deserialize_allocation_plan(bytes);
    test.check(decoded.plan_id == plan.plan_id, "wire round trip preserves plan id");
    test.check(
        decoded.activation_frame == plan.activation_frame,
        "wire round trip preserves activation frame");
    test.check(decoded.sensing_mode == plan.sensing_mode, "wire round trip preserves sensing mode");
    test.check(
        decoded.constellation_ids == plan.constellation_ids,
        "wire round trip preserves per-subcarrier constellation ids");
    test.check(decoded.power_linear == plan.power_linear, "wire round trip preserves exact powers");
    test.check(decoded.coherent_symbols == 16, "wire round trip preserves coherent symbol count");

    auto corrupt = bytes;
    corrupt[0] = 'X';
    test.expect_throw(
        [&] { (void)openisac::power_control::deserialize_allocation_plan(corrupt); },
        "invalid wire magic is rejected");
    corrupt = bytes;
    corrupt[4] = 2;
    test.expect_throw(
        [&] { (void)openisac::power_control::deserialize_allocation_plan(corrupt); },
        "unknown wire version is rejected");
    test.expect_throw(
        [&] {
            (void)openisac::power_control::deserialize_allocation_plan(
                bytes.data(), bytes.size() - 1U);
        },
        "truncated wire payload is rejected");
}

}  // namespace

int main() {
    TestContext test;
    test_catalog(test);
    test_qam_gray_labels(test);
    test_plan_validation(test);
    test_wire_round_trip(test);
    return test.result();
}
