"""What the bot keeps between runs. It holds only what the bot itself experienced; delete the file and it starts from nothing.

Per level (told apart by the static geometry): places where a landing or a step ended in death, the depths that kill,
and the places where pushing opened a way.
For the game as a whole: in which order of buttons the hero got free when the stick did not move it.
The order counts, not only the last button: a game may ask for one thing after the other.
"""
import hashlib
import json
import math
import os
from pathlib import Path


class Memory:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.data = {'version': 2, 'free': [], 'levels': {}}
        if self.path and self.path.exists():
            data = json.loads(self.path.read_text())
            if data.get('version') != 2:
                raise ValueError(f'unknown version of the bot memory: {self.path}')
            self.data = data
        self.level = None

    def enter(self, world):
        """world: the floats of all static triangles; the same level gives the same name in every run."""
        name = hashlib.sha256(world.tobytes()).hexdigest()[:16]
        self.level = self.data['levels'].setdefault(name, {'deaths': [], 'depths': [], 'openers': []})
        for key in ('deaths', 'depths', 'openers'):
            self.level.setdefault(key, [])
        return self.level

    def _add(self, key, p, near):
        for q in self.level[key]:
            if math.dist(q[:3], p) < near:
                q[3] += 1
                break
        else:
            self.level[key].append([round(v, 2) for v in p]+[1])
        self.save()

    def death(self, place):
        self._add('deaths', place, 1.2)

    def depth(self, place):
        self._add('depths', place, 4)

    def opener(self, place):
        self._add('openers', place, 3)

    def freed(self, tried):
        """tried: the buttons in the order in which they were used until the hero was free."""
        for entry in self.data['free']:
            if entry[0] == list(tried):
                entry[1] += 1
                break
        else:
            self.data['free'].append([list(tried), 1])
        self.save()

    def orders(self, all_):
        """Orders of buttons to try: what helped before (most often first, then the shorter one), then all buttons."""
        known = sorted(self.data['free'], key=lambda e: (-e[1], len(e[0])))
        return [e[0] for e in known]+[list(all_)]

    def save(self):
        if self.path:
            part = self.path.with_name(self.path.name+'.part')
            part.write_text(json.dumps(self.data, indent=1))
            os.replace(part, self.path)
