"""Physical channel/clock phase, corruption and run-identity rejection tests."""
import struct
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zlib
import numpy as np
from scripts.pilot_frame_identity import CARRIER_COUNT, active_carriers, decode, key

COMB = [571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451]
CARRIERS = [k for k in range(1024) if k not in COMB][:CARRIER_COUNT]


def fixture(session=0x123456789abcdef, frame=0x100000002):
    body=struct.pack('>HQQ',0xd3a5,session,frame)
    bits=np.unpackbits(np.frombuffer(body+struct.pack('>I',zlib.crc32(body)),dtype=np.uint8))
    grid=np.ones((1024,100),dtype=np.complex64)
    grid[CARRIERS,4]=1.0-2.0*np.tile(bits,5)
    return grid


class PilotIdentityTests(unittest.TestCase):
    def test_guarded_grid_identity_uses_only_transmitted_carriers(self):
        comb=[604,660,716,772,828,884,940,996,28,84,140,196,252,308,364,420]
        active=active_carriers(1024,896)
        carriers=np.array([k for k in active if k not in comb])
        self.assertEqual(len(carriers),CARRIER_COUNT)
        grid=np.zeros((1024,100),dtype=np.complex64)
        grid[active]=1
        word=struct.pack('>HQQ',0xd3a5,123456789,987654321)
        bits=np.unpackbits(np.frombuffer(word+struct.pack('>I',zlib.crc32(word)),dtype=np.uint8))
        grid[carriers,4]=1.0-2.0*np.tile(bits,5)
        self.assertEqual(key(decode(grid,comb,active_count=896)),('00000000075bcd15',987654321))
        self.assertIsNone(decode(grid,comb))

    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler unavailable')
    def test_production_cpp_encoder_matches_python_decoder(self):
        source=r'''
#include "PilotFrameIdentity.hpp"
#include <iostream>
#include <set>
int main() {
    std::set<int> comb{571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451};
    std::vector<int> carriers;
    for(int k=0;k<1024;++k)if(!comb.count(k))carriers.push_back(k);
    std::vector<std::complex<float>> grid(1024*100,{1,0});
    openisac::pilot_identity::apply(grid.data()+4*1024,carriers,0x123456789abcdefULL,0x100000002ULL);
    std::cout.write(reinterpret_cast<const char*>(grid.data()),grid.size()*sizeof(grid[0]));
}'''
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory);(path/'encoder.cpp').write_text(source)
            root=Path(__file__).resolve().parents[1]
            subprocess.run(['c++','-std=c++17','-I'+str(root/'include'),str(path/'encoder.cpp'),'-o',str(path/'encoder')],check=True)
            raw=subprocess.check_output([str(path/'encoder')])
        grid=np.frombuffer(raw,dtype=np.complex64).reshape(100,1024).T
        np.testing.assert_array_equal(grid,fixture())
        self.assertEqual(key(decode(grid,COMB)),('0123456789abcdef',0x100000002))

    def test_frequency_selective_channel_and_cfo_phase(self):
        rng=np.random.default_rng(731)
        k=np.arange(1024)
        channel=1+.4*np.exp(-2j*np.pi*k*5/1024+.6j)
        grid=fixture()*channel[:,None]
        grid[:,4]*=np.exp(1.2j)  # Adjacent-symbol phase from CFO; comb pilots remove it.
        grid+=.01*(rng.normal(size=grid.shape)+1j*rng.normal(size=grid.shape))
        self.assertEqual(key(decode(grid,COMB)),('0123456789abcdef',0x100000002))

    def test_one_frequency_replica_can_be_corrupted(self):
        grid=fixture();grid[CARRIERS[:176],4]*=-1
        self.assertIsNotNone(decode(grid,COMB))

    def test_corrupted_identity_is_rejected_by_crc(self):
        grid=fixture()
        for r in range(5):grid[CARRIERS[r*176+24],4]*=-1
        self.assertIsNone(decode(grid,COMB))

    def test_unmarked_fallback_and_unrelated_runs_are_not_matched(self):
        self.assertIsNone(decode(np.ones((1024,100),complex),COMB))
        self.assertNotEqual(key(decode(fixture(1),COMB)),key(decode(fixture(2),COMB)))

    def test_low_confidence_or_zero_identity_is_rejected(self):
        self.assertIsNone(decode(fixture(0),COMB))
        self.assertIsNone(decode(fixture(frame=0),COMB))
        grid=fixture();grid[CARRIERS[:176*2],4]*=-1
        self.assertIsNone(decode(grid,COMB))


if __name__=='__main__':unittest.main()
