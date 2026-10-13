#include "power_control/AllocationPlan.hpp"
#include "power_control/Constellation.hpp"
#include "power_control/Phase1Modem.hpp"
#include "power_control/Phase2Optimizer.hpp"
#include "power_control/Phase4PlanProtocol.hpp"

#include <cmath>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

std::vector<std::uint8_t> label_bits(std::uint16_t label, std::uint8_t width) {
    std::vector<std::uint8_t> bits;
    bits.reserve(width);
    for (std::uint8_t bit = 0; bit < width; ++bit) {
        bits.push_back(static_cast<std::uint8_t>(
            (label >> (width - bit - 1U)) & 1U));
    }
    return bits;
}

bool symbols_differ(
    const openisac::power_control::ConstellationDefinition& left,
    const openisac::power_control::ConstellationDefinition& right)
{
    if (left.points.size() != right.points.size()) return true;
    for (std::size_t index = 0; index < left.points.size(); ++index) {
        if (std::abs(left.points[index].symbol - right.points[index].symbol) >
            1.0e-12) {
            return true;
        }
    }
    return false;
}

}  // namespace

int main() {
    using namespace openisac::power_control;
    try {
        const auto& catalog = constellation_catalog();
        require(catalog.size() == 16U, "catalog does not contain 16 constellations");

        AllocationPlan all_plan;
        all_plan.plan_id = 16;
        all_plan.constellation_ids.reserve(catalog.size());
        all_plan.power_linear.assign(catalog.size(), 1.0);
        for (const auto& constellation : catalog) {
            all_plan.constellation_ids.push_back(constellation.id);
            require(
                constellation.points.size() ==
                    (1U << constellation.bits_per_symbol),
                constellation.name + " point count does not match its rate");

            std::complex<double> mean{};
            double average_energy = 0.0;
            for (const auto& point : constellation.points) {
                mean += point.symbol;
                average_energy += std::norm(point.symbol);
            }
            mean /= static_cast<double>(constellation.points.size());
            average_energy /= static_cast<double>(constellation.points.size());
            require(std::abs(mean) < 1.0e-12, constellation.name + " is not centered");
            require(
                std::abs(average_energy - 1.0) < 1.0e-12,
                constellation.name + " is not unit-energy normalized");
            const double required_snr =
                required_symbol_snr(constellation.id, 1.0e-4);
            require(
                std::isfinite(required_snr) && required_snr > 0.0,
                constellation.name + " has no valid optimizer BER model");

            AllocationPlan plan;
            plan.constellation_ids = {constellation.id};
            plan.power_linear = {1.7};
            const std::vector<int> resources{0};
            for (std::uint16_t label = 0; label < constellation.points.size(); ++label) {
                const auto expected = label_bits(label, constellation.bits_per_symbol);
                const std::vector<std::complex<float>> sample{
                    modulate_payload_label(plan, 0, label)};
                require(
                    hard_demodulate_payload_bits(
                        plan, resources, 0, sample, expected.size()) == expected,
                    constellation.name + " noiseless hard-RX round trip failed");

                std::vector<float> llrs;
                append_payload_max_log_llrs(
                    plan,
                    resources,
                    0,
                    sample.data(),
                    sample.size(),
                    expected.size(),
                    1.0e-3,
                    llrs);
                require(llrs.size() == expected.size(), "LLR width mismatch");
                for (std::size_t bit = 0; bit < expected.size(); ++bit) {
                    require(
                        (llrs[bit] < 0.0F) == (expected[bit] != 0U),
                        constellation.name + " noiseless soft-RX bit failed");
                }
            }
        }

        all_plan.average_power = allocation_average_power(all_plan);
        all_plan.peak_power = 1.0;

        // Golden hash from the original generic Fisher-Yates generator. An idle
        // fast path must retain the waveform, not merely its power distribution.
        AllocationPlan golden_plan;
        golden_plan.plan_id = 3000;
        golden_plan.constellation_ids.assign(16, ConstellationId::Qpsk);
        golden_plan.power_linear.assign(16, 1.0);
        IdleConstellationSequence golden_sequence(16);
        golden_sequence.configure(golden_plan);
        std::uint64_t golden_hash = UINT64_C(14695981039346656037);
        for (size_t index = 0; index < 4096; ++index) {
            for (size_t sc = 0; sc < 16; ++sc) {
                const auto label = nearest_bit_label(
                    constellation_definition(ConstellationId::Qpsk),
                    std::complex<double>(golden_sequence.next_symbol(sc)));
                golden_hash ^= label;
                golden_hash *= UINT64_C(1099511628211);
            }
        }
        require(golden_hash == UINT64_C(3463781030751648197),
                "QPSK idle fast path changed the original symbol sequence");

        // Exercise the runtime generator across frame-sized chunks, including
        // alphabets larger than a frame and the hardware sensing stride.
        auto sequence_plan = all_plan;
        for (size_t sc = 0; sc < catalog.size(); ++sc) {
            sequence_plan.power_linear[sc] = 0.25 + 0.2 * sc;
        }
        IdleConstellationSequence sequence(catalog.size()), replica(catalog.size());
        sequence.configure(sequence_plan);
        replica.configure(sequence_plan);
        // Compare cached scalar/batch generation against the original mapper.
        // Rotation changes constellation sizes as well as powers at each epoch.
        {
            IdleConstellationSequence scalar(catalog.size());
            IdleConstellationSequence batch(catalog.size());
            IdleConstellationSequence reference(catalog.size());
            std::vector<int> resources;
            for (size_t symbol = 0; symbol < 93; ++symbol)
                for (size_t sc = 0; sc < catalog.size(); ++sc)
                    if ((symbol + sc) % 7 != 0) resources.push_back(static_cast<int>(sc));
            batch.configure_resources(resources);
            for (size_t epoch = 0; epoch < catalog.size(); ++epoch) {
                auto plan = sequence_plan;
                plan.plan_id += epoch;
                for (size_t sc = 0; sc < catalog.size(); ++sc) {
                    plan.constellation_ids[sc] = catalog[(sc + epoch) % catalog.size()].id;
                    plan.power_linear[sc] = 0.001 + (sc + 1) * (epoch + 1) * 0.137;
                }
                scalar.configure(plan);
                batch.configure(plan);
                reference.configure(plan);
                for (size_t frame = 0; frame < 16; ++frame) {
                    const size_t first = frame % 5 == 0 ? resources.size() : (frame * 31) % resources.size();
                    std::vector<std::complex<float>> output(resources.size(), {123, 456});
                    batch.fill_symbols(first, output.data());
                    for (size_t re = 0; re < resources.size(); ++re) {
                        if (re < first) {
                            require(output[re] == std::complex<float>(123,456), "method overwrote payload prefix");
                            continue;
                        }
                        const size_t sc = resources[re];
                        const auto expected = reference.next_symbol(sc);
                        require(output[re] == expected && scalar.next_symbol(sc) == expected,
                                "idle cached scalar/batch waveforms differ");
                        const auto& definition = constellation_definition(plan.constellation_ids[sc]);
                        const auto label = nearest_bit_label(definition,
                            std::complex<double>(expected) / std::sqrt(plan.power_linear[sc]));
                        require(expected == modulate_payload_label(plan, sc, label),
                                "idle cache differs from original payload mapper");
                    }
                }
            }
            auto invalid = sequence_plan;
            invalid.power_linear[0] = -1.0;
            bool rejected = false;
            try { scalar.configure(invalid); } catch (const std::invalid_argument&) { rejected = true; }
            require(rejected, "idle method accepted negative power");
        }
        {
            IdleConstellationSequence scalar(catalog.size()), batch(catalog.size());
            std::vector<int> resources;
            for (size_t symbol = 0; symbol < 93; ++symbol)
                for (size_t sc = 0; sc < catalog.size(); ++sc)
                    if ((symbol + sc) % 7 != 0) resources.push_back(static_cast<int>(sc));
            batch.configure_resources(resources);
            for (size_t epoch = 0; epoch < 2; ++epoch) {
                auto plan = sequence_plan;
                plan.plan_id += epoch;
                scalar.configure(plan);
                batch.configure(plan);
                for (size_t frame = 0; frame < 137; ++frame) {
                    // Mix full, empty and partial UDP payload prefixes; only
                    // the remaining RE may advance each carrier's idle PRNG.
                    const size_t first = frame % 5 == 0 ? resources.size() : (frame * 31) % resources.size();
                    std::vector<std::complex<float>> output(resources.size(), {123, 456});
                    batch.fill_symbols(first, output.data());
                    for (size_t re = 0; re < resources.size(); ++re)
                        require(output[re] == (re < first ? std::complex<float>(123,456)
                            : scalar.next_symbol(resources[re])),
                            "batch idle generation changed symbols or consumed real payload RE");
                }
            }
        }
        for (size_t sc = 0; sc < catalog.size(); ++sc) {
            const auto& constellation = catalog[sc];
            const size_t count = constellation.points.size();
            // Independent original modulo-based Fisher-Yates oracle: fast
            // remainder must preserve every PRNG draw and every emitted label.
            auto state = sequence_plan.plan_id ^
                (UINT64_C(0xd1b54a32d192ed03) * (sc + 1U));
            auto random_word = [&]() {
                auto value = (state += UINT64_C(0x9e3779b97f4a7c15));
                value = (value ^ (value >> 30U)) * UINT64_C(0xbf58476d1ce4e5b9);
                value = (value ^ (value >> 27U)) * UINT64_C(0x94d049bb133111eb);
                return value ^ (value >> 31U);
            };
            std::vector<size_t> oracle(count);
            std::vector<size_t> cycle_counts(count), sampled_counts(count);
            double energy = 0.0, fourth = 0.0;
            for (size_t frame = 0; frame < 2048; ++frame) {
                for (size_t re = 0; re < 100; ++re) {
                    const size_t index = frame * 100 + re;
                    if (index % count == 0) {
                        for (size_t k = 0; k < count; ++k) oracle[k] = k;
                        for (std::uint64_t n = count; n > 1; --n) {
                            const auto threshold = (std::uint64_t{0} - n) % n;
                            std::uint64_t word;
                            do { word = random_word(); } while (word < threshold);
                            std::swap(oracle[n - 1], oracle[word % n]);
                        }
                    }
                    const auto symbol = sequence.next_symbol(sc);
                    require(symbol == modulate_payload_label(sequence_plan, sc,
                        static_cast<std::uint16_t>(oracle[index % count])),
                        "optimized shuffle changed the original waveform");
                    require(symbol == replica.next_symbol(sc), "idle sequence is not reproducible");
                    const auto normalized = std::complex<double>(symbol) /
                        std::sqrt(sequence_plan.power_linear[sc]);
                    const auto label = nearest_bit_label(constellation, normalized);
                    require(std::abs(normalized - point_for_label(constellation, label).symbol) < 1e-6,
                        "idle symbol is outside selected constellation");
                    ++cycle_counts[label];
                    if (index % 20 == 0) ++sampled_counts[label];
                    energy += std::norm(normalized);
                    fourth += std::norm(normalized) * std::norm(normalized);
                    if ((index + 1) % count == 0) {
                        for (auto& hits : cycle_counts) {
                            require(hits == 1, "idle cycle omitted or duplicated a constellation point");
                            hits = 0;
                        }
                        require(std::abs(energy / count - 1.0) < 1e-6, "idle mean power mismatch");
                        require(std::abs(fourth / count - constellation.fourth_moment) < 1e-6,
                            "idle fourth moment mismatch");
                        energy = fourth = 0.0;
                    }
                }
            }
            for (const auto hits : sampled_counts) {
                require(hits > 0, "stride-20 sensing aliases away constellation points");
            }
        }

        AllocationPlan idle_plan;
        idle_plan.constellation_ids = {
            ConstellationId::Qam16, ConstellationId::Qam16};
        idle_plan.power_linear = {0.5, 3.0};
        const std::complex<float> idle_reference{0.70710678F, -0.70710678F};
        const auto idle_low = modulate_idle_reference(
            idle_plan, 0, idle_reference);
        const auto idle_high = modulate_idle_reference(
            idle_plan, 1, idle_reference);
        require(
            std::abs(std::norm(idle_high) / std::norm(idle_low) - 6.0F) <
                1.0e-4F,
            "idle sensing RE did not apply per-subcarrier power");

        const auto restored = deserialize_allocation_plan(
            serialize_allocation_plan(all_plan));
        require(
            restored.constellation_ids == all_plan.constellation_ids,
            "16-constellation wire round trip failed");
        const auto phase4_bytes = make_phase4_plan_announcement(all_plan, 0x5AU);
        const auto phase4_message = parse_phase4_message(
            phase4_bytes.data(), phase4_bytes.size(), catalog.size());
        require(
            phase4_message.plan.has_value() &&
                phase4_message.plan->constellation_ids == all_plan.constellation_ids,
            "16-constellation Phase4 announcement round trip failed");

        require(
            symbols_differ(
                constellation_definition(ConstellationId::Apsk64B),
                constellation_definition(ConstellationId::Apsk64BOffset)),
            "B-64APSK offset geometry was lost");
        require(
            symbols_differ(
                constellation_definition(ConstellationId::Apsk64C),
                constellation_definition(ConstellationId::Apsk64COffset)),
            "C-64APSK offset geometry was lost");
        require(
            symbols_differ(
                constellation_definition(ConstellationId::Apsk16D),
                constellation_definition(ConstellationId::Apsk16DOffset)),
            "D-16APSK offset geometry was lost");

        Phase2OptimizerConfig optimizer;
        optimizer.average_power = 2.0;
        optimizer.peak_power = 4.0;
        optimizer.minimum_average_rate = 2.0;
        optimizer.ber_threshold = 1.0e-2;
        optimizer.communication_noise = 1.0e-4;
        optimizer.bilevel_max_iterations = 40;
        optimizer.dual_search_rate_samples = 9;
        optimizer.dual_search_power_samples = 11;
        optimizer.dual_search_mf_rate_max = 20.0;
        const std::vector<double> communication_csi(8, 1.0);
        const std::vector<double> flat_sensing_csi(8, 1.0);
        const std::vector<double> selective_sensing_csi{
            8.0, 8.0, 4.0, 2.0, 0.5, 0.25, 0.125, 0.0625};
        const auto legacy = optimize_frequency_selective_allocation(
            communication_csi,
            SensingFilterMode::MatchedFilter,
            optimizer);
        const auto flat_joint = optimize_frequency_selective_joint_allocation(
            communication_csi,
            flat_sensing_csi,
            SensingFilterMode::MatchedFilter,
            optimizer);
        require(
            legacy.plan.constellation_ids == flat_joint.plan.constellation_ids,
            "flat sensing CSI changed the legacy constellation plan");
        for (std::size_t index = 0;
             index < legacy.plan.power_linear.size();
             ++index) {
            require(
                std::abs(
                    legacy.plan.power_linear[index] -
                    flat_joint.plan.power_linear[index]) < 1.0e-10,
                "flat sensing CSI changed the legacy power plan");
        }
        const auto joint = optimize_frequency_selective_joint_allocation(
            communication_csi,
            selective_sensing_csi,
            SensingFilterMode::MatchedFilter,
            optimizer);
        const double legacy_score =
            evaluate_phase2_channel_weighted_sensing_metric(
                optimizer, legacy.plan, selective_sensing_csi);
        const double joint_score =
            evaluate_phase2_channel_weighted_sensing_metric(
                optimizer, joint.plan, selective_sensing_csi);
        require(
            joint_score >= legacy_score,
            "joint CSI did not improve the channel-weighted sensing objective");
        require(
            joint.achieved_average_rate + 1.0e-9 >=
                optimizer.minimum_average_rate,
            "joint CSI violated the communication rate constraint");
        for (std::size_t index = 0;
             index < joint.plan.power_linear.size();
             ++index) {
            require(
                joint.plan.power_linear[index] + 1.0e-9 >=
                    joint.ber_minimum_power[index],
                "joint CSI violated a BER power lower bound");
        }

        std::cout << "ConstellationModemUnit passed: 16 catalogs, complete idle cycles, stride 20, power/moments, optimizer, TX, hard RX, soft RX, static/dynamic wire\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
