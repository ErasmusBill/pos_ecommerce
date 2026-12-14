import uuid

from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria
from sqlmodel import Field

from common.models import TenantScoped
from tenancy.models import Tenant


class TenantScopedLink:
    __tenant_scoped__ = True
    tenant_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="tenants.id",
        index=True,
        nullable=False,
    )


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(execute_state) -> None:
    if execute_state.execution_options.get("skip_tenant_scope"):
        return
    if not (execute_state.is_select or execute_state.is_update or execute_state.is_delete):
        return

    tenant_id = execute_state.session.info.get("tenant_id")
    criteria = [
        with_loader_criteria(
            mapper.class_,
            lambda model: model.tenant_id == tenant_id,
            include_aliases=True,
        )
        for mapper in Tenant.__mapper__.registry.mappers
        if getattr(mapper.class_, "__tenant_scoped__", False)
    ]
    if criteria:
        execute_state.statement = execute_state.statement.options(*criteria)


@event.listens_for(Session, "before_flush")
def _assign_tenant_id(session: Session, flush_context, instances) -> None:
    tenant_id = session.info.get("tenant_id")
    for instance in session.new.union(session.dirty).union(session.deleted):
        if not getattr(type(instance), "__tenant_scoped__", False):
            continue
        if tenant_id is None:
            raise ValueError("A tenant context is required to write tenant-scoped data")
        if instance.tenant_id is None:
            instance.tenant_id = tenant_id
        elif instance.tenant_id != tenant_id:
            raise ValueError("Cannot write tenant-scoped data for another tenant")
