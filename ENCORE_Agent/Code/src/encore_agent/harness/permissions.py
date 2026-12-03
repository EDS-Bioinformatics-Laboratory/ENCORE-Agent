"""Application-level folder boundary; not an OS execution sandbox."""

from pathlib import Path


class ProjectAccessError(ValueError):
    """An operation would violate the selected project boundary."""


class ProjectAccess:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ProjectAccessError("Project root must be an existing directory")

    def path(self, relative: str | Path = ".") -> Path:
        relative = Path(relative)
        if relative.is_absolute() or relative.drive or ".." in relative.parts:
            raise ProjectAccessError("Only project-relative paths without '..' are allowed")
        current = self.root
        for part in relative.parts:
            current = current / part
            if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
                raise ProjectAccessError(f"Linked paths are not allowed: {relative}")
        if not current.resolve().is_relative_to(self.root):
            raise ProjectAccessError("Path leaves the selected project")
        return current

    def state_path(self, relative: str | Path) -> Path:
        return self.path(Path(".agent") / relative)
