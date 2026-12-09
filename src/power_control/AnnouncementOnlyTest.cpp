#include "power_control/Phase3BsController.hpp"
#include "power_control/Phase4PlanProtocol.hpp"
#include "power_control/Phase1Modem.hpp"
#include <iostream>
#include <stdexcept>

using namespace openisac::power_control;
void require(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }
int main() {
    try {
        Phase3BsConfig optimizer;
        optimizer.monostatic_only = true;
        optimizer.use_monostatic_csi = true;
        optimizer.csi_min_observations = 1;
        optimizer.optimizer.minimum_average_rate = 4;
        optimizer.optimizer.bilevel_max_iterations = 40;
        optimizer.optimizer.dual_search_rate_samples = 9;
        optimizer.optimizer.dual_search_power_samples = 11;
        Phase3CsiAccumulator accumulator(optimizer, 4);
        const double sensing[] = {8, 1, .2, 2};
        const auto snapshot = accumulator.ingest_power_gains(sensing, 4, 10);
        auto candidate = generate_phase3_standalone_monostatic_plan_candidate(*snapshot, optimizer);
        require(candidate.sensing_csi.has_value() && candidate.standalone_monostatic,
            "monostatic optimizer unexpectedly needs communication CSI");
        auto plan = candidate.optimization.plan;
        plan.activation_frame = 100;
        Phase4RuntimeConfig config;
        config.enabled = config.announcement_only = true;
        config.announcement_interval_frames = 1;
        config.minimum_announcements = 3;
        config.announcement_guard_frames = 5;
        Phase4BsPlanController bs(config);
        require(bs.stage_candidate(plan), "cannot stage announcement-only plan");
        for (auto frame : {10, 20, 30}) require(bs.announcement_if_due(frame).has_value(), "missing announcement");
        require(!bs.tx_plan(1000), "enqueuing alone activated the plan");
        bs.announcement_transmitted(plan.plan_id + 100, 10);
        bs.announcement_transmitted(plan.plan_id, 10);
        bs.announcement_transmitted(plan.plan_id, 10); // same TX frame is not a second copy
        bs.announcement_transmitted(plan.plan_id, 20);
        require(!bs.tx_plan(1000), "insufficient transmitted repetitions activated the plan");
        bs.announcement_transmitted(plan.plan_id, 30);
        require(!bs.tx_plan(99), "activation_frame was ignored");
        require(bs.tx_plan(100)->plan_id == plan.plan_id, "no-ACK activation failed");

        // UE joining after activation recovers from repeated active-plan broadcasts.
        Phase4UePlanController ue(4);
        auto protected_wire = make_phase4_plan_announcement(plan, allocation_plan_tag(plan), true);
        require(protected_wire.size() == phase4_plan_announcement_size(plan.constellation_ids.size(), true),
                "invalid checksummed wire size");
        require(parse_phase4_message(protected_wire.data(), protected_wire.size(), plan.constellation_ids.size(), true)
                    .plan_id == plan.plan_id, "valid checksummed plan rejected");
        protected_wire.back() ^= 1U;
        bool rejected_checksum = false;
        try {
            (void)parse_phase4_message(protected_wire.data(), protected_wire.size(), plan.constellation_ids.size(), true);
        } catch (const std::invalid_argument&) {
            rejected_checksum = true;
        }
        require(rejected_checksum, "corrupted plan accepted");

        auto wire = *bs.announcement_if_due(100);
        auto message = parse_phase4_message(wire.data(), wire.size(), 4);
        require(ue.accept_announcement(message, false).empty(), "receive-only UE generated ACK");
        require(ue.select_plan(message.plan_tag, true)->plan_id == plan.plan_id, "late UE could not decode active plan");
        auto ack = make_phase4_plan_acknowledgement(plan.plan_id, plan.activation_frame, message.plan_tag);
        require(!bs.accept_acknowledgement(parse_phase4_message(ack.data(), ack.size(), 4)), "broadcast controller consumed ACK");

        auto next = plan;
        ++next.plan_id;
        next.activation_frame = 120;
        require(bs.stage_candidate(next), "second plan staging failed");
        require(!ue.select_plan(allocation_plan_tag(next), false), "unknown plan fell back to a wrong constellation");
        for (auto frame : {120, 130, 140}) bs.announcement_transmitted(next.plan_id, frame);
        require(bs.tx_plan(144)->plan_id == plan.plan_id, "TX guard was skipped");
        require(bs.tx_plan(145)->plan_id == next.plan_id, "next plan did not activate without ACK");
        wire = *bs.announcement_if_due(146);
        message = parse_phase4_message(wire.data(), wire.size(), 4);
        ue.accept_announcement(message, false);
        require(ue.select_plan(message.plan_tag, true)->plan_id == next.plan_id, "missed announcement recovery failed");
        auto pending = next;
        ++pending.plan_id;
        pending.activation_frame = 160;
        require(bs.stage_candidate(pending), "third plan staging failed");
        require(bs.reject_untransmitted_plan(next.plan_id), "untransmitted active plan was not rejected");
        require(bs.active_plan()->plan_id == plan.plan_id, "rollback did not restore the previous plan");
        require(bs.pending_plan()->plan_id == pending.plan_id, "rollback removed a different pending plan");
        for (auto frame : {160, 161, 162}) bs.announcement_transmitted(pending.plan_id, frame);
        require(bs.tx_plan(167)->plan_id == pending.plan_id, "unrelated pending plan could not activate after rollback");
        std::cout << "AnnouncementOnlyUnit passed: monostatic-only CSI, TX counts, guard, no ACK, late UE recovery\n";
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n'; return 1;
    }
}
