"""Adapter from Rayforge's machine connection to kerfkit.pilot's Transport protocol (write / readline / close).

Not implemented: it needs Rayforge's driver API for sending a raw line and receiving the controller's replies while
Rayforge keeps the port. kerfkit's gate in front of it limits what can be sent to the read-only allowlist.
"""


class RayforgeTransport:
    name = "rayforge"

    def __init__(self, context):
        self.context = context
        raise NotImplementedError("RayforgeTransport is not implemented yet")

    def write(self, data: bytes) -> None:  # pragma: no cover - skeleton
        raise NotImplementedError

    def readline(self, timeout: float):  # pragma: no cover - skeleton
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - skeleton
        pass
