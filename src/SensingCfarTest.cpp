#include "OFDMCore.hpp"
#include <iostream>
#include <stdexcept>

namespace {
void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Result {
    std::vector<SensingDetectionPoint> points;
    SensingCfarStats stats;
};

Result detect(const AlignedFloatVector& db, size_t rows, size_t cols,
              const SensingCfarParams& params) {
    Result result;
    uint32_t raw = 0, shown = 0;
    run_os_cfar_2d_full(db, rows, cols, params, result.points, raw, shown, result.stats);
    check(raw >= shown && shown == result.points.size(), "invalid detection counts");
    return result;
}

bool has(const Result& result, int row, int col) {
    return std::any_of(result.points.begin(), result.points.end(), [&](const auto& point) {
        return point.doppler_idx == row && point.range_idx == col;
    });
}
} // namespace

int main() {
    constexpr size_t rows = 100, cols = 128;
    constexpr int target_row = 50;
    SensingCfarParams params;
    params.enabled = true;

    // The old full-window detector cannot see these near/far edge reflectors.
    for (const int col : {0, 1, 2, 8, 29, 30, 64, 97, 127}) {
        AlignedFloatVector db(rows * cols, 0.0f);
        db[target_row * cols + col] = 40.0f;
        const auto result = detect(db, rows, cols, params);
        check(has(result, target_row, col), "isolated reflector missing at range edge/interior");
        check(result.points.size() == 1, "flat background generated spurious detections");
    }

    AlignedFloatVector db(rows * cols, 0.0f);
    db[target_row * cols + 2] = 40.0f;
    params.min_range_bin = 3;
    check(!has(detect(db, rows, cols, params), target_row, 2), "Min R ignored");
    params.min_range_bin = 2;
    check(has(detect(db, rows, cols, params), target_row, 2), "Min R must be inclusive");
    params.dc_exclusion_bins = 1;
    check(!has(detect(db, rows, cols, params), target_row, 2), "DC exclusion ignored");
    params.dc_exclusion_bins = 0;
    params.min_range_bin = 0;

    // Check the actual clipped-window percentile against an independent oracle.
    // Only the 60 dB CUT passes the absolute floor, so stats describe that CUT.
    constexpr int oracle_col = 2;
    for (size_t row = 0; row < rows; ++row)
        for (size_t col = 0; col < cols; ++col)
            db[row * cols + col] = static_cast<float>((row * 7 + col * 11) % 101) / 10.0f;
    // A strong far-edge background must never wrap into the near-edge window.
    for (size_t row = 0; row < rows; ++row)
        for (size_t col = 100; col < cols; ++col)
            db[row * cols + col] = 25.0f;
    db[target_row * cols + oracle_col] = 60.0f;
    std::vector<double> training;
    for (int row = target_row - 30; row <= target_row + 30; ++row)
        for (int col = 0; col <= oracle_col + 30; ++col) {
            if (std::abs(row - target_row) <= 10 && std::abs(col - oracle_col) <= 10)
                continue;
            training.push_back(std::pow(10.0, static_cast<double>(db[row * cols + col]) / 10.0));
        }
    std::sort(training.begin(), training.end());
    params.min_power_db = 30.0f;
    for (float percentile : {0.0f, 50.0f, 75.0f, 100.0f}) {
        params.os_rank_percent = percentile;
        const size_t index = static_cast<size_t>(std::llround(percentile / 100.0 * (training.size() - 1)));
        const auto result = detect(db, rows, cols, params);
        check(has(result, target_row, oracle_col), "edge percentile lost target");
        check(std::abs(result.stats.noise_min - training[index]) < 1e-4,
              "edge OS rank does not use the actual available training cells");
        check(std::abs(result.stats.thresh_min - training[index] * 50.0) < 0.01,
              "unexpected CFAR threshold");
    }

    params.os_rank_percent = 75.0f;
    params.min_power_db = -100.0f;
    db.assign(rows * cols, -80.0f);
    db[target_row * cols + 1] = -40.0f;
    check(has(detect(db, rows, cols, params), target_row, 1), "negative-dB near target lost");
    params.min_power_db = 0.0f;
    check(detect(db, rows, cols, params).points.empty(), "absolute power floor ignored");

    // A narrow range view is valid when it still has training cells in Doppler.
    AlignedFloatVector narrow(rows * 8, 0.0f);
    narrow[target_row * 8] = 40.0f;
    check(has(detect(narrow, rows, 8, params), target_row, 0), "narrow range view rejected");
    // With no Doppler training and all available range cells guarded, fail closed.
    params.train_doppler = 0;
    params.guard_range = 10;
    check(detect(narrow, rows, 8, params).points.empty(), "no-training window detected a target");
    check(detect({}, 0, 0, params).points.empty(), "empty RD produced detections");
    std::cout << "PASS: near/far edges, interior, clipped rank oracle, no wrapping, "
                 "Min R/DC/power exclusions, narrow/empty/no-training windows\n";
}
