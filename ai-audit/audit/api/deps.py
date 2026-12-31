"""Who is asking and what they may see."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select

from audit.agents.orchestrator import Orchestrator
from audit.ai.client import ClaudeClient
from audit.connectors.service import ConnectorService
from audit.core import security
from audit.core.queue import JobQueue
from audit.db.models import (
    ActionLog,
    AgentTask,
    Audit,
    Business,
    Connection,
    Document,
    Finding,
    Journal,
    Membership,
    Page,
    Record,
    User,
)
from audit.db.session import session_scope
from audit.documents.service import DocumentService
from audit.reports.build import plain


class Out(JSONResponse):
    """Decimals and dates as plain JSON values."""

    def render(self, content: Any) -> bytes:
        return super().render(plain(content))


class Route(APIRoute):
    """Answers are encoded by `Out`: a model made from the annotation would turn money into strings."""

    def __init__(self, path: str, endpoint: Any, **kw: Any) -> None:
        kw["response_model"] = None
        super().__init__(path, endpoint, **kw)


class Services:
    def __init__(self, transport: Any = None, connector_factory: Any = None, workers: int = 4) -> None:
        self.queue = JobQueue(workers)
        self.claude = ClaudeClient(transport)
        self.docs = DocumentService(self.claude, self.queue)
        self.orch = Orchestrator(self.claude, self.queue, self.docs.submit)
        self.conn = ConnectorService(self.queue, self.docs, connector_factory, self.orch.create)
        self.queue.on_failure = self._failed

    def _failed(self, kind: str, ref: int, err: str) -> None:
        self.docs.failed(kind, ref, err)
        self.orch.failed(kind, ref, err)
        self.conn.failed(kind, ref, err)


def services(request: Request) -> Services:
    return request.app.state.services


def current(request: Request) -> User:
    with session_scope() as db:
        u = security.user_by_token(db, request.cookies.get(security.COOKIE))
    if not u:
        raise HTTPException(401, "Войдите в систему")
    return u


def here(request: Request) -> None:
    """Keys, passwords and folders are not taken from a telephone in Wi-Fi: there they would go unencrypted."""
    if request.scope.get("lan"):
        raise HTTPException(403, "Это делается на самом компьютере: по Wi-Fi пароли и ключи идут без шифрования. Для входа возьмите код: «Настройки» → «На телефоне»")


def _role(name: str):
    def check(u: Annotated[User, Depends(current)]) -> User:
        if security.ROLES[u.role] < security.ROLES[name]:
            raise HTTPException(403, "Недостаточно прав")
        return u
    return check


Svc = Annotated[Services, Depends(services)]
Viewer = Annotated[User, Depends(current)]
Auditor = Annotated[User, Depends(_role("auditor"))]
Admin = Annotated[User, Depends(_role("admin"))]


def allowed(u: User) -> set[int] | None:
    """Businesses the user can open; None means all."""
    if u.role == "admin":
        return None
    with session_scope() as db:
        return set(db.scalars(select(Membership.business_id).where(Membership.user_id == u.id)))


def business(u: User, business_id: int) -> Business:
    ids = allowed(u)
    with session_scope() as db:
        b = db.get(Business, business_id)
    if not b or (ids is not None and b.id not in ids):  # the same answer: existence is not disclosed
        raise HTTPException(404, "Предприятие не найдено")
    return b


def owned(u: User, model: type[Any], ref: int) -> Any:
    """Load an object and check that its business is open to the user."""
    with session_scope() as db:
        x = db.get(model, ref)
        if x is None:
            raise HTTPException(404, "Не найдено")
        if isinstance(x, (Document, Record, Journal, Connection, Audit)):
            biz = x.business_id
        elif isinstance(x, Page):
            biz = db.get(Document, x.document_id).business_id
        elif isinstance(x, (AgentTask, Finding)):
            biz = db.get(Audit, x.audit_id).business_id
        else:
            raise TypeError(model)
    business(u, biz)
    return x


def act(u: User | str, action: str, business_id: int | None = None, **details: Any) -> None:
    with session_scope() as db:
        db.add(ActionLog(user=u if isinstance(u, str) else u.login, action=action, business_id=business_id, details=plain(details)))
