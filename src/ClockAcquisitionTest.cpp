#include "OFDMCore.hpp"
#include <iostream>
#include <random>
void check(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }
int main() {
    try {
        constexpr size_t n=1024, cp=128, symbol=n+cp, length=6*symbol;
        const auto zc=generate_zc_freq(n,29);
        AlignedVector td(n), input(zc), samples(length), scratch;
        auto plan=fftwf_plan_dft_1d(n, reinterpret_cast<fftwf_complex*>(input.data()),
            reinterpret_cast<fftwf_complex*>(td.data()), FFTW_BACKWARD, FFTW_ESTIMATE);
        fftwf_execute(plan);fftwf_destroy_plan(plan);
        for(auto& x:td)x/=std::sqrt(static_cast<float>(n));
        AlignedVector reference(symbol);
        std::copy(td.end()-cp,td.end(),reference.begin());
        std::copy(td.begin(),td.end(),reference.begin()+cp);
        SyncProcessor sync(length,n,cp,zc);
        std::mt19937 rng(173);
        std::normal_distribution<float> noise(0.0f,0.02f);
        for(int offset:{-180,180}) {
            for(auto& x:samples)x={noise(rng),noise(rng)};
            const size_t expected=2*symbol;
            const size_t pos=static_cast<size_t>(static_cast<int>(expected)+offset);
            for(size_t i=0;i<symbol;++i) {
                samples[pos-symbol+i]+=reference[i];
                samples[pos+i]+=reference[i];
            }
            const auto local=sync.find_local_sync(samples,expected-2*cp,expected+2*cp,true);
            check(local.valid && local.max_pos==static_cast<int>(pos),"local recovery beyond CP chose wrong timing");
            check(local.max_corr/local.avg_corr>100.0f,"local recovery confidence below threshold");
            for(double cfo:{-95000.0,95000.0}) {
                AlignedVector shifted=samples;
                for(size_t i=0;i<shifted.size();++i)
                    shifted[i]*=std::polar(1.0f,static_cast<float>(2*M_PI*cfo*i/30720000.0));
                const double period=30720000.0/symbol;
                const double modulo=std::remainder(cfo,period);
                const auto refined=sync.refine_sync_cfo_alias(shifted,modulo,period,30720000.0,
                    expected-2*cp,expected+2*cp,4,scratch,true,true);
                auto selected=refined;
                check(SyncProcessor::select_alias_closest_to_cfo_reference(selected,cfo),"training reference rejected");
                check(selected.max_pos==static_cast<int>(pos) && std::abs(selected.cfo_hz-cfo)<1.0,
                      "ZC alias disagrees with CFO training reference");
            }
        }
        for(auto& x:samples)x={noise(rng),noise(rng)};
        const auto noise_only=sync.find_local_sync(samples,symbol,3*symbol,true);
        check(!noise_only.valid || noise_only.max_corr/noise_only.avg_corr<100.0f,"noise falsely accepted for local recovery");

        constexpr size_t batch_size = 32768;
        SyncProcessor full(batch_size, n, cp, zc, FFTW_ESTIMATE);
        SyncProcessor segmented(SyncProcessor::overlap_save_data_len(batch_size, symbol),
                                n, cp, zc, FFTW_ESTIMATE);
        const size_t stride = segmented.correlation_fft_len() - symbol + 1;
        const size_t early = stride - 1, late = 2 * stride + 1;
        for (float late_scale : {1.0f, 1.0000005f}) {
            samples.assign(batch_size, {});
            std::copy(reference.begin(), reference.end(), samples.begin() + early);
            for (size_t i = 0; i < symbol; ++i) samples[late + i] = reference[i] * late_scale;
            int full_pos = 0, segmented_pos = 0;
            float peak = 0, mean = 0;
            full.find_sync_position(samples, full_pos, peak, mean, 100.0f);
            segmented.find_sync_position_overlap_save(samples, segmented_pos, peak, mean, nullptr, 100.0f);
            const auto expected = static_cast<int>(late_scale == 1.0f ? early : late);
            check(full_pos == expected && segmented_pos == expected,
                  "full and segmented ZC disagree on close peaks across blocks");
        }
        std::cout<<"ClockAcquisitionUnit PASS: +/-180-sample recovery, +/-95kHz aliases, noise rejection\n";
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
