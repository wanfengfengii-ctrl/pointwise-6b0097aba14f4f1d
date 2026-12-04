"""Single-round single-shot wall transplant of one painted fragment.

``POST /wall/transplant`` moves the fragment of a registered workstation
stroke that sits at the requested origin cell onto the top of the requested
destination cell.  The original pen source (``origin``) and the stable fragment
identity are preserved; active covers (erasures keyed by fragment) travel with
the fragment.  Each round accepts at most one successful transplant; the
request number makes the operation idempotent for the same parameters.
"""
import json
from dataclasses import dataclass

from composition.erasures import backfill_moved_fragment
from composition.layers import (PaintOrigin, find_fragment_layer,
                                move_fragment_to_cell)
from composition.revisions import publish_revision
from intake.identity import canonical_json, checked_id
from intake.transaction import BusinessError, write_transaction
from wall.layout import load_layout
from wall.releases import get_release


TRANSPLANT_FIELDS = ('round', 'id', 'revision', 'stroke', 'from', 'to')


def install_transplant_store(db):
    db.execute('''CREATE TABLE IF NOT EXISTS transplant_requests (
        round_id TEXT NOT NULL REFERENCES rounds(round_id),
        request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        base_sequence INTEGER NOT NULL,
        fragment_id TEXT NOT NULL,
        stroke TEXT NOT NULL,
        from_cell TEXT NOT NULL,
        to_cell TEXT NOT NULL,
        new_sequence INTEGER NOT NULL,
        receipt TEXT NOT NULL,
        PRIMARY KEY (round_id, request_id)
    )''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS transplant_one_per_round
        ON transplant_requests (round_id)''')


def _read_stroke(value, round_id):
    origin = PaintOrigin.from_dict(value)
    if origin.kind != 'station':
        raise BusinessError('invalid_stroke', 400)
    checked_id(origin.round_id)
    checked_id(origin.station)
    checked_id(origin.name)
    if origin.round_id != round_id:
        raise BusinessError('wrong_round')
    return origin


@dataclass(frozen=True)
class TransplantRequest:
    round_id: str
    request_id: str
    revision: dict
    stroke: PaintOrigin
    from_cell: str
    to_cell: str


def _parse_request(data):
    round_id = checked_id(data['round'])
    request_id = checked_id(data['id'])
    from_cell = checked_id(data['from'])
    to_cell = checked_id(data['to'])
    revision = data['revision']
    if not isinstance(revision, dict) or revision.get('scope') != 'formal':
        raise BusinessError('formal_revision_required')
    if set(revision) != {'scope', 'round', 'seq'}:
        raise BusinessError('invalid_fields')
    seq = revision['seq']
    if type(seq) is not int or not 0 <= seq < 2**63:
        raise BusinessError('invalid_revision')
    revision_round = checked_id(revision['round'])
    if revision_round != round_id:
        raise BusinessError('wrong_round')
    stroke = _read_stroke(data['stroke'], round_id)
    return TransplantRequest(round_id, request_id, dict(revision), stroke, from_cell, to_cell)


def transplant_wall(db, data):
    req = _parse_request(data)
    fingerprint = canonical_json({
        'round': req.round_id, 'id': req.request_id, 'revision': req.revision,
        'stroke': req.stroke.as_dict(), 'from': req.from_cell, 'to': req.to_cell,
    })
    with write_transaction(db):
        prior = db.execute('''SELECT fingerprint, receipt FROM transplant_requests
            WHERE round_id = ? AND request_id = ?''',
            (req.round_id, req.request_id)).fetchone()
        if prior is not None:
            if prior[0] != fingerprint:
                raise BusinessError('parameter_conflict', 409)
            return json.loads(prior[1])

        other = db.execute('''SELECT request_id FROM transplant_requests
            WHERE round_id = ? AND request_id <> ? LIMIT 1''',
            (req.round_id, req.request_id)).fetchone()
        if other is not None:
            raise BusinessError('transplant_exists', 409)

        layout = load_layout(db, req.round_id)
        if req.from_cell not in layout.cells:
            raise BusinessError('cell_not_found', 404)
        if req.to_cell not in layout.cells:
            raise BusinessError('cell_not_found', 404)
        if req.from_cell == req.to_cell:
            raise BusinessError('same_transplant_cell', 409)

        # The referenced formal revision must exist and be the current head:
        # a known but superseded revision is an expired request.
        release = get_release(db, req.revision, expected_round=req.round_id)
        head_row = db.execute('SELECT sequence FROM wall_heads WHERE round_id = ?',
                              (req.round_id,)).fetchone()
        head = None if head_row is None else head_row[0]
        if head is None:
            raise BusinessError('round_not_found', 404)
        if release.sequence != head:
            raise BusinessError('revision_expired', 409)

        stroke_key = req.stroke.storage_key()
        stroke_row = db.execute('''SELECT fragment_id FROM paint_layers
            WHERE round_id = ? AND origin = ? LIMIT 1''',
            (req.round_id, stroke_key)).fetchone()
        if stroke_row is None:
            raise BusinessError('stroke_not_found', 404)

        piece = db.execute('''SELECT fragment_id FROM paint_layers
            WHERE round_id = ? AND cell = ? AND origin = ?
            ORDER BY stack_order DESC LIMIT 1''',
            (req.round_id, req.from_cell, stroke_key)).fetchone()
        if piece is None:
            raise BusinessError('fragment_not_in_cell', 409)
        fragment_id = piece[0]
        if find_fragment_layer(db, req.round_id, fragment_id) is None:
            raise BusinessError('fragment_not_found', 404)

        # Move the fragment row itself: origin/color/birth sequence stay
        # untouched, only its current cell and stack position change.
        move_fragment_to_cell(db, req.round_id, fragment_id, req.to_cell)
        # Existing effective covers link to the stable fragment id; the
        # backfill also upgrades target-only records from older writes.
        backfill_moved_fragment(db, req.round_id, stroke_key, req.from_cell, fragment_id)

        new_release = publish_revision(db, req.round_id)
        receipt = {
            'status': 'accepted',
            'round': req.round_id,
            'id': req.request_id,
            'stroke': req.stroke.as_dict(),
            'fragment': fragment_id,
            'from': req.from_cell,
            'to': req.to_cell,
            'revision': new_release.revision,
        }
        db.execute('''INSERT INTO transplant_requests
            (round_id, request_id, fingerprint, base_sequence, fragment_id, stroke,
             from_cell, to_cell, new_sequence, receipt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (req.round_id, req.request_id, fingerprint, release.sequence, fragment_id,
             stroke_key, req.from_cell, req.to_cell, new_release.sequence,
             canonical_json(receipt)))
        return receipt
