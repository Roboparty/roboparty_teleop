"""RP1 deploy inference output policy.

Sits after the Supervisor: GMR health stays generic, while this package owns
the idle stand pose, start/stop, and the ROS 2 reference sent to
``rp1_deploy_new`` inference.
"""

from .config import validate_deploy_options
from .policy import DeployReferencePolicy
from .services import DeployTeleopServices

__all__ = [
    "DeployReferencePolicy",
    "DeployTeleopServices",
    "validate_deploy_options",
]
