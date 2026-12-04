"""Stable identity of a single painted fragment.

A workstation stroke (for example station 甲's op ``P``) may paint several
cells in one edit; every cell it paints is a distinct *fragment* of the same
original pen.  The fragment id is a stable opaque string derived only from
the round, the original pen source and the cell where that fragment was born,
so it stays identical across restarts, replays and a later transplant move.

The helper only relies on the ``storage_key()`` method of a PaintOrigin-like
object, so this module stays free of import cycles.
"""
from hashlib import sha256


def fragment_id_for(origin, cell: str) -> str:
    basis = origin.storage_key() + '\x1f' + str(cell)
    digest = sha256(basis.encode('utf-8')).hexdigest()
    return 'F-' + digest[:24]


def is_fragment_id(value) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()
