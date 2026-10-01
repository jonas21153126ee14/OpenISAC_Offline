#pragma once
#include <algorithm>
#include <cmath>
#include <complex>
#include <stdexcept>

namespace openisac::power_control {
// Returns the applied amplitude multiplier. Zero preserves legacy backoff.
// Every sample (including CP/control symbols) contributes to measured TX RMS.
template <class Samples>
double normalize_tx_rms(Samples& samples, double target) {
    if (target == 0.0) return 1.0;
    if (!(target > 0.0 && target <= 1.0) || !std::isfinite(target) || samples.empty())
        throw std::invalid_argument("invalid TX RMS normalization request");
    double energy=0.0, peak=0.0;
    for (auto x : samples) {
        const double e=std::norm(std::complex<double>(x));
        if (!std::isfinite(e)) throw std::runtime_error("nonfinite TX IQ");
        energy+=e; peak=std::max(peak,e);
    }
    if (!(energy>0.0)) throw std::runtime_error("cannot normalize zero TX frame");
    const double scale=target/std::sqrt(energy/samples.size());
    if (peak*scale*scale>1.0) throw std::runtime_error("requested TX RMS would clip; experiment rejected");
    for(auto& x:samples) x*=static_cast<float>(scale);
    return scale;
}
}
