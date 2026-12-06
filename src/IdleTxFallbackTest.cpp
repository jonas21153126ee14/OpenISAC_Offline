#include "IdleTxFallback.hpp"
#include <iostream>
#include <random>

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

static void check_tdd_pilot_reuse(Config cfg, SymbolVector templates) {
    cfg.uplink.enabled = true;
    cfg.uplink.duplex.mode = DuplexMode::TDD;
    cfg.uplink.duplex.ul_symbol_start = 25;
    cfg.uplink.duplex.ul_symbol_count = 50;
    cfg.uplink.duplex.ul_guard_symbols = 0;
    cfg.uplink.duplex.dl_guard_symbols = 25;
    cfg.sensing.continuous_tx_during_tdd = true;
    for (size_t sym = 25; sym < templates.size(); ++sym) {
        templates[sym] = templates.front();
    }
    // A distinct non-DL template must still use its own transform.
    templates[80] = templates[1];

    IdleTxFallbackBuilder builder(cfg);
    const auto fallback = builder.prepare(templates, {}, std::nullopt, 2.0)->fallback;
    check(*fallback->symbols == templates, "TDD fallback reference changed");

    AlignedVector input(cfg.ofdm.fft_size), output(cfg.ofdm.fft_size);
    AlignedVector expected(cfg.samples_per_frame());
    const auto plan = fftwf_plan_dft_1d(static_cast<int>(cfg.ofdm.fft_size),
        reinterpret_cast<fftwf_complex*>(input.data()),
        reinterpret_cast<fftwf_complex*>(output.data()), FFTW_BACKWARD, FFTW_ESTIMATE);
    check(plan != nullptr, "failed to plan reference IFFT");
    const float base = 1.0f / std::sqrt(cfg.ofdm.fft_size) / 4.0f;
    const float scale = base / 2.0f;
    auto samples = expected.begin();
    for (const auto& symbol : templates) {
        std::copy(symbol.begin(), symbol.end(), input.begin());
        fftwf_execute(plan);
        samples = std::transform(output.end() - cfg.ofdm.cp_length, output.end(), samples,
                                 [scale](auto sample) { return sample * scale; });
        samples = std::transform(output.begin(), output.end(), samples,
                                 [scale](auto sample) { return sample * scale; });
    }
    fftwf_destroy_plan(plan);
    const float expected_reference_scale = scale * static_cast<float>(
        openisac::power_control::normalize_tx_rms(expected, cfg.power_control.experiment_tx_rms)) / base;
    check(std::memcmp(fallback->samples.data(), expected.data(),
                      expected.size() * sizeof(std::complex<float>)) == 0,
          "TDD fallback IQ differs from per-symbol IFFT");
    check(fallback->reference_scale == expected_reference_scale,
          "TDD fallback reference scale changed");
}

