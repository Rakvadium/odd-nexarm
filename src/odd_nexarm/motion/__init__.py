"""Layer 5. Joint moves, named poses, sequences, and a stop. It reaches the arm only through `SafeArm`.

Trajectories, in `trajectory`, glide through keyframes of joint counts or tool poses, and a new one replaces a running
one mid-motion. The web session plays them for agents.
"""

from .library import Library, LibraryError
from .mover import Mover
from .plan import Step, Target

__all__ = ["Library", "LibraryError", "Mover", "Step", "Target"]
