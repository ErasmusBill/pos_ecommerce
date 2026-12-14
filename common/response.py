from typing import Any, Generic, TypeVar

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

T = TypeVar("T")


class DataResponse(BaseModel, Generic[T]):
    message: str
    data: T


class OptionalDataResponse(BaseModel, Generic[T]):
    message: str
    data: T | None = None


class MessageResponse(BaseModel):
    message: str


class CustomResponse(JSONResponse):
    """Standardized JSON response wrapper."""

    def __init__(self, message: str, data: Any = None, status_code: int = status.HTTP_200_OK,) -> None:
        
        content: dict[str, Any] = {"message": message}

        if data is not None:
            content["data"] = jsonable_encoder(data)
        super().__init__(content=content, status_code=status_code)
