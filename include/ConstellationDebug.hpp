#pragma once

// Display-only, bounded sampling. No socket or recorder dependency in the DSP path.
#include "LdpcPacketFlags.hpp"
#include "power_control/Phase1Modem.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <locale>
#include <optional>
#include <sstream>
#include <vector>

namespace openisac::constellation_debug {
constexpr std::size_t kTypes = 16;
constexpr std::size_t kSamples = 256;
// UE is built with -ffast-math: inspect IEEE exponent bits instead of relying
// on std::isfinite, which that compiler mode may optimize to true.
inline bool finite(float value) {
    std::uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    return (bits & 0x7f800000U) != 0x7f800000U;
}
inline bool finite(double value) {
    std::uint64_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    return (bits & 0x7ff0000000000000ULL) != 0x7ff0000000000000ULL;
}
struct Sample {
    std::uint32_t subcarrier = 0;
    float power = 1.0F;
    std::complex<float> iq{};
};
struct Group {
    std::array<Sample, kSamples> samples;
    std::size_t count = 0, seen = 0;
    std::uint64_t plan_id = 0, frame = 0, time_ns = 0;
    std::uint8_t plan_tag = 0;
    bool mapped = false;
};

struct Frame {
    std::array<Group, kTypes> groups;
    std::optional<power_control::AllocationPlan> allocation;
    std::uint64_t frame = 0, time_ns = 0;
    bool has_payload = false;

    void reset(std::uint64_t sequence, std::uint64_t timestamp) {
        frame = sequence;
        time_ns = timestamp;
        has_payload = false;
        allocation.reset();
        for (auto& g : groups) { g.count = 0; g.seen = 0; }
    }

    // Called only after a valid mini-header and successful payload-range check.
    // The caller supplies the packet's selected plan, never the global active plan.
    void add_payload(std::uint8_t flags, const power_control::AllocationPlan* plan,
                     std::uint8_t tag, const std::vector<int>& subcarriers,
                     std::size_t first, const std::complex<float>* iq, std::size_t count) {
        if (!framing::is_user_payload_flags(flags) || !count || !iq ||
            first > subcarriers.size() || count > subcarriers.size() - first ||
            ((flags == framing::kPowerControlMapping) != (plan != nullptr))) return;
        // Validate the whole range before admitting any points.
        for (std::size_t i = 0; i < count; ++i) {
            const int k = subcarriers[first + i];
            if (k < 0) return;
            if (plan && (static_cast<std::size_t>(k) >= plan->constellation_ids.size() ||
                         static_cast<std::size_t>(k) >= plan->power_linear.size() ||
                         !power_control::is_known_constellation_id(plan->constellation_ids[k]) ||
                         !finite(plan->power_linear[k]) || plan->power_linear[k] <= 0.0 ||
                         !finite(static_cast<float>(plan->power_linear[k])) ||
                         static_cast<float>(plan->power_linear[k]) <= 0.0F)) return;
        }
        has_payload = true;
        if (plan) allocation = *plan;
        else allocation.reset();
        for (std::size_t i = 0; i < count; ++i) {
            if (!finite(iq[i].real()) || !finite(iq[i].imag())) continue;
            const auto k = static_cast<std::uint32_t>(subcarriers[first + i]);
            const auto id = plan ? static_cast<unsigned>(plan->constellation_ids[k]) : 1U;
            auto& g = groups[id - 1];
            const auto pid = plan ? plan->plan_id : 0;
            if (g.count && (g.mapped != (plan != nullptr) || g.plan_id != pid || g.plan_tag != tag)) {
                g.count = 0;
                g.seen = 0;
            }
            g.mapped = plan != nullptr;
            g.plan_id = pid;
            g.plan_tag = tag;
            g.frame = frame;
            g.time_ns = time_ns;
            ++g.seen;
            // Deterministic reservoir covers the whole payload without unbounded storage.
            std::uint64_t hash = (frame + g.seen * 0x9e3779b97f4a7c15ULL);
            hash = (hash ^ (hash >> 30)) * 0xbf58476d1ce4e5b9ULL;
            hash = (hash ^ (hash >> 27)) * 0x94d049bb133111ebULL;
            hash ^= hash >> 31;
            const std::size_t slot = g.count < kSamples ? g.count++ : hash % g.seen;
            if (slot < kSamples) g.samples[slot] = {k, plan ? static_cast<float>(plan->power_linear[k]) : 1.0F, iq[i]};
        }
    }
};

struct Snapshot {
    std::array<Group, kTypes> groups;
    std::optional<power_control::AllocationPlan> allocation;
    std::uint64_t session = 0, frame = 0, time_ns = 0;
    std::uint64_t allocation_frame = 0, allocation_time_ns = 0;
    bool has_payload = false;
    std::vector<int> data_indices, pilot_indices;
    std::vector<std::complex<float>> overview;

