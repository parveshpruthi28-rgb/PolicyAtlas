import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Policy(Base):
    __tablename__ = "policies"

    policy_number: Mapped[str] = mapped_column(Text, primary_key=True)
    f_code: Mapped[str] = mapped_column(Text, default="")
    policy_holder: Mapped[str] = mapped_column(Text, default="")
    date_of_birth: Mapped[str] = mapped_column(Text, default="")
    commencement_date: Mapped[str] = mapped_column(Text, default="")
    fup_date: Mapped[str] = mapped_column(Text, default="")
    plan: Mapped[str] = mapped_column(Text, default="")
    term: Mapped[str] = mapped_column(Text, default="")
    ppt: Mapped[str] = mapped_column(Text, default="")
    sum_assured: Mapped[str] = mapped_column(Text, default="")
    base_premium: Mapped[str] = mapped_column(Text, default="")
    total_premium: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(Text, default="")
    nominee: Mapped[str] = mapped_column(Text, default="")
    neft: Mapped[str] = mapped_column(Text, default="")
    maturity_date: Mapped[str] = mapped_column(Text, default="")
    agent_code: Mapped[str] = mapped_column(Text, default="")
    address: Mapped[str] = mapped_column(Text, default="")
    email: Mapped[str] = mapped_column(Text, default="")
    mobile: Mapped[str] = mapped_column(Text, default="")
    source_page: Mapped[str] = mapped_column(Text, default="")


class UploadedFile(Base):
    __tablename__ = "uploaded_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    original_filename: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(Text, default="nb_statement", server_default="nb_statement")
    storage_path: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    byte_size: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    uploaded_by: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text)
    duplicate_of_id: Mapped[str | None] = mapped_column(ForeignKey("uploaded_files.id"))


class Import(Base):
    __tablename__ = "imports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    uploaded_file_id: Mapped[str] = mapped_column(ForeignKey("uploaded_files.id"), unique=True)
    parser_version: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(Text, default="nb_statement", server_default="nb_statement")
    status: Mapped[str] = mapped_column(Text, default="preview")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    committed_by: Mapped[str | None] = mapped_column(Text)


class ImportRow(Base):
    __tablename__ = "import_rows"
    __table_args__ = (Index("ix_import_rows_import_row", "import_id", "row_number", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    import_id: Mapped[str] = mapped_column(ForeignKey("imports.id"))
    row_number: Mapped[int] = mapped_column(Integer)
    # Draft rows may name policies that do not exist yet, so no FK until committed.
    policy_number: Mapped[str] = mapped_column(Text, index=True)
    values: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    warnings: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    errors: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    source_details: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), default=dict, server_default="{}"
    )


class PolicyMetadata(Base):
    __tablename__ = "policy_metadata"

    policy_number: Mapped[str] = mapped_column(
        ForeignKey("policies.policy_number"), primary_key=True
    )
    last_import_id: Mapped[str | None] = mapped_column(ForeignKey("imports.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_from_commission_bill: Mapped[str] = mapped_column(Text, default="no", server_default="no")
    updated_from_commission_bill: Mapped[str] = mapped_column(Text, default="no", server_default="no")


class PolicyChange(Base):
    __tablename__ = "policy_changes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    policy_number: Mapped[str] = mapped_column(ForeignKey("policies.policy_number"), index=True)
    import_id: Mapped[str | None] = mapped_column(ForeignKey("imports.id"))
    action: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    after: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    changed_by: Mapped[str] = mapped_column(Text)
