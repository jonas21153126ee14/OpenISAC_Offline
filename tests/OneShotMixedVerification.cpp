#include "LDPCCodec.hpp"
#include "OFDMCore.hpp"
#include "power_control/Phase1Modem.hpp"
#include "power_control/Phase4PlanProtocol.hpp"
#include <iostream>
#include <random>

using namespace openisac::power_control;

int main() {
    async_logger::AsyncLoggerGuard logger;
    LDPCCodec codec(make_ldpc_5041008_cfg());
    Scrambler scrambler(1008);
    BitBlockInterleaver interleaver(1008, 21);
    std::mt19937 rng(3012);
    // The log supplies counts only. Locations, powers and fades are synthetic.
    std::vector<ConstellationId> ids;
    using Id = ConstellationId;
    for (auto [id, count] : std::vector<std::pair<Id,int>>{
             {Id::Qpsk,504}, {Id::Qam16,165}, {Id::Qam64,26}, {Id::Apsk8,27},
             {Id::Apsk16,107}, {Id::Apsk16D,129}, {Id::Apsk16DOffset,26}})
        ids.insert(ids.end(), count, id);
    std::shuffle(ids.begin(), ids.end(), rng);
    AllocationPlan plan;
    plan.plan_id = 3012;
    plan.activation_frame = 3987;
    plan.constellation_ids.assign(1250, Id::Qpsk);
    plan.power_linear.assign(1250, 1.);
    plan.peak_power = 1.5;
    std::vector<int> sc;
    for (int k = 1; k < 1250; ++k) {
        const int f = std::abs(k <= 625 ? k : k - 1250);
        if (f > 500 || (f <= 375 && f % 50 == 25)) continue;
        plan.constellation_ids[k] = ids.at(sc.size());
        plan.power_linear[k] = (sc.size() % 2) ? 1.07 : .93;
        sc.push_back(k);
    }
    if (sc.size() != ids.size()) return 1;
    const auto tag = allocation_plan_tag(plan);
    const auto wire = make_phase4_plan_announcement(plan, tag);
    const auto rx = *parse_phase4_message(wire.data(), wire.size(), 1250).plan;
    const auto payload = make_phase4_plan_acknowledgement(plan.plan_id, plan.activation_frame, tag);
    LDPCCodec::AlignedByteVector padded(63, 0);
    std::copy(payload.begin(), payload.end(), padded.begin());
    LDPCCodec::AlignedIntVector encoded, tmp;
    codec.encode_frame(padded, encoded);
    scrambler.scramble(encoded);
    interleaver.interleave_inplace(encoded, tmp);
    std::vector<uint8_t> bits(encoded.begin(), encoded.end());
    constexpr auto first = LdpcPacketFraming::kControlSymbols;
    auto mapped = map_payload_bits(plan, sc, first, bits);
    auto decode = [&](const auto& samples, const std::vector<float>* powers) {
        std::vector<float> soft;
        append_payload_max_log_llrs(rx, sc, first, samples.data(), samples.size(),
                                    bits.size(), .01, soft, powers);
        LDPCCodec::AlignedFloatVector llrs(soft.begin(), soft.end()), scratch;
        interleaver.deinterleave_inplace(llrs, scratch);
        scrambler.soft_descramble(llrs);
        LDPCCodec::AlignedByteVector out;
        codec.decode_frame(llrs, out);
        return out;
    };
    std::vector<float> powers(mapped.symbols.size(), 1.f);
    if (decode(mapped.symbols, nullptr) != padded || decode(mapped.symbols, &powers) != padded)
        throw std::runtime_error("clean mixed verification failed");
    std::normal_distribution<float> noise(0.f, .07f);
    int old_ok = 0, new_ok = 0, bad_header = 0;
    for (int trial = 0; trial < 64; ++trial) {
        auto samples = mapped.symbols;
        for (size_t i = 0; i < samples.size(); ++i) {
            // A moving spectral null. Both decoders get identical ZF samples.
            float h = (i + trial * 7) % 32 < 4 ? .02f : 1.f;
            powers[i] = h*h;
            samples[i] += std::complex<float>(noise(rng), noise(rng)) / h;
        }
        const auto old = decode(samples, nullptr);
        old_ok += old == padded;
        bad_header += !looks_like_phase4_message(reinterpret_cast<const uint8_t*>(old.data()), payload.size());
        new_ok += decode(samples, &powers) == padded;
    }
    std::cout << "64 trials: old=" << old_ok << " invalid_magic=" << bad_header
              << " weighted=" << new_ok << std::endl;
    if (new_ok != 64 || new_ok <= old_ok || !bad_header) return 1;

    // Separate sanity check: use the logged solver gain range, without
    // assuming its extrema identify the channel during verification.
    int range_old = 0, range_new = 0;
    std::normal_distribution<float> unit(0.f, std::sqrt(.5f));
    for (int trial = 0; trial < 64; ++trial) {
        auto samples = mapped.symbols;
        for (size_t i = 0; i < samples.size(); ++i) {
            const double x = ((i + trial * 13) % 97) / 96.;
            powers[i] = static_cast<float>(6.67899 + (137.285 - 6.67899) * std::pow(x, 2.6));
            samples[i] += std::complex<float>(unit(rng), unit(rng)) / std::sqrt(powers[i]);
        }
        range_old += decode(samples, nullptr) == padded;
        range_new += decode(samples, &powers) == padded;
    }
    std::cout << "Synthetic gain range, 64 trials: old=" << range_old
              << " weighted=" << range_new << std::endl;
    return range_new >= range_old && range_new > 0 ? 0 : 1;
}
