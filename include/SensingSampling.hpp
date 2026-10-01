#pragma once
#include <cstddef>
#include <cstdint>

namespace openisac {
// Zero preserves the legacy restart-at-boundary behavior. A nonzero phase
// selects a fixed global symbol residue, including after plan/epoch resets.
inline std::uint64_t sensing_sampling_start(std::uint64_t boundary,
    std::size_t stride, std::size_t phase)
{
    if (phase == 0 || stride == 0) return boundary;
    return boundary + (phase % stride + stride - boundary % stride) % stride;
}
}
