from asyncio import to_thread
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import WithJsonSchema
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import policy_status
from app.accounts import register_account_routes
from app.agencies import agency_predicate
from app.api_docs import register_api_docs
from app.auth import current_user
from app.config import Settings, get_settings
from app.db import get_health_session, get_session, make_engine, make_session_factory
from app.due_families import due_families
from app.due_list import due_list_options, due_list_policies
from app.due_report import DEFAULT_COLUMNS, FAMILY_COLUMNS, due_document, report_columns
from app.families import family_search
from app.family_heads import attach_family_heads, choose_family_head
from app.file_locks import lock_file_operations
from app.file_maintenance import delete_all_files
from app.import_jobs import ImportSaveWorker, get_save_job, start_save_job
from app.lapsation import lapsation_policies, payment_modes
from app.late_fees import attach_late_fee_estimates, calculate_late_fees, late_fee_summary
from app.models import Import, Policy, PolicyChange, PolicyMetadata, UploadedFile, now
from app.new_business import new_business_policies
from app.overview import workspace_overview
from app.policy_dates import parse_policy_date
from app.policy_deposits import deposit_candidates, mark_policy_paid, preview_deposit
from app.policy_form import family_members
from app.policy_register_backup import register_policy_backup_routes
from app.policy_search import register_search
from app.renewal_lists import register_renewal_list_routes
from app.schemas import (
    ChooseFamilyHeadRequest,
    CommitRequest,
    CommitResult,
    DeleteAllFilesRequest,
    DeleteAllFilesResult,
    DeleteAllPoliciesRequest,
    DeleteAllPoliciesResult,
    DiscardImportResult,
    FCCodeTransferRequest,
    FCCodeTransferResult,
    FCodeTransferRequest,
    FCodeTransferResult,
    LateFeeRequest,
    PolicyCreate,
    PolicyDepositRequest,
    PolicyPatch,
    VersionRequest,
)
from app.services import (
    audit,
    commit_import,
    delete_all_policies,
    discard_import,
    ensure_mutable_fields,
    finish_fpr_create,
    get_policy,
    import_preview,
    lock_policy,
    policy_response,
    policy_values,
    prepare_fpr_create,
    receive_file,
    upload_response,
)
from app.storage import FileStorage, StorageError
from app.transfers import (
    fc_transfer_candidates,
    transfer_candidates,
    transfer_fc_code,
    transfer_fcode,
)
from app.workspace_backup import register_backup_routes
from app.workspace_session import WorkspaceSession
from app.workspaces import WorkspaceDep, register_workspace_routes
from app.xlsx_parser import MAX_FILE_BYTES as MAX_XLSX_BYTES
from app.xlsx_parser import MIME_TYPE as XLSX_MIME

SessionDep = Annotated[Session, Depends(get_session)]
UserDep = Annotated[str, Depends(current_user)]
DueOptions = Annotated[dict, Depends(due_list_options)]
PDFUpload = Annotated[
    UploadFile,
    # Swagger UI 5 needs format=binary to render a file picker. Recent FastAPI
    # versions emit only contentMediaType for UploadFile, which renders as text.
    WithJsonSchema({"type": "string", "format": "binary", "contentMediaType": "application/pdf"}),
]


class BodyLimitMiddleware:
    """Enforce a total request bound before multipart files are fully spooled."""

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(
                scope, receive, send
            )
        if length > self.max_bytes:
            return await JSONResponse(
                {"detail": "Request exceeds the batch upload limit"}, status_code=413
            )(scope, receive, send)
        total = 0

        async def limited_receive() -> Message:
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_bytes:
                    # MultiPartException causes Starlette to close temporary upload files.
                    raise MultiPartException("Request exceeds the batch upload limit")
            return message

        await self.app(scope, limited_receive, send)


