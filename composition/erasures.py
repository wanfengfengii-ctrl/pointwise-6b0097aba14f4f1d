from dataclasses import dataclass
import json
import sqlite3

from composition.layers import (PaintOrigin, _row_to_layer, find_fragment_layer,
                                find_paint_layer, paint_origin_exists)
from intake.identity import UploadKey, canonical_json, targets_document
from intake.transaction import BusinessError


@dataclass(frozen=True)
class EraseEffect:
    key: UploadKey
    targets: dict[str, PaintOrigin | None]
    active: bool
    fragment_refs: dict[str, str]


@dataclass(frozen=True)
class EraseResolution:
    missing: dict[str, PaintOrigin]
    refs: dict[str, str]
    # Witness cells whose target followed a transplant-moved fragment under the
    # museum-wide "follow the fragment" first-processing policy.
    followed: dict[str, str]


def install_erase_store(db):
    db.execute('''CREATE TABLE IF NOT EXISTS erasures (
        round_id TEXT NOT NULL REFERENCES rounds(round_id),
        station TEXT NOT NULL,
        op_id TEXT NOT NULL,
        active INTEGER NOT NULL CHECK (active IN (0, 1)),
        targets TEXT NOT NULL,
        fragment_refs TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (round_id, station, op_id)
    )''')
    columns = {row[1] for row in db.execute('PRAGMA table_info(erasures)')}
    if 'fragment_refs' not in columns:
        db.execute("ALTER TABLE erasures ADD COLUMN fragment_refs TEXT NOT NULL DEFAULT '{}'")


def _load_transplant(db, round_id):
    """The single successful transplant of a round, if any."""
    try:
        row = db.execute('''SELECT fragment_id, stroke, from_cell, to_cell
            FROM transplant_requests WHERE round_id = ? LIMIT 1''', (round_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    return {'fragment_id': row[0], 'stroke': row[1], 'from_cell': row[2], 'to_cell': row[3]}


def resolve_erase(db, key, targets, supplied_fragments=None):
    """Resolve an erase submission to concrete fragments.

    ``targets`` keeps the witnessed cell -> original pen mapping (the original
    submission shape).  ``supplied_fragments`` is the optional ``fragments``
    supplement keyed by the same witnessed cells.  The returned ``refs`` maps
    witnessed cells to the stable fragment ids that the central mask applies
    to; masks are keyed by fragment id and therefore follow a transplanted
    fragment to its new cell.
    """
    supplied_fragments = supplied_fragments or {}
    missing = {}
    refs = {}
    followed = {}
    move = _load_transplant(db, key.round_id)

    for cell, origin in targets.items():
        if origin is None:
            continue
        if origin.round_id != key.round_id:
            raise BusinessError('invalid_target')
        if origin.kind == 'station' and (origin.station, origin.name) == (key.station, key.op_id):
            raise BusinessError('invalid_target')

        supplied_fid = supplied_fragments.get(cell)
        if supplied_fid:
            layer = find_fragment_layer(db, key.round_id, supplied_fid)
            if layer is not None:
                if layer.origin.storage_key() != origin.storage_key():
                    raise BusinessError('invalid_fragment', 400)
                refs[cell] = layer.fragment_id
                continue

        direct = find_paint_layer(db, key.round_id, cell, origin)
        if direct is not None:
            # After a transplant the destination cell can hold two fragments
            # of the same pen: the native piece and the moved piece on top.
            # An old-style witness recorded at the destination still means the
            # native piece, not the moved one.
            if (move is not None and origin.storage_key() == move['stroke']
                    and cell == move['to_cell'] and direct.fragment_id == move['fragment_id']):
                row = db.execute('''SELECT cell, color, origin, fragment_id FROM paint_layers
                    WHERE round_id = ? AND cell = ? AND origin = ? AND fragment_id <> ?
                    ORDER BY stack_order DESC LIMIT 1''',
                    (key.round_id, cell, origin.storage_key(), move['fragment_id'])).fetchone()
                if row is not None:
                    direct = _row_to_layer(row)
            refs[cell] = direct.fragment_id
            continue

        # The witnessed cell no longer holds the piece because it was moved
        # out: under the published follow-the-fragment policy the erase is
        # applied to the moved fragment at its destination cell while the
        # receipt keeps the original witnessed cell.
        if (move is not None and origin.storage_key() == move['stroke']
                and cell == move['from_cell']):
            moved = find_fragment_layer(db, key.round_id, move['fragment_id'])
            if moved is not None:
                refs[cell] = moved.fragment_id
                followed[cell] = moved.fragment_id
                continue

        if origin.kind != 'station' or origin.station != key.station:
            raise BusinessError('invalid_target')
        if paint_origin_exists(db, key.round_id, origin):
            raise BusinessError('invalid_target')
        missing[cell] = origin

    return EraseResolution(missing=missing, refs=refs, followed=followed)


def record_erasure(db, key, targets, fragment_refs=None):
    refs = fragment_refs or {}
    db.execute('''INSERT INTO erasures (round_id, station, op_id, active, targets, fragment_refs)
        VALUES (?, ?, ?, 1, ?, ?)''',
        (*key.sql_values(), canonical_json(targets_document(targets)),
         canonical_json(refs)))


def _decode_targets(text):
    return {cell: None if origin is None else PaintOrigin.from_dict(origin)
            for cell, origin in json.loads(text).items()}


def _decode_refs(text):
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def get_erasure(db, key):
    row = db.execute('''SELECT active, targets, fragment_refs FROM erasures
        WHERE round_id = ? AND station = ? AND op_id = ?''', key.sql_values()).fetchone()
    if row is None:
        return None
    return EraseEffect(key, _decode_targets(row[1]), bool(row[0]), _decode_refs(row[2]))


def list_active_masks(db, round_id):
    """Return the set of masked fragment ids for the round."""
    rows = db.execute('SELECT fragment_refs FROM erasures WHERE round_id = ? AND active = 1',
                     (round_id,))
    masks = set()
    for (text,) in rows:
        masks.update(fid for fid in _decode_refs(text).values() if isinstance(fid, str))
    return masks


def deactivate_erasure(db, key):
    updated = db.execute('''UPDATE erasures SET active = 0
        WHERE round_id = ? AND station = ? AND op_id = ? AND active = 1''', key.sql_values())
    if updated.rowcount != 1:
        raise BusinessError('already_retracted', 409)


def backfill_moved_fragment(db, round_id, stroke_key, from_cell, fragment_id):
    """Link pre-existing target-only erasures to the fragment that moved.

    Erasures accepted by the current code already store fragment refs, so this
    is a safety net that keeps an effective cover attached to its fragment across
    the move.  Witnessed cells in the stored ``targets`` are never rewritten.
    """
    rows = db.execute('''SELECT station, op_id, targets, fragment_refs FROM erasures
        WHERE round_id = ?''', (round_id,)).fetchall()
    for station, op_id, targets_text, refs_text in rows:
        targets = _decode_targets(targets_text)
        refs = _decode_refs(refs_text)
        changed = False
        for cell, origin in targets.items():
            if origin is None:
                continue
            if origin.storage_key() == stroke_key and cell == from_cell and refs.get(cell) != fragment_id:
                refs[cell] = fragment_id
                changed = True
        if changed:
            db.execute('''UPDATE erasures SET fragment_refs = ?
                WHERE round_id = ? AND station = ? AND op_id = ?''',
                (canonical_json(refs), round_id, station, op_id))
