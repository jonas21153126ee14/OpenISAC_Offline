// Measure the actual production generator. Run Release builds pinned to one CPU.
// OPENISAC_IDLE_LEGACY builds this same harness against the pre-change header/lib.
#include "power_control/Phase1Modem.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>
#include <vector>
using namespace openisac::power_control;
using Clock = std::chrono::steady_clock;

static std::uint64_t hash_symbols(const std::vector<std::complex<float>>& values) {
    std::uint64_t hash = UINT64_C(14695981039346656037);
    for (const auto value : values) {
        for (float x : {value.real(), value.imag()}) {
            std::uint32_t bits;
            std::memcpy(&bits, &x, sizeof bits);
            hash ^= bits;
            hash *= UINT64_C(1099511628211);
        }
    }
    return hash;
}

static void stats(const char* name, std::vector<double> values) {
    const double mean = std::accumulate(values.begin(), values.end(), 0.0) / values.size();
    std::sort(values.begin(), values.end());
    std::cout << ",\"" << name << "\":{\"mean\":" << mean
              << ",\"p50\":" << values[values.size()/2]
              << ",\"p99\":" << values[(values.size()-1)*99/100]
              << ",\"max\":" << values.back() << ",\"samples\":" << values.size() << '}';
}

int main(int argc, char** argv) {
    if (argc != 4) { std::cerr << "Usage: IdleSymbolBenchmark METHOD REPETITION PLANS.txt\n"; return 2; }
    try {
        const std::string method = argv[1];
#ifdef OPENISAC_IDLE_LEGACY
        if (method != "original_cache") throw std::runtime_error("legacy benchmark requires original_cache");
#else
        if (method != "scaled_cache") throw std::runtime_error("idle generation is fixed to scaled_cache");
#endif
        const int repetition = std::stoi(argv[2]);
        std::ifstream file(argv[3]);
        std::size_t nplans = 0, fft = 0;
        file >> nplans >> fft;
        if (!file || !nplans || fft != 1024) throw std::runtime_error("expected 1024-bin recorded plans");
        std::vector<AllocationPlan> recorded(nplans);
        for (auto& p : recorded) {
            file >> p.plan_id;
            p.constellation_ids.resize(fft); p.power_linear.resize(fft);
            for (size_t k = 0; k < fft; ++k) {
                unsigned id; file >> id >> p.power_linear[k];
                p.constellation_ids[k] = static_cast<ConstellationId>(id);
            }
        }
        if (!file) throw std::runtime_error("truncated plan input");
        const std::vector<int> pilots{571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451};
        std::vector<int> resources;
        for (int row = 0; row < 93; ++row)
            for (int k = 1; k < 1024; ++k)
                if (std::find(pilots.begin(), pilots.end(), k) == pilots.end()) resources.push_back(k);
        if (resources.size() != 93651) throw std::runtime_error("wrong DC-null layout");
        const auto& catalog = constellation_catalog();
        for (const auto kind : {"QPSK", "16QAM", "256QAM", "A-64APSK", "mixed16", "recorded_dynamic"}) {
            std::vector<AllocationPlan> plans = recorded;
            if (std::string(kind) != "recorded_dynamic") {
                plans.resize(16);
                for (size_t e = 0; e < plans.size(); ++e) {
                    auto& p = plans[e]; p.plan_id = 3000 + e;
                    p.constellation_ids.resize(fft); p.power_linear.resize(fft);
                    for (size_t k = 0; k < fft; ++k) {
                        p.constellation_ids[k] = std::string(kind) == "mixed16" ? catalog[(k+e)%catalog.size()].id
                            : (std::string(kind) == "QPSK" ? ConstellationId::Qpsk
                            : (std::string(kind) == "16QAM" ? ConstellationId::Qam16
                            : (std::string(kind) == "256QAM" ? ConstellationId::Qam256 : ConstellationId::Apsk64A)));
                        p.power_linear[k] = 1 + .8 * std::sin((k+e)*6.283185307179586/1024);
                    }
                }
            }
            IdleConstellationSequence sequence(fft);
            sequence.configure_resources(resources);
            std::vector<std::complex<float>> output(resources.size());
            for (size_t i = 0; i < 32; ++i) sequence.configure(plans[i%plans.size()]);
            std::vector<double> configure_us, fill_us;
            for (size_t i = 0; i < 300; ++i) {
                const auto start = Clock::now();
                sequence.configure(plans[i%plans.size()]);
                configure_us.push_back(std::chrono::duration<double,std::micro>(Clock::now()-start).count());
            }
            sequence.configure(plans.back());
            for (int frame = 0; frame < 50; ++frame) sequence.fill_symbols(0, output.data());
            for (int frame = 0; frame < 500; ++frame) {
                const auto start = Clock::now();
                sequence.fill_symbols(0, output.data());
                fill_us.push_back(std::chrono::duration<double,std::micro>(Clock::now()-start).count());
            }
            std::cout << std::setprecision(12) << "{\"method\":\"" << method << "\",\"case\":\"" << kind
                      << "\",\"repetition\":" << repetition << ",\"fft\":1024,\"idle_re\":" << resources.size()
                      << ",\"waveform_hash\":\"" << hash_symbols(output) << '\"';
            stats("configure_us", configure_us); stats("fill_us", fill_us);
            std::cout << "}\n" << std::flush;
            if (std::string(kind) != "recorded_dynamic") continue;
            // Directly time configure + F full frames, rather than inferring
            // amortized totals from isolated hot-cache measurements alone.
            for (const size_t period : {1, 16, 256, 1536}) {
                const size_t frames = 3072;
                sequence.configure(plans.front());
                const auto start = Clock::now();
                for (size_t frame = 0; frame < frames; ++frame) {
                    if (frame % period == 0) sequence.configure(plans[(frame/period)%plans.size()]);
                    sequence.fill_symbols(0, output.data());
                }
                const double us = std::chrono::duration<double,std::micro>(Clock::now()-start).count()/frames;
                std::cout << "{\"method\":\"" << method << "\",\"case\":\"recorded_amortized\",\"repetition\":"
                          << repetition << ",\"period_frames\":" << period << ",\"frames\":" << frames
                          << ",\"us_per_frame\":" << us << ",\"waveform_hash\":\"" << hash_symbols(output) << "\"}\n" << std::flush;
            }
        }
        return 0;
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
