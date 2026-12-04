import json
import unittest

from tests.support import WallCase, base, cell, formal, stroke


L, R = 'L', 'R'


def two_cell_wall(case: WallCase, *, station='甲', pen='P', erase_stations=('乙',)):
    """Build the TRANSPLANT.md two-cell material: L blue, R green, P paints both."""
    rev0 = case.post('/round/open', round='R', cells=[L, R],
                     base={L: 'BLUE', R: 'GREEN'})['revision']
    case.take(station, rev0)
    paint_payload = case.edit(station, pen, [L, R], 'RED')['payload']
    rev1 = case.upload(paint_payload)['revision']
    origin = stroke(station, pen)
    old_sample = case.seal('old-sample', rev1)['sample']
    erasers = {}
    for eraser_station in erase_stations:
        case.take(eraser_station, rev1)
        erasers[eraser_station] = {
            'E': case.edit(eraser_station, 'E', [L])['payload'],
            'F': case.edit(eraser_station, 'F', [R])['payload'],
        }
    request = {'round': 'R', 'id': 'M', 'revision': rev1,
               'stroke': origin, 'from': L, 'to': R}
    return {'rev0': rev0, 'rev1': rev1, 'origin': origin, 'old_sample': old_sample,
            'erasers': erasers, 'request': request}


class TransplantHappyPathTests(WallCase):
    def test_move_left_fragment_onto_right_top_keeps_origin_and_identity(self):
        material = two_cell_wall(self)
        origin = material['origin']
        receipt = self.post('/wall/transplant', **material['request'])
        frag_l = receipt['fragment']
        self.assertEqual(set(receipt), {'status', 'round', 'id', 'stroke',
                                        'fragment', 'from', 'to', 'revision'})
        self.assertEqual(receipt, {'status': 'accepted', 'round': 'R', 'id': 'M',
                                   'stroke': origin, 'fragment': frag_l,
                                   'from': L, 'to': R, 'revision': formal(2)})
        self.assertTrue(isinstance(frag_l, str) and frag_l.startswith('F-'))

        wall = self.current()
        self.assertEqual(wall['revision'], formal(2))
        self.assertEqual(wall['cells'],
                         [cell(L, 'BLUE', base(L)), cell(R, 'RED', origin)])

        # The sealed pre-move print keeps both red cells and the old revision.
        old_print = self.retrieve(material['old_sample'])
        self.assertEqual(old_print['revision'], formal(1))
        self.assertEqual(old_print['cells'],
                         [cell(L, 'RED', origin), cell(R, 'RED', origin)])

        # A new checkout of the new revision sees the moved fragment on R top.
        view = self.take('乙', formal(2))
        self.assertEqual(view['source_revision'], formal(2))
        self.assertEqual(view['cells'][1], cell(R, 'RED', origin))
        self.assertEqual(view['fragments'][R], frag_l)
        self.assertTrue(view['fragments'][L].startswith('F-'))

        # The seed's pre-move E/F submissions stay in the original format.
        e_payload = material['erasers']['乙']['E']
        f_payload = material['erasers']['乙']['F']
        self.assertNotIn('fragments', e_payload)
        self.assertNotIn('fragments', f_payload)

    def test_new_checkout_erases_two_same_pen_fragments_in_one_cell(self):
        material = two_cell_wall(self)
        origin = material['origin']
        move = self.post('/wall/transplant', **material['request'])
        frag_l = move['fragment']

        self.take('乙', formal(2))
        first = self.edit('乙', 'G1', [R])
        self.assertEqual(first['payload']['targets'], {R: origin})
        self.assertEqual(first['payload']['fragments'], {R: frag_l})
        g1 = self.upload(first['payload'])
        self.assertEqual(g1['revision'], formal(3))
        self.assertEqual(g1['targets'], {R: origin})
        self.assertEqual(g1['fragments'], {R: frag_l})
        # First erase removes the moved top piece: the native P-R piece remains.
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))

        second = self.edit('乙', 'G2', [R])
        frag_r = second['payload']['fragments'][R]
        self.assertNotEqual(frag_r, frag_l)
        self.assertEqual(second['payload']['targets'], {R: origin})
        g2 = self.upload(second['payload'])
        self.assertEqual(g2['revision'], formal(4))
        self.assertEqual(g2['fragments'], {R: frag_r})
        # Second erase removes the native piece: green base shows.
        self.assertEqual(self.current()['cells'][1], cell(R, 'GREEN', base(R)))

        # Retract only the first erase: its cover lifts and the moved left
        # fragment is restored on top; the second erase still covers native R.
        undo = self.retract('U1', '乙', 'G1')
        self.assertEqual(undo['revision'], formal(5))
        wall = self.current()
        self.assertEqual(wall['cells'][0], cell(L, 'BLUE', base(L)))
        self.assertEqual(wall['cells'][1], cell(R, 'RED', origin))
        fresh = self.take('丙', formal(5))
        self.assertEqual(fresh['fragments'][R], frag_l)

        # The second erasure and its receipt remain in force / replayable.
        self.assertEqual(self.receipt('乙', 'G2'), g2)
        self.assertEqual(self.retract('U1', '乙', 'G1'), undo)

    def test_new_paint_above_masked_fragment_stays_visible_and_late_erase_hits_only_its_fragment(self):
        material = two_cell_wall(self)
        origin = material['origin']
        frag_l = self.post('/wall/transplant', **material['request'])['fragment']
        self.take('乙', formal(2))
        g1 = self.upload(self.edit('乙', 'G1', [R])['payload'])
        self.assertEqual(g1['fragments'], {R: frag_l})
        # A new pen painted after the transplant stacks above everything.
        self.take('甲', formal(3))
        q = self.upload(self.edit('甲', 'Q', [R], 'RED')['payload'])
        self.assertEqual(q['revision'], formal(4))
        shown = self.current()['cells'][1]
        self.assertEqual(shown, cell(R, 'RED', stroke('甲', 'Q')))
        # The late second erase names the native P-R fragment explicitly;
        # the new Q layer above stays untouched and visible.
        g2_edit = self.edit('乙', 'G2', [R])
        frag_r = g2_edit['payload']['fragments'][R]
        g2 = self.upload(g2_edit['payload'])
        self.assertEqual(g2['fragments'], {R: frag_r})
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', stroke('甲', 'Q')))


