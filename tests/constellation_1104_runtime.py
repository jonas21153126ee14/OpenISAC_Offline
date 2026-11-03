"""Bounded tests of all 1104 fixed-constellation BS/UE software-radio profiles."""
import argparse,copy,hashlib,json,os,signal,socket,struct,subprocess,sys,time,uuid
from pathlib import Path
import numpy as np
import yaml,zmq

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts')]
from scripts.constellation_stream import decode_message
from check_recording import inspect_recording


def run_case(name,build,out):
    out.mkdir(parents=True,exist_ok=False)
    source=ROOT/'config/1104/02_Constellation_Comparison'/name
    configs={r:yaml.safe_load((source/f'{r}.yaml').read_text()) for r in ('BS','UE')}
    sim=dict(session='const1104_'+uuid.uuid4().hex[:12],enable_comm_rx=True,enable_sensing_rx=True,
        enable_uplink=False,pacing_enabled=True,snr_control_enable=False,noise_power_dbfs=-65,
        comm_noise_power_dbfs=-65,cfo_hz=5000,sample_rate_offset_ppm=20,timing_offset_samples=0,
        ring_capacity_samples=1048576,control_port=25002,
        comm_multipath_taps=[dict(delay_samples=0,gain_db=0,phase_deg=0),dict(delay_samples=5,gain_db=-8,phase_deg=35)],
        targets=[dict(range_m=300,velocity_mps=0,gain_db=-12,angle_deg=0)],
        bistatic_targets=[dict(range_m=0,velocity_mps=0,gain_db=-1000,angle_deg=0)])
    for role,cfg in configs.items():
        cfg['radio']['radio_backend']='sim';cfg['simulation']=copy.deepcopy(sim)
        cfg['offline_recorder'].update(output_dir=str(out/'recordings'),dataset_id=role.lower(),
            max_frames=96,save_raw_iq=False,capture_pre_sync_raw_iq=False,capture_rx_stream_raw_iq=False)
        cfg['network_output']={k:(v+2000 if k.endswith('_port') else v) for k,v in cfg['network_output'].items()}
        cfg['logging']['modules'].update(mod_profiling='warn',sync='info',offline='info')
        if role=='UE':cfg['network_output']['udp_output_ip']='127.0.0.1'
        if role=='BS':cfg['sensing']['rx_channels'][0]['alignment']=0
        (out/f'{role}.yaml').write_text(yaml.safe_dump(cfg,sort_keys=False))
    bs,ue=configs['BS'],configs['UE']
    env=dict(os.environ,OPENISAC_ASSET_DIR=str(ROOT),OMP_NUM_THREADS='1')
    ctx=zmq.Context();sub=ctx.socket(zmq.SUB);sub.setsockopt(zmq.SUBSCRIBE,b'');sub.setsockopt(zmq.LINGER,0)
    sub.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    tx=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);rx=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    rx.bind(('127.0.0.1',ue['network_output']['udp_output_port']));rx.setblocking(False)
    processes={};logs=[];expected={};received=set();corrupt=0;duplicates=0;errors=[];samples=[];last={}
    rng=np.random.default_rng(11042026)
    def service():
        nonlocal corrupt,duplicates
        if any(p.poll() is not None for p in processes.values()):raise RuntimeError('Process exited early')
        while True:
            try:packet=rx.recv(65536)
            except BlockingIOError:break
            if packet not in expected:corrupt+=1
            elif packet in received:duplicates+=1
            else:received.add(packet)
        for _ in range(64):
            if not sub.poll(0):break
            meta,_,groups=decode_message(sub.recv_multipart())
            for group,points in groups:
                if meta['catalog'].get(str(group['id']))!=name or group['frame']<=last.get(group['id'],-1):continue
                last[group['id']]=group['frame']
                if sum(len(v) for v in samples)<16384:
                    samples.append((points['i']+1j*points['q'])/np.sqrt(points['power']))
    def pump(seconds,send=False):
        end=time.monotonic()+seconds;next_send=time.monotonic()
        while time.monotonic()<end:
            now=time.monotonic()
            if send and now>=next_send:
                sequence=len(expected)
                packet=b'C1104UDP'+struct.pack('!I',sequence)+rng.integers(0,256,1024,dtype=np.uint8).tobytes()
                expected[packet]=now;tx.sendto(packet,('127.0.0.1',bs['network_output']['udp_input_port']))
                next_send=now+.025
            service();time.sleep(.002)
    try:
        for process in ('ChannelSimulator','UE','BS'):
            log=(out/f'{process}.log').open('wb');logs.append(log)
            processes[process]=subprocess.Popen([str(build/process)],cwd=out,env=env,stdout=log,stderr=subprocess.STDOUT)
            time.sleep(.8 if process!='UE' else 2)
        pump(2);pump(4,send=True);pump(2)
    except Exception as exc:errors.append(repr(exc))
    finally:
        for process in ('BS','UE','ChannelSimulator'):
            p=processes.get(process)
            if p and p.poll() is None:p.send_signal(signal.SIGINT)
            if p:
                try:p.wait(timeout=30)
                except subprocess.TimeoutExpired:p.kill();p.wait();errors.append(process+' shutdown timeout')
            if process=='BS':time.sleep(.5)
        for log in logs:log.close()
        tx.close();rx.close();sub.close();ctx.term()
    iq=np.concatenate(samples)[:16384] if samples else np.empty(0,dtype=np.complex64)
    np.save(out/'received_constellation.npy',iq)
    health=inspect_recording(out/'recordings')
    rd_peaks=[];tx_constellations=set();null_max=0
    for metadata in (out/'recordings').rglob('metadata.json'):
        m=json.loads(metadata.read_text());a=m.get('artifacts',{})
        if m.get('record_kind')=='sensing_batch':
            rd=np.load(metadata.parent/a['rd_complex']['path']);rd_peaks.append(list(map(int,np.unravel_index(np.argmax(abs(rd)**2),rd.shape))))
        if m.get('role')=='bs_downlink_tx':
            grid=np.load(metadata.parent/a['tx_symbol_grid']['path'])
            null=np.r_[0,449:576];null_max=max(null_max,float(abs(grid[null]).max()))
            plan=m.get('power_control',{})
            tx_constellations.add(str(plan.get('plan_id')))
    result=dict(name=name,scope='actual BS/UE/ChannelSimulator; finite high-SNR payload/recording check, not an SNR performance curve',
        sent=len(expected),correct=len(received),corrupt_outputs=corrupt,duplicates=duplicates,
        exact_packet_delivery_fraction=len(received)/max(len(expected),1),observed_iq_points=len(iq),
        cfo_hz=5000,sro_ppm=20,ue_started_before_bs_seconds=2,errors=errors,
        exit_codes={n:p.returncode for n,p in processes.items()},health=health,rd_peaks=rd_peaks,null_grid_max=null_max,
        source_yaml_sha256={r:hashlib.sha256((source/f'{r}.yaml').read_bytes()).hexdigest() for r in configs},
        adaptations=['radio=sim and explicit known channel','BS alignment=0','isolated ports/session',
            'bounded 96 records per stream; raw-IQ disabled in this smoke test'],
        pass_=not errors and len(expected)>=100 and len(received)==len(expected) and corrupt==duplicates==0
            and len(iq)>0 and health['health_ok'] and null_max<1e-7 and bool(rd_peaks)
            and all(p==[0,61] for p in rd_peaks) and all(p.returncode==0 for p in processes.values()))
    (out/'result.json').write_text(json.dumps(result,indent=2))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--build',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--names',nargs='+')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    names=args.names or [p.name for p in sorted((ROOT/'config/1104/02_Constellation_Comparison').iterdir()) if p.is_dir()]
    results=[]
    for name in names:
        os.sync();print('START '+name,flush=True)
        result=run_case(name,args.build.resolve(),args.output/name);results.append(result)
        (args.output/'runtime_summary.json').write_text(json.dumps(results,indent=2))
        print(json.dumps({k:result[k] for k in ('name','sent','correct','corrupt_outputs','observed_iq_points','pass_')}),flush=True)
    return 0 if all(r['pass_'] for r in results) else 1


if __name__=='__main__':raise SystemExit(main())
