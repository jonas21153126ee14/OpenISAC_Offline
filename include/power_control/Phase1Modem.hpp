#pragma once

#include "power_control/AllocationPlan.hpp"

#include <complex>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace openisac::power_control {

inline constexpr const char* kPowerControlPhase1Contract = "Power_Control_Phase1";

struct PayloadMapResult {
    std::vector<std::complex<float>> symbols;
    std::vector<std::uint16_t> labels;
    std::size_t resource_elements = 0;
    std::size_t consumed_bits = 0;
    std::size_t padded_bits = 0;
};

/**
 * Return the compact frame-header tag for a static allocation plan.
 *
 * The tag is a CRC-8 over the canonical Phase 0 wire representation, so a UE
 * detects both a different plan_id and different per-subcarrier allocation.
 */
std::uint8_t allocation_plan_tag(const AllocationPlan& plan);

std::size_t payload_capacity_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource = 0,
    std::size_t resource_count = static_cast<std::size_t>(-1));

std::size_t payload_resource_elements_for_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    std::size_t bit_count);

std::complex<float> modulate_payload_label(
    const AllocationPlan& plan,
    std::size_t subcarrier,
    std::uint16_t label);

/**
 * Map a deterministic legacy-QPSK reference onto the constellation and power
 * selected for one subcarrier. This keeps idle sensing RE deterministic while
 * making them obey the active allocation plan.
 */
std::complex<float> modulate_idle_reference(
    const AllocationPlan& plan,
    std::size_t subcarrier,
    std::complex<float> reference);

PayloadMapResult map_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::uint8_t* bits,
    std::size_t bit_count);

inline PayloadMapResult map_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::vector<std::uint8_t>& bits)
{
    return map_payload_bits(
        plan, resource_subcarriers, first_resource, bits.data(), bits.size());
}

/**
 * Append max-log LLRs in transmitter bit order. Positive LLR means bit 0,
 * matching OpenISAC's LDPC decoder convention.
 */
void append_payload_max_log_llrs(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::complex<float>* samples,
    std::size_t sample_count,
    std::size_t requested_bits,
    double noise_variance,
    std::vector<float>& llrs);

std::vector<std::uint8_t> hard_demodulate_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::complex<float>* samples,
    std::size_t sample_count,
    std::size_t requested_bits);

inline std::vector<std::uint8_t> hard_demodulate_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::vector<std::complex<float>>& samples,
    std::size_t requested_bits)
{
    return hard_demodulate_payload_bits(
        plan,
        resource_subcarriers,
        first_resource,
        samples.data(),
        samples.size(),
        requested_bits);
}

}  // namespace openisac::power_control
