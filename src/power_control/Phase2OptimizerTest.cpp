// Exercise the actual bounded-allocation and dual-search implementation against
// independent numerical oracles. This target compiles Phase2Optimizer once here.
#include "Phase2Optimizer.cpp"
#include <iostream>
#include <random>

using namespace openisac::power_control;
namespace {
void require(bool value, const char* message) { if(!value) throw std::runtime_error(message); }
void near(double a,double b,double tol,const char* message){require(std::abs(a-b)<=tol,message);}
unsigned hamming(unsigned a,unsigned b){unsigned v=a^b,n=0;while(v){n+=v&1;v>>=1;}return n;}
}
int main(){try {
    const auto known=allocate_with_lower_bounds(3,{1.5,.01,.01},{1,100,1},2);
    near(known[0],1.5,1e-10,"lower clamp");near(known[1],150.0/101,1e-10,"released upper clamp");
    near(known[2],1.5/101,1e-10,"free power");
    std::mt19937_64 rng(20261028);std::uniform_real_distribution<double> u(0,1);
    for(int trial=0;trial<500;++trial){
        const int n=2+trial%29;std::vector<double> lower(n),weights(n);
        double lower_sum=0;for(int k=0;k<n;++k){lower[k]=1.9*u(rng);weights[k]=std::exp(20*u(rng)-10);lower_sum+=lower[k];}
        const double budget=lower_sum+u(rng)*(2*n-lower_sum);
        const auto actual=allocate_with_lower_bounds(budget,lower,weights,2);
        double lo=0,hi=2/(*std::min_element(weights.begin(),weights.end()));
        for(int i=0;i<120;++i){double t=(lo+hi)/2,sum=0;for(int k=0;k<n;++k)sum+=std::clamp(t*weights[k],lower[k],2.0);if(sum<budget)lo=t;else hi=t;}
        near(std::accumulate(actual.begin(),actual.end(),0.0),budget,1e-7,"power equality");
        for(int k=0;k<n;++k)near(actual[k],std::clamp(hi*weights[k],lower[k],2.0),1e-7,"independent allocation oracle");
    }
    for(const auto& c:constellation_catalog())if(c.family==ConstellationFamily::Apsk){
        double last=0;
        for(double target:{.1,.01,.001,.0001,.00003,.000001,1e-9,1e-10}){
            const double snr=required_symbol_snr(c.id,target);require(snr>=last,"BER lookup monotonicity");last=snr;
            double bound=0;
            for(const auto& a:c.points)for(const auto& b:c.points)if(a.bit_label!=b.bit_label)
                bound+=hamming(a.bit_label,b.bit_label)*.5*std::erfc(std::abs(a.symbol-b.symbol)*std::sqrt(snr)/2);
            bound/=c.points.size()*c.bits_per_symbol;
            require(bound<=target*(1+1e-9),"APSK Hamming-weighted BER bound");
        }
    }
    Phase2OptimizerConfig cfg;cfg.average_power=1;cfg.peak_power=4;cfg.minimum_average_rate=2;
    cfg.bilevel_max_iterations=100;cfg.dual_search_power_samples=41;cfg.dual_search_rate_samples=31;
    {
        auto diagnostic = cfg;
        diagnostic.peak_power = 2;
        diagnostic.communication_noise = 1;
        diagnostic.allowed_constellations = {ConstellationId::Qpsk, ConstellationId::Qam16};
        const double q = required_symbol_snr(ConstellationId::Qpsk, diagnostic.ber_threshold);
        const double q16 = required_symbol_snr(ConstellationId::Qam16, diagnostic.ber_threshold);
        const auto failure = [&](std::vector<double> gains) -> std::string {
            try {
                (void)optimize_frequency_selective_allocation(gains, SensingFilterMode::MatchedFilter, diagnostic);
            } catch (const std::runtime_error& e) { return e.what(); }
            throw std::runtime_error("expected infeasible allocation");
        };
        const auto peak = failure({q/3, q/4, q});
        require(peak.find("blocked_bins=2/3") != std::string::npos &&
                peak.find("allocation_index=1") != std::string::npos, "worst bin and total blocked");
        require(failure({q/1.2,q/1.2}).find("BER_minimum_exceeds_total_power") != std::string::npos,
                "aggregate BER budget diagnosis");
        diagnostic.minimum_average_rate = 4;
        require(failure({q,q}).find("rate_unreachable_under_power_limit") != std::string::npos,
                "peak-limited rate diagnosis");
        require(failure({q16/1.5,q16/1.5}).find("target_rate_exceeds_total_power") != std::string::npos,
                "joint rate and power diagnosis");
        diagnostic.uniform_power = true;
        require(failure({q/1.5,q}).find("uniform_power_exceeded") != std::string::npos,
                "uniform power diagnosis");
    }
    {
        auto paper = cfg;
        paper.paper_mf = true;
        paper.communication_noise = 1;
        paper.peak_power = 2;
        paper.coherent_symbols = 80;
        paper.ber_threshold = .001;
        paper.allowed_constellations = {ConstellationId::Qpsk, ConstellationId::Qam16};
        const std::vector<double> flat(20, 500);
        auto run = [&] {return optimize_frequency_selective_allocation(flat, SensingFilterMode::MatchedFilter, paper);};
        const auto equal = run();
        for(double p:equal.plan.power_linear) near(p,1,1e-9,"QPSK must use uniform MF power");
        paper.minimum_average_rate = 2.1;
        const auto mix = run();
        near(mix.achieved_average_rate,2.1,1e-9,"one 16QAM tone required");
        const auto a = [](double mu) {return 20.0/80*(mu-1)+400.0/19;};
        const double expected=400.0/(19/a(1)+1/a(1.32));
        near(mix.objective,expected,1e-7,"Eq. 51 closed-form solution");
        near(mix.total_power,20,1e-7,"Eq. 51 power equality");
        double sq=0,moment=0;
        for(size_t i=0;i<20;++i){
            const double p=mix.plan.power_linear[i];
            require(p>=mix.ber_minimum_power[i]-1e-9 && p<=2,"Eq. 51 BER and peak");
            sq+=p*p;
            if(mix.plan.constellation_ids[i]==ConstellationId::Qam16)moment+=.32*p*p;
        }
        near(mix.sensing_metric,(400+moment/80)/((19*moment/80+20*sq-400)/19+
             paper.sensing_noise*20/80),1e-5,"Eq. 35 MF SINR");
    }
    AllocationPlan plan;plan.plan_id=1;plan.average_power=1;plan.peak_power=4;plan.minimum_average_rate=2;
    plan.coherent_symbols=16;plan.constellation_ids.assign(16,ConstellationId::Qpsk);plan.power_linear.assign(16,1);
    plan.sensing_mode=SensingFilterMode::ReciprocalFilter;
    near(evaluate_phase2_sensing_metric(cfg,plan),256/.0094,1e-8,"RF noise multiplication");
    cfg.communication_noise=1e-12;
    near(evaluate_phase2_sensing_metric(cfg,plan),256/.0094,1e-8,"sensing noise independent of communication");
    plan.sensing_mode=SensingFilterMode::MatchedFilter;plan.constellation_ids.assign(16,ConstellationId::Qam16);cfg.clutter_power_other=3;
    near(evaluate_phase2_sensing_metric(cfg,plan),256.32/(3*.32+.0094),1e-8,"MF clutter factor");
    cfg.clutter_power_other=1;cfg.communication_noise=.0094;
    for(int trial=0;trial<40;++trial){
        cfg.minimum_average_rate=2+(trial%9)*.5;cfg.average_power=1+trial%3;
        std::vector<double> h(8),g(8);for(auto& v:h)v=std::exp(2*u(rng)-1);for(auto& v:g)v=std::exp(2*u(rng)-1);
        const auto lower=make_minimum_power_matrix(h,cfg);
        const auto incumbent=run_projected_subgradient(cfg,SensingFilterMode::MatchedFilter,lower,g,8);
        if(!incumbent.feasible)continue;
        const auto result=optimize_frequency_selective_joint_allocation(h,g,SensingFilterMode::MatchedFilter,cfg);
        require(result.objective<=incumbent.objective+1e-7,"refinement discarded a better feasible incumbent");
    }
    cfg.enforce_communication_ber=false;cfg.minimum_average_rate=4;cfg.average_power=1;
    auto mono=optimize_frequency_selective_allocation(std::vector<double>(16,0),SensingFilterMode::MatchedFilter,cfg);
    require(!mono.communication_ber_enforced,"sensing-only provenance");
    require(std::all_of(mono.ber_minimum_power.begin(),mono.ber_minimum_power.end(),[](double p){return p==0;}),"sensing-only BER floor");
    cfg.max_solve_time_ms=1e-9;bool timed_out=false;
    try{(void)optimize_frequency_selective_allocation(std::vector<double>(16,0),SensingFilterMode::MatchedFilter,cfg);}catch(const std::runtime_error& e){timed_out=std::string(e.what()).find("deadline")!=std::string::npos;}
    require(timed_out,"solve budget did not abort");
    std::cout<<"PASS: 500 bounded-power oracles, APSK BER bounds, independent sensing noise, incumbent retention, sensing-only and deadline\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
