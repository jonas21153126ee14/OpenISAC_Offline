"""Regression checks for single-direction recording and exact packet acceptance."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import check_recording as check
import experiment_20260922 as experiment
import preflight_recording as preflight
import analyze_communication_recording as communication


class RecordingChecks(unittest.TestCase):
    def inspect(self, *, uplink=False, bi=False, missing_dl=False):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            roots = [directory/'bs', directory/'ue']
            for root in roots:
                (root/'configs').mkdir(parents=True)
                for side in ('BS','UE'):
                    cfg = dict(uplink=dict(enabled=uplink), sensing=dict(bi_enabled=bi))
                    (root/'configs'/f'{side}.yaml').write_text(yaml.safe_dump(cfg))

            class Loader:
                def __init__(self, root, validate=False):
                    self.side = root.name
                    self.manifest = dict(dataset_id=self.side, status='complete',
                                         profile='isac_full' if self.side=='bs' else 'communication_full')
                def list_roles(self):
                    return ['bs_downlink_tx','bs_monostatic_rx_ch0'] if self.side=='bs' else ([] if missing_dl else ['ue_downlink_rx'])
                def list_frames(self, role):
                    return [object()]
                def list_nodes(self):
                    return [self.side+'0']
                def validate(self):
                    return []

            def stats(path):
                count = 2 if path.parent.name=='bs' else (0 if missing_dl else 1)
                return dict(frames_committed=count, **{key:0 for key in check.ZERO_LOSS_FIELDS})

            with patch.object(check,'discover_dataset_roots',return_value=roots), \
                 patch.object(check,'DatasetLoader',Loader), \
                 patch.object(check,'issue_rows',return_value=[]), \
                 patch.object(check,'read_json_if_present',side_effect=stats), \
                 patch.object(check,'live_message'):
                return check.inspect_recording(directory)

    def test_disabled_ul_and_bistatic_are_not_required(self):
        self.assertTrue(self.inspect()['health_ok'])

    def test_enabled_ul_missing_remains_failure(self):
        result = self.inspect(uplink=True)
        self.assertFalse(result['health_ok'])
        self.assertTrue(any(x['code']=='missing_communication_role' for x in result['errors']))

    def test_enabled_bistatic_missing_remains_failure(self):
        result = self.inspect(bi=True)
        self.assertTrue(any(x['code']=='missing_bistatic_role' for x in result['errors']))

    def test_downlink_is_still_required(self):
        result = self.inspect(missing_dl=True)
        self.assertTrue(any(x['code']=='missing_communication_role' for x in result['errors']))

    def test_cfo_training_overlap_rejected_before_launch(self):
        bs = yaml.safe_load((ROOT/'config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text(encoding='utf-8'))
        ue = yaml.safe_load((ROOT/'config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text(encoding='utf-8'))
        bs['sensing']['symbol_stride'] = 2
        errors,_ = preflight._recording_pair_issues(bs, ue, ROOT)
        self.assertTrue(any('CFO training symbol' in x for x in errors))

    def test_mismatched_waveform_rejected(self):
        bs = yaml.safe_load((ROOT/'config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text(encoding='utf-8'))
        ue = yaml.safe_load((ROOT/'config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text(encoding='utf-8'))
        ue['ofdm_frame']['cp_length'] = 64
        errors,_ = preflight._recording_pair_issues(bs, ue, ROOT)
        self.assertTrue(any('ofdm_frame.cp_length' in x for x in errors))

    def fixed_pair(self):
        pair = [yaml.safe_load((ROOT/f'config/{role}_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text(encoding='utf-8'))
                for role in ('BS', 'UE')]
        for cfg in pair:
            cfg['offline_recorder']['yaml_snapshots'] = []
            cfg['power_control'] = dict(enabled=True, optimizer_enabled=False, dynamic_enabled=False,
                plan_id=42, constellations=['QPSK']*1024, power_linear=[1.]*1024)
        return pair

    def test_same_plan_id_does_not_hide_different_vectors(self):
        for key, value in [('constellations', '16QAM'), ('power_linear', 1.25)]:
            bs, ue = self.fixed_pair()
            ue['power_control'][key][0] = value
            errors, _ = preflight._recording_pair_issues(bs, ue, ROOT)
            self.assertTrue(any('power_control.'+key in error for error in errors))

    def test_equivalent_allocation_forms_are_accepted(self):
        bs, ue = self.fixed_pair()
        ue['power_control'].pop('constellations')
        ue['power_control'].pop('power_linear')
        ue['power_control']['allocations'] = [dict(first_subcarrier=0, last_subcarrier=1023,
                                                   constellation='QPSK', power_linear=1.)]
        errors, _ = preflight._recording_pair_issues(bs, ue, ROOT)
        self.assertEqual(errors, [])

    def test_different_modem_modes_are_rejected(self):
        for key in ('enabled', 'dynamic_enabled'):
            bs, ue = self.fixed_pair()
            ue['power_control'][key] = not ue['power_control'][key]
            errors, _ = preflight._recording_pair_issues(bs, ue, ROOT)
            self.assertTrue(any('power_control.'+key in error for error in errors))

    def test_output_file_or_file_ancestor_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/'blocked'
            path.write_text('file, not directory')
            self.assertTrue(preflight._output_directory_issues(path))
            self.assertTrue(preflight._output_directory_issues(path/'nested'))
            self.assertEqual(preflight._output_directory_issues(Path(name)/'new_directory'), [])

    def test_exact_packets_pass_but_duplicate_does_not_hide_missing(self):
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            packets = [experiment.packet('test',i).hex() for i in range(3)]
            (p/'tx.json').write_text(json.dumps(dict(sent=packets,count=3,bytes_per_packet=256,elapsed_s=1)))
            (p/'rx.json').write_text(json.dumps(dict(received=packets)))
            self.assertTrue(experiment.truth(p/'tx.json',p/'rx.json')['pass_'])
            (p/'rx.json').write_text(json.dumps(dict(received=[packets[0],packets[0],packets[2]])))
            result = experiment.truth(p/'tx.json',p/'rx.json')
            self.assertFalse(result['pass_'])
            self.assertEqual(result['missing_or_wrong'],1)

    def test_one_corrupt_byte_is_failure(self):
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            data = experiment.packet('test',0)
            damaged = bytearray(data)
            damaged[120] ^= 1
            (p/'tx.json').write_text(json.dumps(dict(sent=[data.hex()],count=1,bytes_per_packet=256,elapsed_s=1)))
            (p/'rx.json').write_text(json.dumps(dict(received=[damaged.hex()])))
            result = experiment.truth(p/'tx.json',p/'rx.json')
            self.assertFalse(result['pass_'])
            self.assertEqual(result['corrupt_or_unexpected_outputs'],1)

    def test_communication_report_disabled_link_and_missing_enabled_link(self):
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            (p/'configs').mkdir()
            dataset = dict(root=str(p), dataset_id='fixture', status='complete', recorder_stats={})
            links = {'uplink': dict(tx_frames=0, rx_frames=0, matched_frames=0)}
            for enabled in (False, True):
                for side in ('BS','UE'):
                    (p/'configs'/f'{side}.yaml').write_text(yaml.safe_dump({'uplink':{'enabled':enabled}}))
                with patch.object(communication,'live_message'):
                    errors = communication._communication_anomalies([dataset], links, {},
                        minimum_match_ratio=.8, maximum_ber=.1, maximum_ser=.1)
                self.assertEqual(any(e['code']=='missing_link_role' for e in errors), enabled)


if __name__=='__main__':
    unittest.main()
