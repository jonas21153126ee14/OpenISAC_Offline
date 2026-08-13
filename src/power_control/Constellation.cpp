#include "power_control/Constellation.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace openisac::power_control {
namespace {

constexpr double kPi = 3.141592653589793238462643383279502884;

unsigned int gray_to_binary(unsigned int gray) noexcept {
    unsigned int value = gray;
    while (gray >>= 1U) value ^= gray;
    return value;
}

ConstellationDefinition finish_definition(
    ConstellationId id,
    const char* name,
    ConstellationFamily family,
    std::uint8_t bits_per_symbol,
    std::vector<std::complex<double>> symbols)
{
    std::complex<double> mean{};
    for (const auto symbol : symbols) mean += symbol;
    mean /= static_cast<double>(symbols.size());

    double average_energy = 0.0;
    for (auto& symbol : symbols) {
        symbol -= mean;
        average_energy += std::norm(symbol);
    }
    average_energy /= static_cast<double>(symbols.size());
    if (!(average_energy > 0.0) || !std::isfinite(average_energy)) {
        throw std::logic_error("constellation has invalid average energy");
    }
    const double scale = 1.0 / std::sqrt(average_energy);

    ConstellationDefinition result;
    result.id = id;
    result.name = name;
    result.family = family;
    result.bits_per_symbol = bits_per_symbol;
    result.points.reserve(symbols.size());
    for (std::size_t label = 0; label < symbols.size(); ++label) {
        result.points.push_back(ConstellationPoint{
            symbols[label] * scale,
            static_cast<std::uint16_t>(label),
        });
    }

    for (const auto& point : result.points) {
        const double energy = std::norm(point.symbol);
        result.fourth_moment += energy * energy;
        result.inverse_second_moment += 1.0 / energy;
    }
    const double count = static_cast<double>(result.points.size());
    result.fourth_moment /= count;
    result.inverse_second_moment /= count;
    return result;
}

ConstellationDefinition square_qam(
    ConstellationId id,
    const char* name,
    std::uint8_t bits_per_symbol,
    ConstellationFamily family = ConstellationFamily::Qam)
{
    const unsigned int axis_bits = bits_per_symbol / 2U;
    const unsigned int side = 1U << axis_bits;
    const unsigned int mask = side - 1U;
    const unsigned int point_count = 1U << bits_per_symbol;
    std::vector<std::complex<double>> symbols(point_count);
    for (unsigned int label = 0; label < point_count; ++label) {
        const unsigned int i_gray = (label >> axis_bits) & mask;
        const unsigned int q_gray = label & mask;
        // Keep the legacy OpenISAC sign convention: a zero sign bit selects
        // the positive axis (QPSK label 00 maps to +I,+Q). Higher-order QAM
        // extends the same convention while remaining Gray along each axis.
        const int i_level =
            static_cast<int>(side - 1U) - 2 * static_cast<int>(gray_to_binary(i_gray));
        const int q_level =
            static_cast<int>(side - 1U) - 2 * static_cast<int>(gray_to_binary(q_gray));
        symbols[label] = {
            static_cast<double>(i_level),
            static_cast<double>(q_level),
        };
    }
    return finish_definition(id, name, family, bits_per_symbol, std::move(symbols));
}

ConstellationDefinition apsk(
    ConstellationId id,
    const char* name,
    std::uint8_t bits_per_symbol,
    const std::vector<unsigned int>& points_per_ring,
    const std::vector<double>& radii)
{
    std::vector<std::complex<double>> symbols;
    symbols.reserve(1U << bits_per_symbol);
    for (std::size_t ring = 0; ring < radii.size(); ++ring) {
        const unsigned int count = points_per_ring[ring];
        const double phase_offset = (ring % 2U) == 0U ? 0.0 : kPi / count;
        for (unsigned int index = 0; index < count; ++index) {
            const double phase = 2.0 * kPi * index / count + phase_offset;
            symbols.emplace_back(
                radii[ring] * std::cos(phase),
                radii[ring] * std::sin(phase));
        }
    }
    if (symbols.size() != (1U << bits_per_symbol)) {
        throw std::logic_error("APSK ring population does not match bit width");
    }
    return finish_definition(
        id, name, ConstellationFamily::Apsk, bits_per_symbol, std::move(symbols));
}

std::vector<ConstellationDefinition> build_catalog() {
    std::vector<ConstellationDefinition> result;
    result.reserve(7);
    result.push_back(square_qam(
        ConstellationId::Qpsk, "QPSK", 2, ConstellationFamily::Psk));
    result.push_back(square_qam(ConstellationId::Qam16, "16QAM", 4));
    result.push_back(square_qam(ConstellationId::Qam64, "64QAM", 6));
    result.push_back(square_qam(ConstellationId::Qam256, "256QAM", 8));
    // These APSK layouts intentionally reproduce make_constellations.m in
    // Constellation_Selection_and_Power_Control_code_Case2_Release_v1.
    result.push_back(apsk(ConstellationId::Apsk8, "8APSK", 3, {4, 4}, {1.0, 2.85}));
    result.push_back(apsk(ConstellationId::Apsk16, "16APSK", 4, {4, 12}, {1.0, 1.90}));
    result.push_back(apsk(
        ConstellationId::Apsk32,
        "32APSK",
        5,
        {8, 8, 16},
        {1.0, 1.50, 2.00}));
    return result;
}

}  // namespace

