"""Single-six/seven / dual-arm S2 viewer. Python 3.10+, standard library only.

Default SocketCAN operation sends NO application frames. --init-feedback explicitly
sends STOP + 5 ms periodic-feedback configuration once. No actuation web API exists.
"""
import argparse
import copy
from collections import deque
import json
import math
from pathlib import Path
import socket
import struct
import sys
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from zero_reference import ZeroReference

ROOT = Path(__file__).resolve().parent
EFF = 0x80000000
RTR = 0x40000000
ERR = 0x20000000
ID_MASK = 0x1FFFFFFF
CAN_FRAME = struct.Struct('=IB3x8s')


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_config(path):
    cfg = json.loads(Path(path).read_text(encoding='utf-8'))
    joints = cfg.get('joints', [])
    arms = cfg['arms']
    single = len(arms) == 1 and [a['id'] for a in arms] == ['left'] and len(joints) in (6, 7)
    dual = len(arms) == 2 and [a['id'] for a in arms] == ['left', 'right'] and len(joints) == 14
    if not (single or dual):
        raise ValueError('Use one six/seven-axis arm or two seven-axis arms.')
    for arm in arms:
        if len(arm['base_m']) != 3 or not all(finite_number(x) for x in arm['base_m']):
            raise ValueError('Invalid arm base.')
    ids = []
    for i, joint in enumerate(joints):
        mid = joint['motor_id']
        if type(mid) is not int or not 1 <= mid <= 126:
            raise ValueError('motor_id must be an integer in 1..126')
        ids.append(mid)
        arm_id = 'left' if i < 7 else 'right'
        prefix = 'J' if single else ('L' if i < 7 else 'R')
        if joint['arm'] != arm_id or joint['name'] != f'{prefix}{i%7+1}' or not isinstance(joint['model'], str):
            raise ValueError('Joint order must be L1..L7, R1..R7 with correct arm membership.')
        for key in ('axis', 'origin_m', 'origin_rpy_deg', 'link_m'):
            vec = joint[key]
            if not isinstance(vec, list) or len(vec) != 3 or not all(finite_number(x) for x in vec):
                raise ValueError(f'Invalid vector: {key}')
        if not math.isclose(sum(x*x for x in joint['axis']), 1, abs_tol=1e-6):
            raise ValueError('Joint axis must be a unit vector.')
        if not finite_number(joint['zero_turn']) or joint['sign'] not in (-1, 1):
            raise ValueError('Invalid joint zero/sign.')
        if not finite_number(joint['ratio']) or joint['ratio'] <= 0:
            raise ValueError('ratio must be positive.')
        if not finite_number(joint['radius_m']) or joint['radius_m'] <= 0:
            raise ValueError('radius_m must be positive.')
    if len(set(ids)) != len(joints):
        raise ValueError('Duplicate motor IDs.')
    blocked = cfg.get('blocked_motor_ids', [])
    if not isinstance(blocked, list) or any(type(mid) is not int or mid not in ids for mid in blocked):
        raise ValueError('Blocked IDs must be configured motor IDs.')
    if not finite_number(cfg['stale_ms']) or not 10 <= cfg['stale_ms'] <= 2000:
        raise ValueError('stale_ms must be in 10..2000.')
    if not finite_number(cfg['base_height_m']) or cfg['base_height_m'] < 0:
        raise ValueError('Invalid base_height_m.')
    for key in ('geometry_verified', 'calibration_verified'):
        if type(cfg[key]) is not bool:
            raise ValueError(f'{key} must be true or false.')
    return cfg


def decode_status(packet, allowed_ids):
    """Reject standard, RTR, error, FD, non-state, and non-whitelisted frames."""
    if len(packet) != CAN_FRAME.size:
        return None
    can_id, dlc, data = CAN_FRAME.unpack(packet)
    if not can_id & EFF or can_id & (RTR | ERR) or dlc != 8 or data[0] != 0x0E:
        return None
    wire_id = can_id & ID_MASK
    motor_id = (wire_id >> 8) & 0x7F
    if motor_id not in allowed_ids or wire_id != (0x10000 | motor_id << 8):
        return None
    p, v, tq = struct.unpack_from('<hhh', data, 2)
    return motor_id, {'error': data[1], 'position_turn': p / 10000,
                      'velocity_turn_s': v / 4000, 'torque_nm': tq / 100,
                      'raw_position': p}


