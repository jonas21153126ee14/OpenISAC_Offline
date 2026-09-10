#pragma once
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include "ClockMath.hpp"

namespace openisac {
// Time is measured in nominal BS sample-clock seconds. Each oscillator has its
// own offset, linear thermal drift and seeded, smooth low-frequency wander.
// These are configurable experiment parameters, not measured N310 specifications.
struct OscillatorModel {
    double offset_ppm = 0.0;
    double drift_ppm_per_s = 0.0;
    double wander_ppm = 0.0;
    double period_s = 20.0;
    double phase = 0.0;
    double ppm(double t) const {
        constexpr double tau = 6.2831853071795864769;
        return offset_ppm + drift_ppm_per_s * t + wander_ppm *
            (0.7 * std::sin(tau * t / period_s + phase) +
             0.3 * std::sin(tau * t / (period_s * 0.371) + 2.1 * phase));
    }
};

struct IndependentClockModel {
    OscillatorModel bs, ue;
    struct State { double ratio; double cfo_hz; double bs_ppm; double ue_ppm; };
    State at(double t, double carrier_hz, double extra_cfo_hz = 0.0,
             double extra_sro_ppm = 0.0) const {
        const double b = bs.ppm(t), u = ue.ppm(t);
        const double ratio = (1.0 + u * 1e-6) / (1.0 + b * 1e-6);
        // RX complex baseband is TX carrier minus RX LO. A faster UE clock
        // therefore gives positive SRO and NEGATIVE downlink CFO.
        const double effective_ratio = ratio * (1.0 + extra_sro_ppm * 1e-6);
        if (!finite_clock_value(effective_ratio) || effective_ratio < 0.999 ||
            effective_ratio > 1.001 || !finite_clock_value(b) || !finite_clock_value(u)) {
            throw std::runtime_error("independent clock model exceeds +/-1000 ppm");
        }
        return {effective_ratio, carrier_hz * (1.0 - ratio) + extra_cfo_hz, b, u};
    }
    static double seeded_phase(uint64_t seed) {
        seed += 0x9e3779b97f4a7c15ULL;
        seed = (seed ^ (seed >> 30)) * 0xbf58476d1ce4e5b9ULL;
        seed = (seed ^ (seed >> 27)) * 0x94d049bb133111ebULL;
        seed ^= seed >> 31;
        return static_cast<double>(seed >> 11) * (6.2831853071795864769 / 9007199254740992.0);
    }
};
} // namespace openisac
