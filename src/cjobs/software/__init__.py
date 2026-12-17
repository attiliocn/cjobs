"""Login-node software/container management and scientific software recipes."""

from .manager import (
    ArtifactListing,
    ResolvedArtifact,
    SoftwareError,
    add_software_source,
    list_available_modules,
    list_local_artifacts,
    list_source_artifacts,
    parse_module_avail_output,
    register_software,
    resolve_artifact,
    sync_from_remote,
)
from .recipes import RECIPES, SoftwareRecipe, get_recipe

__all__ = [
    "ArtifactListing",
    "RECIPES",
    "ResolvedArtifact",
    "SoftwareError",
    "SoftwareRecipe",
    "add_software_source",
    "get_recipe",
    "list_available_modules",
    "list_local_artifacts",
    "list_source_artifacts",
    "parse_module_avail_output",
    "register_software",
    "resolve_artifact",
    "sync_from_remote",
]
