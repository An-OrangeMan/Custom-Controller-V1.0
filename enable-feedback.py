"""Enable only periodic S2 feedback for explicitly selected, verified motor IDs.

Does not send STOP, motion, zeroing, ID changes or persistent-save commands.
Example: python3 enable-feedback.py --ids 6 7 8 9 10 --hz 100
"""
import argparse
import time
from server import ROOT, load_config, open_can, make_frame

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--ids', nargs='+', required=True, type=int)
parser.add_argument('--hz', type=int, default=100, choices=(50, 100, 200))
parser.add_argument('--interface', default='can0')
args = parser.parse_args()
cfg = load_config(ROOT/'config.json')
if set(args.ids) & set(cfg.get('blocked_motor_ids', [])):
    parser.error('Selected motor identity is unresolved; configure unique IDs first.')
if len(set(args.ids)) != len(args.ids) or any(not 1 <= mid <= 126 for mid in args.ids):
    parser.error('Use unique motor IDs in 1..126')
period_us = round(1_000_000/args.hz)
payload = bytes.fromhex('03 00 05 0e') + period_us.to_bytes(4, 'little')
sock = open_can(args.interface)
try:
    for mid in args.ids:
        sock.send(make_frame(mid, payload))
        time.sleep(.02)
        print(f'CAN ID {mid}: requested {args.hz} Hz status feedback')
finally:
    sock.close()
print('Check /api/state to confirm actual reception; a successful send is not motor acknowledgement.')
