import hashlib
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


DEFAULT_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (CheckConstraint("last_fc_number >= 0", name="ck_workspace_fc_counter"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    initialized: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    last_fc_number: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'active', 'rejected', 'disabled')", name="ck_user_profile_status"),
        Index("ix_user_profiles_status_created", "status", "created_at"),
    )
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, default="", server_default="")
    full_name: Mapped[str] = mapped_column(Text, default="", server_default="")
    mobile: Mapped[str] = mapped_column(Text, default="", server_default="")
    agency_name: Mapped[str] = mapped_column(Text, default="", server_default="")
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=text("CURRENT_TIMESTAMP"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(Text)


class Membership(Base):
    __tablename__ = "workspace_memberships"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_profiles.id"), primary_key=True)
    role: Mapped[str] = mapped_column(Text)


class WorkspaceOwned:
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id"),
        default=DEFAULT_WORKSPACE_ID,
        server_default=DEFAULT_WORKSPACE_ID,
        nullable=False,
    )


class RegisterBackupState(WorkspaceOwned, Base):
    __tablename__ = "register_backup_states"
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), primary_key=True,
    )
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    drive_file_id: Mapped[str | None] = mapped_column(Text)


class RenewalList(WorkspaceOwned, Base):
    __tablename__ = "renewal_lists"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_renewal_list_name"),
        CheckConstraint("length(name) BETWEEN 1 AND 80", name="ck_renewal_list_name_length"),
        CheckConstraint("jsonb_typeof(policy_numbers) = 'array'", name="ck_renewal_list_policy_numbers"),
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), primary_key=True,
        default=DEFAULT_WORKSPACE_ID, server_default=DEFAULT_WORKSPACE_ID,
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(Text)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    filters: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=dict)
    policy_numbers: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_by: Mapped[str] = mapped_column(Text)


class RenewalListEntry(WorkspaceOwned, Base):
    __tablename__ = "renewal_list_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "list_id"], ["renewal_lists.workspace_id", "renewal_lists.id"],
            name="fk_renewal_list_entry_list", ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('not_contacted', 'reached', 'will_pay', 'payment_reported', "
            "'renewal_confirmed', 'needs_revival_help', 'closed')",
            name="ck_renewal_list_entry_status",
        ),
        CheckConstraint(
            "contact_channel IS NULL OR contact_channel IN "
            "('call', 'whatsapp', 'sms', 'email', 'in_person', 'other')",
            name="ck_renewal_list_entry_channel",
        ),
        CheckConstraint("length(note) <= 500", name="ck_renewal_list_entry_note_length"),
        Index("ix_renewal_list_entries_next_follow_up", "workspace_id", "next_follow_up_date"),
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), primary_key=True,
        default=DEFAULT_WORKSPACE_ID, server_default=DEFAULT_WORKSPACE_ID,
    )
    list_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    policy_number: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, default="not_contacted", server_default="not_contacted")
    contact_date: Mapped[date | None] = mapped_column(Date)
    contact_channel: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    next_follow_up_date: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str] = mapped_column(Text)


class Policy(WorkspaceOwned, Base):
    __tablename__ = "policies"
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id"),
        primary_key=True,
        default=DEFAULT_WORKSPACE_ID,
        server_default=DEFAULT_WORKSPACE_ID,
    )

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


class FamilyHead(WorkspaceOwned, Base):
    __tablename__ = "family_heads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "policy_number"],
            ["policies.workspace_id", "policies.policy_number"],
            name="fk_family_head_policy_workspace", ondelete="CASCADE",
        ),
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), primary_key=True,
        default=DEFAULT_WORKSPACE_ID, server_default=DEFAULT_WORKSPACE_ID,
    )
    # Legacy column names retained for backup compatibility. From migration 0009,
    # these store the shared FC Code and its hash, rather than imported F Code.
    f_code_key: Mapped[str] = mapped_column(
        String(64), primary_key=True,
        default=lambda context: hashlib.sha256(context.get_current_parameters()["f_code"].encode()).hexdigest(),
    )
    f_code: Mapped[str] = mapped_column(Text)
    policy_number: Mapped[str] = mapped_column(Text)
    revision: Mapped[str] = mapped_column(String(36), default=new_id)
    chosen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    chosen_by: Mapped[str] = mapped_column(Text)