class PreMoveEraserPolicyTests(WallCase):
    def test_late_first_processing_of_moved_piece_follows_fragment_policy_a(self):
        material = two_cell_wall(self)
        origin = material['origin']
        e_payload = material['erasers']['乙']['E']
        f_payload = material['erasers']['乙']['F']
        move = self.post('/wall/transplant', **material['request'])
        frag_l = move['fragment']

        # E was recorded at L before the move and is first accepted afterwards.
        e_ok = self.upload(e_payload)
        self.assertEqual(e_ok['status'], 'accepted')
        self.assertEqual(e_ok['revision'], formal(3))
        self.assertEqual(e_ok['targets'], {L: origin})
        self.assertEqual(e_ok['fragments'], {L: frag_l})
        self.assertEqual(self.receipt('乙', 'E'), e_ok)
        # The moved fragment is covered at R; the native R piece still renders.
        self.assertEqual(self.current()['cells'],
                         [cell(L, 'BLUE', base(L)), cell(R, 'RED', origin)])

        # F points at the native R piece witnessed before the move: old
        # format, old receipt shape, and it covers exactly that fragment.
        f_ok = self.upload(f_payload)
        self.assertEqual(f_ok['revision'], formal(4))
        self.assertEqual(f_ok['targets'], {R: origin})
        self.assertNotIn('fragments', f_ok)
        self.assertEqual(self.current()['cells'][1], cell(R, 'GREEN', base(R)))

        # A print sealed at the doubly-covered revision is the green grid.
        covered_sample = self.seal('covered', formal(4))['sample']
        covered_print = self.retrieve(covered_sample)
        self.assertEqual(covered_print['cells'],
                         [cell(L, 'BLUE', base(L)), cell(R, 'GREEN', base(R))])

        # Retract E alone: the moved L fragment returns to the R top while
        # F still covers the native P-R piece.
        undo_e = self.retract('U-E', '乙', 'E')
        self.assertEqual(undo_e['revision'], formal(5))
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))
        fresh = self.take('丙', formal(5))
        self.assertEqual(fresh['fragments'][R], frag_l)

        # Retract F as well; both covers are lifted and the moved piece is top.
        self.retract('U-F', '乙', 'F')
        final = self.current()
        self.assertEqual(final['revision'], formal(6))
        self.assertEqual(final['cells'],
                         [cell(L, 'BLUE', base(L)), cell(R, 'RED', origin)])
        final_view = self.take('丁', formal(6))
        self.assertEqual(final_view['fragments'][R], frag_l)

        # The pre-move sealed sample remains the two-red wall.
        old_print = self.retrieve(material['old_sample'])
        self.assertEqual(old_print['cells'],
                         [cell(L, 'RED', origin), cell(R, 'RED', origin)])
        # A new sample on the new revision can still be sealed and retrieved.
        new_sample = self.seal('new-after-transplant', final['revision'])['sample']
        new_print = self.retrieve(new_sample)
        self.assertEqual(new_print['revision'], formal(6))
        self.assertEqual(new_print['cells'], final['cells'])

    def test_cover_accepted_before_move_travels_with_fragment(self):
        material = two_cell_wall(self)
        origin = material['origin']
        e_payload = material['erasers']['乙']['E']
        e_ok = self.upload(e_payload)
        self.assertEqual(e_ok['revision'], formal(2))
        self.assertNotIn('fragments', e_ok)
        self.assertEqual(self.current()['cells'][0], cell(L, 'BLUE', base(L)))

        # A covered origin cell is still transplantable.
        move = self.post('/wall/transplant', **{**material['request'],
                                                'revision': formal(2)})
        frag_l = move['fragment']
        self.assertEqual(move['revision'], formal(3))
        wall = self.current()
        self.assertEqual(wall['cells'],
                         [cell(L, 'BLUE', base(L)), cell(R, 'RED', origin)])

        # E's effective cover moved with the fragment: R top visible is the
        # native P-R piece while the moved piece stays hidden.
        covered_view = self.take('丙', formal(3))
        self.assertNotEqual(covered_view['fragments'][R], frag_l)
        self.assertEqual(covered_view['cells'][1], cell(R, 'RED', origin))

        # Retracting E lifts only E's cover and restores the moved piece.
        undo = self.retract('U1', '乙', 'E')
        self.assertEqual(undo['revision'], formal(4))
        restored = self.take('丙', formal(4))
        self.assertEqual(restored['fragments'][R], frag_l)
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))
        self.assertEqual(self.receipt('乙', 'E'), e_ok)

    def test_pending_eraser_resumed_with_original_after_transplant(self):
        rev0 = self.post('/round/open', round='R', cells=[L, R],
                         base={L: 'BLUE', R: 'GREEN'})['revision']
        self.take('乙', rev0)
        p_payload = self.edit('乙', 'P', [L, R], 'RED')['payload']
        e_payload = self.edit('乙', 'E', [L])['payload']
        origin = stroke('乙', 'P')
        # The paint is still local: the erase captures the deterministic fragment.
        self.assertEqual(e_payload['targets'], {L: origin})
        self.assertIn('fragments', e_payload)
        pending = self.upload(e_payload, status=202)
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(pending['missing'], {L: origin})

        rev1 = self.upload(p_payload)['revision']
        move = self.post('/wall/transplant', **{'round': 'R', 'id': 'M',
                                                'revision': rev1, 'stroke': origin,
                                                'from': L, 'to': R})
        self.assertEqual(move['fragment'], e_payload['fragments'][L])

        resumed = self.upload(e_payload)
        self.assertEqual(resumed['status'], 'accepted')
        self.assertEqual(resumed['revision'], formal(3))
        self.assertEqual(resumed['targets'], {L: origin})
        self.assertEqual(resumed['fragments'], {L: move['fragment']})
        # The moved fragment is covered; the native R piece remains red.
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))


