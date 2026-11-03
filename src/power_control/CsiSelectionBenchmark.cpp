#include "power_control/Phase3BsController.hpp"
#include <chrono>
#include <cmath>
#include <iostream>
#include <iomanip>

using namespace openisac::power_control;
int main() {
    std::cout << std::setprecision(10);
    for (int source=0;source<3;++source) {
        for (auto filter : {SensingFilterMode::MatchedFilter, SensingFilterMode::ReciprocalFilter}) {
            Phase3BsConfig c;
            c.enabled=true;c.use_monostatic_csi=true;c.sensing_mode=filter;
            c.communication_csi.source=source==2 ? CommunicationCsiSource::DownlinkFeedback : CommunicationCsiSource::UplinkReciprocity;
            c.optimizer.average_power=1;c.optimizer.peak_power=4;c.optimizer.minimum_average_rate=4;
            c.optimizer.bilevel_max_iterations=100;c.optimizer.dual_search_rate_samples=31;c.optimizer.dual_search_power_samples=41;
            c.optimizer.max_solve_time_ms=200;
            configure_phase3_feedback_mode(c,source!=0);
            configure_phase3_receiver_window(c,1024,100);
            const std::vector<std::size_t> pilots{571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451};
            for (std::size_t k=0;k<1024;++k) {
                bool pilot=false;for(auto p:pilots)if(k==p)pilot=true;
                if(!pilot)c.allocation_subcarriers.push_back(k);
            }
            Phase3JointCsiSnapshot s;
            s.communication.communication_source=c.communication_csi.source;
            for(int k=0;k<1024;++k) {
                // Equal effective SNR for both CSI sources; measure source overhead fairly.
                s.communication.channel_power_gains.push_back((1+.6*std::cos(.017*k))/(source==2?c.optimizer.communication_noise:1));
                s.monostatic.channel_power_gains.push_back(1+.7*std::sin(.031*k));
            }
            for(int i=0;i<31;++i) {
                const auto t=std::chrono::steady_clock::now();
                auto p=source==0 ? generate_phase3_standalone_monostatic_plan_candidate(s.monostatic,c) : generate_phase3_plan_candidate(s,c);
                const double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count();
                std::cout << "{\"mode\":\"" << (source==0?"sensing_only":to_string(c.communication_csi.source))
                    << "\",\"filter\":\"" << to_string(filter) << "\",\"iteration\":" << i
                    << ",\"solve_ms\":" << ms << ",\"rate\":" << p.optimization.achieved_average_rate
                    << ",\"objective\":" << p.optimization.objective << "}\n";
            }
        }
    }
}
