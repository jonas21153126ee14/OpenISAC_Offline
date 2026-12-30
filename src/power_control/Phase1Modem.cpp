#include "power_control/Phase1Modem.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace openisac::power_control {
namespace {

constexpr std::size_t kAllResources = static_cast<std::size_t>(-1);
constexpr float kMaxAbsLlr = 1.0e6F;

constexpr auto shuffle_thresholds() {
    std::array<std::uint64_t, 257> result{};
    for (std::uint64_t n = 1; n < result.size(); ++n)
        result[n] = (std::uint64_t{0} - n) % n;
    return result;
}
constexpr auto kShuffleThresholds = shuffle_thresholds();

#if defined(__SIZEOF_INT128__)
constexpr auto shuffle_reciprocals() {
    std::array<std::uint64_t, 257> result{};
    for (std::uint64_t n = 2; n < result.size(); ++n)
        result[n] = std::numeric_limits<std::uint64_t>::max() / n;
    return result;
}
constexpr auto kShuffleReciprocals = shuffle_reciprocals();
#endif

std::uint64_t shuffle_remainder(std::uint64_t word, std::size_t bound) {
#if defined(__SIZEOF_INT128__)
    // floor((2^64-1)/bound) underestimates the quotient by at most one.
    // One correction therefore gives exactly word % bound, without a hardware
    // divide per shuffled label. Rejection sampling and PRNG draws stay intact.
    __extension__ using Wide = unsigned __int128;
    const auto quotient = static_cast<std::uint64_t>(
        (static_cast<Wide>(word) * kShuffleReciprocals[bound]) >> 64U);
    const auto remainder = word - quotient * bound;
    return remainder >= bound ? remainder - bound : remainder;
#else
    return word % bound;
#endif
}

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
    : channels_(subcarriers), scaled_alphabets_(subcarriers) {}

std::uint64_t IdleConstellationSequence::random_word(Channel& channel) {
    // SplitMix64: explicitly specified operations keep replay independent of
    // standard-library shuffle/distribution implementations.
    auto value = (channel.random_state += UINT64_C(0x9e3779b97f4a7c15));
    value = (value ^ (value >> 30U)) * UINT64_C(0xbf58476d1ce4e5b9);
    value = (value ^ (value >> 27U)) * UINT64_C(0x94d049bb133111eb);
    return value ^ (value >> 31U);
}

void IdleConstellationSequence::shuffle(Channel& channel) {
    if (channel.count == 4) {
        // QPSK is the common RF/Rmin=2 allocation. Preserve the exact generic
        // Fisher-Yates sequence while making all divisors compile-time constants;
        // variable 64-bit division in every four-symbol cycle is costly at RF rate.
        channel.labels[0] = 0;
        channel.labels[1] = 1;
        channel.labels[2] = 2;
        channel.labels[3] = 3;
        std::swap(channel.labels[3], channel.labels[random_word(channel) & 3U]);
        std::uint64_t word;
        do { word = random_word(channel); } while (word < UINT64_C(1));
        std::swap(channel.labels[2], channel.labels[word % UINT64_C(3)]);
        std::swap(channel.labels[1], channel.labels[random_word(channel) & 1U]);
        channel.cursor = 0;
        return;
    }
    for (std::size_t i = 0; i < channel.count; ++i) {
        channel.labels[i] = static_cast<std::uint16_t>(i);
    }
    for (std::size_t size = channel.count; size > 1; --size) {
        const auto threshold = kShuffleThresholds[size];
        std::uint64_t word;
        do { word = random_word(channel); } while (word < threshold);
        std::swap(channel.labels[size - 1], channel.labels[shuffle_remainder(word, size)]);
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
        if (definition.points.empty() || definition.points.size() > channel.labels.size()) {
            throw std::invalid_argument("idle sequence constellation size unsupported");
        }
        channel.count = definition.points.size();
        const double scale = std::sqrt(checked_power(plan, sc));
        channel.random_state = plan.plan_id ^
            (UINT64_C(0xd1b54a32d192ed03) * (sc + 1U));
        auto& alphabet = scaled_alphabets_[sc];
        for (std::size_t label = 0; label < channel.count; ++label) {
            const auto point = definition.points[label].symbol;
            alphabet[label] = {static_cast<float>(point.real() * scale),
                               static_cast<float>(point.imag() * scale)};
        }
        shuffle(channel);
    }
}

std::complex<float> IdleConstellationSequence::next_symbol(std::size_t subcarrier) {
    auto& channel = channels_.at(subcarrier);
    if (channel.count == 0) throw std::logic_error("idle sequence is not configured");
    if (channel.cursor == channel.count) shuffle(channel);
    const auto label = channel.labels[channel.cursor++];
    return scaled_alphabets_[subcarrier][label];
}

void IdleConstellationSequence::configure_resources(const std::vector<int>& subcarriers) {
    std::vector<std::vector<std::size_t>> resources(channels_.size());
    for (std::size_t i = 0; i < subcarriers.size(); ++i) {
        const int sc = subcarriers[i];
        if (sc < 0 || static_cast<std::size_t>(sc) >= channels_.size())
            throw std::out_of_range("idle resource subcarrier is out of range");
        resources[sc].push_back(i);
    }
    resources_ = std::move(resources);
    resource_count_ = subcarriers.size();
}

void IdleConstellationSequence::fill_symbols(std::size_t first, std::complex<float>* output) {
    if (resources_.size() != channels_.size() || first > resource_count_)
        throw std::out_of_range("idle resource layout is not configured or offset is invalid");
    if (first == resource_count_) return;
    if (!output) throw std::invalid_argument("idle symbol output is null");
    // Process one carrier at a time. Independent PRNG states mean
    // this scheduling change leaves the emitted waveform bit-for-bit intact.
    for (std::size_t sc = 0; sc < channels_.size(); ++sc) {
        const auto& positions = resources_[sc];
        auto it = std::lower_bound(positions.begin(), positions.end(), first);
        if (it == positions.end()) continue;
        auto& channel = channels_[sc];
        if (!channel.count) throw std::logic_error("idle sequence is not configured");
        const auto& alphabet = scaled_alphabets_[sc];
        for (; it != positions.end(); ++it) {
            if (channel.cursor == channel.count) shuffle(channel);
            output[*it] = alphabet[channel.labels[channel.cursor++]];
        }
    }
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
    std::vector<float>& llrs,
    const std::vector<float>* zf_channel_power)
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

    // ZF makes the noise variance N0 / |H[k]|^2. Equal weights let a
    // deeply faded tone dominate the decoder after division by a small H.
    double mean_power = 1.0;
    if (zf_channel_power && required_resources) {
        if (zf_channel_power->size() != required_resources)
            throw std::invalid_argument("ZF channel powers do not match payload resources");
        double sum = 0.0;
        for (const float p : *zf_channel_power) {
            if (!(p >= 0.0f) || !std::isfinite(p))
                throw std::invalid_argument("Invalid ZF channel power");
            sum += p;
        }
        mean_power = sum > 0.0 ? sum / required_resources : 1.0;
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

        const double reliability = zf_channel_power ? (*zf_channel_power)[offset] / mean_power : 1.0;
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
            const double raw = (min_one - min_zero) / noise_variance * reliability;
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
