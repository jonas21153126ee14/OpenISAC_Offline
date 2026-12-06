#pragma once

#include "Common.hpp"
#include "power_control/TxPowerNormalization.hpp"
#include <cstring>
#include <fftw3.h>

// A complete payload-free frame, including its exact sensing reference. It is
// immutable after preparation and travels with the corresponding queued frame;
// TX must never pick a future plan merely because it has already been prepared.
struct IdleTxFallback {
    AlignedVector samples;
    std::shared_ptr<const SymbolVector> symbols;
    std::shared_ptr<const openisac::power_control::AllocationPlan> plan;
    float reference_scale = 1.0f;
    std::uint8_t plan_tag = 0;
    std::uint64_t csi_valid_until_frame = std::numeric_limits<std::uint64_t>::max();
    double csi_valid_until_ms = std::numeric_limits<double>::infinity();
    double csi_tx_gain_db = std::numeric_limits<double>::quiet_NaN();
};

struct PreparedIdlePlan {
    explicit PreparedIdlePlan(size_t carriers) : sequence(carriers) {}
    openisac::power_control::IdleConstellationSequence sequence;
    std::shared_ptr<const IdleTxFallback> fallback;
    double backoff = 1.0;
};

// Each caller owns a builder (and FFTW workspace). Construct both builders
// before starting threads: no FFTW planning or shared FFT buffers in workers.
class IdleTxFallbackBuilder {
public:
    explicit IdleTxFallbackBuilder(const Config& cfg)
        : cfg_(cfg), input_(cfg.ofdm.fft_size), output_(cfg.ofdm.fft_size) {
        plan_ = fftwf_plan_dft_1d(static_cast<int>(cfg.ofdm.fft_size),
            reinterpret_cast<fftwf_complex*>(input_.data()),
            reinterpret_cast<fftwf_complex*>(output_.data()),
            FFTW_BACKWARD, FFTW_ESTIMATE);
        if (!plan_) throw std::runtime_error("cannot prepare idle fallback IFFT");
    }
    ~IdleTxFallbackBuilder() { fftwf_destroy_plan(plan_); }
    IdleTxFallbackBuilder(const IdleTxFallbackBuilder&) = delete;
    IdleTxFallbackBuilder& operator=(const IdleTxFallbackBuilder&) = delete;

    std::shared_ptr<PreparedIdlePlan> prepare(
        const SymbolVector& templates, const std::vector<int>& carriers,
        const std::optional<openisac::power_control::AllocationPlan>& allocation,
        double backoff,
        std::uint64_t valid_until_frame = std::numeric_limits<std::uint64_t>::max(),
        double valid_until_ms = std::numeric_limits<double>::infinity(),
        double tx_gain_db = std::numeric_limits<double>::quiet_NaN()) {
        auto prepared = std::make_shared<PreparedIdlePlan>(cfg_.ofdm.fft_size);
        prepared->backoff = backoff;
        prepared->sequence.configure_resources(carriers);
        auto fallback = std::make_shared<IdleTxFallback>();
        fallback->csi_valid_until_frame = valid_until_frame;
        fallback->csi_valid_until_ms = valid_until_ms;
        fallback->csi_tx_gain_db = tx_gain_db;
        auto symbols = std::make_shared<SymbolVector>(templates);
        const auto layout = build_data_resource_grid_layout(cfg_);
        const auto duplex = build_duplex_frame_layout(cfg_);
        if (allocation) {
            prepared->sequence.configure(*allocation);
            fallback->plan = std::make_shared<const openisac::power_control::AllocationPlan>(*allocation);
            fallback->plan_tag = openisac::power_control::allocation_plan_tag(*allocation);
            // Use a copy so the normal stream's PRNG starts at exactly the same
            // state as before; emergency frames never consume its idle sequence.
            auto emergency_sequence = prepared->sequence;
            AlignedVector idle(carriers.size());
            emergency_sequence.fill_symbols(0, idle.data());
            for (size_t sym = 0; sym < cfg_.ofdm.num_symbols; ++sym) {
                const int rank = layout.actual_symbol_to_data_symbol[sym];
                if (rank < 0 || is_reserved_sync_symbol(cfg_, sym)) continue;
                for (size_t re = layout.payload_offsets[rank];
                     re < layout.payload_offsets[rank + 1]; ++re)
                    (*symbols)[sym][carriers[re]] = idle[re];
            }
        }
        fallback->samples.resize(cfg_.samples_per_frame());
        const float base = 1.0f / std::sqrt(cfg_.ofdm.fft_size) / 4.0f;
        float scale = static_cast<float>(static_cast<double>(base) / backoff);
        const size_t symbol_samples = cfg_.ofdm.fft_size + cfg_.ofdm.cp_length;
        const size_t reference_bytes = cfg_.ofdm.fft_size * sizeof(std::complex<float>);
        const std::complex<float>* fixed_pilot_reference = nullptr;
        const std::complex<float>* fixed_pilot_waveform = nullptr;
        for (size_t sym = 0; sym < cfg_.ofdm.num_symbols; ++sym) {
            auto* out = fallback->samples.data() + sym * symbol_samples;
            auto& reference = (*symbols)[sym];
            const bool outside_downlink = !duplex.is_downlink(sym);
            if (outside_downlink && !cfg_.sensing.continuous_tx_during_tdd) {
                std::fill(reference.begin(), reference.end(), std::complex<float>{});
                std::fill_n(out, symbol_samples, std::complex<float>{});
                continue;
            }
            const bool pilot_candidate = outside_downlink && reference.size() == cfg_.ofdm.fft_size;
            // Templates may contain special symbols. Only reuse a waveform
            // when the complete frequency-domain inputs are identical.
            if (pilot_candidate && fixed_pilot_reference != nullptr &&
                std::memcmp(reference.data(), fixed_pilot_reference, reference_bytes) == 0) {
                std::copy_n(fixed_pilot_waveform, symbol_samples, out);
                continue;
            }
            std::copy(reference.begin(), reference.end(), input_.begin());
            fftwf_execute(plan_);
            for (size_t j = 0; j < cfg_.ofdm.cp_length; ++j)
                out[j] = output_[cfg_.ofdm.fft_size - cfg_.ofdm.cp_length + j] * scale;
            for (size_t j = 0; j < cfg_.ofdm.fft_size; ++j)
                out[cfg_.ofdm.cp_length + j] = output_[j] * scale;
            if (pilot_candidate) {
                fixed_pilot_reference = reference.data();
                fixed_pilot_waveform = out;
            }
        }
        scale *= static_cast<float>(openisac::power_control::normalize_tx_rms(
            fallback->samples, cfg_.power_control.experiment_tx_rms));
        fallback->reference_scale = scale / base;
        fallback->symbols = std::move(symbols);
        prepared->fallback = std::move(fallback);
        return prepared;
    }

private:
    const Config& cfg_;
    AlignedVector input_, output_;
    fftwf_plan plan_ = nullptr;
};
