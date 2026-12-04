from enum import StrEnum
from typing import Literal, get_args

RoleName = Literal["administrator", "operator", "developer", "viewer"]
ROLES = get_args(RoleName)


class Capability(StrEnum):
    ADMIN = "admin"
    OBSERVE = "observe"
    OPERATE = "operate"
    COMPUTE = "compute"


ROLE_CAPABILITIES = {
    "administrator": frozenset(Capability),
    "operator": frozenset({Capability.OBSERVE, Capability.OPERATE}),
    "developer": frozenset({Capability.OBSERVE, Capability.COMPUTE}),
    "viewer": frozenset({Capability.OBSERVE}),
}
