#include "power_control/Phase1Modem.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace openisac::power_control {
namespace {

constexpr std::size_t kAllResources = static_cast<std::size_t>(-1);
constexpr float kMaxAbsLlr = 1.0e6F;

std::size_t checked_subcarrier(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t resource_index)
{
    if (resource_index >= resource_subcarriers.size()) {
        throw std::out_of_range("Power_Control_Phase1 resource index is out of range");
    }
    const int subcarrier = resource_subcarriers[resource_index];
    if (subcarrier < 0 ||
        static_cast<std::size_t>(subcarrier) >= plan.constellation_ids.size()) {
        throw std::out_of_range(
            "Power_Control_Phase1 subcarrier is outside the allocation plan");
    }
    return static_cast<std::size_t>(subcarrier);
}

std::size_t available_resource_count(
    const std::vector<int>& resources,
    std::size_t first_resource,
    std::size_t requested)
{
    if (first_resource > resources.size()) {
        throw std::out_of_range("Power_Control_Phase1 first resource is out of range");
    }
    const std::size_t available = resources.size() - first_resource;
    return requested == kAllResources ? available : std::min(available, requested);
}

double checked_power(const AllocationPlan& plan, std::size_t subcarrier) {
    if (subcarrier >= plan.power_linear.size()) {
        throw std::out_of_range("Power_Control_Phase1 power allocation is missing");
    }
    const double power = plan.power_linear[subcarrier];
    if (!(power > 0.0) || !std::isfinite(power)) {
        throw std::invalid_argument(
            "Power_Control_Phase1 power must be finite and positive");
    }
    return power;
}

std::uint16_t scaled_nearest_label(
    const ConstellationDefinition& constellation,
    double power,
    std::complex<float> sample)
{
    const double inv_scale = 1.0 / std::sqrt(power);
    return nearest_bit_label(
        constellation,
        std::complex<double>(sample.real(), sample.imag()) * inv_scale);
}

}  // namespace

std::uint8_t allocation_plan_tag(const AllocationPlan& plan) {
    require_valid_allocation_plan(plan);
    const std::vector<std::uint8_t> bytes = serialize_allocation_plan(plan);
    std::uint8_t crc = 0;
    for (const std::uint8_t byte : bytes) {
        crc ^= byte;
        for (int bit = 0; bit < 8; ++bit) {
            crc = static_cast<std::uint8_t>(
                (crc & 0x80U) != 0U ? (crc << 1U) ^ 0x07U : crc << 1U);
        }
    }
    return crc;
}

std::size_t payload_capacity_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    std::size_t resource_count)
{
    const std::size_t count = available_resource_count(
        resource_subcarriers, first_resource, resource_count);
    std::size_t capacity = 0;
    for (std::size_t offset = 0; offset < count; ++offset) {
        const std::size_t subcarrier = checked_subcarrier(
            plan, resource_subcarriers, first_resource + offset);
        const std::size_t bps = constellation_definition(
            plan.constellation_ids[subcarrier]).bits_per_symbol;
        if (capacity > std::numeric_limits<std::size_t>::max() - bps) {
            throw std::overflow_error(
                "Power_Control_Phase1 payload capacity overflow");
        }
        capacity += bps;
    }
    return capacity;
}

std::size_t payload_resource_elements_for_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    std::size_t bit_count)
{
    if (first_resource > resource_subcarriers.size()) {
        throw std::out_of_range("Power_Control_Phase1 first resource is out of range");
    }
    std::size_t capacity = 0;
    std::size_t count = 0;
    while (capacity < bit_count) {
        const std::size_t resource = first_resource + count;
        if (resource >= resource_subcarriers.size()) {
            throw std::length_error(
                "Power_Control_Phase1 payload does not fit available resource elements");
        }
        const std::size_t subcarrier = checked_subcarrier(
            plan, resource_subcarriers, resource);
        capacity += constellation_definition(
            plan.constellation_ids[subcarrier]).bits_per_symbol;
        ++count;
    }
    return count;
}

std::complex<float> modulate_payload_label(
    const AllocationPlan& plan,
    std::size_t subcarrier,
    std::uint16_t label)
{
    if (subcarrier >= plan.constellation_ids.size()) {
        throw std::out_of_range(
            "Power_Control_Phase1 subcarrier is outside the allocation plan");
    }
    const auto& constellation = constellation_definition(
        plan.constellation_ids[subcarrier]);
    const auto& point = point_for_label(constellation, label);
    const double scale = std::sqrt(checked_power(plan, subcarrier));
    return {
        static_cast<float>(point.symbol.real() * scale),
        static_cast<float>(point.symbol.imag() * scale)};
}