class TransplantReplayAndConflictTests(WallCase):
    def test_same_id_same_params_replays_after_lost_answer_reopen_and_head_change(self):
        material = two_cell_wall(self)
        request = material['request']
        # Lost response on the first successful call: the request still commits.
        self.request('POST', '/wall/transplant', data=request, discard=True)
        first = self.post('/wall/transplant', **request)
        self.assertEqual(first['revision'], formal(2))
        frag = first['fragment']

        # The wall advances afterwards; the success number still reclaims the
        # exact same receipt with the original new revision.
        self.take('甲', formal(2))
        self.upload(self.edit('甲', 'Q', [L], 'GREEN')['payload'])
        self.assertEqual(self.current()['revision'], formal(3))
        self.reopen()
        again = self.post('/wall/transplant', **request)
        self.assertEqual(again, first)
        self.assertEqual(again['fragment'], frag)
        # Replaying does not move anything a second time.
        self.assertEqual(self.current()['revision'], formal(3))
        self.assertEqual(self.current()['cells'][0], cell(L, 'GREEN', stroke('甲', 'Q')))

    def test_same_id_changed_params_and_other_id_are_conflicts(self):
        material = two_cell_wall(self)
        request = material['request']
        first = self.post('/wall/transplant', **request)
        before = self.current()

        changed = {**request, 'from': R}
        body = self.request('POST', '/wall/transplant', data=changed, status=409)
        self.assertEqual(body, {'error': 'parameter_conflict'})

        other_id = {**request, 'id': 'N'}
        body = self.request('POST', '/wall/transplant', data=other_id, status=409)
        self.assertEqual(body, {'error': 'transplant_exists'})

        # A malformed replay attempt is still a field error, not a conflict.
        bad_shape = {**request, 'revision': {'scope': 'formal', 'round': 'R'}}
        body = self.request('POST', '/wall/transplant', data=bad_shape, status=400)
        self.assertEqual(body, {'error': 'invalid_fields'})

        self.reopen()
        self.assertEqual(self.post('/wall/transplant', **request), first)
        self.assertEqual(self.current(), before)


