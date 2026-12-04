"""Seven-axis software zero persistence, rejection and HTTP tests. No real CAN."""
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class ZeroTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'config.zero.json'
        self.cfg = server.load_config(server.ROOT/'configs'/'single-seven.json')
        self.state = server.State(self.cfg, 'socketcan', 'can0', self.path)

    def fill(self, end=10, changed_id=None, error=0, velocity=0):
        for step in range(71):
            for mid in range(1,8):
                self.state.accept(mid, {'position_turn': mid/10,
                    'velocity_turn_s': velocity if mid==changed_id else 0,
                    'error': error if mid==changed_id else 0, 'torque_nm':0}, end-.7+step*.01)

    def test_seven_axis_vertical_reference(self):
        self.assertEqual([j['motor_id'] for j in self.cfg['joints']], list(range(1,8)))
        for j in self.cfg['joints']:
            self.assertEqual(j['origin_rpy_deg'], [0,0,0])
            self.assertEqual(j['origin_m'], [0,0,0])
            self.assertEqual((j['link_m'][0],j['link_m'][2]), (0,0))
            self.assertGreater(j['link_m'][1], 0)

    def test_save_zero_relative_motion_and_reload(self):
        self.fill()
        with patch('server.open_can') as can:
            self.state.set_zero(self.state.session, 0, 10.01)
            can.assert_not_called()
        snap=self.state.snapshot(10.02)
        self.assertTrue(snap['zero']['is_set'])
        self.assertTrue(all(j['q_rad']==0 for j in snap['joints']))
        self.assertFalse(snap['calibrated'])  # Zero alone is not full calibration.
        restored = server.State(server.load_config(server.ROOT/'configs'/'single-seven.json'),
                                'socketcan', 'can0', self.path)
        self.assertEqual(restored.zero.revision,1)
        self.assertEqual(restored.config['joints'][6]['zero_turn'], .7)
        restored.accept(7, {'position_turn':.75,'velocity_turn_s':0,'error':0,'torque_nm':0},10)
        self.assertAlmostEqual(restored.snapshot(10.01)['joints'][6]['q_rad'],math.tau*.05)

    def test_reject_missing_stale_fault_moving_and_gaps(self):
        for kind in ('missing','stale','fault','velocity','drift','gap'):
            with self.subTest(kind=kind):
                self.state=server.State(copy.deepcopy(self.cfg),'socketcan','can0',self.path)
                self.fill(changed_id=7, error=1 if kind=='fault' else 0,
                          velocity=.1 if kind=='velocity' else 0)
                if kind=='missing': self.state.values.pop(7)
                if kind=='drift':
                    self.state.accept(7, {'position_turn':.8,'velocity_turn_s':0,'error':0,'torque_nm':0},10)
                if kind=='gap':
                    self.state.still_samples[7].clear()
                    self.state.still_samples[7].extend([(9.3,.7,0,0),(10,.7,0,0)])
                with self.assertRaises(ValueError):
                    self.state.set_zero(self.state.session,0,10.2 if kind=='stale' else 10.01)
                self.assertFalse(self.path.exists())
                self.assertEqual(self.state.zero.revision,0)

    def test_file_failure_preserves_previous_reference(self):
        self.fill()
        self.state.set_zero(self.state.session,0,10.01)
        old=self.path.read_bytes()
        with patch('zero_reference.os.replace',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError): self.state.set_zero(self.state.session,1,10.02)
        self.assertEqual(self.path.read_bytes(),old)
        self.assertEqual(self.state.zero.revision,1)
        self.assertEqual(list(self.path.parent.glob('*.tmp')),[])

    def test_reject_changed_mapping_and_malformed_saved_zero(self):
        self.fill(); self.state.set_zero(self.state.session,0,10.01)
        cfg=copy.deepcopy(self.cfg); cfg['joints'][0]['sign'] *= -1
        with self.assertRaises(ValueError): server.State(cfg,'socketcan','can0',self.path)
        data=json.loads(self.path.read_text()); data['zero_turns'][0]=float('nan')
        self.path.write_text(json.dumps(data))
        with self.assertRaises(ValueError): server.State(self.cfg,'socketcan','can0',self.path)

    def test_demo_cannot_persist_and_stale_dialog_cannot_overwrite(self):
        demo=server.State(copy.deepcopy(self.cfg),'demo','simulation',self.path)
        with self.assertRaises(ValueError): demo.set_zero(demo.session,0,10)
        self.fill(); self.state.set_zero(self.state.session,0,10.01)
        for session,rev in [('old-session',1),(self.state.session,0)]:
            with self.assertRaises(ValueError): self.state.set_zero(session,rev,10.02)
        self.assertEqual(self.state.zero.revision,1)

    def test_http_save_validation_and_sse_revision(self):
        http=server.ThreadingHTTPServer(('127.0.0.1',0),server.handler_for(self.state))
        thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{http.server_port}'
        def post(body, origin=None, token=None):
            request=urllib.request.Request(base+'/api/zero',data=json.dumps(body).encode(),
                headers={'Content-Type':'application/json','Origin':origin or base,
                         'X-Calibration-Token': token or self.state.zero_token})
            try:
                with urllib.request.urlopen(request,timeout=2) as r: return r.status,json.load(r)
            except urllib.error.HTTPError as e: return e.code,json.load(e)
        body={'session':self.state.session,'revision':0,'confirm_vertical':True}
        try:
            self.assertEqual(post(body,origin='https://other.example')[0],403)
            self.assertEqual(post(body,token='wrong-token')[0],403)
            self.assertEqual(post(dict(body,confirm_vertical=False))[0],409)
            self.assertEqual(post(body)[0],409) # No samples yet.
            self.fill(end=time.monotonic())
            code,result=post(body)
            self.assertEqual(code,200,result)
            self.assertEqual(result['revision'],1)
            self.assertEqual(post(body)[0],409)
            with urllib.request.urlopen(base+'/api/events',timeout=2) as r:
                snap=json.loads(r.readline().decode()[6:])
                self.assertTrue(snap['zero']['is_set'])
                self.assertEqual(snap['zero']['revision'],1)
                self.assertEqual(len(snap['joints']),7)
        finally:
            self.state.stop.set();http.shutdown();http.server_close();thread.join()


if __name__=='__main__': unittest.main()
