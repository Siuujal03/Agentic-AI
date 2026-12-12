from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.db.session import get_db

DatabaseSession = Annotated[Session, Depends(get_db)]
Actor = Annotated[str, Header(alias="X-Actor", min_length=1, max_length=200)]