class UploadedFile(WorkspaceOwned, Base):
    __tablename__ = "uploaded_files"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_uploaded_files_workspace_id"),
        ForeignKeyConstraint(
            ["workspace_id", "duplicate_of_id"],
            ["uploaded_files.workspace_id", "uploaded_files.id"],
            name="fk_uploaded_files_duplicate_workspace",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    original_filename: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(
        Text, default="nb_statement", server_default="nb_statement"
    )
    storage_path: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    byte_size: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    uploaded_by: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text)
    duplicate_of_id: Mapped[str | None] = mapped_column(String(36))


class Import(WorkspaceOwned, Base):
    __tablename__ = "imports"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_imports_workspace_id"),
        ForeignKeyConstraint(
            ["workspace_id", "uploaded_file_id"],
            ["uploaded_files.workspace_id", "uploaded_files.id"],
            name="fk_imports_upload_workspace",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    uploaded_file_id: Mapped[str] = mapped_column(String(36), unique=True)
    parser_version: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(
        Text, default="nb_statement", server_default="nb_statement"
    )
    status: Mapped[str] = mapped_column(Text, default="preview")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    committed_by: Mapped[str | None] = mapped_column(Text)


class ImportSaveJob(WorkspaceOwned, Base):
    __tablename__ = "import_save_jobs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "import_id", name="uq_import_save_job"),
        ForeignKeyConstraint(
            ["workspace_id", "import_id"], ["imports.workspace_id", "imports.id"],
            name="fk_import_save_job_import", ondelete="CASCADE",
        ),
        Index("ix_import_save_job_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    import_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(Text, default="queued")
    actor: Mapped[str] = mapped_column(Text)
    decisions: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    progress: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=dict)
    result: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    error: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportRow(WorkspaceOwned, Base):
    __tablename__ = "import_rows"
    __table_args__ = (
        Index("ix_import_rows_import_row", "import_id", "row_number", unique=True),
        ForeignKeyConstraint(
            ["workspace_id", "import_id"],
            ["imports.workspace_id", "imports.id"],
            name="fk_import_rows_import_workspace",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    import_id: Mapped[str] = mapped_column(String(36))
    row_number: Mapped[int] = mapped_column(Integer)
    # Draft rows may name policies that do not exist yet, so no FK until committed.
    policy_number: Mapped[str] = mapped_column(Text, index=True)
    values: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    warnings: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    errors: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    source_details: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), default=dict, server_default="{}"
    )


class PolicyMetadata(WorkspaceOwned, Base):
    __tablename__ = "policy_metadata"
    __table_args__ = (
        Index("ix_policy_family_fc_code", "workspace_id", "fc_code"),
        CheckConstraint("fc_code ~ '^FC[0-9]{3,19}$' AND substring(fc_code FROM 3)::numeric > 0", name="ck_policy_fc_code"),
        CheckConstraint("manual_status IS NULL OR manual_status IN ('surrender', 'death_claim')", name="ck_policy_manual_status"),
        ForeignKeyConstraint(
            ["workspace_id", "policy_number"],
            ["policies.workspace_id", "policies.policy_number"],
            name="fk_metadata_policy_workspace",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "last_import_id"],
            ["imports.workspace_id", "imports.id"],
            name="fk_metadata_import_workspace",
        ),
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id"),
        primary_key=True,
        default=DEFAULT_WORKSPACE_ID,
        server_default=DEFAULT_WORKSPACE_ID,
    )

    policy_number: Mapped[str] = mapped_column(Text, primary_key=True)
    last_import_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manual_status: Mapped[str | None] = mapped_column(Text)
    created_from_commission_bill: Mapped[str] = mapped_column(
        Text, default="no", server_default="no"
    )
    updated_from_commission_bill: Mapped[str] = mapped_column(
        Text, default="no", server_default="no"
    )
    # Generated by the database trigger; never accepted as a source/edit field.
    fc_code: Mapped[str] = mapped_column(Text, server_default=FetchedValue())


class PolicyChange(WorkspaceOwned, Base):
    __tablename__ = "policy_changes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "policy_number"],
            ["policies.workspace_id", "policies.policy_number"],
            name="fk_changes_policy_workspace",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "import_id"],
            ["imports.workspace_id", "imports.id"],
            name="fk_changes_import_workspace",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    policy_number: Mapped[str] = mapped_column(Text, index=True)
    import_id: Mapped[str | None] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    after: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    changed_by: Mapped[str] = mapped_column(Text)