const std::vector<ConstellationDefinition>& constellation_catalog() {
    static const auto catalog = build_catalog();
    return catalog;
}

const ConstellationDefinition& constellation_definition(ConstellationId id) {
    const auto& catalog = constellation_catalog();
    const auto it = std::find_if(catalog.begin(), catalog.end(), [&](const auto& item) {
        return item.id == id;
    });
    if (it == catalog.end()) throw std::invalid_argument("unknown constellation id");
    return *it;
}

bool is_known_constellation_id(ConstellationId id) noexcept {
    const auto& catalog = constellation_catalog();
    return std::any_of(catalog.begin(), catalog.end(), [&](const auto& item) {
        return item.id == id;
    });
}

std::optional<ConstellationId> constellation_id_from_name(const std::string& name) noexcept {
    const auto& catalog = constellation_catalog();
    const auto it = std::find_if(catalog.begin(), catalog.end(), [&](const auto& item) {
        return item.name == name;
    });
    if (it == catalog.end()) return std::nullopt;
    return it->id;
}

const char* to_string(ConstellationId id) noexcept {
    switch (id) {
    case ConstellationId::Qpsk: return "QPSK";
    case ConstellationId::Qam16: return "16QAM";
    case ConstellationId::Qam64: return "64QAM";
    case ConstellationId::Qam256: return "256QAM";
    case ConstellationId::Apsk8: return "8APSK";
    case ConstellationId::Apsk16: return "16APSK";
    case ConstellationId::Apsk32: return "32APSK";
    }
    return "unknown";
}

const char* to_string(ConstellationFamily family) noexcept {
    switch (family) {
    case ConstellationFamily::Psk: return "psk";
    case ConstellationFamily::Qam: return "qam";
    case ConstellationFamily::Apsk: return "apsk";
    }
    return "unknown";
}

const ConstellationPoint& point_for_label(
    const ConstellationDefinition& constellation,
    std::uint16_t bit_label)
{
    if (bit_label >= constellation.points.size()) {
        throw std::out_of_range("constellation bit label is out of range");
    }
    const auto& point = constellation.points[bit_label];
    if (point.bit_label != bit_label) {
        throw std::logic_error("constellation catalog label ordering is corrupt");
    }
    return point;
}

std::uint16_t nearest_bit_label(
    const ConstellationDefinition& constellation,
    std::complex<double> sample)
{
    if (constellation.points.empty()) {
        throw std::invalid_argument("cannot demap an empty constellation");
    }
    double best_distance = std::numeric_limits<double>::infinity();
    std::uint16_t best_label = 0;
    for (const auto& point : constellation.points) {
        const double distance = std::norm(sample - point.symbol);
        if (distance < best_distance) {
            best_distance = distance;
            best_label = point.bit_label;
        }
    }
    return best_label;
}

}  // namespace openisac::power_control
