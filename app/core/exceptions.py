class ParserServiceError(Exception):
    """Base exception for Parser Service."""


class UnsupportedPlatformError(ParserServiceError):
    pass


class PlatformMismatchError(ParserServiceError):
    pass


class ParserNotImplementedError(ParserServiceError):
    pass


class ParsingError(ParserServiceError):
    pass


class MetricUnavailableError(ParsingError):
    pass


class JobNotFoundError(Exception):
    def __init__(self, job_id):
        super().__init__(f"Job {job_id} not found")