std::complex<float> modulate_idle_reference(
    const AllocationPlan& plan,
    std::size_t subcarrier,
    std::complex<float> reference)
{
    if (subcarrier >= plan.constellation_ids.size()) {
        throw std::out_of_range(
            "Power_Control_Phase1 idle subcarrier is outside the allocation plan");
    }
    const auto& constellation = constellation_definition(
        plan.constellation_ids[subcarrier]);
    const auto label = nearest_bit_label(
        constellation,
        {static_cast<double>(reference.real()),
         static_cast<double>(reference.imag())});
    return modulate_payload_label(plan, subcarrier, label);
}

IdleConstellationSequence::IdleConstellationSequence(std::size_t subcarriers)
    : channels_(subcarriers) {}

std::uint64_t IdleConstellationSequence::random_word(Channel& channel) {
    // SplitMix64: explicitly specified operations keep replay independent of
    // standard-library shuffle/distribution implementations.
    auto value = (channel.random_state += UINT64_C(0x9e3779b97f4a7c15));
    value = (value ^ (value >> 30U)) * UINT64_C(0xbf58476d1ce4e5b9);
    value = (value ^ (value >> 27U)) * UINT64_C(0x94d049bb133111eb);
    return value ^ (value >> 31U);
}

void IdleConstellationSequence::shuffle(Channel& channel) {
    for (std::size_t i = 0; i < channel.count; ++i) {
        channel.labels[i] = static_cast<std::uint16_t>(i);
    }
    for (std::size_t size = channel.count; size > 1; --size) {
        const auto bound = static_cast<std::uint64_t>(size);
        const auto threshold = (std::uint64_t{0} - bound) % bound;
        std::uint64_t word;
        do { word = random_word(channel); } while (word < threshold);
        std::swap(channel.labels[size - 1], channel.labels[word % bound]);
    }
    channel.cursor = 0;
}

void IdleConstellationSequence::configure(const AllocationPlan& plan) {
    if (plan.constellation_ids.size() != channels_.size() ||
        plan.power_linear.size() != channels_.size()) {
        throw std::invalid_argument("idle sequence allocation size mismatch");
    }
    for (std::size_t sc = 0; sc < channels_.size(); ++sc) {
        auto& channel = channels_[sc];
        const auto& definition = constellation_definition(plan.constellation_ids[sc]);
        if (definition.points.empty() || definition.points.size() > channel.alphabet.size()) {
            throw std::invalid_argument("idle sequence constellation size unsupported");
        }
        channel.count = definition.points.size();
        channel.random_state = plan.plan_id ^
            (UINT64_C(0xd1b54a32d192ed03) * (sc + 1U));
        for (std::size_t label = 0; label < channel.count; ++label) {
            channel.alphabet[label] = modulate_payload_label(
                plan, sc, static_cast<std::uint16_t>(label));
        }
        shuffle(channel);
    }
}

std::complex<float> IdleConstellationSequence::next_symbol(std::size_t subcarrier) {
    auto& channel = channels_.at(subcarrier);
    if (channel.count == 0) throw std::logic_error("idle sequence is not configured");
    if (channel.cursor == channel.count) shuffle(channel);
    return channel.alphabet[channel.labels[channel.cursor++]];
}

PayloadMapResult map_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::uint8_t* bits,
    std::size_t bit_count)
{
    if (bit_count != 0 && bits == nullptr) {
        throw std::invalid_argument("Power_Control_Phase1 bit input is null");
    }

    PayloadMapResult result;
    result.resource_elements = payload_resource_elements_for_bits(
        plan, resource_subcarriers, first_resource, bit_count);
    result.consumed_bits = bit_count;
    result.symbols.reserve(result.resource_elements);
    result.labels.reserve(result.resource_elements);

    std::size_t bit_offset = 0;
    for (std::size_t offset = 0; offset < result.resource_elements; ++offset) {
        const std::size_t subcarrier = checked_subcarrier(
            plan, resource_subcarriers, first_resource + offset);
        const auto& constellation = constellation_definition(
            plan.constellation_ids[subcarrier]);
        std::uint16_t label = 0;
        for (std::size_t bit = 0; bit < constellation.bits_per_symbol; ++bit) {
            label = static_cast<std::uint16_t>(label << 1U);
            if (bit_offset < bit_count) {
                label = static_cast<std::uint16_t>(
                    label | (bits[bit_offset] & 1U));
                ++bit_offset;
            } else {
                ++result.padded_bits;
            }
        }
        result.symbols.push_back(modulate_payload_label(plan, subcarrier, label));
        result.labels.push_back(label);
    }
    return result;
}

