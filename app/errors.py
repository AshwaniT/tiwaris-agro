class ApiError(Exception):
    """A business-rule failure. `code` is stable, so an agent can branch on it."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
