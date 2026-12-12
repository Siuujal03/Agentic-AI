from typing import Any


class ApplicationError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class NotFoundError(ApplicationError):
    def __init__(self, resource: str, resource_id: object) -> None:
        super().__init__(
            "RESOURCE_NOT_FOUND",
            f"{resource} '{resource_id}' was not found.",
            404,
        )


class ConflictError(ApplicationError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__("RESOURCE_CONFLICT", message, 409, details)


class DomainValidationError(ApplicationError):
    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(code, message, 422, details)
