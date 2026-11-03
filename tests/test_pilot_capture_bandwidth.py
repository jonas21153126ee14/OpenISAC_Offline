"""Reproduce edge interpolation loss using the production C++ resampler."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class PilotCaptureBandwidthTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler unavailable')
    def test_guarded_band_avoids_fractional_resampler_edge_loss(self):
        source=r'''
#include "StreamingResampler.hpp"
#include <iostream>
int main() {
    constexpr double tau=6.2831853071795864769,step=1.00002;
    for(int bin: {1,128,256,384,448,480,500,511}) {
        openisac::StreamingResampler resampler(step,1.0);
        std::vector<openisac::sample_t> in(60000),out;
        for(size_t i=0;i<in.size();++i)
            in[i]=std::polar(1.0f,static_cast<float>(std::remainder(tau*bin*i/1024.0,tau)));
        resampler.append(in.data(),in.size());resampler.produce(out);
        double error=0;
        for(size_t i=32;i<out.size();++i) {
            auto expected=std::polar(1.0f,static_cast<float>(std::remainder(tau*bin*i*step/1024.0,tau)));
            error+=std::norm(out[i]-expected);
        }
        std::cout << bin << " " << std::sqrt(error/(out.size()-32)) << "\n";
    }
}'''
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp); (folder/'probe.cpp').write_text(source)
            root=Path(__file__).resolve().parents[1]
            subprocess.run(['c++','-O2','-std=c++17','-I'+str(root/'include'),str(folder/'probe.cpp'),'-o',str(folder/'probe')],check=True)
            output=subprocess.check_output([str(folder/'probe')],text=True)
        values={int(k):float(v) for k,v in (line.split() for line in output.splitlines())}
        print('Production resampler tone relative RMS errors:',values)
        self.assertLess(max(v for k,v in values.items() if k<=448),.015)
        self.assertGreater(values[511],.1)


if __name__=='__main__':unittest.main()
