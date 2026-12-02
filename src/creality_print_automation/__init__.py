"""Creality Print model-aware 3MF automation."""

from .errors import (
    CrprintError,
    EnvironmentProblem,
    RiskConfirmationRequired,
    ValidationBlocked,
)
from .models import InstallInfo
from .versioning import (
    CompatibilityDecision,
    CrealityVersion,
    ProjectVersionMetadata,
    VersionIdentity,
    load_compatibility_manifest,
)

__all__ = [
    "CompatibilityDecision",
    "CrealityVersion",
    "CrprintError",
    "EnvironmentProblem",
    "InstallInfo",
    "ProjectVersionMetadata",
    "RiskConfirmationRequired",
    "ValidationBlocked",
    "VersionIdentity",
    "load_compatibility_manifest",
]

__version__ = "0.9.0"

