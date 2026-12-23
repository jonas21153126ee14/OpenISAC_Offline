#include "power_control/CsiFeedback.hpp"
#include "power_control/Phase3BsController.hpp"
#include "power_control/Phase4PlanProtocol.hpp"
#include "power_control/Phase1Modem.hpp"
#include <cmath>
#include <iostream>
#include <functional>
#include <limits>
#include <stdexcept>
using namespace openisac::power_control;
namespace {
void check(bool c,const char* why){if(!c)throw std::runtime_error(why);}
void rejects(const std::function<void()>& f,const char* reason){try{f();}catch(const std::exception& e){check(std::string(e.what()).find(reason)!=std::string::npos,e.what());return;}throw std::runtime_error(reason);}
}
int main(){try {
    CsiFeedbackConfig cfg;cfg.source=CommunicationCsiSource::DownlinkFeedback;cfg.group_size=2;
    CsiProbe probe{91,0,72,4,2};auto encoded=encode_csi_probe(probe);
    check(decode_csi_probe(encoded.data(),encoded.size()).token==91,"probe roundtrip");
    {
        DownlinkCsiFeedback tones;
        tones.probe = {91,0,72,1250,1};
        tones.noise_power = .001;
        tones.rx_time_ns = 1;
        for(int k=0;k<1250;++k) tones.group_power_gains.push_back(float(k+1));
        const auto wire = encode_csi_feedback(tones);
        check(wire.size()==5088 && decode_csi_feedback(wire.data(),wire.size()).group_power_gains
              == tones.group_power_gains,"per-tone 1250 feedback roundtrip");
    }
    DownlinkCsiFeedback f;f.probe=probe;f.measurement_frame=17;f.rx_time_ns=500;f.rx_gain_db=12;f.noise_power=.001;
    f.group_power_gains=conservative_csi_groups({1,.5,2,4},2);
    check(f.group_power_gains[0]==.5f && f.group_power_gains[1]==2,"group minimum");
    auto wire=encode_csi_feedback(f);auto parsed=decode_csi_feedback(wire.data(),wire.size());
    check(wire.size()==96&&parsed.measurement_frame==17,"feedback roundtrip");
    for(std::size_t n=0;n<wire.size();++n)rejects([&]{decode_csi_feedback(wire.data(),n);},"csi_");
    auto corrupt=wire;corrupt[4]=2;rejects([&]{decode_csi_feedback(corrupt.data(),corrupt.size());},"csi_");
    CsiTxReference ref{probe,30,0,.5,4,100};
    auto gains=feedback_solver_gains(f,ref,cfg,35,0,4,120,.25);
    check(std::abs(gains[0]-125)<1e-10&&std::abs(gains[3]-500)<1e-10,"noise and actual TX scale");
    auto gain_scaled=f;gain_scaled.noise_power*=10;for(auto& g:gain_scaled.group_power_gains)g*=10;gain_scaled.rx_gain_db+=10;
    check(feedback_solver_gains(gain_scaled,ref,cfg,35,0,4,120,.25)==gains,"RX gain cancellation");
    rejects([&]{feedback_solver_gains(f,ref,cfg,600,0,4,120,.25);},"csi_expired");
    rejects([&]{feedback_solver_gains(f,ref,cfg,35,0,4,2200,.25);},"csi_expired");
    rejects([&]{feedback_solver_gains(f,ref,cfg,35,1,4,120,.25);},"csi_plan_mismatch");
    rejects([&]{feedback_solver_gains(f,ref,cfg,35,0,5,120,.25);},"csi_tx_gain_changed");
    auto wrong=f;wrong.probe.waveform_id++;rejects([&]{feedback_solver_gains(wrong,ref,cfg,35,0,4,120,.25);},"csi_probe_identity");
    auto bad=f;bad.noise_power=std::numeric_limits<double>::quiet_NaN();rejects([&]{encode_csi_feedback(bad);},"csi_invalid_scale");
    Phase3BsConfig pc;pc.enabled=true;pc.use_monostatic_csi=true;pc.communication_csi=cfg;
    pc.optimizer.average_power=1;pc.optimizer.peak_power=4;pc.optimizer.minimum_average_rate=2;
    pc.optimizer.allowed_constellations={ConstellationId::Qpsk};pc.optimizer.bilevel_max_iterations=10;
    pc.optimizer.dual_search_rate_samples=3;pc.optimizer.dual_search_power_samples=3;
    Phase3JointCsiSnapshot s;s.communication.channel_power_gains=gains;s.monostatic.channel_power_gains.assign(4,1);
    s.communication.communication_source=CommunicationCsiSource::DownlinkFeedback;
    configure_phase3_feedback_mode(pc,true);
    auto down=generate_phase3_plan_candidate(s,pc);check(down.optimization.communication_ber_enforced,"downlink BER");
    auto noise_changed=pc;noise_changed.optimizer.communication_noise=1e8;
    check(generate_phase3_plan_candidate(s,noise_changed).optimization.ber_minimum_power==down.optimization.ber_minimum_power,"feedback used YAML noise instead of UE noise");
    pc.communication_csi.source=CommunicationCsiSource::UplinkReciprocity;
    rejects([&]{generate_phase3_plan_candidate(s,pc);},"csi_unselected_source");
    s.communication.communication_source=CommunicationCsiSource::UplinkReciprocity;
    auto up=generate_phase3_plan_candidate(s,pc);check(up.optimization.communication_ber_enforced,"reciprocity BER");
    configure_phase3_feedback_mode(pc,false);
    auto mono=generate_phase3_standalone_monostatic_plan_candidate(s.monostatic,pc);
    check(!mono.optimization.communication_ber_enforced,"no uplink BER constraint");
    Phase4RuntimeConfig rt;rt.enabled=true;Phase4BsPlanController controller(rt);
    auto original=mono.optimization.plan;original.plan_id=10;original.activation_frame=1;
    check(controller.stage_local_candidate(original)&&controller.tx_plan(1)->plan_id==10,"original plan");
    auto next=original;next.plan_id=11;next.activation_frame=4;
    check(controller.stage_candidate(next,3),"stage expiring plan");
    auto ack=make_phase4_plan_acknowledgement(11,4,allocation_plan_tag(next));
    controller.accept_acknowledgement(parse_phase4_message(ack.data(),ack.size(),4));
    check(controller.expire_candidate(4)&&controller.tx_plan(4)->plan_id==10,"expired ACK replaced active plan");
    check(controller.stage_local_candidate(next)&&controller.tx_plan(5)->plan_id==11,"local deadline reset");
    check(controller.reject_untransmitted_plan(11)&&controller.active_plan()->plan_id==10,"late TX rollback");
    check(!controller.reject_untransmitted_plan(11),"duplicate rollback");
    std::cout<<"PASS: three modes, source isolation, wire bounds, age/config/gain rejection, noise scaling, expired activation\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
