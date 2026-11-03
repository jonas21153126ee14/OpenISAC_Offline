"""Independent QAM rectangle-probability check of the matched-BER experiment."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
import numpy as np
from scipy.special import ndtr


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent',type=Path)
    args=parser.parse_args()
    parent=args.parent;out=parent/'matched_ber'
    catalog={r['name']:r for r in json.loads((parent/'model/catalog.json').read_text())}
    heldout=json.loads((out/'heldout_per_seed.json').read_text())
    channel=json.loads((parent/'model/channel.json').read_text())
    h=np.array(channel['h_real'])+1j*np.array(channel['h_imag'])
    checks=[]
    for row in heldout:
        name=row['name']
        if name not in ('16QAM','64QAM'):continue
        points=np.array(catalog[name]['points'])
        m=len(points);bits=row['bits_per_symbol']
        axes=[np.unique(points[:,axis]) for axis in (0,1)]
        assert len(axes[0])*len(axes[1])==m
        edges=[np.r_[-np.inf,(values[:-1]+values[1:])/2,np.inf] for values in axes]
        locations=[np.searchsorted(axes[axis],points[:,axis]) for axis in (0,1)]
        gains=np.ones(1) if row['profile']=='AWGN' else abs(h)
        sigma=10**(-row['required_esn0_db']/20)/np.sqrt(2)/gains
        probability=np.ones((len(gains),m,m))  # channel bin, TX label, RX label
        for axis in (0,1):
            lower=edges[axis][locations[axis]]
            upper=edges[axis][locations[axis]+1]
            mean=points[:,axis]
            a=(lower[None,None,:]-mean[None,:,None])/sigma[:,None,None]
            b=(upper[None,None,:]-mean[None,:,None])/sigma[:,None,None]
            probability*=ndtr(b)-ndtr(a)
        np.testing.assert_allclose(probability.sum(axis=2),1,atol=2e-14,rtol=2e-14)
        hamming=np.array([[(a^b).bit_count() for b in range(m)] for a in range(m)])
        first=(probability*hamming).sum(axis=(1,2))/m
        second=(probability*hamming**2).sum(axis=(1,2))/m
        symbols=row['symbols_per_seed']*row['seeds']
        counts=np.full(len(gains),symbols//len(gains),dtype=np.int64)
        counts[:symbols%len(gains)]+=1
        expected_errors=float(counts@first)
        variance=float(counts@(second-first**2))
        observed=sum(row['heldout_bit_errors'])
        z=(observed-expected_errors)/np.sqrt(variance)
        assert abs(z)<5, (name,row['profile'],row['target_ber'],z)
        checks.append(dict(name=name,profile=row['profile'],target_ber=row['target_ber'],
            exact_expected_ber=expected_errors/(symbols*bits),observed_ber=observed/(symbols*bits),
            standardized_error=float(z),pass_=True))
    assert len(checks)==12
    result=dict(pass_=True,method='Gaussian CDF over exact native-QAM Voronoi rectangles; exact Hamming moments',
        checks=checks,max_absolute_standardized_error=max(abs(r['standardized_error']) for r in checks),
        source_sha256=sha(Path(__file__)),heldout_sha256=sha(out/'heldout_per_seed.json'))
    (out/'independent_qam_check.json').write_text(json.dumps(result,indent=2)+'\n')
    shutil.copy2(Path(__file__),out/Path(__file__).name)
    print(json.dumps(result))


if __name__=='__main__':main()
