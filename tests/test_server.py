"""Protocol / freshness / HTTP integration checks; no hardware transmission."""
import copy
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class ProtocolTests(unittest.TestCase):
    def packet(self, mid=1, p=200, v=400, tq=3, err=0):
        return server.CAN_FRAME.pack(server.EFF | (0x10000 | mid << 8), 8,
                                     struct.pack('<BBhhh', 14, err, p, v, tq))

    def test_manual_example_and_signed_values(self):
        mid, value = server.decode_status(self.packet(), {1})
        self.assertEqual(mid, 1)
        self.assertEqual((value['position_turn'], value['velocity_turn_s'], value['torque_nm']), (.02, .1, .03))
        _, value = server.decode_status(self.packet(p=-32768, v=-400, tq=-100), {1})
        self.assertEqual((value['position_turn'], value['velocity_turn_s'], value['torque_nm']), (-3.2768, -.1, -1))

    def test_reject_other_frame_types_and_malformed_frames(self):
        packet = self.packet()
        for flags in (0, server.EFF | server.RTR, server.EFF | server.ERR):
            invalid = struct.pack('=I', flags | 0x10100) + packet[4:]
            self.assertIsNone(server.decode_status(invalid, {1}))
        for invalid in (packet[:8], packet+b'\0'*48, packet[:4]+b'\x07'+packet[5:], packet[:8]+b'\x04'+packet[9:]):
            self.assertIsNone(server.decode_status(invalid, {1}))
        self.assertIsNone(server.decode_status(self.packet(mid=2), {1}))
        invalid = struct.pack('=I', server.EFF | 0x10101) + packet[4:]
        self.assertIsNone(server.decode_status(invalid, {1}))

    def test_all_fourteen_ids(self):
        for mid in range(1, 15):
            self.assertEqual(server.decode_status(self.packet(mid=mid), set(range(1, 15)))[0], mid)

    def test_transmit_frames_are_extended_and_bounded(self):
        packet = server.make_frame(7, bytes.fromhex('03 00 05 0E 88 13 00 00'))
        cid, length, data = server.CAN_FRAME.unpack(packet)
        self.assertEqual((cid, length), (server.EFF | 0x18007, 8))
        self.assertEqual(struct.unpack('<I', data[4:])[0], 5000)
        for mid, data in [(0, b''), (127, b''), (1, b'x'*9)]:
            with self.assertRaises(ValueError): server.make_frame(mid, data)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.cfg = server.load_config(server.ROOT/'configs'/'dual-arm.json')
        self.state = server.State(self.cfg, 'socketcan', 'can0')

    def test_no_fake_angles_before_feedback(self):
        snap = self.state.snapshot(10)
        self.assertFalse(snap['all_valid'])
        self.assertTrue(all(j['q_rad'] is None and not j['online'] for j in snap['joints']))

    def test_calibration_direction_and_stale_timeout(self):
        self.cfg['joints'][0].update(zero_turn=.1, sign=-1, ratio=2)
        self.state.accept(1, {'position_turn':.6,'velocity_turn_s':.5,'torque_nm':0,'error':0}, 10)
        j = self.state.snapshot(10.05)['joints'][0]
        self.assertAlmostEqual(j['q_rad'], -server.math.pi/2)
        self.assertAlmostEqual(j['dq_rad_s'], -server.math.pi/2)
        self.assertTrue(j['online'] and j['valid'])
        stale = self.state.snapshot(10.2)['joints'][0]
        self.assertFalse(stale['valid'])
        self.assertEqual(j['q_rad'], stale['q_rad'])

    def test_error_keeps_online_but_invalidates_pose(self):
        for mid in range(1,15):
            self.state.accept(mid, {'position_turn':0,'velocity_turn_s':0,'torque_nm':0,'error':1 if mid==4 else 0},10)
        snap=self.state.snapshot(10.01)
        self.assertFalse(snap['all_valid'])
        self.assertTrue(all(j['online'] for j in snap['joints']))
        self.assertFalse(snap['joints'][3]['valid'])

    def test_config_rejects_duplicate_ids_and_nonfinite_values(self):
        for kind in ('duplicate','nan','ratio','axis'):
            cfg=copy.deepcopy(self.cfg)
            if kind=='duplicate': cfg['joints'][1]['motor_id']=1
            elif kind=='nan': cfg['joints'][0]['zero_turn']=float('nan')
            elif kind=='ratio': cfg['joints'][0]['ratio']=0
            else: cfg['joints'][0]['axis']=[0,0,0]
            with tempfile.TemporaryDirectory() as temp:
                path=Path(temp)/'config.json';path.write_text(json.dumps(cfg),encoding='utf-8')
                with self.assertRaises(ValueError): server.load_config(path)

    def test_arms_fail_and_recover_independently(self):
        value = {'position_turn': .2, 'velocity_turn_s': 0, 'torque_nm': 0, 'error': 0}
        for mid in range(1, 15): self.state.accept(mid, value, 10)
        self.assertTrue(self.state.snapshot(10.01)['all_valid'])
        for mid in range(1, 8): self.state.accept(mid, value, 10.2)
        snap = self.state.snapshot(10.21)
        self.assertTrue(snap['arms'][0]['all_valid'])
        self.assertFalse(snap['arms'][1]['all_valid'])
        self.assertEqual([a['online'] for a in snap['arms']], [7, 0])
        for mid in range(8, 15): self.state.accept(mid, value, 10.22)
        self.state.accept(14, dict(value, error=1), 10.22)
        snap = self.state.snapshot(10.23)
        self.assertTrue(snap['arms'][0]['all_valid'])
        self.assertFalse(snap['arms'][1]['all_valid'])
        self.assertEqual(snap['arms'][1]['online'], 7)
        self.state.accept(14, value, 10.24)
        self.assertTrue(self.state.snapshot(10.25)['all_valid'])

    def test_config_rejects_cross_arm_duplicate_or_membership(self):
        for kind in ('duplicate', 'membership', 'name', 'base'):
            cfg = copy.deepcopy(self.cfg)
            if kind == 'duplicate': cfg['joints'][7]['motor_id'] = 1
            elif kind == 'membership': cfg['joints'][7]['arm'] = 'left'
            elif kind == 'name': cfg['joints'][13]['name'] = 'R6'
            else: cfg['arms'][1]['base_m'] = [0, float('inf'), 0]
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp)/'config.json'
                path.write_text(json.dumps(cfg), encoding='utf-8')
                with self.assertRaises(ValueError): server.load_config(path)

    def test_default_can_loop_sends_no_application_frames(self):
        state = self.state
        class FakeSocket:
            def __init__(self): self.sent=[]; self.closed=False
            def send(self, data): self.sent.append(data); return len(data)
            def recv(self, size):
                state.stop.set()
                return server.CAN_FRAME.pack(server.EFF | 0x10100, 8, bytes.fromhex('0E 00 C8 00 90 01 03 00'))
            def close(self): self.closed=True
        sock=FakeSocket()
        server.run_can(state,sock,False)
        self.assertEqual(sock.sent,[])
        self.assertEqual(state.count,1)
        self.assertTrue(sock.closed)

    def test_explicit_init_only_sends_stop_and_period_config(self):
        self.state.stop.set()
        class FakeSocket:
            def __init__(self): self.sent=[]
            def send(self,data): self.sent.append(data); return len(data)
            def close(self): pass
        sock=FakeSocket()
        with patch('server.time.sleep'):
            server.run_can(self.state,sock,True)
        self.assertEqual(len(sock.sent),28)
        for i in range(14):
            cid,dlc,data=server.CAN_FRAME.unpack(sock.sent[2*i])
            self.assertEqual((cid,dlc,data[:2]),(server.EFF | 0x18000 | (i+1),2,bytes.fromhex('01 0E')))
            cid,dlc,data=server.CAN_FRAME.unpack(sock.sent[2*i+1])
            self.assertEqual((dlc,data),(8,bytes.fromhex('03 00 05 0E 88 13 00 00')))