void append_payload_max_log_llrs(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::complex<float>* samples,
    std::size_t sample_count,
    std::size_t requested_bits,
    double noise_variance,
    std::vector<float>& llrs)
{
    if (sample_count != 0 && samples == nullptr) {
        throw std::invalid_argument("Power_Control_Phase1 sample input is null");
    }
    if (!(noise_variance > 0.0) || !std::isfinite(noise_variance)) {
        throw std::invalid_argument(
            "Power_Control_Phase1 noise variance must be finite and positive");
    }
    const std::size_t required_resources = payload_resource_elements_for_bits(
        plan, resource_subcarriers, first_resource, requested_bits);
    if (sample_count < required_resources) {
        throw std::length_error(
            "Power_Control_Phase1 sample input is shorter than requested bits");
    }

    llrs.reserve(llrs.size() + requested_bits);
    std::size_t emitted_bits = 0;
    for (std::size_t offset = 0; offset < required_resources; ++offset) {
        const std::size_t subcarrier = checked_subcarrier(
            plan, resource_subcarriers, first_resource + offset);
        const auto& constellation = constellation_definition(
            plan.constellation_ids[subcarrier]);
        const double scale = std::sqrt(checked_power(plan, subcarrier));
        const std::complex<double> sample(
            samples[offset].real(), samples[offset].imag());

        for (std::size_t bit = 0;
             bit < constellation.bits_per_symbol && emitted_bits < requested_bits;
             ++bit) {
            const std::uint16_t mask = static_cast<std::uint16_t>(
                1U << (constellation.bits_per_symbol - bit - 1U));
            double min_zero = std::numeric_limits<double>::infinity();
            double min_one = std::numeric_limits<double>::infinity();
            for (const auto& point : constellation.points) {
                const std::complex<double> reference = point.symbol * scale;
                const double distance = std::norm(sample - reference);
                double& candidate =
                    (point.bit_label & mask) == 0U ? min_zero : min_one;
                candidate = std::min(candidate, distance);
            }
            const double raw = (min_one - min_zero) / noise_variance;
            llrs.push_back(static_cast<float>(std::clamp(
                raw,
                -static_cast<double>(kMaxAbsLlr),
                static_cast<double>(kMaxAbsLlr))));
            ++emitted_bits;
        }
    }
}

std::vector<std::uint8_t> hard_demodulate_payload_bits(
    const AllocationPlan& plan,
    const std::vector<int>& resource_subcarriers,
    std::size_t first_resource,
    const std::complex<float>* samples,
    std::size_t sample_count,
    std::size_t requested_bits)
{
    if (sample_count != 0 && samples == nullptr) {
        throw std::invalid_argument("Power_Control_Phase1 sample input is null");
    }
    const std::size_t required_resources = payload_resource_elements_for_bits(
        plan, resource_subcarriers, first_resource, requested_bits);
    if (sample_count < required_resources) {
        throw std::length_error(
            "Power_Control_Phase1 sample input is shorter than requested bits");
    }

    std::vector<std::uint8_t> bits;
    bits.reserve(requested_bits);
    for (std::size_t offset = 0; offset < required_resources; ++offset) {
        const std::size_t subcarrier = checked_subcarrier(
            plan, resource_subcarriers, first_resource + offset);
        const auto& constellation = constellation_definition(
            plan.constellation_ids[subcarrier]);
        const std::uint16_t label = scaled_nearest_label(
            constellation, checked_power(plan, subcarrier), samples[offset]);
        for (std::size_t bit = 0;
             bit < constellation.bits_per_symbol && bits.size() < requested_bits;
             ++bit) {
            const std::size_t shift =
                constellation.bits_per_symbol - bit - 1U;
            bits.push_back(static_cast<std::uint8_t>((label >> shift) & 1U));
        }
    }
    return bits;
}

}  // namespace openisac::power_control
