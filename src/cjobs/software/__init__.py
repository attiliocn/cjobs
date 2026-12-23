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
    remove_software,
    remove_software_source,
    resolve_artifact,
    sync_from_remote,
)
from .metadata import ContainerMetadata, ToolMetadata, load_metadata, sidecar_path_for
from .recipes import RECIPES, SoftwareRecipe, get_recipe

__all__ = [
    "ArtifactListing",
    "ContainerMetadata",
    "RECIPES",
    "ResolvedArtifact",
    "SoftwareError",
    "SoftwareRecipe",
    "ToolMetadata",
    "add_software_source",
    "get_recipe",
    "list_available_modules",
    "list_local_artifacts",
    "list_source_artifacts",
    "load_metadata",
    "parse_module_avail_output",
    "register_software",
    "remove_software",
    "remove_software_source",
    "resolve_artifact",
    "sidecar_path_for",
    "sync_from_remote",
]