class TransplantErrorMatrixTests(WallCase):
    def _call(self, payload, status):
        return self.request('POST', '/wall/transplant', data=payload, status=status)

    def test_reference_and_field_errors(self):
        material = two_cell_wall(self)
        origin = material['origin']
        req = material['request']
        before = self.current()

        # Unknown round (nested references consistent with the unknown round).
        payload = {'round': 'S', 'id': 'M', 'revision': formal(0, 'S'),
                   'stroke': stroke('甲', 'P', 'S'), 'from': L, 'to': R}
        self.assertEqual(self._call(payload, 404), {'error': 'round_not_found'})

        # Unknown revision sequence.
        self.assertEqual(self._call({**req, 'revision': formal(99)}, 404),
                         {'error': 'revision_not_found'})

        # Malformed / mismatched revisions and strokes are field errors.
        self.assertEqual(self._call({**req, 'revision': {'scope': 'local', 'round': 'R',
                                                         'checkout': 1, 'seq': 0}}, 400),
                         {'error': 'formal_revision_required'})
        self.assertEqual(self._call({**req, 'revision': {'scope': 'formal', 'round': 'R',
                                                         'seq': '1'}}, 400),
                         {'error': 'invalid_revision'})
        self.assertEqual(self._call({**req, 'revision': formal(1, 'S')}, 400),
                         {'error': 'wrong_round'})
        self.assertEqual(self._call({**req, 'stroke': {'kind': 'station', 'round': 'R',
                                                        'station': '甲'}}, 400),
                         {'error': 'invalid_origin'})
        self.assertEqual(self._call({**req, 'stroke': {'kind': 'base', 'round': 'R',
                                                        'cell': L}}, 400),
                         {'error': 'invalid_stroke'})

        # Unknown cells and unknown pen are 404.
        self.assertEqual(self._call({**req, 'from': 'X'}, 404), {'error': 'cell_not_found'})
        self.assertEqual(self._call({**req, 'to': 'X'}, 404), {'error': 'cell_not_found'})
        self.assertEqual(self._call({**req, 'stroke': stroke('甲', 'NOPE')}, 404),
                         {'error': 'stroke_not_found'})

        # Structural field errors.
        missing = {k: v for k, v in req.items() if k != 'to'}
        self.assertEqual(self._call(missing, 400), {'error': 'invalid_fields'})
        self.assertEqual(self._call({**req, 'extra': 1}, 400), {'error': 'invalid_fields'})
        self.assertEqual(self._call({**req, 'id': 7}, 400), {'error': 'invalid_identifier'})
        self.assertEqual(self._call({**req, 'from': ' L'}, 400), {'error': 'invalid_identifier'})

        # Same origin and destination is a qualification conflict.
        self.assertEqual(self._call({**req, 'to': L}, 409),
                         {'error': 'same_transplant_cell'})

        # The wall and its revision are untouched by every rejection.
        self.assertEqual(self.current(), before)

    def test_expired_revision_and_missing_fragment_are_conflicts(self):
        rev0 = self.post('/round/open', round='R', cells=[L, R],
                         base={L: 'BLUE', R: 'GREEN'})['revision']
        self.take('甲', rev0)
        p_rev = self.upload(self.edit('甲', 'P', [L, R], 'RED')['payload'])['revision']
        origin = stroke('甲', 'P')
        # Advance the head with an unrelated paint.
        self.upload(self.edit('甲', 'Q', [L], 'GREEN')['payload'])
        current = self.current()
        self.assertEqual(current['revision'], formal(2))

        req = {'round': 'R', 'id': 'M', 'revision': p_rev, 'stroke': origin,
               'from': L, 'to': R}
        self.assertEqual(self.request('POST', '/wall/transplant', data=req, status=409),
                         {'error': 'revision_expired'})
        self.assertEqual(self.current(), current)

        # A round whose stroke only painted the destination cell: no fragment at from.
        q0 = self.post('/round/open', round='Q2', cells=['A', 'B'],
                       base={'A': 'BLUE', 'B': 'GREEN'})['revision']
        self.post('/station/checkout', round='Q2', station='甲', revision=q0)
        p2 = self.edit('甲', 'P2', ['B'], 'RED', round_id='Q2')['payload']
        self.upload(p2)
        bad = {'round': 'Q2', 'id': 'MQ', 'revision': formal(1, 'Q2'),
               'stroke': stroke('甲', 'P2', 'Q2'), 'from': 'A', 'to': 'B'}
        self.assertEqual(self.request('POST', '/wall/transplant', data=bad, status=409),
                         {'error': 'fragment_not_in_cell'})
        self.assertEqual(self.get('/wall/current', round='Q2')['cells'][0],
                         cell('A', 'BLUE', base('A', 'Q2')))

        # Re-confirming from the current revision lets the original request succeed.
        fresh_req = {**req, 'revision': formal(2)}
        receipt = self.post('/wall/transplant', **fresh_req)
        self.assertEqual(receipt['revision'], formal(3))
        self.assertEqual(self.current()['cells'][0], cell(L, 'GREEN', stroke('甲', 'Q')))

    def test_moved_fragment_lands_above_all_existing_destination_layers(self):
        rev0 = self.post('/round/open', round='R', cells=[L, R],
                         base={L: 'BLUE', R: 'GREEN'})['revision']
        self.take('甲', rev0)
        p = self.upload(self.edit('甲', 'P', [L, R], 'RED')['payload'])['revision']
        origin = stroke('甲', 'P')
        # A newer unrelated pen already stacks on R above P's right piece.
        self.take('甲', p)
        q = self.upload(self.edit('甲', 'Q', [R], 'GREEN')['payload'])['revision']
        self.assertEqual(self.current()['cells'][1], cell(R, 'GREEN', stroke('甲', 'Q')))

        move = self.request('POST', '/wall/transplant', status=200, data={
            'round': 'R', 'id': 'M', 'revision': q, 'stroke': origin,
            'from': L, 'to': R})
        frag_l = move['fragment']
        # The moved P-left piece is now the R top even though Q was newer.
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))
        view = self.take('乙', move['revision'])
        self.assertEqual(view['fragments'][R], frag_l)

        # Consecutive local erases walk down: moved P-left, then Q (unique
        # origin -> legacy target), then native P-right (ambiguous -> fragment).
        g1 = self.edit('乙', 'G1', [R])
        self.assertEqual(g1['payload']['fragments'], {R: frag_l})
        self.upload(g1['payload'])
        self.assertEqual(self.current()['cells'][1], cell(R, 'GREEN', stroke('甲', 'Q')))

        g2 = self.edit('乙', 'G2', [R])
        self.assertEqual(g2['payload']['targets'][R], stroke('甲', 'Q'))
        self.assertNotIn('fragments', g2['payload'])
        self.upload(g2['payload'])
        self.assertEqual(self.current()['cells'][1], cell(R, 'RED', origin))

        g3 = self.edit('乙', 'G3', [R])
        frag_r = g3['payload']['fragments'][R]
        self.assertNotEqual(frag_r, frag_l)
        self.upload(g3['payload'])
        self.assertEqual(self.current()['cells'][1], cell(R, 'GREEN', base(R)))

    def test_move_fragment_below_newer_origin_layers_leaves_others_in_place(self):
        rev0 = self.post('/round/open', round='R', cells=[L, R],
                         base={L: 'BLUE', R: 'GREEN'})['revision']
        self.take('甲', rev0)
        p_rev = self.upload(self.edit('甲', 'P', [L, R], 'RED')['payload'])['revision']
        origin = stroke('甲', 'P')
        # A newer pen covers L above P's left piece before the transplant.
        self.take('甲', p_rev)
        q_rev = self.upload(self.edit('甲', 'Q', [L], 'GREEN')['payload'])['revision']
        self.assertEqual(self.current()['cells'][0], cell(L, 'GREEN', stroke('甲', 'Q')))

        move = self.post('/wall/transplant', **{'round': 'R', 'id': 'M', 'revision': q_rev,
                                                 'stroke': origin, 'from': L, 'to': R})
        frag_l = move['fragment']
        # Only P's L fragment leaves L: the newer Q layer still renders there.
        wall = self.current()
        self.assertEqual(wall['cells'][0], cell(L, 'GREEN', stroke('甲', 'Q')))
        # The moved piece is placed above every existing R layer.
        self.assertEqual(wall['cells'][1], cell(R, 'RED', origin))
        view = self.take('乙', move['revision'])
        self.assertTrue(view['fragments'][L].startswith('F-'))
        self.assertEqual(view['fragments'][R], frag_l)

    def test_scenario_record(self):
        material = two_cell_wall(self)
        move = self.post('/wall/transplant', **material['request'])
        self.take('乙', formal(2))
        g1_edit = self.edit('乙', 'G1', [R])
        g1 = self.upload(g1_edit['payload'])
        after_first = self.current()['cells']
        g2_edit = self.edit('乙', 'G2', [R])
        g2 = self.upload(g2_edit['payload'])
        after_two = self.current()['cells']
        self.retract('U1', '乙', 'G1')
        after_retract = self.current()['cells']
        measured = {
            'move_receipt': move,
            'after_first_erase': after_first,
            'after_two_erasures': after_two,
            'after_retract_first': after_retract,
            'g1_fragment': g1['fragments'][R],
            'g2_fragment': g2['fragments'][R],
            'g1_captured_fragment': g1_edit['payload']['fragments'][R],
            'g2_captured_fragment': g2_edit['payload']['fragments'][R],
        }
        print('POINTWISE_TRANSPLANT ' + json.dumps(measured, ensure_ascii=False,
                                                    sort_keys=True), flush=True)


if __name__ == '__main__':
    unittest.main()