    // Ordered collector owns this bank. Repeated publication retains dormant types.
    void merge(const Frame& update) {
        frame = update.frame;
        time_ns = update.time_ns;
        for (std::size_t i = 0; i < kTypes; ++i)
            if (update.groups[i].count) groups[i] = update.groups[i];
        if (update.has_payload) {
            has_payload = true;
            allocation = update.allocation;
            allocation_frame = update.frame;
            allocation_time_ns = update.time_ns;
        }
    }
};

struct Wire {
    std::string metadata;
    std::vector<std::uint8_t> samples;
};
inline void append_u32(std::vector<std::uint8_t>& bytes, std::uint32_t value) {
    for (unsigned shift = 0; shift < 32; shift += 8) bytes.push_back(static_cast<std::uint8_t>(value >> shift));
}
inline void append_float(std::vector<std::uint8_t>& bytes, float value) {
    static_assert(sizeof(float) == 4, "display wire uses float32");
    std::uint32_t bits;
    std::memcpy(&bits, &value, 4);
    append_u32(bytes, bits);
}
inline Wire serialize(const Snapshot& s) {
    Wire wire;
    std::ostringstream out;
    out.imbue(std::locale::classic());
    out << std::setprecision(17);
    out << "{\"format\":\"openisac.constellation\",\"version\":1,\"session\":\"" << s.session
        << "\",\"frame\":" << s.frame << ",\"time_ns\":" << s.time_ns
        << ",\"fft_size\":" << s.overview.size() << ",\"catalog\":{";
    bool comma = false;
    for (const auto& c : power_control::constellation_catalog()) {
        if (comma) out << ',';
        comma = true;
        out << '"' << static_cast<unsigned>(c.id) << "\":\"" << c.name << '"';
    }
    auto indices = [&out](const char* name, const auto& values) {
        out << ",\"" << name << "\":[";
        for (std::size_t i = 0; i < values.size(); ++i) { if (i) out << ','; out << values[i]; }
        out << ']';
    };
    out << '}';
    indices("data_indices", s.data_indices);
    indices("pilot_indices", s.pilot_indices);
    out << ",\"allocation\":";
    if (!s.has_payload) out << "null";
    else {
        out << "{\"plan_id\":";
        if (s.allocation) out << s.allocation->plan_id; else out << "null";
        out << ",\"frame\":" << s.allocation_frame << ",\"time_ns\":" << s.allocation_time_ns;
        out << ",\"constellation_ids\":[";
        for (std::size_t i = 0; i < s.data_indices.size(); ++i) {
            if (i) out << ',';
            out << (s.allocation ? static_cast<unsigned>(s.allocation->constellation_ids[s.data_indices[i]]) : 1U);
        }
        out << "],\"power_linear\":[";
        for (std::size_t i = 0; i < s.data_indices.size(); ++i) {
            if (i) out << ',';
            out << (s.allocation ? s.allocation->power_linear[s.data_indices[i]] : 1.0);
        }
        out << "]}";
    }
    out << ",\"groups\":[";
    comma = false;
    for (std::size_t i = 0; i < kTypes; ++i) {
        const auto& g = s.groups[i];
        if (!g.count) continue;
        if (comma) out << ',';
        comma = true;
        out << "{\"id\":" << i + 1 << ",\"plan_id\":";
        if (g.mapped) out << g.plan_id; else out << "null";
        out << ",\"plan_tag\":" << static_cast<unsigned>(g.plan_tag)
            << ",\"frame\":" << g.frame << ",\"time_ns\":" << g.time_ns
            << ",\"offset\":" << wire.samples.size() / 16 << ",\"count\":" << g.count << '}';
        for (std::size_t j = 0; j < g.count; ++j) {
            const auto& p = g.samples[j];
            append_u32(wire.samples, p.subcarrier);
            append_float(wire.samples, p.power);
            append_float(wire.samples, p.iq.real());
            append_float(wire.samples, p.iq.imag());
        }
    }
    out << "]}";
    wire.metadata = out.str();
    return wire;
}
} // namespace openisac::constellation_debug
