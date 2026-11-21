"""Public GovKG API.

Importers should use `from integrations.kg import ...` rather than
reaching into submodules.
"""

from .build import build_graph
from .query import (
    active_version,
    circular_of_clause,
    circulars_in_program,
    is_superseded_by,
    ministry_of_program,
    program_of_circular,
    programs_in_ministry,
    supersession_chain,
)
from .schema import (
    AMENDS, BELONGS_TO, CIRCULAR, CLAUSE, CONTRADICTS,
    CROSS_MINISTRY_LINK, GOVERNED_BY, IMPLEMENTS, MINISTRY, PROGRAM,
    REFERENCES, SUPERSEDES, nid, node_key_of, node_type_of,
)
from .store import load_graph, save_graph

__all__ = [
    "MINISTRY", "PROGRAM", "CIRCULAR", "CLAUSE",
    "BELONGS_TO", "IMPLEMENTS", "GOVERNED_BY", "SUPERSEDES",
    "AMENDS", "REFERENCES", "CONTRADICTS", "CROSS_MINISTRY_LINK",
    "nid", "node_type_of", "node_key_of",
    "build_graph", "save_graph", "load_graph",
    "circular_of_clause", "program_of_circular", "ministry_of_program",
    "supersession_chain", "is_superseded_by", "active_version",
    "circulars_in_program", "programs_in_ministry",
]