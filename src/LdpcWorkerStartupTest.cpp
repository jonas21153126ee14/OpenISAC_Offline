#include "LDPCCodec.hpp"
#include <algorithm>
#include <iostream>

// Every newly created worker must decode its first full SIMD batch and tail,
// both precisions, before it has seen any other payload (no warm-up masking).
int main(int argc, char** argv) {
    const bool int16 = argc == 2 && std::string(argv[1]) == "int16";
    try {
        async_logger::AsyncLoggerGuard logger;
        auto config = make_ldpc_5041008_cfg();
        config.fixed_point = int16;
        LDPCCodec encoder(config);
        for (size_t blocks : {size_t{17}, size_t{33}}) {
            LDPCCodec::AlignedByteVector input(blocks * 63);
            for (size_t i = 0; i < input.size(); ++i) input[i] = static_cast<int8_t>((i * 37 + 19) & 255);
            LDPCCodec::AlignedIntVector encoded;
            encoder.encode_frame(input, encoded);
            LDPCCodec::AlignedFloatVector floating(encoded.size());
            LDPCCodec::AlignedShortVector fixed(encoded.size());
            for (size_t i = 0; i < encoded.size(); ++i) {
                floating[i] = encoded[i] ? -10.0f : 10.0f;
                fixed[i] = encoded[i] ? -256 : 256;
            }
            for (int worker = 0; worker < 4; ++worker) {
                LDPCCodec decoder(config);
                LDPCCodec::AlignedByteVector output;
                if (int16) decoder.decode_frame(fixed, output);
                else decoder.decode_frame(floating, output);
                if (output != input) throw std::runtime_error("Fresh LDPC worker corrupted its first packet");
                // Re-use must remain correct as well as cold-start decoding.
                if (int16) decoder.decode_frame(fixed, output);
                else decoder.decode_frame(floating, output);
                if (output != input) throw std::runtime_error("Re-used LDPC worker corrupted a packet");
            }
        }
        std::cout << "LDPC worker cold-start PASS (4 workers, " << (int16 ? "int16" : "float")
                  << ", full batches + tails)\n";
        return 0;
    } catch (const std::exception& error) {
        // Some AFF3CT installations were built for SSE2 only, whose MIPP Q16
        // absolute-value operation is unavailable. Report unsupported, not pass.
        if (int16 && std::string(error.what()).find("mipp::abs<int16_t> (SSE2) is undefined") != std::string::npos) {
            std::cerr << "SKIP: installed AFF3CT lacks Q16 SIMD support\n";
            return 77;
        }
        std::cerr << "LDPC worker cold-start FAIL: " << error.what() << '\n';
        return 1;
    }
}
