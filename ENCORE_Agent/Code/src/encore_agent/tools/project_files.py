from encore_agent.harness.logging import EventLog
from encore_agent.harness.permissions import ProjectAccess, ProjectAccessError


class ProjectFiles:
    def __init__(self, access: ProjectAccess, log: EventLog):
        self.access, self.log = access, log

    def read_bytes(self, relative: str, max_bytes: int = 20_000_000) -> bytes:
        """Read bounded binary input through the same project access boundary."""
        try:
            if type(max_bytes) is not int or max_bytes < 0:
                raise ValueError("max_bytes must be a nonnegative integer")
            path = self.access.path(relative)
            if not path.is_file() or path.stat().st_nlink > 1:
                raise ProjectAccessError("Only regular, non-hard-linked files can be read")
            if path.stat().st_size > max_bytes:
                raise ValueError("File exceeds the read limit")
            with path.open("rb") as stream:
                data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("File exceeds the read limit")
            self.log.record("file_read", path=str(relative), bytes=len(data), mode="binary")
            return data
        except (OSError, ValueError) as exc:
            self.log.record("file_read_error", path=str(relative), error=str(exc))
            raise

    def read_text(self, relative: str, max_bytes: int = 1_000_000) -> str:
        try:
            if max_bytes < 0:
                raise ValueError("max_bytes must be nonnegative")
            path = self.access.path(relative)
            if not path.is_file() or path.stat().st_nlink > 1:
                raise ProjectAccessError("Only regular, non-hard-linked files can be read")
            with path.open("rb") as stream:
                data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("File exceeds the read limit")
            result = data.decode("utf-8")
            self.log.record("file_read", path=relative, bytes=len(data))
            return result
        except (OSError, ValueError) as exc:
            self.log.record("file_read_error", path=str(relative), error=str(exc))
            raise
