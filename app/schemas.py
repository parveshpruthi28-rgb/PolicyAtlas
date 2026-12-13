from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.payment_modes import canonical_mode

TextValue = Annotated[str, StringConstraints(strict=True, max_length=10000)]
PolicyNumber = Annotated[
    str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
]


class PolicyValues(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_number: PolicyNumber
    f_code: TextValue = ""
    policy_holder: TextValue = ""
    date_of_birth: TextValue = ""
    commencement_date: TextValue = ""
    fup_date: TextValue = ""
    plan: TextValue = ""
    term: TextValue = ""
    ppt: TextValue = ""
    sum_assured: TextValue = ""
    base_premium: TextValue = ""
    total_premium: TextValue = ""
    mode: TextValue = ""
    nominee: TextValue = ""
    neft: TextValue = ""
    maturity_date: TextValue = ""
    agent_code: TextValue = ""
    address: TextValue = ""
    email: TextValue = ""
    mobile: TextValue = ""
    source_page: TextValue = ""

    @field_validator("mode")
    @classmethod
    def normalize_mode(cls, value):
        return canonical_mode(value)


POLICY_FIELDS = tuple(PolicyValues.model_fields)
ManualStatus = Literal["surrender", "death_claim"] | None


class PolicyCreate(PolicyValues):
    manual_status: ManualStatus = None
    fpr_import_id: UUID | None = None
    fc_code: str | None = Field(default=None, pattern=r"^FC[0-9]{3,19}$", max_length=21)

    @field_validator("fc_code", mode="before")
    @classmethod
    def uppercase_fc_code(cls, value):
        return value.upper() if isinstance(value, str) else value


class PolicyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    values: dict[str, TextValue] = Field(default_factory=dict)
    manual_status: ManualStatus = None

    @model_validator(mode="after")
    def require_change(self):
        if "mode" in self.values:
            self.values["mode"] = canonical_mode(self.values["mode"])
        if not self.values and "manual_status" not in self.model_fields_set:
            raise ValueError("Provide policy values or a manual status change")
        return self


class VersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)


class PolicyDepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: UUID
    expected_version: int = Field(ge=1, strict=True)
    expected_fup_date: TextValue
    expected_mode: TextValue
    expected_next_fup_date: TextValue
    installments: int = Field(default=1, ge=1, le=120000, strict=True)


class DeleteAllPoliciesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation: Literal["DELETE_ALL_POLICIES"]
    expected_policy_count: int = Field(ge=0, strict=True)


class DeleteAllPoliciesResult(BaseModel):
    deleted_policies: int
    deleted_metadata: int
    deleted_changes: int


class DeleteAllFilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["DELETE_ALL_FILES"]
    expected_file_count: int = Field(ge=0, strict=True)


class DeleteAllFilesResult(BaseModel):
    deleted_files: int
    cleared_storage_paths: int
    deleted_imports: int
    deleted_import_rows: int
    detached_policy_metadata: int
    detached_policy_changes: int


class RowDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: str
    action: Literal["apply", "skip"] = "apply"
    expected_version: int | None = Field(default=None, ge=1)
    # Only fields explicitly present here can clear an existing value.
    overrides: dict[str, TextValue] = Field(default_factory=dict)


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"decisions": []}]})
    decisions: list[RowDecision] = Field(default_factory=list, max_length=5000)


class CommitResult(BaseModel):
    id: str
    status: Literal["committed"]
    inserted: int = Field(ge=0)
    updated: int = Field(ge=0)
    unchanged: int = Field(ge=0)
    skipped: int = Field(ge=0)


class DiscardImportResult(BaseModel):
    id: str
    status: Literal["discarded"]
    skipped: int = Field(ge=0)
    discarded_at: datetime


class TransferPolicySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_number: PolicyNumber
    expected_version: int = Field(ge=1, strict=True)
    expected_f_code: TextValue


class FCodeTransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_f_code: TextValue
    policies: list[TransferPolicySelection] = Field(min_length=1, max_length=500)
    destination_policy: TransferPolicySelection | None = None

    @field_validator("destination_f_code")
    @classmethod
    def nonblank_destination(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Destination F Code cannot be blank")
        return value


class FCTransferSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_number: PolicyNumber
    expected_version: int = Field(ge=1, strict=True)
    expected_fc_code: str = Field(pattern=r"^FC[0-9]{3,19}$", max_length=21)

    @field_validator("expected_fc_code", mode="before")
    @classmethod
    def uppercase_expected_fc_code(cls, value):
        return value.upper() if isinstance(value, str) else value


class FCCodeTransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_fc_code: str = Field(pattern=r"^FC[0-9]{3,19}$", max_length=21)
    policies: list[FCTransferSelection] = Field(min_length=1, max_length=500)
    destination_policy: FCTransferSelection | None = None

    @field_validator("destination_fc_code", mode="before")
    @classmethod
    def uppercase_destination_fc_code(cls, value):
        return value.upper() if isinstance(value, str) else value

    @field_validator("destination_fc_code")
    @classmethod
    def valid_fc_number(cls, value: str) -> str:
        if not 0 < int(value[2:]) <= 9223372036854775807:
            raise ValueError("FC Code number is out of range")
        return value


class ChooseFamilyHeadRequest(FCTransferSelection):
    expected_head_revision: str | None = Field(max_length=36)


class FCodeTransferItem(BaseModel):
    policy_number: str
    from_f_code: str
    to_f_code: str
    version: int


class FCodeTransferResult(BaseModel):
    destination_f_code: str
    updated: int
    unchanged: int
    policies: list[FCodeTransferItem]


class FCCodeTransferItem(BaseModel):
    policy_number: str
    from_fc_code: str
    to_fc_code: str
    version: int


class FCCodeTransferResult(BaseModel):
    destination_fc_code: str
    updated: int
    unchanged: int
    policies: list[FCCodeTransferItem]


class LateFeeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    premium: Decimal = Field(gt=0, le=Decimal('1000000000'), max_digits=12, decimal_places=2)
    mode: Literal['M', 'Q', 'H', 'Y']
    fup_date: date
    calculation_date: date
    annual_rate: Decimal = Field(default=Decimal('9.5'), ge=0, le=100, max_digits=7, decimal_places=4)
