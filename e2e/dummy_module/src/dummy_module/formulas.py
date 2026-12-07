"""A custom decorated object type, uploaded through this package's own parser
plugin (``dummy_module.plugin``), not one built into the toolkit."""

from collections.abc import Callable


class Formula:
    """A closed-form physics formula, wrapping the function that evaluates it."""

    def __init__(self, func: Callable[..., float]) -> None:
        self.func = func

    def __call__(self, *args: float) -> float:
        return self.func(*args)


def formula(func: Callable[..., float]) -> Formula:
    """Mark *func* as a formula."""
    return Formula(func)


@formula
def kinetic_energy(mass: float, velocity: float) -> float:
    """Kinetic energy of a moving mass.

    Args:
        mass: The moving mass.
        velocity: Its velocity.

    Returns:
        The kinetic energy, mass * velocity**2 / 2.
    """
    return 0.5 * mass * velocity**2
