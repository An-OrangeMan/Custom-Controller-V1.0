"""Persistent software reference only; this module never opens a CAN socket."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile


class ZeroReference:
    def __init__(self, config, path=None):
        self.path = Path(path) if path is not None else None
        self.revision = 0
        self.is_set = False
        self.ids = [j['motor_id'] for j in config['joints']]
        binding = [{k: j[k] for k in ('name', 'motor_id', 'model', 'sign', 'ratio')}
                   for j in config['joints']]
        self.signature = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
        if self.path and self.path.exists():
            data = json.loads(self.path.read_text(encoding='utf-8'))
            offsets = data.get('zero_turns', [])
            if (data.get('schema') != 1 or data.get('signature') != self.signature or
                data.get('reference') != 'vertical_up' or data.get('motor_ids') != self.ids or
                type(data.get('revision')) is not int or data['revision'] < 1 or
                len(offsets) != len(self.ids) or
                any(type(x) not in (int, float) or not math.isfinite(x) for x in offsets)):
                raise ValueError('Saved zero reference is invalid or does not match the joint configuration.')
            for joint, value in zip(config['joints'], offsets):
                joint['zero_turn'] = value
            self.revision, self.is_set = data['revision'], True

    def save(self, offsets):
        if self.path is None:
            raise ValueError('没有可用的零位保存路径。')
        data = {'schema': 1, 'signature': self.signature, 'motor_ids': self.ids,
                'reference': 'vertical_up', 'revision': self.revision + 1, 'zero_turns': offsets}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             prefix=self.path.name+'.', suffix='.tmp', delete=False) as f:
                temporary = f.name
                json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
                f.write('\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
        self.revision, self.is_set = data['revision'], True
