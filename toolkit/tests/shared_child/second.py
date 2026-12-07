import flowrep as fr

from tests.shared_child.common import double


@fr.workflow
def doubled(x: float) -> float:
    """Double *x* once."""
    y = double(x)
    return y
