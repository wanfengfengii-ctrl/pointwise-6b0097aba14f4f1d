from dataclasses import dataclass

from composition.fragments import fragment_id_for
from composition.layers import PaintLayer, make_station_origin
from composition.render import render_wall, top_visible_layer
from station.journal import StationCheckout, get_checkout, list_edits


@dataclass(frozen=True)
class LocalFrame:
    checkout: StationCheckout
    sequence: int
    stacks: dict[str, list[PaintLayer]]
    fragments: dict[str, str | None]

    def visible_origin(self, cell):
        top = top_visible_layer(self.stacks[cell])
        return None if top is None else top.origin

    def visible_fragment(self, cell):
        top = top_visible_layer(self.stacks[cell])
        return None if top is None else top.identity

    def as_dict(self):
        checkout = self.checkout
        return {
            'revision': {'scope': 'local', 'round': checkout.round_id, 'station': checkout.station,
                         'checkout': checkout.number, 'seq': self.sequence},
            'source_revision': checkout.release.revision,
            'cells': render_wall(checkout.release.layout, self.stacks),
            'fragments': dict(self.fragments),
        }


def render_station_view(db, checkout, through=None):
    stacks = {cell: list(layers) for cell, layers in checkout.release.stacks.items()}
    sequence = 0
    for edit in list_edits(db, checkout, through):
        payload = edit.payload
        sequence = edit.sequence
        if payload['kind'] == 'paint':
            origin = make_station_origin(checkout.round_id, checkout.station, payload['id'])
            for cell in payload['cells']:
                stacks[cell].append(PaintLayer(cell, payload['color'], origin,
                                               fragment_id_for(origin, cell)))
        else:
            for cell in payload['cells']:
                if stacks[cell]:
                    stacks[cell].pop()
    fragments = {cell: (top_visible_layer(stacks[cell]).identity
                        if top_visible_layer(stacks[cell]) is not None else None)
                 for cell in checkout.release.layout.cells}
    return LocalFrame(checkout, sequence, stacks, fragments)


def render_edit_result(db, edit):
    payload = edit.payload
    checkout = get_checkout(db, payload['round'], payload['station'], edit.checkout_number)
    frame = render_station_view(db, checkout, through=edit.sequence)
    return {'frame': frame.as_dict(), 'sequence': edit.sequence, 'payload': payload}
