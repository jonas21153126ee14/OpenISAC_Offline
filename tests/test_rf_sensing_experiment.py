import argparse
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import rf_sensing_experiment as exp
from rf_sensing_statistics import *


class StatisticsTests(unittest.TestCase):
    def test_discrete_pd_zero_ci_boundary_is_not_significant(self):
        a=np.array([.43,.49,.48,.38,.37,.48,.48,.49,.41,.43])
        b=np.array([.48,.48,.55,.47,.51,.45,.48,.44,.53,.43])
        result=mean_ci(b-a)
        self.assertAlmostEqual(result["mean"],.038)
        self.assertEqual(result["ci95"][0],0.0)
        self.assertFalse(result["significant"])

    def test_noise_holdout_and_broken_threshold(self):
        rng=np.random.default_rng(300)
        blocks=[(rng.normal(size=(80,32))+1j*rng.normal(size=(80,32)))/math.sqrt(2) for _ in range(20)]
        cells=np.arange(32)
        detector=calibrate_detector(np.concatenate(blocks[:10]),cells,.01)
        measured=validate_detector(blocks[:10],blocks[10:],cells,detector,repetitions=200)
        self.assertAlmostEqual(measured["mean"],.01,delta=.004)
        # Negative control: zero threshold must report all cells as false alarms.
        result=evaluate_profiles(blocks[10],np.zeros(32),blocks[10],[],dict(detector,threshold=0),cells,1)
        self.assertEqual(result["false_alarm_probability_per_cell"],1)
        broken=validate_detector(blocks[:10],blocks[10:],cells,dict(detector,threshold=0),repetitions=200)
        self.assertFalse(broken["pass_"])

    def test_truth_rmse_misses_and_empty(self):
        p=np.zeros((3,32),complex); p[0,8]=10; p[1,9]=10
        targets=[dict(delay_samples=8)]
        result=evaluate_profiles(p,p[0],np.ones_like(p),targets,dict(threshold=1),np.arange(1,30),2,2)
        self.assertAlmostEqual(result["pd"],2/3)
        self.assertAlmostEqual(result["miss_rate"],1/3)
        self.assertAlmostEqual(result["range_rmse_m"],math.sqrt(2))
        empty=evaluate_profiles(np.zeros_like(p),p[0],np.ones_like(p),[],dict(threshold=1),np.arange(1,30),2)
        self.assertIsNone(empty["pd"]); self.assertEqual(empty["false_alarm_probability_per_cell"],0)

    def test_seed_pairing_and_failed_run_exclusion(self):
        rows=[]
        for seed in range(10):
            for group in "AB":
                rows.append(dict(group=group,seed=seed,rate=4,snr_db=0,scene="single",valid=True,
                                 pd=.5+(group=="B")*.1,range_rmse_m=seed))
        rows.append(dict(group="B",seed=999,rate=4,snr_db=0,scene="single",valid=False,pd=-100))
        pair=[r for r in paired_comparisons(rows) if r["metric"]=="pd"][0]
        self.assertEqual(pair["n"],10); self.assertAlmostEqual(pair["mean"],.1)
        self.assertTrue(pair["significant"])

    def test_runtime_failures_not_decoder_error(self):
        result=dict(exit_codes={"BS":0,"UE":0},recording_loss_free=True,
                    dl=dict(sent=100,packet_error_ratio=.8))
        v=live_validity(result,{}, {},100,100,[1],1)
        self.assertTrue(v["valid"])
        self.assertFalse(live_validity(result,{"bs":{"sensing_sampling_gap":1}}, {},100,100,[1],1)["valid"])
        self.assertFalse(live_validity(result,{"bs":{"tx_blank_frame_injected":1}}, {},100,100,[1],1)["valid"])
        self.assertFalse(live_validity(result,{"bs":{"tx_partial_send":1}}, {},100,100,[1],1)["valid"])
        self.assertTrue(live_validity(result,{"bs":{"tx_cancelled_at_shutdown":1}}, {},100,100,[1],1)["valid"])
        self.assertFalse(live_validity(result,{}, {},99,100,[1],1)["valid"])
        self.assertFalse(live_validity(result,{}, {},100,100,[2],1)["valid"])


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.spec=yaml.safe_load(exp.DEFAULT_SPEC.read_text(encoding="utf-8"))

    def test_matrix_and_seed_split(self):
        exp.validate_spec(self.spec)
        s=copy.deepcopy(self.spec); s["calibration_seed_offset"]=1
        with self.assertRaises(ValueError): exp.validate_spec(s)
        s=copy.deepcopy(self.spec); s["groups"]["D"]["constellation_ids"].append(14)
        with self.assertRaises(ValueError): exp.validate_spec(s)

    def test_noise_reproducibility_and_independence(self):
        catalog={1:dict(points=[[1,0],[0,1],[-1,0],[0,-1]])}
        plan=dict(ids=[1]*32,power=[1]*32)
        a,energy,example=exp.noise_profiles(plan,catalog,1,3,100)
        b,_,_=exp.noise_profiles(plan,catalog,1,3,100)
        c,_,_=exp.noise_profiles(plan,catalog,2,3,100)
        np.testing.assert_array_equal(a,b); self.assertFalse(np.array_equal(a,c))
        self.assertAlmostEqual(np.mean(abs(example[0])**2),1)
        self.assertEqual(energy,[1]*3)

    def test_transition_scope_and_independent_exploration(self):
        spec=yaml.safe_load((ROOT/"config/Sensing_Performance_RF/transition.yaml").read_text(encoding="utf-8"))
        exp.validate_spec(spec)
        self.assertEqual(len(spec["groups"]["D"]["constellation_ids"]),16)
        spec["exploration_seed_offset"]=spec["validation_seed_offset"]
        with self.assertRaises(ValueError): exp.validate_spec(spec)

    def test_qpsk_noise_gain_matches_analytic(self):
        n=64; m=100
        p,_,_=exp.noise_profiles(dict(ids=[1]*n,power=[1]*n),{1:dict(points=[[1,0]])},123,100,m)
        w=np.hamming(n); w/=w.mean()
        expected=np.mean(w*w)/(n*m)
        self.assertAlmostEqual(float(np.mean(abs(p)**2))/expected,1,delta=.07)

    def test_materialized_configs(self):
        catalog=[dict(id=i,name=name) for i,name in enumerate([
            "QPSK","16QAM","64QAM","256QAM","8APSK","16APSK","32APSK",
            "A-64APSK","B-64APSK","C-64APSK","D-16APSK","E-16APSK","F-16APSK"],1)]
        plan=dict(ids=[2]*1024,power=[1]*1024)
        with tempfile.TemporaryDirectory() as td:
            td=Path(td); prep=td/"prepared"; prep.mkdir()
            exp.write_json(prep/"experiment.json",dict(spec=self.spec,catalog=catalog,plans={"A_r4":plan},source_sha256={}))
            args=argparse.Namespace(prepared=prep,output=td/"calibration")
            exp.prepare_calibration(args)
            bs=yaml.safe_load((args.output/"BS.yaml").read_text(encoding="utf-8"))
            ue=yaml.safe_load((args.output/"UE.yaml").read_text(encoding="utf-8"))
            self.assertEqual(bs["ofdm_frame"]["sensing_symbol_num"],100)
            self.assertNotIn("ofdm",bs)
            self.assertFalse(bs["sensing"]["mti_enabled"])
            self.assertEqual(bs["sensing"]["symbol_offset"],0)
            self.assertEqual(bs["power_control"]["sensing_mode"],"RF")
            self.assertEqual(set(bs["power_control"]["constellations"]),{"QPSK"})
            self.assertEqual(bs["power_control"]["experiment_tx_rms"],.05)
            self.assertFalse(bs["power_control"]["optimizer_monostatic_only"])
            self.assertFalse(bs["power_control"]["optimizer_standalone_monostatic"])
            self.assertFalse(bs["power_control"]["dynamic_announcement_only"])
            self.assertFalse(ue["uplink"]["enabled"])
            self.assertLess(ue["downlink"]["equalizer_mag_floor"],.05**2*10**(-40/10))
            self.assertFalse(bs["simulation"]["snr_control_enable"])
            self.assertEqual(bs["simulation"]["noise_seed"],ue["simulation"]["noise_seed"])
            self.assertNotIn("allocations",bs["power_control"])

    def test_missing_calibration_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError): exp.calibrate_tx(argparse.Namespace(recording=Path(td),output=Path(td)/"out.json"))

    def test_independent_dl_floor_does_not_rescale_sensing(self):
        spec=yaml.safe_load((ROOT/"config/Sensing_Performance_RF/transition.yaml").read_text(encoding="utf-8"))
        catalog=[dict(id=i,name=f"constellation_{i}") for i in range(1,17)]
        plan=dict(ids=[2]*1024,power=[1]*1024)
        with tempfile.TemporaryDirectory() as td:
            td=Path(td); prep=td/"prepared"; prep.mkdir()
            exp.write_json(prep/"experiment.json",dict(spec=spec,catalog=catalog,plans={"A_r4":plan},source_sha256={}))
            calibration=td/"calibration.json"
            exp.write_json(calibration,dict(evidence="software_radio_qpsk_tx_iq",tx_power=.0025,sample_rate_hz=30720000))
            configs=[]
            for snr in (-20,-10):
                output=td/str(snr)
                exp.materialize(argparse.Namespace(prepared=prep,output=output,calibration=calibration,
                    group="A",rate=4,snr=snr,seed=40000,scene="strong_weak",dynamic=False))
                configs.append(yaml.safe_load((output/"BS.yaml").read_text()))
            a,b=[c["simulation"] for c in configs]
            self.assertEqual(configs[0]["sensing"]["symbol_offset"],3)
            self.assertEqual(configs[0]["sensing"]["symbol_stride"],20)
            self.assertAlmostEqual(a["noise_power_dbfs"]-b["noise_power_dbfs"],10)
            self.assertEqual(a["comm_noise_power_dbfs"],b["comm_noise_power_dbfs"])
            self.assertAlmostEqual(a["comm_noise_power_dbfs"],10*math.log10(.0025e-4)-30)
            self.assertEqual(a["targets"],b["targets"])
            self.assertEqual(a["comm_multipath_taps"],b["comm_multipath_taps"])
            self.assertFalse(a["snr_control_enable"])
            self.assertFalse(a["sensing_snr_control_enable"])

    def test_plan_identity_requires_actual_vectors(self):
        bs=dict(ofdm_frame=dict(fft_size=4),power_control=dict(minimum_average_rate=4,
            constellations=["16QAM"]*4,power_linear=[1]*4))
        prep=dict(group="A",dynamic=False)
        pc=dict(sensing_mode="RF",coherent_symbols=100,constellation_ids=[2]*4,
            constellation_names=["16QAM"]*4,power_linear=[1]*4,bits_per_symbol=[4]*4)
        self.assertTrue(exp.plan_matches(pc,bs,prep))
        self.assertFalse(exp.plan_matches(dict(pc,power_linear=[.5,1.5,1,1]),bs,prep))
        self.assertFalse(exp.plan_matches(dict(pc,constellation_ids=[14]*4),bs,prep))
        self.assertFalse(exp.plan_matches(dict(pc,constellation_names=["64QAM"]*4),bs,prep))
        self.assertFalse(exp.plan_matches(dict(pc,bits_per_symbol=[2]*4),bs,prep))

    def test_live_matrix_has_disjoint_holdouts_and_pairs(self):
        with tempfile.TemporaryDirectory() as td:
            td=Path(td); prepared=td/"prepared"; prepared.mkdir()
            exp.write_json(prepared/"experiment.json",dict(spec=self.spec))
            exp.live_matrix(argparse.Namespace(execute=False,dynamic=False,prepared=prepared,output=td/"matrix"))
            matrix=json.loads((td/"matrix/matrix.json").read_text(encoding="utf-8"))
            self.assertFalse(matrix["executed"])
            counts={split:sum(p["split"]==split for p in matrix["points"])
                    for split in ("evaluation","calibration","validation")}
            self.assertEqual(counts,dict(evaluation=1680,calibration=560,validation=560))
            self.assertEqual(len({tuple(sorted(p.items())) for p in matrix["points"]}),2800)

    def test_missing_live_data_cannot_pass_summary(self):
        with tempfile.TemporaryDirectory() as td:
            td=Path(td); exp.write_json(td/"experiment.json",dict(spec=self.spec))
            self.assertEqual(exp.summarize_live(argparse.Namespace(directory=td,output=td/"analysis")),2)
            summary=json.loads((td/"analysis/summary.json").read_text(encoding="utf-8"))
            self.assertFalse(summary["complete"])


if __name__=="__main__": unittest.main()
