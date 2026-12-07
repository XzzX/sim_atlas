import flowrep as fr

from tests.shared_child.common import double


@fr.workflow
def quadruple(x: float) -> float:
    """Double *x* twice."""
    y = double(x)
    z = double(y)
    return z


class Unparseable:
    """No parser handles a plain class."""
