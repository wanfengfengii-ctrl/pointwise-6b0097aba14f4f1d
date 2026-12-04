from composition.layers import origin_fragment_count
from composition.render import top_visible_layer
from intake.identity import checked_id, targets_document
from intake.transaction import write_transaction
from station.journal import append_edit, find_edit_replay, get_checkout
from station.view import render_edit_result, render_station_view


def capture_erase_targets(frame, db, round_id, cells):
    """Capture the witnessed origin and, when the origin alone would be
    ambiguous in the formal fragment store, the concrete fragment id."""
    targets = {}
    fragments = {}
    for cell in cells:
        top = top_visible_layer(frame.stacks[cell])
        targets[cell] = None if top is None else top.origin
        if top is None:
            continue
        fragment_id = top.identity
        # A single (cell, origin) row uniquely names the piece in every
        # pre-transplant state.  After a transplant the destination cell can
        # hold two fragments of the same pen; supplement the stable fragment
        # id so the central cover reaches exactly the witnessed piece.
        if origin_fragment_count(db, round_id, cell, top.origin) != 1:
            fragments[cell] = fragment_id
    return targets, fragments


def erase(db, round_id, station, op_id, cells):
    round_id, station, op_id = map(checked_id, (round_id, station, op_id))
    with write_transaction(db):
        parameters = {'kind': 'erase', 'cells': cells}
        prior = find_edit_replay(db, round_id, station, op_id, parameters)
        if prior is not None:
            return render_edit_result(db, prior)
        work = get_checkout(db, round_id, station)
        selected = work.release.layout.select(cells)
        before = render_station_view(db, work)
        targets, fragments = capture_erase_targets(before, db, round_id, selected)
        fields = {'kind': 'erase', 'cells': list(selected),
                  'targets': targets_document(targets)}
        if fragments:
            fields['fragments'] = dict(fragments)
        edit = append_edit(db, work, op_id, fields)
        return render_edit_result(db, edit)
