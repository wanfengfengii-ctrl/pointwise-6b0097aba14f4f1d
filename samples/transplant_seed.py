import json
import unittest

from tests.support import WallCase, cell, stroke


class TransplantSeed(WallCase):
    def test_prepare_same_stroke(self):
        initial = self.post('/round/open', round='R', cells=['L', 'R'],
                            base={'L': 'BLUE', 'R': 'GREEN'})['revision']
        self.take('甲', initial)
        paint = self.edit('甲', 'P', ['L', 'R'], 'RED')['payload']
        revision = self.upload(paint)['revision']
        origin = stroke('甲', 'P')
        self.take('乙', revision)
        left_erase = self.edit('乙', 'E', ['L'])['payload']
        right_erase = self.edit('乙', 'F', ['R'])['payload']
        self.assertEqual(left_erase['targets'], {'L': origin})
        self.assertEqual(right_erase['targets'], {'R': origin})
        for eraser in ('E', 'F'):
            self.receipt('乙', eraser, status=404)
        wall = self.current()
        self.assertEqual(wall['revision'], revision)
        self.assertEqual(wall['cells'], [cell('L', 'RED', origin), cell('R', 'RED', origin)])
        sample = self.seal('before', revision)['sample']
        self.assertEqual(self.retrieve(sample)['cells'], wall['cells'])
        print(json.dumps({
            'before': wall,
            'old_sample': sample,
            'transplant_request': {'round': 'R', 'id': 'M', 'revision': revision,
                                   'stroke': origin, 'from': 'L', 'to': 'R'},
            'unsubmitted': [{'round': 'R', 'payload': payload}
                            for payload in (left_erase, right_erase)],
        }, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    unittest.main()
