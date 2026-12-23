"""Learned SPU entry points (spu_entries.py): a jump from outside into the middle of a block runs translated in the next build."""
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest
from unittest import mock

from anyps3 import program, spu_entries
from anyps3.errors import AnyPS3Error
from anyps3.spu import lift_parts
from anyps3.spu_block import generate_blocks
from tests import test_spu_block
from tests.test_spufast3_leaders import starts

AI = lambda value, reg: (0x1c << 24) | (value << 14) | (reg << 7) | reg
# A straight run: nothing in it is a leader but its start. The module's caller enters it at 0x120.
CODE = {0x100 + 4 * i: AI(i + 1, 3 + i % 5) for i in range(40)}
CODE[0x100 + 160] = 0x00000001   # STOP 1
PAYLOAD = b''.join(CODE[a].to_bytes(4, 'big') for a in sorted(CODE))
KEY = spu_entries.digest(PAYLOAD[0x20:0x40])


class SpuEntryTests(unittest.TestCase):
    def test_a_digest_makes_a_leader_wherever_the_code_occurs(self):
        image = test_spu_block.image(CODE)
        plain, _ = generate_blocks([image], ((),), lift_parts)
        self.assertNotIn(0x120, starts(plain, 0x100))
        learned, _ = generate_blocks([image], ((),), lift_parts, frozenset({KEY}))
        self.assertEqual(starts(learned, 0x100) - starts(plain, 0x100), {0x120})
        # Content decides, not the address: the same bytes in an overlay at another base.
        moved, _ = generate_blocks([image], (((0x2000, PAYLOAD),),), lift_parts, frozenset({KEY}))
        self.assertIn(0x2020, starts(moved, 0x2000))
        self.assertEqual(spu_entries.entry_leaders(0, PAYLOAD[:-4] + b'\0\0\0\0', {spu_entries.digest(PAYLOAD[-32:])}), set())

    @unittest.skipUnless(shutil.which('c++'), 'Requires native C++ compiler')
    def test_recorded_entry_is_translated_by_the_next_build_with_the_same_result(self):
        body = r'''
 for(unsigned n=0;n<%d;++n){t.pc=0x120;t.stopped=false;const auto steps=t.steps;(void)spu_run(s,1000);assert(t.steps==steps+33);}
 // 33 instructions per run: registers 3..7 get the immediates 9..40 of their turn.
 unsigned want[5]={};for(unsigned i=8;i<40;++i)want[i%%5]+=(i+1)*%d;
 for(unsigned r=0;r<5;++r)for(unsigned lane=0;lane<4;++lane)assert(spu_word(t.gpr[3+r],lane)==want[r]);
 assert((t.interpreted_instructions.value.load()==0)==%s);
'''
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'entries.log'
            with mock.patch.dict(os.environ, ANYPS3_SPU_ENTRY_LOG=str(log)):
                test_spu_block.SpuBlockTests().native(CODE, body % (100, 100, 'false'))
            self.assertEqual(spu_entries.observed(log), {KEY: 64})     # the last doubling of 100
            profile = Path(directory) / 'profile.json'
            profile.write_text(json.dumps({'title': 'Č', 'spu_entry_digests': ['0' * 32]}))
            for minimum, expected in ((65, ['0' * 32]), (64, sorted(['0' * 32, KEY]))):
                subprocess.run([sys.executable, '-m', 'anyps3.spu_entries', str(log), str(profile), '--minimum', str(minimum)], check=True, capture_output=True)
                self.assertEqual(json.loads(profile.read_text()), {'title': 'Č', 'spu_entry_digests': expected})
        original = program.generate_spu
        with mock.patch.object(program, 'generate_spu', lambda images, overlays=(), entry_digests=frozenset(): original(images, overlays, frozenset({KEY}))):
            test_spu_block.SpuBlockTests().native(CODE, body % (100, 100, 'true'))

    def test_invalid_inputs_stop(self):
        for value in ('x', [KEY.upper() + 'A'], [KEY[:-1]], [5]):
            with self.assertRaises(AnyPS3Error):
                spu_entries.check(value)
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'log'
            for text in ('spu-entry-2 ' + '0' * 64 + ' 1 0', 'spu-entry-1 00 1 0', 'spu-entry-1 ' + '0' * 64 + ' x 0'):
                log.write_text(text + '\n')
                with self.assertRaises(AnyPS3Error):
                    spu_entries.observed(log)


if __name__ == '__main__':
    unittest.main()
