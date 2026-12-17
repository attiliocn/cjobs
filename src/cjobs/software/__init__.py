"""Login-node software/container management and scientific software recipes."""

from .manager import (
    ResolvedArtifact,
    SoftwareError,
    list_local_artifacts,
    register_software,
    resolve_artifact,
    sync_from_remote,
)
from .recipes import RECIPES, SoftwareRecipe, get_recipe

__all__ = [
    "RECIPES",
    "ResolvedArtifact",
    "SoftwareError",
    "SoftwareRecipe",
    "get_recipe",
    "list_local_artifacts",
    "register_software",
    "resolve_artifact",
    "sync_from_remote",
]
