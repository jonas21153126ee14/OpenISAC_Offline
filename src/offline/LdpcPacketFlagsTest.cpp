#include "LdpcPacketFlags.hpp"

#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

}  // namespace

int main() {
    try {
        for (unsigned raw = 0; raw <= 0xFFU; ++raw) {
            const auto flags = static_cast<std::uint8_t>(raw);
            const bool expected_user = raw == 0x00U || raw == 0x04U;
            const bool expected_known = raw <= 0x0FU;
            require(
                openisac::framing::is_user_payload_flags(flags) == expected_user,
                "user-payload flag classification mismatch");
            require(
                openisac::framing::flags_are_known(flags) == expected_known,
                "known flag-mask classification mismatch");
        }
        std::cout << "LdpcPacketFlagsUnit passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
