#pragma once
#include <cstdint>
#include <cstring>
namespace openisac {
// Keep rejection of NaN/Inf effective in the UE's -ffast-math build.
inline bool finite_clock_value(double value) {
    uint64_t bits;
    static_assert(sizeof(bits) == sizeof(value), "requires 64-bit double");
    std::memcpy(&bits, &value, sizeof(bits));
    return (bits & UINT64_C(0x7ff0000000000000)) != UINT64_C(0x7ff0000000000000);
}
} // namespace openisac