class SingleSixTests(unittest.TestCase):
    def test_ambiguous_id_never_becomes_joint_angle(self):
        cfg = server.load_config(server.ROOT/'configs'/'single-six.json')
        cfg['blocked_motor_ids'] = [1]
        state = server.State(cfg, 'socketcan', 'can0')
        value = {'position_turn': .1, 'velocity_turn_s': 0, 'torque_nm': 0, 'error': 0}
        state.accept(1, value, 10)
        state.accept(2, value, 10)
        snap = state.snapshot(10.01)
        self.assertEqual(len(snap['joints']), 6)
        self.assertIsNone(snap['joints'][0]['q_rad'])
        self.assertTrue(snap['joints'][1]['valid'])
        self.assertEqual(snap['arms'][0]['online'], 1)
        self.assertEqual(snap['ignored_frames'], 1)
        demo = server.State(cfg, 'demo', 'simulation')
        for mid in range(1,7): demo.accept(mid, value, 10)
        self.assertTrue(demo.snapshot(10.01)['all_valid'])

    def test_init_refuses_ambiguous_id_before_any_send(self):
        cfg = server.load_config(server.ROOT/'configs'/'single-six.json')
        cfg['blocked_motor_ids'] = [1]
        state = server.State(cfg, 'socketcan', 'can0')
        class FakeSocket:
            def __init__(self): self.sent=[]; self.closed=False
            def send(self,data): self.sent.append(data)
            def close(self): self.closed=True
        sock=FakeSocket()
        server.run_can(state, sock, True)
        self.assertEqual(sock.sent, [])
        self.assertTrue(sock.closed)
        self.assertIn('unresolved motor identity', state.last_error)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg=server.load_config(server.ROOT/'configs'/'dual-arm.json')
        cls.state=server.State(cfg,'demo','simulation')
        cls.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.handler_for(cls.state))
        cls.base=f'http://127.0.0.1:{cls.http.server_port}'
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.state.stop.set();cls.http.shutdown();cls.http.server_close();cls.thread.join()

    def test_config_state_and_local_assets(self):
        for path in ['/','/style.css','/app.js','/vendor/three.module.js','/vendor/OrbitControls.js']:
            with urllib.request.urlopen(self.base+path,timeout=2) as response:
                self.assertEqual(response.status,200)
                self.assertGreater(len(response.read()),100)
        with urllib.request.urlopen(self.base+'/api/state',timeout=2) as response:
            self.assertEqual(json.load(response)['mode'],'demo')
        with urllib.request.urlopen(self.base+'/api/config',timeout=2) as response:
            self.assertEqual(len(json.load(response)['joints']),14)

    def test_sse_delivers_snapshot(self):
        with urllib.request.urlopen(self.base+'/api/events',timeout=2) as response:
            self.assertEqual(response.headers['Content-Type'],'text/event-stream; charset=utf-8')
            line=response.readline().decode()
            self.assertTrue(line.startswith('data: '))
            self.assertEqual(len(json.loads(line[6:])['joints']),14)

    def test_no_motor_write_api(self):
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(urllib.request.Request(self.base+'/api/control',data=b'{}',method='POST'),timeout=2)
        self.assertEqual(err.exception.code,404)


if __name__ == '__main__':
    unittest.main()
