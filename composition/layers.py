from dataclasses import dataclass
import json

from composition.fragments import fragment_id_for
from intake.transaction import BusinessError


@dataclass(frozen=True)
class PaintOrigin:
    kind: str
    round_id: str
    name: str
    station: str | None = None

    def as_dict(self):
        if self.kind == 'base':
            return {'kind': 'base', 'round': self.round_id, 'cell': self.name}
        return {'kind': 'station', 'round': self.round_id, 'station': self.station, 'id': self.name}

    @classmethod
    def from_dict(cls, data):
        if isinstance(data, dict) and data.get('kind') == 'base':
            if set(data) == {'kind', 'round', 'cell'}:
                return make_base_origin(data['round'], data['cell'])
        if isinstance(data, dict) and data.get('kind') == 'station':
            if set(data) == {'kind', 'round', 'station', 'id'}:
                return make_station_origin(data['round'], data['station'], data['id'])
        raise BusinessError('invalid_origin')

    def storage_key(self):
        return json.dumps(self.as_dict(), sort_keys=True, separators=(',', ':'))


@dataclass(frozen=True)
class PaintLayer:
    cell: str
    color: str
    origin: PaintOrigin
    fragment_id: str | None = None

    @property
    def identity(self):
        return self.fragment_id or fragment_id_for(self.origin, self.cell)


def make_base_origin(round_id, cell):
    return PaintOrigin('base', round_id, cell)


def make_station_origin(round_id, station, op_id):
    return PaintOrigin('station', round_id, op_id, station)


def install_layer_store(db):
    db.execute('''CREATE TABLE IF NOT EXISTS paint_layers (
        round_id TEXT NOT NULL REFERENCES rounds(round_id),
        cell TEXT NOT NULL,
        origin TEXT NOT NULL,
        color TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        fragment_id TEXT NOT NULL,
        stack_order INTEGER NOT NULL,
        PRIMARY KEY (round_id, cell, fragment_id),
        UNIQUE (round_id, cell, stack_order)
    )''')
    db.execute('''CREATE INDEX IF NOT EXISTS paint_layers_by_origin
        ON paint_layers (round_id, origin)''')
    db.execute('''CREATE INDEX IF NOT EXISTS paint_layers_by_fragment
        ON paint_layers (round_id, fragment_id)''')


def _next_stack_order(db, round_id, cell):
    row = db.execute('''SELECT COALESCE(MAX(stack_order), -1) + 1
        FROM paint_layers WHERE round_id = ? AND cell = ?''', (round_id, cell)).fetchone()
    return row[0]


def _insert_layers(db, layers, sequence):
    rows = []
    for layer in layers:
        fragment_id = layer.fragment_id or fragment_id_for(layer.origin, layer.cell)
        stack_order = _next_stack_order(db, layer.origin.round_id, layer.cell)
        rows.append((layer.origin.round_id, layer.cell, layer.origin.storage_key(),
                     layer.color, sequence, fragment_id, stack_order))
    db.executemany('''INSERT INTO paint_layers
        (round_id, cell, origin, color, sequence, fragment_id, stack_order)
        VALUES (?, ?, ?, ?, ?, ?, ?)''', rows)


def append_base_layers(db, layers):
    _insert_layers(db, layers, 0)


def append_paint_layers(db, origin, cells, color, sequence):
    _insert_layers(db, (PaintLayer(cell, color, origin) for cell in cells), sequence)


def _row_to_layer(row):
    cell, color, origin_text, fragment_id = row
    return PaintLayer(cell, color, PaintOrigin.from_dict(json.loads(origin_text)), fragment_id)


def find_paint_layer(db, round_id, cell, origin):
    row = db.execute('''SELECT cell, color, origin, fragment_id FROM paint_layers
        WHERE round_id = ? AND cell = ? AND origin = ?
        ORDER BY stack_order DESC LIMIT 1''',
        (round_id, cell, origin.storage_key())).fetchone()
    return None if row is None else _row_to_layer(row)


def find_fragment_layer(db, round_id, fragment_id):
    row = db.execute('''SELECT cell, color, origin, fragment_id FROM paint_layers
        WHERE round_id = ? AND fragment_id = ?''', (round_id, fragment_id)).fetchone()
    return None if row is None else _row_to_layer(row)


def origin_fragment_count(db, round_id, cell, origin):
    return db.execute('''SELECT COUNT(*) FROM paint_layers
        WHERE round_id = ? AND cell = ? AND origin = ?''',
        (round_id, cell, origin.storage_key())).fetchone()[0]


def paint_origin_exists(db, round_id, origin):
    return db.execute('''SELECT 1 FROM paint_layers
        WHERE round_id = ? AND origin = ? LIMIT 1''',
        (round_id, origin.storage_key())).fetchone() is not None


def max_stack_order(db, round_id, cell):
    row = db.execute('''SELECT COALESCE(MAX(stack_order), -1) FROM paint_layers
        WHERE round_id = ? AND cell = ?''', (round_id, cell)).fetchone()
    return row[0]


def move_fragment_to_cell(db, round_id, fragment_id, to_cell):
    new_order = max_stack_order(db, round_id, to_cell) + 1
    updated = db.execute('''UPDATE paint_layers
        SET cell = ?, stack_order = ?
        WHERE round_id = ? AND fragment_id = ?''',
        (to_cell, new_order, round_id, fragment_id))
    if updated.rowcount != 1:
        raise BusinessError('fragment_not_found', 404)
    return new_order


def load_layers(db, round_id):
    rows = db.execute('''SELECT cell, color, origin, fragment_id FROM paint_layers
        WHERE round_id = ? ORDER BY cell, stack_order, rowid''', (round_id,))
    return tuple(_row_to_layer(row) for row in rows)
