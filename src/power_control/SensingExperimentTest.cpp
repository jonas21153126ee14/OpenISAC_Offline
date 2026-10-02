#include "power_control/Phase2Optimizer.hpp"
#include "power_control/TxPowerNormalization.hpp"
#include "SensingSampling.hpp"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>
using namespace openisac::power_control;
void require(bool value, const char* message) { if (!value) throw std::runtime_error(message); }
int main() {
    try {
        require(openisac::sensing_sampling_start(1201,20,0)==1201,"legacy sampling boundary changed");
        for (std::uint64_t boundary : {0U,1200U,1202U,1204U,1299U}) {
            auto next=openisac::sensing_sampling_start(boundary,20,3);
            require(next>=boundary && next<boundary+20,"sampling phase lost a full stride");
            for (int i=0;i<100;++i,next+=20) {
                auto symbol=next%100;
                require(symbol==3 || symbol==23 || symbol==43 || symbol==63 || symbol==83,
                    "sampling fell onto sync/training/midframe pilot symbols");
            }
        }
        std::vector<std::complex<float>> samples{{1,1},{2,-1},{-.5f,3}};
        auto original=samples;
        require(normalize_tx_rms(samples,0)==1 && samples==original,"default TX normalization changed IQ");
        const double multiplier=normalize_tx_rms(samples,.05);
        double measured=0;
        for(std::size_t i=0;i<samples.size();++i) {
            measured+=std::norm(samples[i]);
            require(std::abs(samples[i]/static_cast<float>(multiplier)-original[i])<1e-6,"TX reference scale differs from samples");
        }
        require(std::abs(measured/samples.size()-.0025)<1e-9,"actual TX RMS not equalized");
        bool clipped=false;
        try { std::vector<std::complex<float>> impulse(100); impulse[0]=1; normalize_tx_rms(impulse,.5); }
        catch(const std::runtime_error&) { clipped=true; }
        require(clipped,"clipping normalization accepted");
        Phase2OptimizerConfig cfg;
        cfg.average_power = 1; cfg.peak_power = 4; cfg.minimum_average_rate = 4;
        cfg.communication_noise = 1e-12; cfg.coherent_symbols = 100;
        cfg.bilevel_max_iterations = 20; cfg.dual_search_rate_samples = 11; cfg.dual_search_power_samples = 11;
        const std::vector<double> comm(4, 1), gains{.1, .3, 1, 2};
        cfg.allowed_constellations = {ConstellationId::Qpsk, ConstellationId::Qam16, ConstellationId::Qam64};
        cfg.uniform_power = true;
        auto uniform = optimize_frequency_selective_joint_allocation(comm, gains, SensingFilterMode::ReciprocalFilter, cfg);
        double exhaustive = 1e100;
        for (unsigned a=0; a<3; ++a) for(unsigned b=0;b<3;++b) for(unsigned c=0;c<3;++c) for(unsigned d=0;d<3;++d) {
            AllocationPlan plan=uniform.plan;
            plan.constellation_ids={cfg.allowed_constellations[a],cfg.allowed_constellations[b],cfg.allowed_constellations[c],cfg.allowed_constellations[d]};
            if (allocation_average_rate(plan) < 4) continue;
            exhaustive=std::min(exhaustive,1.0/evaluate_phase2_channel_weighted_sensing_metric(cfg,plan,gains));
        }
        require(std::abs(uniform.objective-exhaustive)<1e-8,"uniform DP differs from exhaustive optimum");
        for(double p:uniform.plan.power_linear) require(p==1,"uniform power changed");
        cfg.uniform_power=false;
        auto optimized=optimize_frequency_selective_joint_allocation(comm,gains,SensingFilterMode::ReciprocalFilter,cfg);
        require(optimized.objective<=uniform.objective+1e-8,"optimized lost uniform reference");
        for(auto id:optimized.plan.constellation_ids) require(std::find(cfg.allowed_constellations.begin(),cfg.allowed_constellations.end(),id)!=cfg.allowed_constellations.end(),"excluded constellation selected");
        cfg.allowed_constellations={ConstellationId::Qpsk};
        bool rejected=false;
        try { optimize_frequency_selective_joint_allocation(comm,gains,SensingFilterMode::ReciprocalFilter,cfg); }
        catch(const std::invalid_argument&) { rejected=true; }
        require(rejected,"infeasible restricted rate accepted");
        cfg.minimum_average_rate=2; cfg.allowed_constellations={ConstellationId::Qpsk,ConstellationId::Qpsk};
        rejected=false;
        try { optimize_frequency_selective_joint_allocation(comm,gains,SensingFilterMode::ReciprocalFilter,cfg); }
        catch(const std::invalid_argument&) { rejected=true; }
        require(rejected,"duplicate allowed IDs accepted");
        cfg.allowed_constellations={ConstellationId::Qam16}; cfg.uniform_power=true; cfg.minimum_average_rate=4;
        cfg.communication_noise=1;
        rejected=false;
        try { optimize_frequency_selective_joint_allocation(comm,gains,SensingFilterMode::ReciprocalFilter,cfg); }
        catch(const std::runtime_error&) { rejected=true; }
        require(rejected,"BER-infeasible uniform allocation accepted");
        cfg.allowed_constellations.clear(); cfg.minimum_average_rate=2; cfg.uniform_power=false;
        cfg.communication_noise=std::pow(10.0,-15.0/10.0); cfg.ber_threshold=1e-4;
        auto rectangular=optimize_reciprocal_receiver_allocation(comm,std::vector<double>(4,1),cfg);
        for (std::size_t i=0;i<4;++i) {
            require(rectangular.plan.constellation_ids[i]==ConstellationId::Qpsk,"unconstrained RF should choose QPSK");
            require(std::abs(rectangular.plan.power_linear[i]-1)<1e-7,"rectangular RF lost uniform optimum");
        }
        const std::vector<double> weights{.04,.64,.64,.04};
        auto windowed=optimize_reciprocal_receiver_allocation(comm,weights,cfg);
        const double floor=minimum_power_for_ber(ConstellationId::Qpsk,1,cfg.ber_threshold,cfg.communication_noise);
        require(floor>0.4 && floor<0.5,"BER calibration units changed");
        for (std::size_t i=0;i<4;++i)
            require(std::abs(windowed.plan.power_linear[i]-(i==0 || i==3 ? floor : 2-floor))<1e-6,
                "windowed RF differs from independent bounded water-filling solution");
        require(windowed.objective<1.36,"windowed RF lost feasible Q baseline");
        cfg.uniform_power=true; cfg.allowed_constellations={ConstellationId::Qpsk}; cfg.communication_noise=.1;
        rejected=false;
        try { optimize_reciprocal_receiver_allocation(comm,weights,cfg); }
        catch(const std::runtime_error&) { rejected=true; }
        require(rejected,"10 dB QPSK incorrectly passes BER 1e-4");
        std::cout << "PASS: uniform exhaustive oracle, restrictions, optimized control, invalid inputs\n";
    } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
