#include "OFDMCore.hpp"
#include <iostream>
#include <random>
#include <stdexcept>

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int main() {
    Config cfg;
    cfg.ofdm.fft_size = 2048;
    cfg.ofdm.cp_length = 256;
    cfg.ofdm.dc_null_active_subcarriers = 1024;
    cfg.ofdm.pilot_positions = {1595,1655,1716,1776,1836,1896,1957,2017,
                               30,90,151,211,271,331,392,452};
    const auto layout = build_data_resource_grid_layout(cfg);
    check(layout.num_non_pilot_subcarriers == 1008, "payload count changed");
    check(layout.subcarrier_to_non_pilot_index[0] == -1, "DC is payload");
    check(layout.subcarrier_to_non_pilot_index[512] >= 0, "+512 is missing");
    check(layout.subcarrier_to_non_pilot_index[1536] >= 0, "-512 is missing");
    size_t active = 0;
    for (size_t k=0; k<2048; ++k) active += ofdm_subcarrier_active(cfg.ofdm,k);
    check(active == 1024, "active carrier count");
    const auto sync = generate_zc_freq(cfg,29);
    const auto cfo = mask_ofdm_spectrum(generate_cfo_training_freq(2048,32),cfg);
    const auto mid = mask_ofdm_spectrum(generate_midframe_bpsk_pilot_freq(2048,77,12),cfg);
    for (size_t k=0; k<2048; ++k) {
        if (!ofdm_subcarrier_active(cfg.ofdm,k))
            check(sync[k] == std::complex<float>{} && cfo[k] == std::complex<float>{}
                  && mid[k] == std::complex<float>{}, "reference transmits in DC/guard");
    }
    // A frequency-selective channel and arbitrarily strong receiver DC must
    // not bias the observed edge carriers or produce a divide by zero.
    AlignedVector rx(2048), truth(2048), estimate;
    for (size_t k=0; k<2048; ++k) {
        truth[k] = std::complex<float>(.8f,.2f) + std::polar(.15f,static_cast<float>(-2*M_PI*k*9/2048));
        rx[k] = sync[k]*truth[k];
    }
    rx[0] = {-123.0f, 45.0f};
    ChannelEstimator estimator(2048);
    float snr = 0;
    estimator.estimate_from_sync_lmmse(rx,sync,estimate,256,&snr);
    for (size_t k=0; k<2048; ++k) {
        check(std::isfinite(estimate[k].real()) && std::isfinite(estimate[k].imag()),"nonfinite channel");
        if (ofdm_subcarrier_active(cfg.ofdm,k))
            check(std::abs(estimate[k]-truth[k]) < 2e-6f,"active channel or band edge biased");
        else check(estimate[k] == std::complex<float>{},"invented channel on null");
    }
    check(std::isfinite(snr) && snr > 0,"invalid SNR");
    bool rejected = false;
    cfg.ofdm.fft_size = 1024;
    try { validate_ofdm_subcarriers(cfg.ofdm); } catch(const std::runtime_error&) { rejected=true; }
    check(rejected,"Nyquist aliasing configuration accepted");

    // First option: preserve the 1024-bin grid and remove only bin 0.
    cfg.ofdm.cp_length=128;
    cfg.ofdm.dc_null_active_subcarriers=1023;
    cfg.ofdm.pilot_positions={571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451};
    const auto dc_only_layout=build_data_resource_grid_layout(cfg);
    check(dc_only_layout.num_non_pilot_subcarriers==1007,"DC-only payload count");
    check(dc_only_layout.subcarrier_to_non_pilot_index[0]==-1,"DC-only includes zero");
    check(dc_only_layout.subcarrier_to_non_pilot_index[512]>=0,"Nyquist was dropped");
    const auto sync1024=generate_zc_freq(cfg,29);
    const auto cfo1024=mask_ofdm_spectrum(generate_cfo_training_freq(1024,16),cfg);
    const auto mid1024=mask_ofdm_spectrum(generate_midframe_bpsk_pilot_freq(1024,77,12),cfg);
    check(sync1024[0]==std::complex<float>{} && cfo1024[0]==std::complex<float>{}
          && mid1024[0]==std::complex<float>{},"DC-only reference is not zero");
    for (size_t k=1; k<1024; ++k) {
        check(ofdm_subcarrier_active(cfg.ofdm,k),"DC-only dropped another bin");
        check(std::abs(sync1024[k])>.99f && std::abs(mid1024[k])>.99f,"active reference missing");
    }
    AlignedVector rx1024(1024), truth1024(1024), estimate1024;
    for (size_t k=0; k<1024; ++k) {
        truth1024[k]=std::complex<float>(.8f,.2f)+std::polar(.15f,static_cast<float>(-2*M_PI*k*9/1024));
        rx1024[k]=sync1024[k]*truth1024[k];
    }
    rx1024[0]={-123.f,45.f};
    ChannelEstimator estimator1024(1024);
    estimator1024.estimate_from_sync_lmmse(rx1024,sync1024,estimate1024,128,&snr);
    check(estimate1024[0]==std::complex<float>{},"DC-only invented a DC channel");
    for (size_t k=1; k<1024; ++k)
        check(std::abs(estimate1024[k]-truth1024[k])<2e-6f,"DC-only channel biased");
    // No outer guards exist here: the diagnostic must still estimate noise,
    // and arbitrarily strong DC must not contaminate that estimate.
    std::mt19937 rng(20261010);
    std::normal_distribution<float> normal(0.f,.02f);
    for (size_t k=1; k<1024; ++k) rx1024[k]+=std::complex<float>(normal(rng),normal(rng));
    estimator1024.estimate_from_sync_lmmse(rx1024,sync1024,estimate1024,128,&snr);
    const float expected_snr=(.8f*.8f+.2f*.2f+.15f*.15f)/(2*.02f*.02f);
    check(std::isfinite(snr) && std::abs(snr/expected_snr-1.f)<.2f,"DC-only SNR misses injected noise");
    const float snr_with_dc=snr;
    rx1024[0]={};
    estimator1024.estimate_from_sync_lmmse(rx1024,sync1024,estimate1024,128,&snr);
    check(snr==snr_with_dc,"DC changed active-carrier SNR");
    cfg.ofdm.pilot_positions.push_back(0);
    rejected=false;
    try { validate_ofdm_subcarriers(cfg.ofdm); } catch(const std::runtime_error&) { rejected=true; }
    check(rejected,"DC pilot accepted");
    cfg.ofdm.pilot_positions.pop_back();
    cfg.ofdm.dc_null_active_subcarriers=1001;
    rejected=false;
    try { validate_ofdm_subcarriers(cfg.ofdm); } catch(const std::runtime_error&) { rejected=true; }
    check(rejected,"unsupported odd symmetric count accepted");
    cfg.ofdm.dc_null_active_subcarriers=0;
    cfg.ofdm.pilot_positions={29,89};
    check(build_data_resource_grid_layout(cfg).num_non_pilot_subcarriers==1022,"legacy layout changed");
    cfg.ofdm.fft_size = 1250;
    cfg.ofdm.dc_null_active_subcarriers = 1000;
    cfg.ofdm.cfo_training_period_samples = 25;
    cfg.ofdm.pilot_positions = {25,75,125,175,225,275,325,375,
                                875,925,975,1025,1075,1125,1175,1225};
    const auto old_id = communication_csi_waveform_id(cfg);
    cfg.ofdm.dc_guard_bins_per_side = 8;
    check(old_id != communication_csi_waveform_id(cfg), "DC guard missing from waveform ID");
    const auto guarded = build_data_resource_grid_layout(cfg);
    check(guarded.num_non_pilot_subcarriers == 968, "guarded payload count");
    const auto guarded_sync = generate_zc_freq(cfg, 29);
    for (size_t k = 0; k < 1250; ++k) {
        const bool active = (k >= 9 && k <= 500) || (k >= 750 && k <= 1241);
        check((std::abs(guarded_sync[k]) > .99f) == active, "guarded sync mask");
        check((guarded.subcarrier_to_non_pilot_index[k] >= 0) ==
              (active && !guarded.pilot_mask[k]), "guarded payload mask");
    }
    cfg.ofdm.dc_guard_bins_per_side = 25;
    rejected = false;
    try { validate_ofdm_subcarriers(cfg.ofdm); } catch (const std::runtime_error&) { rejected = true; }
    check(rejected, "guard covering pilot accepted");

    cfg.ofdm.dc_guard_bins_per_side = 0;
    cfg.ofdm.num_symbols = 3995;
    cfg.uplink.enabled = true;
    cfg.uplink.duplex.mode = DuplexMode::TDD;
    cfg.uplink.duplex.ul_symbol_start = 1360;
    cfg.uplink.duplex.ul_symbol_count = 2000;
    cfg.uplink.duplex.ul_guard_symbols = 635;
    cfg.uplink.duplex.dl_guard_symbols = 635;
    const auto uplink = make_uplink_config(cfg);
    const auto uplink_grid = build_data_resource_grid_layout(uplink);
    check(uplink_grid.num_symbols == 1365, "wrong compact uplink frame length");
    check(uplink_grid.data_symbol_count == 1364, "compact uplink must reserve only its sync symbol");

    std::cout << "PASS: 1024 FFT DC-only (1007 data + 16 pilots), Nyquist retained, noise/DC isolation; 2048 symmetric layout and legacy layout\n";
}
