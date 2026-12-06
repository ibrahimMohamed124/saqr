"""Client list and creation endpoints used by the client setup flow.

The API has no authentication or tenant scope yet; keep these endpoints synthetic-only
until server-side authorization is implemented.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.models.client import Client
from app.schemas.client import ClientCreate, ClientRead

router = APIRouter(tags=["clients"])


@router.get("", response_model=list[ClientRead])
def list_clients(session: Annotated[Session, Depends(get_session)]) -> list[ClientRead]:
    """Return clients newest first, matching the frontend's bare-array contract."""
    clients = session.scalars(
        select(Client).order_by(Client.created_at.desc(), Client.id.asc())
    ).all()
    return [ClientRead.model_validate(client) for client in clients]


@router.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(
    payload: ClientCreate,
    session: Annotated[Session, Depends(get_session)],
) -> ClientRead:
    """Persist the client and its explicitly supplied finance-contact details."""
    with session.begin():
        client = Client(
            display_name=payload.display_name,
            contact_name=payload.contact_name,
            contact_whatsapp=payload.contact_whatsapp,
            contact_email=payload.contact_email,
        )
        session.add(client)
        session.flush()
        response = ClientRead.model_validate(client)
    return response