def make_frame(motor_id, data):
    if not 1 <= motor_id <= 126 or len(data) > 8:
        raise ValueError('Invalid classic CAN frame.')
    return CAN_FRAME.pack(EFF | 0x18000 | motor_id, len(data), data.ljust(8, b'\0'))


class State:
    def __init__(self, config, mode, interface, zero_path=None):
        self.config, self.mode, self.interface = config, mode, interface
        self.zero = ZeroReference(config, zero_path if mode == 'socketcan' else None)
        self.zero_token = uuid.uuid4().hex
        self.session = uuid.uuid4().hex[:12]
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.values = {}
        self.still_samples = {j['motor_id']: deque(maxlen=1000) for j in config['joints']}
        self.rates = {j['motor_id']: deque(maxlen=10000) for j in config['joints']}
        self.count = self.ignored = self.can_errors = 0
        self.last_error = ''

    def accept(self, motor_id, value, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            if self.mode == 'socketcan' and motor_id in self.config.get('blocked_motor_ids', []):
                self.ignored += 1
                return
            self.values[motor_id] = dict(value, received_at=now)
            samples = self.still_samples[motor_id]
            samples.append((now, value['position_turn'], value['velocity_turn_s'], value['error']))
            while samples and samples[0][0] < now - 0.75:
                samples.popleft()
            self.rates[motor_id].append(now)
            self.count += 1

    def public_config(self):
        with self.lock:
            return dict(copy.deepcopy(self.config), zero_token=self.zero_token)

    def zero_readiness(self, now):
        """Called with the state lock held; latest samples alone cannot prove stillness."""
        if self.mode != 'socketcan' or self.zero.path is None:
            return False, '仅实机采集模式支持保存零点。'
        if len(self.config['arms']) != 1:
            return False, '当前功能用于单臂六轴或七轴。'
        for spec in self.config['joints']:
            val = self.values.get(spec['motor_id'])
            if not val or now-val['received_at'] > self.config['stale_ms']/1000 or val['error']:
                return False, f"{spec['name']} 反馈缺失、超时或有故障。"
            samples = self.still_samples[spec['motor_id']]
            if len(samples) < 2 or samples[-1][0]-samples[0][0] < 0.5:
                return False, '请保持静止，等待连续反馈。'
            if any(b[0]-a[0] > self.config['stale_ms']/1000 for a,b in zip(samples, list(samples)[1:])):
                return False, '反馈不连续，请保持静止后重试。'
            if (any(e or not math.isfinite(p) or not math.isfinite(v) or abs(v)*360/spec['ratio'] > 1
                    for _,p,v,e in samples) or
                (max(x[1] for x in samples)-min(x[1] for x in samples))*360/spec['ratio'] > 0.25):
                return False, f"{spec['name']} 正在移动，请保持静止。"
        return True, '反馈有效且已静止；摆成竖直向上姿态后可设置。'

    def set_zero(self, expected_session, expected_revision, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            if expected_session != self.session or expected_revision != self.zero.revision:
                raise ValueError('服务或零位版本已变化，请刷新后重试。')
            ready, reason = self.zero_readiness(now)
            if not ready:
                raise ValueError(reason)
            offsets = [self.values[j['motor_id']]['position_turn'] for j in self.config['joints']]
            self.zero.save(offsets)  # Persist before changing the live coordinate reference.
            for spec, offset in zip(self.config['joints'], offsets):
                spec['zero_turn'] = offset
            return {'revision': self.zero.revision, 'reference': 'vertical_up', 'zero_turns': offsets}

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            joints = []
            for spec in self.config['joints']:
                mid = spec['motor_id']
                val = self.values.get(mid)
                recent = self.rates[mid]
                while recent and recent[0] < now - 1:
                    recent.popleft()
                age = max(0, (now-val['received_at'])*1000) if val else None
                online = age is not None and age <= self.config['stale_ms']
                q = (spec['sign'] * math.tau * (val['position_turn']-spec['zero_turn']) / spec['ratio']) if val else None
                dq = (spec['sign'] * math.tau * val['velocity_turn_s'] / spec['ratio']) if val else None
                joints.append({'name': spec['name'], 'arm': spec['arm'], 'motor_id': mid, 'q_rad': q,
                               'dq_rad_s': dq, 'age_ms': round(age, 1) if age is not None else None,
                               'online': online, 'valid': bool(online and val['error'] == 0),
                               'error': val['error'] if val else None,
                               'position_turn': val['position_turn'] if val else None,
                               'torque_nm': val['torque_nm'] if val else None, 'rx_hz': len(recent)})
            arms = []
            for arm in self.config['arms']:
                members = [j for j in joints if j['arm'] == arm['id']]
                arms.append({'id': arm['id'], 'online': sum(j['online'] for j in members),
                             'all_valid': all(j['valid'] for j in members)})
            zero_ready, zero_reason = self.zero_readiness(now)
            return {'schema': 2, 'mode': self.mode, 'interface': self.interface,
                    'zero': {'is_set': self.zero.is_set, 'revision': self.zero.revision,
                             'reference': 'vertical_up', 'ready': zero_ready, 'reason': zero_reason},
                    'session': self.session, 'server_time_ms': round(now*1000),
                    'received_frames': self.count, 'ignored_frames': self.ignored,
                    'can_error_frames': self.can_errors, 'last_error': self.last_error,
                    'calibrated': self.config['calibration_verified'],
                    'arms': arms, 'joints': joints, 'all_valid': all(j['valid'] for j in joints)}


def run_demo(state):
    started = time.monotonic()
    offsets = [15, 35, 25, 25, -30, 20, 0]
    amplitudes = [25, 13, 16, 28, 17, 24, 30]
    while not state.stop.is_set():
        now = time.monotonic()
        t = now-started
        for i, joint in enumerate(state.config['joints']):
            i %= 7  # Matching demo angles; configured axes provide geometric reflection.
            freq = 0.28 + i*0.045
            deg = offsets[i] + amplitudes[i]*math.sin(t*freq + i*0.7)
            q = math.radians(deg)
            dq = math.radians(amplitudes[i]*freq*math.cos(t*freq+i*0.7))
            state.accept(joint['motor_id'], {
                'error': 0, 'position_turn': joint['zero_turn']+q*joint['ratio']/joint['sign']/math.tau,
                'velocity_turn_s': dq*joint['ratio']/joint['sign']/math.tau,
                'torque_nm': 0}, now)
        state.stop.wait(0.005)


def open_can(interface):
    if not hasattr(socket, 'AF_CAN'):
        raise OSError('SocketCAN requires Linux. Use --mode demo only for local preview.')
    sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
        # SOL_CAN_RAW=101, CAN_RAW_ERR_FILTER=2: collect kernel CAN error notifications.
        sock.setsockopt(101, 2, struct.pack('=I', 0x1FFFFFFF))
        sock.bind((interface,))
        sock.settimeout(0.2)
        return sock
    except Exception:
        sock.close()
        raise


def run_can(state, sock, initialize):
    try:
        if initialize:
            if state.config.get('blocked_motor_ids'):
                raise OSError('Feedback initialization blocked: unresolved motor identity.')
            for joint in state.config['joints']:
                sock.send(make_frame(joint['motor_id'], bytes.fromhex('01 0E')))
                time.sleep(0.01)
                sock.send(make_frame(joint['motor_id'], bytes.fromhex('03 00 05 0E 88 13 00 00')))
                time.sleep(0.01)
        ids = {j['motor_id'] for j in state.config['joints']}
        while not state.stop.is_set():
            try:
                packet = sock.recv(72)
            except socket.timeout:
                continue
            if len(packet) >= 4 and struct.unpack_from('=I', packet)[0] & ERR:
                with state.lock:
                    state.can_errors += 1
                    state.last_error = 'CAN error frame received; inspect ip -details -statistics link show can0'
                continue
            decoded = decode_status(packet, ids)
            if decoded:
                state.accept(*decoded)
            else:
                with state.lock:
                    state.ignored += 1
    except OSError as exc:
        with state.lock:
            state.last_error = f'CAN acquisition stopped: {exc}'
        print(state.last_error, file=sys.stderr, flush=True)
    finally:
        sock.close()


def handler_for(state):
    class Handler(SimpleHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT/'web'), **kwargs)

        def end_headers(self):
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

        def send_json(self, data, status=200):
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.close_connection = True
            if urlsplit(self.path).path != '/api/zero':
                self.send_error(404)
                return
            # A custom token and exact Origin check block cross-site loopback writes.
            host = self.headers.get('Host', '')
            origin = self.headers.get('Origin', '')
            if (not host or origin != 'http://' + host or
                self.headers.get('X-Calibration-Token') != state.zero_token):
                self.send_json({'error': '请求来源无效，请从当前网页操作。'}, 403)
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 1024 or self.headers.get('Content-Type') != 'application/json':
                    raise ValueError('需要有效的 JSON 请求。')
                self.connection.settimeout(3)
                request = json.loads(self.rfile.read(length))
                if (not isinstance(request, dict) or request.get('confirm_vertical') is not True or
                    type(request.get('revision')) is not int):
                    raise ValueError('请先确认机械臂已竖直向上并保持静止。')
                result = state.set_zero(request.get('session'), request['revision'])
                self.send_json(result)
            except (ValueError, TypeError) as exc:
                self.send_json({'error': str(exc)}, 409)
            except OSError:
                self.send_json({'error': '零位文件保存失败，原零位保持不变。'}, 500)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/api/config':
                self.send_json(state.public_config())
            elif path == '/api/state':
                self.send_json(state.snapshot())
            elif path == '/api/events':
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                self.send_header('X-Accel-Buffering', 'no')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.connection.settimeout(3)
                try:
                    while not state.stop.is_set():
                        body = json.dumps(state.snapshot(), ensure_ascii=False, allow_nan=False)
                        self.wfile.write(('data: '+body+'\n\n').encode('utf-8'))
                        self.wfile.flush()
                        state.stop.wait(1/30)
                except (ConnectionError, TimeoutError, OSError):
                    pass
            elif path.startswith('/api/'):
                self.send_error(404)
            else:
                super().do_GET()

        def list_directory(self, path):
            self.send_error(404)
            return None

        def log_message(self, fmt, *args):
            if args and str(args[1] if len(args) > 1 else '') not in ('200', '304'):
                super().log_message(fmt, *args)
    Handler.extensions_map = {**SimpleHTTPRequestHandler.extensions_map, '.js': 'text/javascript', '.css': 'text/css'}
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['demo', 'socketcan'], required=True)
    parser.add_argument('--interface', default='can0')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--config', type=Path, default=ROOT/'config.json')
    parser.add_argument('--init-feedback', action='store_true', help='Send STOP and 200 Hz feedback config once; requires verified S2 firmware.')
    args = parser.parse_args()
    if args.init_feedback and args.mode != 'socketcan':
        parser.error('--init-feedback is only valid in socketcan mode')
    cfg = load_config(args.config)
    state = State(cfg, args.mode, args.interface if args.mode == 'socketcan' else 'simulation',
                  args.config.with_suffix('.zero.json'))
    sock = open_can(args.interface) if args.mode == 'socketcan' else None
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(state))
    except Exception:
        if sock:
            sock.close()
        raise
    worker = threading.Thread(target=run_can if sock else run_demo,
                              args=(state, sock, args.init_feedback) if sock else (state,), daemon=True)
    worker.start()
    print(f'[{args.mode.upper()}] http://127.0.0.1:{args.port} | application CAN TX: {args.init_feedback}', flush=True)
    print('SSH tunnel: ssh -N -L 18765:127.0.0.1:8765 USER@RDK_IP', flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        state.stop.set()
        server.server_close()
        worker.join(timeout=2)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Startup failed: {error}', file=sys.stderr)
        sys.exit(1)
