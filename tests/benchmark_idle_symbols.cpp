// Software microbenchmark, not an N310 streaming acceptance test.
// Build with OPENISAC_BATCH_IDLE after the batch API is available.
#include "power_control/Phase1Modem.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <iostream>
#include <vector>
using namespace openisac::power_control;
int main() {
    for (const auto kind : {"QPSK", "A-64APSK", "mixed16"}) {
        AllocationPlan plan;
        plan.plan_id = 3000;
        plan.constellation_ids.resize(1024);
        plan.power_linear.resize(1024);
        const auto& catalog = constellation_catalog();
        for (size_t k = 0; k < 1024; ++k) {
            plan.constellation_ids[k] = std::string(kind) == "mixed16" ? catalog[k % catalog.size()].id
                : (std::string(kind) == "QPSK" ? ConstellationId::Qpsk : ConstellationId::Apsk64A);
            plan.power_linear[k] = 1 + .8 * std::sin(k * 6.283185307179586 / 1024);
        }
        std::vector<int> resources;
        for (int row = 0; row < 93; ++row)
            for (int k = 0; k < 1008; ++k) resources.push_back(k);
        std::vector<std::complex<float>> output(resources.size());
        IdleConstellationSequence sequence(1024);
        sequence.configure(plan);
#ifdef OPENISAC_BATCH_IDLE
        sequence.configure_resources(resources);
#endif
        std::vector<double> times;
        double checksum = 0;
        for (int frame = 0; frame < 1100; ++frame) {
            const auto start = std::chrono::steady_clock::now();
#ifdef OPENISAC_BATCH_IDLE
            sequence.fill_symbols(0, output.data());
#else
            for (size_t j = 0; j < resources.size(); ++j) output[j] = sequence.next_symbol(resources[j]);
#endif
            const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now()-start).count();
            if (frame >= 100) times.push_back(ms);
            checksum += output[frame % output.size()].real();
        }
        double sum = 0;
        for (double t : times) sum += t;
        std::sort(times.begin(), times.end());
        std::cout << kind << " mean_ms=" << sum/times.size() << " p99_ms=" << times[989]
                  << " max_ms=" << times.back() << " checksum=" << checksum << '\n';
    }
}
