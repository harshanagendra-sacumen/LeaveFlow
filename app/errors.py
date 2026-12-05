"""Domain error types and FastAPI exception handler registration."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.schemas import ErrorResponse


class LeaveFlowError(Exception):
    """Base error mapped to a structured HTTP error response."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def register_error_handlers(app: FastAPI) -> None:
    """Attach LeaveFlow exception handlers to the FastAPI application."""

    @app.exception_handler(LeaveFlowError)
    def handle_leaveflow_error(
        _request: Request, exc: LeaveFlowError
    ) -> JSONResponse:
        payload = ErrorResponse(code=exc.code, message=exc.message)
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())
