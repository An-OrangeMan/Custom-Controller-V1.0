"""Linux integration check using ONLY an existing virtual CAN interface.

Usage: python3 tests/socketcan_smoke.py vcan_cc
Never uses the physical can0 bus. Creates a temporary HTTP server on port 18766.
"""
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
interface = sys.argv[1] if len(sys.argv) == 2 else 'vcan_cc'
details = json.loads(subprocess.check_output(['ip', '-details', '-json', 'link', 'show', 'dev', interface]))
assert details[0].get('linkinfo', {}).get('info_kind') == 'vcan', 'Only virtual CAN is allowed'
cfg = json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
ids = [j['motor_id'] for j in cfg['joints']]
assert not cfg.get('blocked_motor_ids'), 'Resolve blocked IDs in test configuration first'
expected = len(ids)*80
base = 'http://127.0.0.1:18766'
process = subprocess.Popen([sys.executable, str(ROOT/'server.py'), '--mode', 'socketcan',
                            '--interface', interface, '--port', '18766'])
sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
try:
    sock.bind((interface,))
    for attempt in range(50):
        if process.poll() is not None:
            raise RuntimeError('Test server exited')
        try:
            with urllib.request.urlopen(base+'/api/state', timeout=1) as response:
                initial = json.load(response)
            break
        except OSError:
            time.sleep(.05)
    else:
        raise RuntimeError('Test server did not start')
    assert initial['mode'] == 'socketcan' and initial['interface'] == interface
    assert all(j['q_rad'] is None for j in initial['joints'])
    for _ in range(80):
        for mid in ids:
            payload = struct.pack('<BBhhh', 14, 0, mid*100, -400, 3)
            sock.send(struct.pack('=IB3x8s', 0x80000000 | 0x10000 | mid << 8, 8, payload))
        time.sleep(.005)
    with urllib.request.urlopen(base+'/api/state', timeout=2) as response:
        live = json.load(response)
    assert live['all_valid'] and live['received_frames'] == expected, live
    for joint in live['joints']:
        mid = joint['motor_id']
        assert joint['position_turn'] == mid/100
        assert joint['rx_hz'] == 80
    with urllib.request.urlopen(base+'/api/events', timeout=2) as response:
        event = json.loads(response.readline().decode()[6:])
        assert event['mode'] == 'socketcan' and event['received_frames'] == expected
    # Stop the final joint while keeping all others alive.
    for _ in range(35):
        for mid in ids[:-1]:
            payload = struct.pack('<BBhhh', 14, 0, mid*100, -400, 3)
            sock.send(struct.pack('=IB3x8s', 0x80000000 | 0x10000 | mid << 8, 8, payload))
        time.sleep(.005)
    with urllib.request.urlopen(base+'/api/state', timeout=2) as response:
        partial = json.load(response)
    assert not partial['all_valid'] and not partial['joints'][-1]['online']
    assert all(j['online'] for j in partial['joints'][:-1])
    assert not partial['arms'][-1]['all_valid']
    if len(cfg['arms']) == 2: assert partial['arms'][0]['all_valid']
    time.sleep(.15)
    with urllib.request.urlopen(base+'/api/state', timeout=2) as response:
        stale = json.load(response)
    assert not stale['all_valid'] and all(not j['online'] for j in stale['joints'])
    assert [j['q_rad'] for j in live['joints']] == [j['q_rad'] for j in stale['joints']]
    print(f'PASS: virtual SocketCAN -> {expected} initial frames / {len(ids)} axes -> HTTP + SSE -> partial stale -> full stale freeze')
finally:
    sock.close()
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
