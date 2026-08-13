#include "power_control/Phase2Optimizer.hpp"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace pc = openisac::power_control;

namespace {

const std::vector<double> kCase2ChannelGains = {
    2.50676, 2.33784, 2.32432, 2.22297, 2.16216, 2.13176,
    2.10811, 2.07432, 2.06081, 1.98649, 1.93919, 1.81081,
    1.78378, 1.71622, 1.70946, 1.54730, 1.48649, 1.42568,
    1.40541, 1.31757, 1.18919, 1.18243, 1.14189, 1.09459,
    0.99324, 0.96622, 0.94595, 0.93243, 0.89189, 0.81757,
    0.80405, 0.77703, 0.77703, 0.74324, 0.71284, 0.66892,
    0.64189, 0.57432, 0.48649, 0.48649, 0.43919, 0.39865,
    0.39865, 0.39189, 0.37838, 0.37838, 0.37162, 0.35811,
    0.35811, 0.27703, 0.22973, 0.22973, 0.21622, 0.19595,
    0.17568, 0.14865, 0.13514, 0.11486, 0.10811, 0.08784,
    0.08108, 0.02300, 0.01350, 0.01310,
};

void write_result(
    const std::filesystem::path& path,
    const char* mode,
    const pc::Phase2OptimizationResult& result)
{
    std::ofstream stream(path);
    if (!stream) {
        throw std::runtime_error("cannot create " + path.string());
    }
    stream << "mode,sorted_rank,channel_gain,constellation,power_linear,"
              "ber_minimum_power\n";
    for (std::size_t index = 0; index < kCase2ChannelGains.size(); ++index) {
        stream << mode << ',' << index << ',' << kCase2ChannelGains[index]
               << ',' << pc::to_string(result.plan.constellation_ids[index])
               << ',' << result.plan.power_linear[index]
               << ',' << result.ber_minimum_power[index] << '\n';
    }
}

}  // namespace

int main(int argc, char** argv)
{
    try {
        if (argc != 2) {
            std::cerr << "usage: PowerControlCase2Report OUTPUT_DIR\n";
            return 2;
        }
        const std::filesystem::path output(argv[1]);
        std::filesystem::create_directories(output);
        pc::Phase2OptimizerConfig config;
        config.plan_id = 2002;
        const auto mf = pc::optimize_frequency_selective_allocation(
            kCase2ChannelGains, pc::SensingFilterMode::MatchedFilter, config);
        config.plan_id = 2003;
        const auto rf = pc::optimize_frequency_selective_allocation(
            kCase2ChannelGains, pc::SensingFilterMode::ReciprocalFilter, config);
        write_result(output / "case2_mf.csv", "MF", mf);
        write_result(output / "case2_rf.csv", "RF", rf);
        std::cout << "Case2 report: MF metric=" << mf.sensing_metric
                  << " RF metric=" << rf.sensing_metric << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "PowerControlCase2Report: " << error.what() << '\n';
        return 1;
    }
}
