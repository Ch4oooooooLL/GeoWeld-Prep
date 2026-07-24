class GeoWeldError(RuntimeError):
    """Base exception shown to users with its original context preserved."""


class GeometryImportError(GeoWeldError):
    """Raised when a CAD file cannot be read or transferred."""


class GeometryExportError(GeoWeldError):
    """Raised when a CAD file cannot be written or validated."""


class ProjectError(GeoWeldError):
    """Raised for an invalid project operation."""

