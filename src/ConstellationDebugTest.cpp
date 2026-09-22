#include "ConstellationDebug.hpp"
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>

using namespace openisac;
using namespace openisac::constellation_debug;
void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
int main(int argc, char** argv) {
    Frame frame;
    Snapshot bank;
    bank.session = 123456;
    bank.overview.resize(32, {1.0F, -1.0F});
    bank.pilot_indices = {0};
    power_control::AllocationPlan plan;
    plan.plan_id = 42;
    plan.constellation_ids.resize(32, power_control::ConstellationId::Qpsk);
    plan.power_linear.resize(32, 4.0);
    std::vector<int> carriers;
    std::vector<std::complex<float>> iq;
    for (int k = 1; k <= 16; ++k) {
        plan.constellation_ids[k] = static_cast<power_control::ConstellationId>(k);
        bank.data_indices.push_back(k);
    }
    // Each type gets >256 payload REs; all 16 must survive bounded sampling.
    for (int i = 0; i < 600; ++i) for (int k = 1; k <= 16; ++k) {
        carriers.push_back(k);
        const auto& c = power_control::constellation_definition(plan.constellation_ids[k]);
        const auto symbol = c.points[i % c.points.size()].symbol * 2.0;
        iq.emplace_back(static_cast<float>(symbol.real()), static_cast<float>(symbol.imag()));
    }
    frame.reset(1, 1700000000000000000ULL);
    frame.add_payload(framing::kPowerControlMapping, &plan, 3, carriers, 0, iq.data(), iq.size());
    for (const auto& g : frame.groups) {
        check(g.count == 256, "sample bound/type coverage");
        check(g.plan_id == 42 && g.frame == 1, "packet plan/source binding");
    }
    bank.merge(frame);
    // No payload / idle still republishes all dormant types with original timestamps.
    frame.reset(2, 1700000000050000000ULL);
    bank.merge(frame);
    check(bank.groups[15].count == 256 && bank.groups[15].frame == 1, "dormant type lost");
    check(bank.allocation_frame == 1, "idle changed confirmed allocation");
    const auto golden = serialize(bank);
    check(golden.samples.size() == 16 * 256 * 16, "binary sample length");
    if (argc == 2) {
        const std::string prefix = argv[1];
        std::ofstream(prefix + ".json") << golden.metadata;
        std::ofstream raw(prefix + ".iq", std::ios::binary);
        raw.write(reinterpret_cast<const char*>(bank.overview.data()), bank.overview.size() * 8);
        std::ofstream samples(prefix + ".bin", std::ios::binary);
        samples.write(reinterpret_cast<const char*>(golden.samples.data()), golden.samples.size());
    }
    // Mini-header/control/idle must never enter typed payload groups.
    for (const auto flags : {1, 2, 8, 5, 6, 12}) {
        frame.reset(3, 1700000000100000000ULL);
        frame.add_payload(static_cast<std::uint8_t>(flags), &plan, 3, carriers, 0, iq.data(), iq.size());
        check(!frame.has_payload && !frame.groups[0].count, "control classified as user data");
    }
    frame.reset(3, 1700000000100000000ULL);
    frame.add_payload(4, nullptr, 3, carriers, 0, iq.data(), iq.size());
    check(!frame.has_payload, "unknown plan classified");
    frame.add_payload(4, &plan, 3, carriers, carriers.size(), iq.data(), 1);
    check(!frame.has_payload, "truncated range accepted");
    plan.power_linear[3] = 0;
    frame.add_payload(4, &plan, 3, carriers, 0, iq.data(), iq.size());
    check(!frame.has_payload, "invalid power partially accepted");
    plan.power_linear[3] = 4;
    plan.power_linear[3] = std::numeric_limits<double>::quiet_NaN();
    frame.add_payload(4, &plan, 3, carriers, 0, iq.data(), iq.size());
    check(!frame.has_payload, "NaN power accepted under fast-math");
    plan.power_linear[3] = 4;
    // Packet offset excludes a sentinel control RE and uses the exact carrier.
    std::vector<int> short_bins{0, 1};
    const std::complex<float> point{2, -2};
    frame.add_payload(4, &plan, 3, short_bins, 1, &point, 1);
    check(frame.groups[0].samples[0].subcarrier == 1, "payload offset mismatch");
    plan.plan_id = 43;
    frame.add_payload(4, &plan, 4, short_bins, 1, &point, 1);
    check(frame.groups[0].count == 1 && frame.groups[0].plan_id == 43, "mixed plans retained");
    bank.merge(frame);
    check(bank.groups[0].plan_id == 43 && bank.groups[15].plan_id == 42, "per-type plan retention");
    frame.reset(4, 1700000000150000000ULL);
    frame.add_payload(0, nullptr, 0, short_bins, 1, &point, 1);
    check(frame.groups[0].count == 1 && !frame.groups[0].mapped, "legacy payload absent");
    bank.merge(frame);
    check(!bank.allocation && bank.has_payload, "legacy allocation state");
    std::cout << "ConstellationDebug: all checks passed\n";
}
