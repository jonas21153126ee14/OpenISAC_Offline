#ifndef LDPC_PACKET_FLAGS_HPP
#define LDPC_PACKET_FLAGS_HPP

#include <cstdint>

namespace openisac::framing {

inline constexpr std::uint8_t kUserPayload = 0x00;
inline constexpr std::uint8_t kArqFeedback = 0x01;
inline constexpr std::uint8_t kErtmTiming = 0x02;
// This bit selects the Power-Control constellation/power map. By itself it
// still identifies ordinary user payload, not a control message.
inline constexpr std::uint8_t kPowerControlMapping = 0x04;
inline constexpr std::uint8_t kPowerControlUpdate = 0x08;
// The previously unused combination carries the one-shot plan verification.
inline constexpr std::uint8_t kPlanVerification = kArqFeedback | kErtmTiming;
inline constexpr std::uint8_t kKnownMask = 0x0F;

constexpr bool is_plan_verification(std::uint8_t flags) noexcept {
    return (flags & static_cast<std::uint8_t>(~kPowerControlMapping)) == kPlanVerification;
}

constexpr bool flags_are_known(std::uint8_t flags) noexcept {
    return (flags & static_cast<std::uint8_t>(~kKnownMask)) == 0;
}

// The current wire protocol has exactly two user-payload encodings. Any flag
// carrying ARQ feedback, eRTM timing, or a Power-Control update is internal
// control traffic even when combined with kPowerControlMapping.
constexpr bool is_user_payload_flags(std::uint8_t flags) noexcept {
    return flags == kUserPayload || flags == kPowerControlMapping;
}

}  // namespace openisac::framing

#endif
