// Dependency-free bridge: experiment plans and geometry come from production C++.
#include "power_control/Phase2Optimizer.hpp"
#include "power_control/Constellation.hpp"
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <cmath>

using namespace openisac::power_control;
int main(int argc, char** argv) {
    try {
        std::cout << std::setprecision(17);
        if (argc == 2 && std::string(argv[1]) == "--catalog") {
            std::cout << '[';
            bool comma = false;
            for (const auto& c : constellation_catalog()) {
                if (comma) std::cout << ',';
                comma = true;
                std::cout << "{\"id\":" << unsigned(c.id) << ",\"name\":\"" << c.name
                    << "\",\"bits\":" << unsigned(c.bits_per_symbol)
                    << ",\"mu4\":" << c.fourth_moment << ",\"nu_inv2\":" << c.inverse_second_moment
                    << ",\"points\":[";
                for (std::size_t i = 0; i < c.points.size(); ++i) {
                    if (i) std::cout << ',';
                    std::cout << '[' << c.points[i].symbol.real() << ',' << c.points[i].symbol.imag() << ']';
                }
                std::cout << "]}";
            }
            std::cout << "]\n";
            return 0;
        }
        const bool receiver_weights = argc == 2 && std::string(argv[1]) == "--receiver-noise-weights";
        if (argc != 1 && !receiver_weights) throw std::invalid_argument("unknown planner option");
        // Legacy stdin: N Rmin policy allowed_count IDs... comm_gains... sensing_gains...
        // Receiver mode replaces sensing gains with window noise weights and appends noise BER.
        std::size_t n = 0, allowed = 0;
        std::string policy;
        Phase2OptimizerConfig cfg;
        if (!(std::cin >> n >> cfg.minimum_average_rate >> policy >> allowed) ||
            n < 2 || n > 4096 || allowed < 1 || allowed > 16 ||
            (policy != "uniform" && policy != "optimized")) {
            throw std::invalid_argument("invalid experiment plan input header");
        }
        cfg.average_power = 1.0;
        cfg.peak_power = 4.0;
        cfg.coherent_symbols = 100;
        cfg.communication_noise = 1.0e-12; // Explicit non-binding communication model.
        cfg.uniform_power = policy == "uniform";
        cfg.bilevel_max_iterations = 100;
        cfg.dual_search_rate_samples = 31;
        cfg.dual_search_power_samples = 41;
        for (std::size_t i = 0; i < allowed; ++i) {
            unsigned id;
            if (!(std::cin >> id)) throw std::invalid_argument("missing constellation ID");
            cfg.allowed_constellations.push_back(static_cast<ConstellationId>(id));
        }
        std::vector<double> comm(n), sensing(n);
        for (auto& gain : comm) if (!(std::cin >> gain)) throw std::invalid_argument("missing communication CSI");
        for (auto& gain : sensing) if (!(std::cin >> gain)) throw std::invalid_argument("missing sensing CSI");
        if (receiver_weights && (!(std::cin >> cfg.communication_noise >> cfg.ber_threshold) ||
            !std::isfinite(cfg.communication_noise) || cfg.communication_noise <= 0 ||
            !std::isfinite(cfg.ber_threshold) || cfg.ber_threshold <= 0 || cfg.ber_threshold >= 0.5))
            throw std::invalid_argument("receiver mode requires positive communication noise and valid BER");
        std::string extra;
        if (std::cin >> extra) throw std::invalid_argument("unexpected plan input");
        const auto result = receiver_weights ? optimize_reciprocal_receiver_allocation(comm, sensing, cfg) :
            optimize_frequency_selective_joint_allocation(comm, sensing, SensingFilterMode::ReciprocalFilter, cfg);
        std::cout << "{\"receiver\":\"RF\",\"communication_constraints\":\""
            << (receiver_weights ? "calibrated_awgn_ber_model" : "non_binding_model") << "\","
            "\"average_power\":1,\"peak_power\":4,\"coherent_symbols\":100,\"minimum_rate\":"
            << cfg.minimum_average_rate << ",\"achieved_rate\":" << result.achieved_average_rate
            << ",\"predicted_weighted_objective\":" << result.objective
            << ",\"predicted_analytic_metric\":" << result.sensing_metric
            << ",\"communication_noise\":" << cfg.communication_noise
            << ",\"ber_threshold\":" << cfg.ber_threshold
            << ",\"objective_definition\":\"" << (receiver_weights ? "sum(window_squared*nu/power)" : "legacy_target_channel_weighted")
            << "\",\"ber_minimum_power\":[";
        for (std::size_t i = 0; i < n; ++i) {
            if (i) std::cout << ',';
            std::cout << result.ber_minimum_power[i];
        }
        std::cout << "],\"ids\":[";
        for (std::size_t i = 0; i < n; ++i) {
            if (i) std::cout << ',';
            std::cout << unsigned(result.plan.constellation_ids[i]);
        }
        std::cout << "],\"power\":[";
        for (std::size_t i = 0; i < n; ++i) {
            if (i) std::cout << ',';
            std::cout << result.plan.power_linear[i];
        }
        std::cout << "]}\n";
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 2;
    }
}
