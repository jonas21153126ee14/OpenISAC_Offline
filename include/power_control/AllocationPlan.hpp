#pragma once

#include "power_control/Constellation.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace openisac::power_control {

inline constexpr const char* kPowerControlPhase0Contract = "Power_Control_Phase0";
inline constexpr std::uint16_t kAllocationPlanWireVersion = 1;

enum class SensingFilterMode : std::uint8_t {
    MatchedFilter = 0,
    ReciprocalFilter = 1,
};

const char* to_string(SensingFilterMode mode) noexcept;

struct AllocationPlan {
    std::uint64_t plan_id = 0;
    std::uint64_t activation_frame = 0;
    SensingFilterMode sensing_mode = SensingFilterMode::MatchedFilter;
    std::vector<ConstellationId> constellation_ids;
    std::vector<double> power_linear;
    double average_power = 1.0;
    double peak_power = 1.0;
    double minimum_average_rate = 0.0;
    double ber_threshold = 1.0e-4;
    std::uint32_t coherent_symbols = 1;
};

struct AllocationPlanValidation {
    std::vector<std::string> errors;

    bool valid() const noexcept { return errors.empty(); }
    std::string message() const;
};

AllocationPlanValidation validate_allocation_plan(
    const AllocationPlan& plan,
    std::size_t expected_subcarriers = 0,
    double tolerance = 1.0e-9);
void require_valid_allocation_plan(
    const AllocationPlan& plan,
    std::size_t expected_subcarriers = 0,
    double tolerance = 1.0e-9);

double allocation_average_rate(const AllocationPlan& plan);
double allocation_average_power(const AllocationPlan& plan);

std::vector<std::uint8_t> serialize_allocation_plan(const AllocationPlan& plan);
AllocationPlan deserialize_allocation_plan(
    const std::uint8_t* bytes,
    std::size_t size);
inline AllocationPlan deserialize_allocation_plan(
    const std::vector<std::uint8_t>& bytes)
{
    return deserialize_allocation_plan(bytes.data(), bytes.size());
}

}  // namespace openisac::power_control
