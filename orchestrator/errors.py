"""Errors with stable exit codes (see `wpctl --help`)."""

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_VALIDATION = 3
EXIT_NOT_FOUND = 4
EXIT_CONFLICT = 5
EXIT_AUTHORIZATION = 6
EXIT_NOT_DEPLOYED = 7
EXIT_INFRASTRUCTURE = 8
EXIT_MANUAL_ACTION = 10


class WpoError(Exception):
    exit_code = EXIT_ERROR
    code = "error"

    def __init__(self, message, *, code=None, details=None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}

    def as_dict(self):
        d = {"code": self.code, "message": self.message}
        if self.details:
            d["details"] = self.details
        return d


class UsageError(WpoError):
    exit_code = EXIT_USAGE
    code = "usage"


class ValidationError(WpoError):
    exit_code = EXIT_VALIDATION
    code = "invalid"


class NotFoundError(WpoError):
    exit_code = EXIT_NOT_FOUND
    code = "not_found"


class ConflictError(WpoError):
    exit_code = EXIT_CONFLICT
    code = "conflict"


class AuthorizationError(WpoError):
    exit_code = EXIT_AUTHORIZATION
    code = "authorization_required"


class NotDeployedError(WpoError):
    exit_code = EXIT_NOT_DEPLOYED
    code = "not_deployed"


class InfrastructureError(WpoError):
    exit_code = EXIT_INFRASTRUCTURE
    code = "infrastructure"


class ManualActionError(WpoError):
    exit_code = EXIT_MANUAL_ACTION
    code = "manual_action_required"