int main() {
    using namespace openisac::power_control;
    try {
        auto cfg = make_default_bs_config();
        cfg.ofdm.fft_size = 1024;
        cfg.ofdm.cp_length = 128;
        cfg.ofdm.num_symbols = 100;
        cfg.ofdm.dc_null_active_subcarriers = 1023;
        cfg.ofdm.pilot_positions = {571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451};
        cfg.power_control.experiment_tx_rms = .05;
        const auto layout = build_data_resource_grid_layout(cfg);
        SymbolVector templates(100, AlignedVector(1024, {0.70710678f, 0.70710678f}));
        std::mt19937 random(20261011);
        for (auto& symbol : templates)
            for (auto& point : symbol)
                point = {(random() & 1U) ? .70710678f : -.70710678f,
                         (random() & 1U) ? .70710678f : -.70710678f};
        std::vector<int> carriers;
        for (size_t sym = 0; sym < templates.size(); ++sym) {
            templates[sym][0] = {};
            const int rank = layout.actual_symbol_to_data_symbol[sym];
            if (rank < 0 || is_reserved_sync_symbol(cfg, sym)) continue;
            for (size_t i = 0; i < layout.num_non_pilot_subcarriers; ++i)
                if (layout.payload_rank[layout.non_pilot_offsets[rank] + i] >= 0)
                    carriers.push_back(layout.non_pilot_subcarrier_indices[i]);
        }
        IdleTxFallbackBuilder builder(cfg);
        AllocationPlan plan;
        plan.plan_id = 3001;
        plan.constellation_ids.assign(1024, ConstellationId::Apsk64A);
        plan.power_linear.assign(1024, 1.0);
        auto prepared = builder.prepare(templates, carriers, plan, 2.0);
        const auto original = prepared->fallback;
        check(original->plan->plan_id == plan.plan_id, "fallback plan mismatch");
        check(original->plan_tag == allocation_plan_tag(plan), "fallback tag mismatch");
        IdleConstellationSequence reference(1024);
        reference.configure_resources(carriers);
        reference.configure(plan);
        AlignedVector a(carriers.size()), b(carriers.size());
        reference.fill_symbols(0, a.data());
        prepared->sequence.fill_symbols(0, b.data());
        check(a == b, "fallback preparation advanced the normal idle PRNG");
        for (size_t sym = 0; sym < 100; ++sym) {
            check((*original->symbols)[sym][0] == std::complex<float>{}, "fallback transmitted DC");
            const int rank = layout.actual_symbol_to_data_symbol[sym];
            if (rank < 0 || is_reserved_sync_symbol(cfg, sym))
                check((*original->symbols)[sym] == templates[sym], "sync/reference changed");
            else {
                for (const auto pilot : cfg.ofdm.pilot_positions)
                    check((*original->symbols)[sym][pilot] == templates[sym][pilot], "pilot changed");
                for (size_t re = layout.payload_offsets[rank]; re < layout.payload_offsets[rank+1]; ++re)
                    check((*original->symbols)[sym][carriers[re]] == a[re], "fallback contains non-idle payload");
            }
        }
        AlignedVector fft_in(1024), fft_out(1024);
        auto forward = fftwf_plan_dft_1d(1024,
            reinterpret_cast<fftwf_complex*>(fft_in.data()),
            reinterpret_cast<fftwf_complex*>(fft_out.data()), FFTW_FORWARD, FFTW_ESTIMATE);
        const float scale = original->reference_scale / std::sqrt(1024.0f) / 4.0f;
        for (size_t sym = 0; sym < 100; ++sym) {
            const auto* samples = original->samples.data() + sym * 1152;
            for (size_t j = 0; j < 128; ++j)
                check(samples[j] == samples[1024+j], "CP differs from symbol tail");
            std::copy_n(samples+128, 1024, fft_in.begin());
            fftwf_execute(forward);
            for (size_t k = 0; k < 1024; ++k)
                check(std::abs(fft_out[k] / (1024.0f * scale) - (*original->symbols)[sym][k]) < 3e-5,
                    "sensing reference differs from transmitted waveform");
        }
        fftwf_destroy_plan(forward);
        double energy = 0;
        for (auto value : original->samples) energy += std::norm(value);
        check(std::abs(std::sqrt(energy / original->samples.size()) - .05) < 1e-6, "fallback RMS changed");
        plan.plan_id++;
        auto next = builder.prepare(templates, carriers, plan, 2.0);
        check(original->plan->plan_id == 3001 && next->fallback->plan->plan_id == 3002,
            "preparing a future plan mutated the active fallback");
        auto legacy = builder.prepare(templates, carriers, std::nullopt, 1.0);
        check(!legacy->fallback->plan && *legacy->fallback->symbols == templates,
            "legacy startup fallback changed its reference");
        check_tdd_pilot_reuse(cfg, templates);
        std::cout << "IdleTxFallbackUnit passed: waveform/reference, CP, DC, pilots, RMS, plan lifetime, unchanged PRNG, TDD IQ equivalence\n";
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
