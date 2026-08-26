#pragma once

#include <complex>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace openisac::power_control {

enum class ConstellationId : std::uint16_t {
    Qpsk = 1,
    Qam16 = 2,
    Qam64 = 3,
    Qam256 = 4,
    Apsk8 = 5,
    Apsk16 = 6,
    Apsk32 = 7,
    Apsk64A = 8,
    Apsk64B = 9,
    Apsk64C = 10,
    Apsk16D = 11,
    Apsk16E = 12,
    Apsk16F = 13,
    Apsk64BOffset = 14,
    Apsk64COffset = 15,
    Apsk16DOffset = 16,
};

enum class ConstellationFamily {
    Psk,
    Qam,
    Apsk,
};

struct ConstellationPoint {
    std::complex<double> symbol;
    std::uint16_t bit_label = 0;
};

struct ConstellationDefinition {
    ConstellationId id = ConstellationId::Qpsk;
    std::string name;
    ConstellationFamily family = ConstellationFamily::Psk;
    std::uint8_t bits_per_symbol = 0;
    std::vector<ConstellationPoint> points;
    double fourth_moment = 0.0;
    double inverse_second_moment = 0.0;
};

const std::vector<ConstellationDefinition>& constellation_catalog();
const ConstellationDefinition& constellation_definition(ConstellationId id);
bool is_known_constellation_id(ConstellationId id) noexcept;
std::optional<ConstellationId> constellation_id_from_name(const std::string& name) noexcept;
const char* to_string(ConstellationId id) noexcept;
const char* to_string(ConstellationFamily family) noexcept;

const ConstellationPoint& point_for_label(
    const ConstellationDefinition& constellation,
    std::uint16_t bit_label);
std::uint16_t nearest_bit_label(
    const ConstellationDefinition& constellation,
    std::complex<double> sample);

}  // namespace openisac::power_control