def create_app(settings: Settings | None = None, *, engine=None) -> FastAPI:
    settings = settings or get_settings()
    engine = engine or make_engine(settings)
    save_worker = ImportSaveWorker(engine)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        save_worker.start()
        try:
            yield
        finally:
            await to_thread(save_worker.stop)
            engine.dispose()

    application = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None,
        title="PolicyAtlas API",
        version="0.1.0",
        lifespan=lifespan,
        description="Text-preserving policy CRUD and reviewed PDF imports.",
    )
    register_api_docs(application, settings)
    application.state.settings = settings
    application.state.engine = engine
    application.state.session_factory = make_session_factory(engine)
    application.state.import_save_worker = save_worker
    application.state.storage = FileStorage(settings)
    # Allow multipart boundary/header overhead while bounding actual PDF bytes separately.
    application.add_middleware(
        BodyLimitMiddleware, max_bytes=settings.max_batch_bytes + 1024 * 1024
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Workspace-ID"],
        allow_credentials=False,
    )

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError):
        if isinstance(exc, IntegrityError):
            return JSONResponse({"detail": "Database conflict; refresh and retry"}, status_code=409)
        return JSONResponse(
            {"detail": "Database is unavailable or its schema is not ready"}, status_code=503
        )

    @application.exception_handler(StorageError)
    async def storage_error(request: Request, exc: StorageError):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 400 and exc.detail == "Request exceeds the batch upload limit":
            return JSONResponse({"detail": exc.detail}, status_code=413)
        return await http_exception_handler(request, exc)

    register_account_routes(application)
    register_workspace_routes(application)
    register_backup_routes(application)
    register_policy_backup_routes(application)
    register_renewal_list_routes(application)

    @application.get("/health", tags=["health"])
    def health():
        return {"status": "ok"}

    @application.get("/ready", tags=["health"])
    def ready(session: Annotated[Session, Depends(get_health_session)]):
        session.execute(text("SELECT 1 FROM alembic_version"))
        return {"status": "ready"}

    def receive_document_batch(
        request: Request,
        files: list[UploadFile],
        actor: str,
        document_type: str,
        workspace,
    ):
        max_files = 1 if document_type == "xlsx" else settings.max_files
        max_file_bytes = min(settings.max_file_bytes, MAX_XLSX_BYTES) if document_type == "xlsx" else settings.max_file_bytes
        if not files or len(files) > max_files:
            raise HTTPException(422, f"Upload between 1 and {max_files} files" + ("; upload Excel files one at a time" if document_type == "xlsx" else ""))
        if sum(file.size or 0 for file in files) > settings.max_batch_bytes:
            raise HTTPException(413, "Files exceed the batch upload limit")
        results = []
        try:
            for file in files:
                data = file.file.read(max_file_bytes + 1)
                rejection = None
                if len(data) > max_file_bytes:
                    rejection = f"File exceeds the per-file limit of {max_file_bytes} bytes"
                with WorkspaceSession(bind=request.app.state.session_factory.kw["bind"], expire_on_commit=False, workspace_id=workspace.id) as session:
                    results.append(
                        receive_file(
                            session,
                            settings,
                            request.app.state.storage,
                            filename=file.filename or ("unnamed.xlsx" if document_type == "xlsx" else "unnamed.pdf"),
                            data=data,
                            actor=actor,
                            rejection=rejection,
                            actual_size=file.size,
                            document_type=document_type,
                        )
                    )
        finally:
            for file in files:
                file.file.close()
        return {"files": results}

    @application.post("/api/v1/imports", tags=["imports"], summary="Upload NB statements")
    def upload_pdfs(
        request: Request,
        files: Annotated[list[PDFUpload], File(description="Select one or more NB statement PDFs.")],
        actor: UserDep,
        workspace: WorkspaceDep,
    ):
        return receive_document_batch(request, files, actor, "nb_statement", workspace)

    @application.post(
        "/api/v1/commission-imports", tags=["imports"], summary="Upload monthly commission bills",
        description="Extracts Agency Commission - Details only. Review and confirm through the shared import preview/commit endpoints.",
    )
    def upload_commission_pdfs(
        request: Request,
        files: Annotated[list[PDFUpload], File(description="Select one or more monthly commission bill PDFs.")],
        actor: UserDep,
        workspace: WorkspaceDep,
    ):
        return receive_document_batch(request, files, actor, "commission_bill", workspace)

    @application.post("/api/v1/address-imports", tags=["imports"], summary="Upload Policy Lists for address-only updates",
                      description="Accepts the BLISS Policy Statement layout. Only existing active policies can have their address updated, after review and explicit version-checked confirmation. No policy creation or other field updates.")
    def upload_address_pdfs(request: Request,
                            files: Annotated[list[PDFUpload], File(description="Select Policy List PDFs for address updates only.")],
                            actor: UserDep, workspace: WorkspaceDep):
        return receive_document_batch(request, files, actor, "policy_list", workspace)

    @application.post("/api/v1/fpr-imports", tags=["imports"], summary="Upload First Premium Receipts",
                      description="Stages one policy per receipt PDF. Existing-policy confirmation fills only blank requested fields. To create a new policy, link the staged FPR from Add Policy. No existing value is replaced.")
    def upload_fpr_pdfs(request: Request,
                        files: Annotated[list[PDFUpload], File(description="Select single-page First Premium Receipt PDFs.")],
                        actor: UserDep, workspace: WorkspaceDep):
        return receive_document_batch(request, files, actor, "fpr", workspace)

    @application.post("/api/v1/xlsx-imports", tags=["imports"], summary="Upload XLSX Policy Lists for reviewed data import")
    def upload_xlsx(request: Request, files: Annotated[list[UploadFile], File(description="Select XLSX Policy List exports")],
                    actor: UserDep, workspace: WorkspaceDep):
        return receive_document_batch(request, files, actor, "xlsx", workspace)

    @application.get("/api/v1/commission-imports/latest", tags=["imports"])
    def latest_commission_import(session: SessionDep, actor: UserDep):
        latest = session.execute(
            select(Import, UploadedFile)
            .join(UploadedFile, (UploadedFile.id == Import.uploaded_file_id)
                  & (UploadedFile.workspace_id == Import.workspace_id))
            .where(Import.document_type == "commission_bill", Import.status == "committed")
            .order_by(Import.committed_at.desc(), Import.id.desc()).limit(1)
        ).first()
        if latest is None:
            return {"file": None, "committed_at": None, "row_count": 0}
        draft, upload = latest
        return {"file": upload_response(upload, draft.id, draft.status),
                "committed_at": draft.committed_at, "row_count": draft.row_count}

    @application.get("/api/v1/imports", tags=["imports"])
    def list_imports(
        session: SessionDep,
        actor: UserDep,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        rows = session.scalars(
            select(Import).order_by(Import.created_at.desc(), Import.id).offset(offset).limit(limit)
        ).all()
        return {
            "total": session.scalar(select(func.count()).select_from(Import)),
            "items": [
                {
                    "id": row.id,
                    "uploaded_file_id": row.uploaded_file_id,
                    "status": row.status,
                    "row_count": row.row_count,
                    "document_type": row.document_type,
                    "created_at": row.created_at,
                    "committed_at": row.committed_at,
                }
                for row in rows
            ],
        }

    @application.get("/api/v1/imports/{import_id}", tags=["imports"])
    def preview(
        import_id: str,
        session: SessionDep,
        actor: UserDep,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        return import_preview(session, import_id, offset=offset, limit=limit)

    @application.get("/api/v1/imports/{import_id}/save", tags=["imports"], summary="Read background import progress")
    def save_progress(import_id: str, session: SessionDep, actor: UserDep):
        return get_save_job(session, import_id)

    @application.post("/api/v1/imports/{import_id}/save", tags=["imports"], status_code=202,
                      summary="Confirm an import and save it in the background")
    def save_in_background(import_id: str, body: CommitRequest, session: SessionDep, actor: UserDep):
        job = start_save_job(session, import_id, body, actor)
        save_worker.wakeup.set()
        return job

    @application.post(
        "/api/v1/imports/{import_id}/commit",
        tags=["imports"],
        response_model=CommitResult,
        summary="Confirm a reviewed policy import",
    )
    def commit(
        import_id: str,
        body: Annotated[
            CommitRequest,
            Body(
                openapi_examples={
                    "save_new_policies": {
                        "summary": "Save new policies",
                        "description": "Save new rows and leave identical policies unchanged. Updates require actual row IDs from this import's preview.",
                        "value": {"decisions": []},
                    }
                }
            ),
        ],
        session: SessionDep,
        actor: UserDep,
    ):
        return commit_import(session, import_id, body, actor)

    @application.post(
        "/api/v1/imports/{import_id}/discard", tags=["imports"], response_model=DiscardImportResult,
        summary="Discard an entire pending PDF import without changing policies",
        description="Retains the original PDF and extracted rows as history. Discarded imports cannot commit and no longer cause pending-import conflicts. Re-upload the PDF to review it again.",
    )
    def discard(import_id: str, session: SessionDep, actor: UserDep):
        return discard_import(session, import_id, actor)

    @application.get("/api/v1/uploaded-files", tags=["files"])
    def uploaded_files(
        session: SessionDep,
        actor: UserDep,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        search: str = Query("", max_length=200),
        status: Literal["pending", "processed", "committed", "duplicate", "failed", "discarded"] | None = None,
        document_type: Literal["nb_statement", "commission_bill", "policy_list", "fpr", "xlsx"] | None = None,
    ):
        query = select(UploadedFile)
        if search:
            query = query.where(UploadedFile.original_filename.icontains(search, autoescape=True))
        if status is not None:
            query = query.where(UploadedFile.status == status)
        if document_type is not None:
            query = query.where(UploadedFile.document_type == document_type)
        uploads = session.scalars(
            query.order_by(UploadedFile.uploaded_at.desc(), UploadedFile.id)
            .offset(offset)
            .limit(limit)
        ).all()
        items = []
        for upload in uploads:
            draft = session.scalar(
                select(Import)
                .where(Import.uploaded_file_id.in_([upload.id, upload.duplicate_of_id or upload.id]))
                # A re-import can reuse a PDF while owning a fresh review.
                .order_by((Import.uploaded_file_id == upload.id).desc())
                .limit(1)
            )
            items.append(upload_response(upload, draft.id if draft else None, draft.status if draft else None))
        return {
            "total": session.scalar(select(func.count()).select_from(query.subquery())),
            "items": items,
        }

    @application.get("/api/v1/uploaded-files/{file_id}/download", tags=["files"])
    def download(file_id: str, request: Request, session: SessionDep, actor: UserDep):
        lock_file_operations(session)
        upload = session.get(UploadedFile, file_id)
        if not upload or not upload.storage_path:
            raise HTTPException(404, "Stored file not found")
        data = request.app.state.storage.read(upload.storage_path)
        is_xlsx = upload.document_type == "xlsx"
        extension = "xlsx" if is_xlsx else "pdf"
        return Response(
            data,
            media_type=XLSX_MIME if is_xlsx else "application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{upload.id}.{extension}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @application.delete(
        "/api/v1/maintenance/files", tags=["maintenance"], response_model=DeleteAllFilesResult,
        summary="Permanently delete all uploaded PDFs and import records",
        description=(
            "Across all agencies in the authorized workspace. Deletes tracked PDF objects, upload history, "
            "imports and extracted rows. Keeps policies and policy audit snapshots, clearing "
            "their import links. Requires DELETE_ALL_FILES and the unfiltered uploaded-files total. "
            "Storage and PostgreSQL are separate systems: a failed cleanup can remove some PDFs "
            "while retaining database records for an idempotent retry."
        ),
    )
    def clear_files(body: DeleteAllFilesRequest, request: Request, session: SessionDep, actor: UserDep):
        return delete_all_files(session, request.app.state.storage, body)

    @application.delete(
        "/api/v1/maintenance/policies",
        tags=["maintenance"],
        response_model=DeleteAllPoliciesResult,
        summary="Permanently delete every policy, including archived records",
        description=(
            "Workspace maintenance operation, available from the UI Actions menu. Permanently removes "
            "policies and their dependent metadata and change history in one transaction. "
            "Resets this workspace's FC Code counter so new policies start at FC00001. "
            "Uploaded PDFs, upload history, imports, and extracted import rows are retained. "
            "Requires normal bearer authentication, the literal confirmation DELETE_ALL_POLICIES, "
            "and the total from GET /api/v1/policies?include_archived=true&limit=1."
        ),
    )
    def clear_policies(body: DeleteAllPoliciesRequest, session: SessionDep, actor: UserDep):
        return delete_all_policies(session, body)

    @application.get("/api/v1/overview", tags=["policies"],
                     summary="Lightweight policy and upload counts for the workspace cards")
    def overview(session: SessionDep, actor: UserDep,
                 agent_code: str | None = Query(None, max_length=10000),
                 without_agent_code: bool = False):
        return workspace_overview(session, agent_code=agent_code, without_agent_code=without_agent_code)

    @application.get("/api/v1/agent-codes", tags=["policies"])
    def list_agent_codes(session: SessionDep, actor: UserDep):
        # Include archived records so the selector also works with Include archived.
        codes = session.scalars(select(Policy.agent_code).distinct().order_by(Policy.agent_code)).all()
        return {"items": [code for code in codes if code.strip(" \t\r\n")],
                "has_unassigned": any(not code.strip(" \t\r\n") for code in codes)}

    @application.get("/api/v1/payment-modes", tags=["policies"])
    def list_payment_modes(session: SessionDep, actor: UserDep):
        return payment_modes(session, include_archived=True)

    @application.get("/api/v1/family-members", tags=["families"])
    def list_family_members(
        session: SessionDep, actor: UserDep,
        fc_code: str = Query(..., max_length=10000),
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    ):
        return family_members(session, fc_code=fc_code, offset=offset, limit=limit)

    @application.get(
        "/api/v1/due-list", tags=["policies"],
        summary="Policies with FUP dates in an inclusive range of up to three calendar months",
        description="Only Active and Lapsed policies are eligible. Defaults to the current month in Asia/Kolkata. Recognizes day/month/year and ISO dates without rewriting source values. Blank and invalid dates are excluded and counted within the selected agency and other filters. Payment mode matches exact saved text.",
    )
    def list_due_policies(
        session: SessionDep,
        actor: UserDep,
        options: DueOptions,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        return due_list_policies(session, offset=offset, limit=limit, **options)

    @application.get("/api/v1/due-list/payment-modes", tags=["policies"])
    def list_due_payment_modes(
        session: SessionDep, actor: UserDep,
        agent_code: str | None = Query(None, max_length=10000), without_agent_code: bool = False,
        include_archived: bool = False,
    ):
        return payment_modes(session, agent_code=agent_code, without_agent_code=without_agent_code,
                             include_archived=include_archived)

    @application.get(
        "/api/v1/due-list/download", tags=["policies"], response_class=Response,
        summary="Download matching due policies as a PDF in policy or family layout",
        description="Exports only Active and Lapsed policies, using the same dates, agency, payment mode, filters, and sorting as Due List. Exports all matching records independently of pagination. Family layout groups only matching due policies by F Code.",
    )
    def download_due_list(
        session: SessionDep, actor: UserDep, options: DueOptions,
        columns: str | None = Query(None, min_length=1, max_length=500),
        view: Literal["policy", "family"] = "policy",
    ):
        selected = report_columns(columns if columns is not None else FAMILY_COLUMNS if view == "family" else DEFAULT_COLUMNS)
        # Count, FUP selection, and full rows must describe the same snapshot.
        result = due_list_policies(session, offset=0, limit=None, **options)
        session.rollback()  # Release the read snapshot before formatting the document.
        if not result["items"]:
            raise HTTPException(404, "No policies match the selected period and filters")
        content = due_document(result, selected, options, view=view)
        filename = f'PolicyAtlas-Due-List-{result["date_from"]}-to-{result["date_to"]}.pdf'
        return Response(
            content,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"',
                     "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @application.get("/api/v1/due-list/families", tags=["policies"])
    def list_due_families(
        session: SessionDep, actor: UserDep, options: DueOptions,
        offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=200),
    ):
        result = due_list_policies(session, offset=0, limit=None, **options)
        session.rollback()
        groups = due_families(result["items"])
        return {**result, "policy_total": result["total"], "total": len(groups),
                "offset": offset, "limit": limit, "items": groups[offset:offset + limit]}

    @application.get(
        "/api/v1/new-business", tags=["policies"],
        summary="Policies with commencement dates in a selected financial year",
        description="Financial years run from 1 April through 31 March. Defaults to the current financial year in Asia/Kolkata. Uses saved commencement dates, not FUP, upload, or record-creation dates. Blank and invalid commencement dates are excluded and counted within the selected filters.",
    )
    def list_new_business(
        session: SessionDep,
        actor: UserDep,
        year: int | None = Query(None, ge=1, le=9998, description="Financial year starting year: 2025 selects FY 2025–26 (1 April 2025 to 31 March 2026)"),
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        search: str = Query("", max_length=200),
        mode: str | None = None,
        agent_code: str | None = Query(None, max_length=10000),
        without_agent_code: bool = False,
        include_archived: bool = False,
        commission_source: Literal["created", "updated", "any"] | None = None,
        sort_by: Literal["commencement_date", "policy_number", "policy_holder"] = "commencement_date",
        descending: bool = False,
    ):
        return new_business_policies(
            session, year=year, offset=offset, limit=limit, search=search, mode=mode,
            agent_code=agent_code, without_agent_code=without_agent_code,
            include_archived=include_archived, commission_source=commission_source,
            sort_by=sort_by, descending=descending,
        )

    @application.get(
        "/api/v1/policy-lapsation", tags=["policies"],
        summary="Lapsed policies by historical FUP month or that month and earlier",
        description="Returns only policies whose calculated business status is Lapsed. Choose 6–1200 months back, using complete calendar months relative to today in Asia/Kolkata. For November, months_ago=6 selects the May FUP cohort and months_ago=60 selects November five years earlier. include_earlier=true also considers older FUP dates. The strict six-month status cutoff still applies within the target month; Active, Fully paid up, Maturity, Surrender and Death claim are excluded. Blank/invalid FUP dates are excluded and counted. Saved source text is retained.",
    )
    def list_lapsed_policies(
        session: SessionDep, actor: UserDep,
        months_ago: int = Query(6, ge=6, le=1200),
        include_earlier: bool = False,
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
        search: str = Query("", max_length=200), mode: str | None = None,
        agent_code: str | None = Query(None, max_length=10000), without_agent_code: bool = False,
        include_archived: bool = False,
        commission_source: Literal["created", "updated", "any"] | None = None,
        sort_by: Literal["fup_date", "policy_number", "policy_holder"] = "fup_date",
        descending: bool = False,
    ):
        return lapsation_policies(
            session, months_ago=months_ago, include_earlier=include_earlier,
            offset=offset, limit=limit, search=search, mode=mode,
            agent_code=agent_code, without_agent_code=without_agent_code,
            include_archived=include_archived, commission_source=commission_source,
            sort_by=sort_by, descending=descending,
        )

    @application.get("/api/v1/policy-lapsation/payment-modes", tags=["policies"])
    def list_lapsation_payment_modes(
        session: SessionDep, actor: UserDep,
        agent_code: str | None = Query(None, max_length=10000), without_agent_code: bool = False,
        include_archived: bool = False,
    ):
        return payment_modes(session, agent_code=agent_code, without_agent_code=without_agent_code,
                             include_archived=include_archived)

    @application.get("/api/v1/policies", tags=["policies"])
    def list_policies(
        session: SessionDep,
        actor: UserDep,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        search: str = Query("", max_length=200),
        mode: str | None = None,
        fup_date: str | None = None,
        unavailable_fup: bool = False,
        agent_code: str | None = Query(None, max_length=10000),
        without_agent_code: bool = False,
        include_archived: bool = False,
        commission_source: Literal["created", "updated", "any"] | None = None,
        sort_by: Literal["policy_number", "policy_holder"] = "policy_number",
        descending: bool = False,
        count_active: bool = Query(False, description="Include unarchived Active-status and current-month due counts before pagination"),
        include_late_fees: bool = False,
    ):
        query = select(Policy, PolicyMetadata).join(PolicyMetadata)
        query = query.where(agency_predicate(agent_code, without_agent_code))
        if not include_archived:
            query = query.where(PolicyMetadata.deleted_at.is_(None))
        if commission_source == "created":
            query = query.where(PolicyMetadata.created_from_commission_bill == "yes")
        elif commission_source == "updated":
            query = query.where(PolicyMetadata.updated_from_commission_bill == "yes")
        elif commission_source == "any":
            query = query.where(
                (PolicyMetadata.created_from_commission_bill == "yes")
                | (PolicyMetadata.updated_from_commission_bill == "yes")
            )
        if search:
            query = query.where(register_search(session, search))
        if mode is not None:
            query = query.where(Policy.mode == mode)
        if fup_date is not None:
            query = query.where(Policy.fup_date == fup_date)
        if unavailable_fup:
            dates = session.execute(query.with_only_columns(Policy.policy_number, Policy.fup_date))
            unavailable_numbers = [number for number, value in dates if parse_policy_date(value) is None]
            query = query.where(Policy.policy_number.in_(unavailable_numbers))
        active_counts = {}
        if count_active:
            today = policy_status.current_date()
            session.info["policy_status_date"] = today
            candidates = session.execute(
                query.with_only_columns(
                    Policy.commencement_date, Policy.term, Policy.ppt, Policy.fup_date,
                    PolicyMetadata.manual_status,
                ).where(PolicyMetadata.deleted_at.is_(None)).execution_options(yield_per=1000)
            ).mappings()
            active_counts = {"active_total": 0, "due_this_month": 0}
            for row in candidates:
                status = policy_status.calculate_status(row, row["manual_status"], today=today)["status"]
                active_counts["active_total"] += status == "active"
                fup = parse_policy_date(row["fup_date"])
                if status in {"active", "lapsed"} and fup and (fup.year, fup.month) == (today.year, today.month):
                    active_counts["due_this_month"] += 1
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        column = getattr(Policy, sort_by)
        rows = session.execute(
            query.order_by(column.desc() if descending else column.asc(), Policy.policy_number)
            .offset(offset)
            .limit(limit)
        ).all()
        items = attach_family_heads(session, [policy_response(policy, metadata) for policy, metadata in rows])
        if include_late_fees:
            attach_late_fee_estimates(items, today=policy_status.current_date())
        return {
            **active_counts,
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": items,
        }

    @application.get(
        "/api/v1/families", tags=["families"],
        summary="Search policy fields and show all policies in each matching family",
        description=(
            "Searches all 21 policy fields with literal, case-insensitive substring matching. "
            "Returns every visible policy sharing a matching row's exact nonblank F Code. "
            "Blank-code policies are separate groups. Mobile search also ignores spaces, "
            "hyphens and brackets. Pagination counts families, not individual policies."
        ),
    )
    def list_families(
        session: SessionDep,
        actor: UserDep,
        search: str = Query("", max_length=200),
        include_archived: bool = False,
        offset: int = Query(0, ge=0),
        limit: int = Query(10, ge=1, le=50),
        agent_code: str | None = Query(None, max_length=10000),
        without_agent_code: bool = False,
        include_late_fees: bool = False,
    ):
        result = family_search(
            session, search=search, include_archived=include_archived, offset=offset, limit=limit,
            agent_code=agent_code, without_agent_code=without_agent_code,
        )
        if include_late_fees:
            policies = [policy for family in result["items"] for policy in family["policies"]]
            attach_late_fee_estimates(policies, today=policy_status.current_date())
            for family in result["items"]:
                family["late_fee_summary"] = late_fee_summary(family["policies"])
        return result

    @application.get("/api/v1/family-heads/candidates", tags=["families"])
    def family_head_candidates(
        session: SessionDep, actor: UserDep,
        search: str = Query("", max_length=200),
        name: str = Query("", max_length=200),
        policy_number: str = Query("", max_length=100),
        fc_code: str = Query("", max_length=200),
        offset: int = Query(0, ge=0), limit: int = Query(10, ge=1, le=50),
    ):
        return family_search(session, search=search, include_archived=False, offset=offset, limit=limit,
                             name=name, policy_number=policy_number, fc_code=fc_code, head_candidates=True)

    @application.post("/api/v1/family-heads", tags=["families"])
    def save_family_head(body: ChooseFamilyHeadRequest, session: SessionDep, actor: UserDep):
        return choose_family_head(session, body, actor)

    @application.get("/api/v1/fcode-transfers/candidates", tags=["families"])
    def fcode_candidates(
        session: SessionDep, actor: UserDep,
        name: str = Query("", max_length=200),
        policy_number: str = Query("", max_length=100),
        f_code: str | None = Query(None, max_length=10000),
        without_fcode: bool = False,
        offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
    ):
        return transfer_candidates(session, name=name, policy_number=policy_number,
            f_code=f_code, without_fcode=without_fcode, offset=offset, limit=limit)

    @application.post(
        "/api/v1/fcode-transfers", tags=["families"], response_model=FCodeTransferResult, deprecated=True,
        summary="Edit imported source F Codes (legacy)",
        description="Changes only the imported source F Code. Family membership uses FC Code; use /fc-code-transfers to move families. Version checks and audit history apply atomically.",
    )
    def transfer_family(body: FCodeTransferRequest, session: SessionDep, actor: UserDep):
        return transfer_fcode(session, body, actor)

    @application.get("/api/v1/fc-code-transfers/candidates", tags=["families"])
    def fc_code_candidates(
        session: SessionDep, actor: UserDep,
        search: str = Query("", max_length=200),
        name: str = Query("", max_length=200),
        policy_number: str = Query("", max_length=100),
        fc_code: str | None = Query(None, max_length=10000),
        offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
    ):
        return fc_transfer_candidates(session, name=name, policy_number=policy_number,
            fc_code=fc_code, offset=offset, limit=limit, search=search)

    @application.post(
        "/api/v1/fc-code-transfers", tags=["families"], response_model=FCCodeTransferResult,
        summary="Transfer selected policies to an existing or new FC Code",
        description="Changes only FC Code, with policy audit history and version checks. All selected policies must be active. An optional destination policy validates an existing family selection. The transfer is atomic.",
    )
    def transfer_fc_family(body: FCCodeTransferRequest, session: SessionDep, actor: UserDep):
        return transfer_fc_code(session, body, actor)

    @application.post("/api/v1/late-fees/calculate", tags=["policies"],
                      summary="Estimate late fees without changing policy records")
    def late_fee_calculation(body: LateFeeRequest, actor: UserDep):
        try:
            return calculate_late_fees(**body.model_dump())
        except (ValueError, OverflowError) as exc:
            raise HTTPException(422, str(exc)) from None

    @application.get("/api/v1/policy-deposits/candidates", tags=["policies"])
    def policy_deposit_candidates(
        session: SessionDep, actor: UserDep,
        policy_number: str = Query("", max_length=100),
        limit: int = Query(20, ge=1, le=50),
    ):
        return deposit_candidates(session, policy_number=policy_number, limit=limit)

    @application.get("/api/v1/policy-deposits/{policy_number}/preview", tags=["policies"])
    def review_policy_deposit(
        policy_number: str, session: SessionDep, actor: UserDep,
        installments: int = Query(1, ge=1, le=120000),
    ):
        return preview_deposit(session, policy_number, installments)

    @application.post("/api/v1/policy-deposits/{policy_number}", tags=["policies"])
    def save_policy_deposit(
        policy_number: str, body: PolicyDepositRequest, session: SessionDep, actor: UserDep,
    ):
        return mark_policy_paid(session, policy_number, body, actor)

    @application.post("/api/v1/policies", status_code=201, tags=["policies"])
    def create_policy(body: PolicyCreate, session: SessionDep, actor: UserDep):
        fpr = prepare_fpr_create(session, str(body.fpr_import_id), body.policy_number) if body.fpr_import_id else None
        lock_policy(session, body.policy_number)
        if session.scalar(select(Policy).where(Policy.policy_number == body.policy_number)):
            raise HTTPException(409, "Policy number already exists, possibly archived")
        policy = Policy(**body.model_dump(exclude={"manual_status", "fpr_import_id", "fc_code"}))
        if body.fc_code is not None and session.scalar(select(PolicyMetadata.policy_number).where(
                PolicyMetadata.fc_code == body.fc_code, PolicyMetadata.deleted_at.is_(None)).limit(1)) is None:
            raise HTTPException(422, "Choose an existing active FC Code or leave it blank for a new family")
        metadata = PolicyMetadata(policy_number=body.policy_number, manual_status=body.manual_status,
                                  last_import_id=fpr.id if fpr else None, **({"fc_code": body.fc_code} if body.fc_code else {}))
        session.add(policy)
        session.flush()
        session.add(metadata)
        session.flush()
        snapshot = policy_values(policy)
        if body.manual_status is not None:
            snapshot["manual_status"] = body.manual_status
        audit(session, body.policy_number, "fpr_create" if fpr else "create", actor, None, snapshot, fpr.id if fpr else None)
        if fpr:
            finish_fpr_create(session, fpr, actor)
        session.commit()
        return policy_response(policy, metadata)

    @application.get("/api/v1/policies/{policy_number}", tags=["policies"])
    def read_policy(
        policy_number: str, session: SessionDep, actor: UserDep, include_archived: bool = False
    ):
        return policy_response(
            *get_policy(session, policy_number, include_archived=include_archived)
        )

    @application.patch("/api/v1/policies/{policy_number}", tags=["policies"])
    def patch_policy(policy_number: str, body: PolicyPatch, session: SessionDep, actor: UserDep):
        ensure_mutable_fields(body.values)
        lock_policy(session, policy_number)
        policy, metadata = get_policy(session, policy_number)
        if metadata.version != body.expected_version:
            raise HTTPException(
                409,
                {
                    "message": "Policy has changed; refresh before saving",
                    "current_version": metadata.version,
                },
            )
        before = policy_values(policy)
        previous_status = metadata.manual_status
        for key, value in body.values.items():
            setattr(policy, key, value)
        if "manual_status" in body.model_fields_set:
            metadata.manual_status = body.manual_status
        status_changed = previous_status != metadata.manual_status
        after = policy_values(policy)
        if after != before or status_changed:
            metadata.version += 1
            metadata.updated_at = now()
            action = "update"
            if status_changed:
                if after == before:
                    action = "update_status"
                before = {**before, "manual_status": previous_status}
                after = {**after, "manual_status": metadata.manual_status}
            audit(session, policy_number, action, actor, before, after)
        session.commit()
        return policy_response(policy, metadata)

    @application.delete("/api/v1/policies/{policy_number}", tags=["policies"])
    def archive_policy(
        policy_number: str,
        session: SessionDep,
        actor: UserDep,
        expected_version: int = Query(..., ge=1),
    ):
        lock_policy(session, policy_number)
        policy, metadata = get_policy(session, policy_number, include_archived=True)
        if metadata.version != expected_version:
            raise HTTPException(409, "Policy has changed; refresh before archiving")
        if metadata.deleted_at is None:
            metadata.deleted_at = metadata.updated_at = now()
            metadata.version += 1
            audit(
                session,
                policy_number,
                "archive",
                actor,
                policy_values(policy),
                policy_values(policy),
            )
        session.commit()
        return policy_response(policy, metadata)

    @application.post("/api/v1/policies/{policy_number}/restore", tags=["policies"])
    def restore_policy(
        policy_number: str, body: VersionRequest, session: SessionDep, actor: UserDep
    ):
        lock_policy(session, policy_number)
        policy, metadata = get_policy(session, policy_number, include_archived=True)
        if metadata.version != body.expected_version:
            raise HTTPException(409, "Policy has changed; refresh before restoring")
        if metadata.deleted_at is not None:
            metadata.deleted_at = None
            metadata.updated_at = now()
            metadata.version += 1
            audit(
                session,
                policy_number,
                "restore",
                actor,
                policy_values(policy),
                policy_values(policy),
            )
        session.commit()
        return policy_response(policy, metadata)

    @application.get("/api/v1/policies/{policy_number}/history", tags=["policies"])
    def history(
        policy_number: str,
        session: SessionDep,
        actor: UserDep,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ):
        get_policy(session, policy_number, include_archived=True)
        changes = session.execute(
            select(PolicyChange, Import.document_type, UploadedFile.original_filename)
            .outerjoin(Import, PolicyChange.import_id == Import.id)
            .outerjoin(UploadedFile, Import.uploaded_file_id == UploadedFile.id)
            .where(PolicyChange.policy_number == policy_number)
            .order_by(PolicyChange.changed_at.desc(), PolicyChange.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": change.id,
                    "action": change.action,
                    "changed_at": change.changed_at,
                    "changed_by": change.changed_by,
                    "import_id": change.import_id,
                    "source_document_type": document_type,
                    "source_filename": filename,
                    "before": change.before,
                    "after": change.after,
                }
                for change, document_type, filename in changes
            ]
        }

    @application.middleware("http")
    async def private_response_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return application
