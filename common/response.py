from typing import Any

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


class CustomResponse(JSONResponse):
    """Standardized JSON response wrapper."""

    def __init__(self, message: str, data: Any = None, status_code: int = status.HTTP_200_OK,) -> None:
        
        content: dict[str, Any] = {"message": message}

        if data is not None:
            content["data"] = jsonable_encoder(data)
        super().__init__(content=content, status_code=status_code)
