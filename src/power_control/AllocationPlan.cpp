#include "power_control/AllocationPlan.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <numeric>
#include <sstream>
#include <stdexcept>

namespace openisac::power_control {
namespace {

constexpr std::size_t kHeaderSize = 64;
constexpr std::size_t kEntrySize = 12;

void append_u16(std::vector<std::uint8_t>& bytes, std::uint16_t value) {
    bytes.push_back(static_cast<std::uint8_t>(value & 0xffU));
    bytes.push_back(static_cast<std::uint8_t>((value >> 8U) & 0xffU));
}

void append_u32(std::vector<std::uint8_t>& bytes, std::uint32_t value) {
    for (unsigned int shift = 0; shift < 32U; shift += 8U) {
        bytes.push_back(static_cast<std::uint8_t>((value >> shift) & 0xffU));
    }
}

void append_u64(std::vector<std::uint8_t>& bytes, std::uint64_t value) {
    for (unsigned int shift = 0; shift < 64U; shift += 8U) {
        bytes.push_back(static_cast<std::uint8_t>((value >> shift) & 0xffU));
    }
}

void append_double(std::vector<std::uint8_t>& bytes, double value) {
    static_assert(sizeof(double) == sizeof(std::uint64_t), "64-bit double required");
    static_assert(std::numeric_limits<double>::is_iec559, "IEEE-754 double required");
    std::uint64_t encoded = 0;
    std::memcpy(&encoded, &value, sizeof(encoded));
    append_u64(bytes, encoded);
}

std::uint16_t read_u16(const std::uint8_t*& cursor) {
    const std::uint16_t value =
        static_cast<std::uint16_t>(cursor[0]) |
        (static_cast<std::uint16_t>(cursor[1]) << 8U);
    cursor += 2;
    return value;
}

std::uint32_t read_u32(const std::uint8_t*& cursor) {
    std::uint32_t value = 0;
    for (unsigned int shift = 0; shift < 32U; shift += 8U) {
        value |= static_cast<std::uint32_t>(*cursor++) << shift;
    }
    return value;
}

std::uint64_t read_u64(const std::uint8_t*& cursor) {
    std::uint64_t value = 0;
    for (unsigned int shift = 0; shift < 64U; shift += 8U) {
        value |= static_cast<std::uint64_t>(*cursor++) << shift;
    }
    return value;
}

double read_double(const std::uint8_t*& cursor) {
    const std::uint64_t encoded = read_u64(cursor);
    double value = 0.0;
    std::memcpy(&value, &encoded, sizeof(value));
    return value;
}

bool nearly_equal(double lhs, double rhs, double tolerance) {
    return std::abs(lhs - rhs) <= tolerance * std::max({1.0, std::abs(lhs), std::abs(rhs)});
}

}  // namespace

const char* to_string(SensingFilterMode mode) noexcept {
    switch (mode) {
    case SensingFilterMode::MatchedFilter: return "MF";
    case SensingFilterMode::ReciprocalFilter: return "RF";
    }
    return "unknown";
}

std::string AllocationPlanValidation::message() const {
    std::ostringstream out;
    for (std::size_t index = 0; index < errors.size(); ++index) {
        if (index != 0) out << "; ";
        out << errors[index];
    }
    return out.str();
}

double allocation_average_rate(const AllocationPlan& plan) {
    if (plan.constellation_ids.empty()) return 0.0;
    double total = 0.0;
    for (const auto id : plan.constellation_ids) {
        if (!is_known_constellation_id(id)) return std::numeric_limits<double>::quiet_NaN();
        total += constellation_definition(id).bits_per_symbol;
    }
    return total / static_cast<double>(plan.constellation_ids.size());
}

double allocation_average_power(const AllocationPlan& plan) {
    if (plan.power_linear.empty()) return 0.0;
    return std::accumulate(plan.power_linear.begin(), plan.power_linear.end(), 0.0) /
           static_cast<double>(plan.power_linear.size());
}

AllocationPlanValidation validate_allocation_plan(
    const AllocationPlan& plan,
    std::size_t expected_subcarriers,
    double tolerance)
{
    AllocationPlanValidation result;
    if (!(tolerance >= 0.0) || !std::isfinite(tolerance)) {
        result.errors.emplace_back("tolerance must be finite and non-negative");
        return result;
    }
    if (plan.sensing_mode != SensingFilterMode::MatchedFilter &&
        plan.sensing_mode != SensingFilterMode::ReciprocalFilter) {
        result.errors.emplace_back("sensing_mode must be MF or RF");
    }
    if (plan.constellation_ids.empty()) {
        result.errors.emplace_back("constellation_ids must not be empty");
    }
    if (plan.constellation_ids.size() != plan.power_linear.size()) {
        result.errors.emplace_back("constellation_ids and power_linear sizes differ");
    }
    if (expected_subcarriers != 0 && plan.constellation_ids.size() != expected_subcarriers) {
        result.errors.emplace_back("allocation length does not match OFDM fft_size");
    }
    if (plan.constellation_ids.size() > std::numeric_limits<std::uint32_t>::max()) {
        result.errors.emplace_back("allocation has too many subcarriers for wire format");
    }
    for (std::size_t index = 0; index < plan.constellation_ids.size(); ++index) {
        if (!is_known_constellation_id(plan.constellation_ids[index])) {
            result.errors.emplace_back(
                "constellation_ids[" + std::to_string(index) + "] is unknown");
        }
    }
    for (std::size_t index = 0; index < plan.power_linear.size(); ++index) {
        const double power = plan.power_linear[index];
        if (!std::isfinite(power) || !(power > 0.0)) {
            result.errors.emplace_back(
                "power_linear[" + std::to_string(index) + "] must be finite and positive");
        }
    }
    if (!std::isfinite(plan.average_power) || !(plan.average_power > 0.0)) {
        result.errors.emplace_back("average_power must be finite and positive");
    }
    if (!std::isfinite(plan.peak_power) || !(plan.peak_power > 0.0)) {
        result.errors.emplace_back("peak_power must be finite and positive");
    }
    if (std::isfinite(plan.average_power) && std::isfinite(plan.peak_power) &&
        plan.peak_power + tolerance < plan.average_power) {
        result.errors.emplace_back("peak_power must not be below average_power");
    }
    if (!std::isfinite(plan.minimum_average_rate) || plan.minimum_average_rate < 0.0) {
        result.errors.emplace_back("minimum_average_rate must be finite and non-negative");
    }
    if (!std::isfinite(plan.ber_threshold) ||
        !(plan.ber_threshold > 0.0 && plan.ber_threshold < 0.5)) {
        result.errors.emplace_back("ber_threshold must be finite and between 0 and 0.5");
    }
    if (plan.coherent_symbols == 0) {
        result.errors.emplace_back("coherent_symbols must be positive");
    }

    if (plan.power_linear.size() == plan.constellation_ids.size() &&
        !plan.power_linear.empty()) {
        for (std::size_t index = 0; index < plan.power_linear.size(); ++index) {
            if (std::isfinite(plan.power_linear[index]) &&
                std::isfinite(plan.peak_power) &&
                plan.power_linear[index] > plan.peak_power + tolerance) {
                result.errors.emplace_back(
                    "power_linear[" + std::to_string(index) + "] exceeds peak_power");
            }
        }
        const double measured_power = allocation_average_power(plan);
        if (std::isfinite(plan.average_power) &&
            !nearly_equal(measured_power, plan.average_power, tolerance)) {
            result.errors.emplace_back("mean(power_linear) does not match average_power");
        }
        const double measured_rate = allocation_average_rate(plan);
        if (std::isfinite(measured_rate) && std::isfinite(plan.minimum_average_rate) &&
            measured_rate + tolerance < plan.minimum_average_rate) {
            result.errors.emplace_back("average constellation rate is below minimum_average_rate");
        }
    }
    return result;
}

void require_valid_allocation_plan(
    const AllocationPlan& plan,
    std::size_t expected_subcarriers,
    double tolerance)
{
    const auto result = validate_allocation_plan(plan, expected_subcarriers, tolerance);
    if (!result.valid()) {
        throw std::invalid_argument("invalid allocation plan: " + result.message());
    }
}

std::vector<std::uint8_t> serialize_allocation_plan(const AllocationPlan& plan) {
    require_valid_allocation_plan(plan);
    const auto count = static_cast<std::uint32_t>(plan.constellation_ids.size());
    std::vector<std::uint8_t> bytes;
    bytes.reserve(kHeaderSize + kEntrySize * count);
    bytes.insert(bytes.end(), {'P', 'C', 'P', '0'});
    append_u16(bytes, kAllocationPlanWireVersion);
    bytes.push_back(static_cast<std::uint8_t>(plan.sensing_mode));
    bytes.push_back(0U);
    append_u64(bytes, plan.plan_id);
    append_u64(bytes, plan.activation_frame);
    append_u32(bytes, plan.coherent_symbols);
    append_u32(bytes, count);
    append_double(bytes, plan.average_power);
    append_double(bytes, plan.peak_power);
    append_double(bytes, plan.minimum_average_rate);
    append_double(bytes, plan.ber_threshold);
    for (std::size_t index = 0; index < count; ++index) {
        append_u16(bytes, static_cast<std::uint16_t>(plan.constellation_ids[index]));
        append_u16(bytes, 0U);
        append_double(bytes, plan.power_linear[index]);
    }
    return bytes;
}

AllocationPlan deserialize_allocation_plan(const std::uint8_t* bytes, std::size_t size) {
    if (bytes == nullptr && size != 0) {
        throw std::invalid_argument("allocation plan buffer is null");
    }
    if (size < kHeaderSize) {
        throw std::invalid_argument("allocation plan wire payload is truncated");
    }
    if (bytes[0] != 'P' || bytes[1] != 'C' || bytes[2] != 'P' || bytes[3] != '0') {
        throw std::invalid_argument("allocation plan wire magic is invalid");
    }
    const std::uint8_t* cursor = bytes + 4;
    const std::uint16_t version = read_u16(cursor);
    if (version != kAllocationPlanWireVersion) {
        throw std::invalid_argument("unsupported allocation plan wire version");
    }
    AllocationPlan plan;
    plan.sensing_mode = static_cast<SensingFilterMode>(*cursor++);
    const std::uint8_t header_reserved = *cursor++;
    if (header_reserved != 0U) {
        throw std::invalid_argument("allocation plan header reserved byte is non-zero");
    }
    plan.plan_id = read_u64(cursor);
    plan.activation_frame = read_u64(cursor);
    plan.coherent_symbols = read_u32(cursor);
    const std::uint32_t count = read_u32(cursor);
    plan.average_power = read_double(cursor);
    plan.peak_power = read_double(cursor);
    plan.minimum_average_rate = read_double(cursor);
    plan.ber_threshold = read_double(cursor);
    if (static_cast<std::size_t>(count) > (size - kHeaderSize) / kEntrySize) {
        throw std::invalid_argument("allocation plan wire subcarrier count is invalid");
    }
    const std::size_t expected_size =
        kHeaderSize + kEntrySize * static_cast<std::size_t>(count);
    if (size != expected_size) {
        throw std::invalid_argument("allocation plan wire payload size is invalid");
    }
    plan.constellation_ids.reserve(count);
    plan.power_linear.reserve(count);
    for (std::uint32_t index = 0; index < count; ++index) {
        plan.constellation_ids.push_back(static_cast<ConstellationId>(read_u16(cursor)));
        const std::uint16_t entry_reserved = read_u16(cursor);
        if (entry_reserved != 0U) {
            throw std::invalid_argument("allocation plan entry reserved field is non-zero");
        }
        plan.power_linear.push_back(read_double(cursor));
    }
    require_valid_allocation_plan(plan);
    return plan;
}

}  // namespace openisac::power_control
