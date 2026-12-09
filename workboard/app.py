"""HTTP interface for the local legal workbench."""

import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import desktop
from .accounts import work_accounts_router
from .backup import BackupError, BackupManager
from .contract_versions import contract_versions_router
from .finance import finance_router
from .imports import import_file, import_folder
from .project_files import project_files_router
from .projects import StageIdentifier, projects_router
from .quick_notes import QuickNotes
from .registry import Registry, registry_router
from .registry_files import registry_files_router
from .store import MATTER_KINDS, Store, StoreError
from .tianyan import tianyan_router
from .todos import Todos

Kind = Literal["contract", "archive", "collection", "litigation"]
Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]
BodyIdentifier = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
PROJECT_API_VERSION = 1


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordForm(Form):
    kind: Kind
    date: str | None = None
    contract_number: str | None = None
    parent_contract_id: BodyIdentifier | None = None
    case_number: str | None = None
    subject: str | None = ""
    contract_type: str | None = None
    company: str | None = None
    title: str | None = None
    amount: str | None = None
    sales: str | None = None
    progress: str | None = None
    priority: str | None = None
    sales_name: str = ""
    sales_contact: str = ""
    client_name: str = ""
    client_contact: str = ""
    court_name: str = ""
    court_contact_name: str = ""
    court_contact: str = ""
    hearing_date: str | None = None


class EventForm(Form):
    event_date: str
    note: str = ""
    payment: str | None = None
    promise_date: str | None = None
    category: str = Field(default="", max_length=100)
    appointment_date: str | None = None
    file_ids: list[BodyIdentifier] = Field(default_factory=list)
    stage_id: StageIdentifier | None = None


class AddEventForm(EventForm):
    request_id: str = Field(min_length=1, max_length=128)
    add_to_todos: StrictBool = False


class CreateForm(RecordForm):
    request_id: str = Field(min_length=1, max_length=128)
    allow_suffix: bool = False
    source_contract_id: BodyIdentifier | None = None
    project_id: BodyIdentifier | None = None
    sync_project_fields: set[Literal["title", "subject", "company", "amount", "sales"]] = Field(default_factory=set)
    # Preserve idempotency when a pre-upgrade client retries an earlier creation request.
    milestone_id: BodyIdentifier | None = None


class PreviewForm(RecordForm):
    record_id: int | None = None
    project_id: BodyIdentifier | None = None
    source_contract_id: BodyIdentifier | None = None
    draft_project: StrictBool = False
    allow_suffix: bool = False


class SettingsForm(Form):
    workspace: str | None = None
    backup_dir: str | None = None
    backup_time: str | None = None
    backup_keep: int | None = Field(default=None, ge=1)


class NavigationForm(Form):
    navigation_order: list[str]


class SubjectForm(Form):
    name: str


class TodoForm(Form):
    title: str
    note: str = ""
    due_date: str | None = None
    done: StrictBool = False
    record_id: BodyIdentifier | None = None
    project_id: BodyIdentifier | None = None
    parent_id: BodyIdentifier | None = None
    request_id: str = Field(min_length=1, max_length=128)


class TodoPatch(Form):
    title: str | None = None
    note: str | None = None
    due_date: str | None = None
    done: StrictBool | None = None
    record_id: BodyIdentifier | None = None
    project_id: BodyIdentifier | None = None


class QuickNoteEdit(Form):
    event_date: str
    note: str = Field(min_length=1, max_length=10000)
    stage_id: StageIdentifier | None = None


class QuickNoteForm(QuickNoteEdit):
    record_id: BodyIdentifier
    request_id: str = Field(min_length=1, max_length=128)


class OpenForm(Form):
    file_id: int | None = None


class RelocateForm(Form):
    path: str


class RefreshForm(Form):
    kind: Kind


class RestoreForm(Form):
    archive: str
    destination: str


def create_app(state_dir: Path, *, schedule: bool = True, assets: Path | None = None) -> FastAPI:
    state_dir = state_dir.resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    store = Store(state_dir / "workboard.sqlite3")
    todos = Todos(store)
    quick_notes = QuickNotes(store)
    backups = BackupManager(store, state_dir)
    token = secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if schedule:
            backups.start()
        try:
            yield
        finally:
            if schedule:
                backups.stop()

    app = FastAPI(title="法务工作台", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)

    @app.middleware("http")
    async def local_browser(request: Request, call_next):
        host = request.headers.get("host", "").lower()
        if host.split(":", 1)[0] not in {"localhost", "127.0.0.1"}:
            return JSONResponse({"detail": "请通过本机地址访问工作台。"}, status_code=403)
        if request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if ((origin and origin != f"{request.url.scheme}://{host}") or
                    request.headers.get("sec-fetch-site") == "cross-site"):
                return JSONResponse({"detail": "来源无效，请从本机工作台操作。"}, status_code=403)
            if request.method not in {"GET", "HEAD"} and not secrets.compare_digest(
                request.headers.get("x-workboard-token", "").encode(), token.encode()
            ):
                return JSONResponse({"detail": "会话已失效，请刷新页面后重试。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path in {"/", "/index.html"}:
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(StoreError)
    @app.exception_handler(BackupError)
    @app.exception_handler(desktop.DesktopError)
    def expected_error(_request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, status_code=getattr(exc, "status", 400))

    @app.exception_handler(OSError)
    def disk_error(_request: Request, exc: OSError):
        logging.getLogger(__name__).warning("本机文件操作失败: %s", exc)
        return JSONResponse({"detail": f"文件操作失败，请检查路径、权限与磁盘空间：{exc}"},
                            status_code=400)

    @app.get("/api/settings")
    def settings():
        return {"project_api_version": PROJECT_API_VERSION, "workspace": store.workspace(),
                "subjects": store.subjects(), "navigation_order": store.navigation_order(),
                "contract_types": store.contract_types(), **backups.settings(), "token": token}

    @app.put("/api/settings/navigation")
    def save_navigation(data: NavigationForm):
        return {"navigation_order": store.set_navigation_order(data.navigation_order)}

    @app.post("/api/settings/subjects")
    def add_subject(data: SubjectForm):
        store.add_subject(data.name)
        return settings()

    @app.put("/api/settings")
    def save_settings(data: SettingsForm):
        options = data.model_dump(exclude_none=True)
        workspace = options.pop("workspace", None)
        if workspace is not None:
            store.set_workspace(workspace)
        if options:
            backups.configure(options)
        return settings()

    @app.post("/api/preview")
    def preview(data: PreviewForm):
        has_context = data.draft_project or data.project_id or data.source_contract_id or data.record_id
        if not has_context and data.date is None:
            raise StoreError("请填写登记日期。", 422)
        payload = data.model_dump(
            exclude={"record_id", "allow_suffix", "project_id", "source_contract_id", "draft_project"},
            exclude_unset=True)
        return store.preview(payload, record_id=data.record_id, allow_suffix=data.allow_suffix,
                             project_id=data.project_id, source_contract_id=data.source_contract_id,
                             draft_project=data.draft_project)

    @app.get("/api/quick-notes")
    def list_quick_notes(page: Annotated[int, Field(ge=1)] = 1, record_id: Identifier | None = None):
        return quick_notes.list(page, record_id)

    @app.post("/api/quick-notes")
    def create_quick_note(data: QuickNoteForm):
        return quick_notes.create(data.record_id, data.event_date, data.note, data.request_id, stage_id=data.stage_id)

    @app.put("/api/quick-notes/{note_id}")
    def update_quick_note(note_id: Identifier, data: QuickNoteEdit):
        return quick_notes.update(note_id, data.event_date, data.note, stage_id=data.stage_id)

    @app.delete("/api/quick-notes/{note_id}")
    def remove_quick_note(note_id: Identifier):
        return quick_notes.delete(note_id)

    @app.get("/api/todos")
    def list_todos(q: str = "", status: Literal["open", "done"] | None = None,
                   kind: Kind | None = None, record_id: Identifier | None = None,
                   project_id: Identifier | None = None):
        return todos.list(q, status, kind, record_id, project_id)

    @app.post("/api/todos")
    def create_todo(data: TodoForm):
        return todos.create(data.model_dump(exclude={"request_id", "parent_id"}), data.request_id, data.parent_id)

    @app.get("/api/todos/projects")
    def todo_projects(kind: Kind, q: str = "", subject: str = "", no_subject: bool = False,
                      page: Annotated[int, Field(ge=1)] = 1):
        return todos.projects(kind, q, subject, no_subject, page)

    @app.get("/api/todos/{todo_id}")
    def get_todo(todo_id: Identifier):
        return todos.get(todo_id)

    @app.patch("/api/todos/{todo_id}")
    def update_todo(todo_id: Identifier, data: TodoPatch):
        return todos.update(todo_id, data.model_dump(exclude_unset=True))

    @app.delete("/api/todos/{todo_id}")
    def remove_todo(todo_id: Identifier):
        return todos.delete(todo_id)

    @app.get("/api/records")
    def records(kind: Kind, request: Request):
        return store.list(kind, dict(request.query_params))

    @app.post("/api/records")
    def create(data: CreateForm):
        if data.project_id is None and data.source_contract_id is None and data.date is None:
            raise StoreError("请填写登记日期。", 422)
        payload = data.model_dump(
            exclude={"request_id", "allow_suffix", "source_contract_id", "project_id", "sync_project_fields", "milestone_id"},
            exclude_unset=True)
        return store.create(payload, data.request_id, data.allow_suffix, source_contract_id=data.source_contract_id,
                            project_id=data.project_id, legacy_milestone_id=data.milestone_id,
                            sync_project_fields=data.sync_project_fields)

    @app.get("/api/records/{record_id}")
    def detail(record_id: int):
        return store.get(record_id, refresh=True)

    @app.put("/api/records/{record_id}")
    def update(record_id: int, data: RecordForm):
        return store.update(record_id, data.model_dump(exclude_unset=True))

    @app.delete("/api/records/{record_id}")
    def remove(record_id: int):
        store.delete(record_id)
        return {"deleted": True}

    @app.get("/api/records/{contract_id}/archives")
    def contract_archives(contract_id: Identifier):
        return store.linked_archives(contract_id)

    @app.put("/api/records/{contract_id}/archives/{archive_id}")
    def link_archive(contract_id: Identifier, archive_id: Identifier):
        return store.set_archive_link(contract_id, archive_id, True)

    @app.delete("/api/records/{contract_id}/archives/{archive_id}")
    def unlink_archive(contract_id: Identifier, archive_id: Identifier):
        return store.set_archive_link(contract_id, archive_id, False)

    @app.post("/api/records/{record_id}/files")
    async def receive_file(record_id: int, request: Request):
        return await import_file(
            store, record_id, request.headers.get("x-workboard-filename"), request.stream(),
            content_type=request.headers.get("content-type"),
        )

    @app.post("/api/records/{record_id}/folders")
    async def receive_folder(record_id: int, request: Request):
        return await import_folder(
            store, record_id, request.headers.get("x-workboard-filename"),
            request.headers.get("x-workboard-manifest-size"), request.stream(),
            content_type=request.headers.get("content-type"),
        )

    @app.post("/api/records/{record_id}/events")
    def add_event(record_id: int, data: AddEventForm):
        return store.add_event(record_id, data.model_dump(exclude={"request_id"}), data.request_id)

    @app.put("/api/records/{record_id}/events/{event_id}")
    def update_event(record_id: int, event_id: int, data: EventForm):
        return store.update_event(record_id, event_id, data.model_dump(exclude_unset=True))

    @app.delete("/api/records/{record_id}/events/{event_id}")
    def delete_event(record_id: int, event_id: int):
        return store.delete_event(record_id, event_id)

    @app.post("/api/records/{record_id}/open")
    def open_record(record_id: int, data: OpenForm):
        desktop.open_native(store.open_path(record_id, data.file_id))
        return {"opened": True}

    @app.post("/api/records/{record_id}/relocate")
    def relocate(record_id: int, data: RelocateForm):
        return store.relocate(record_id, data.path)

    @app.post("/api/refresh")
    def refresh(data: RefreshForm):
        return store.refresh(data.kind)

    @app.post("/api/pick-directory")
    def choose_directory():
        return {"path": desktop.pick_directory()}

    @app.post("/api/backup")
    def backup():
        return backups.run()

    @app.post("/api/restore")
    def restore(data: RestoreForm):
        return backups.restore(data.archive, data.destination)

    app.include_router(work_accounts_router(store))
    app.include_router(contract_versions_router(store))
    app.include_router(projects_router(store))
    for kind in MATTER_KINDS:
        app.include_router(project_files_router(store, kind))
    app.include_router(finance_router(store))
    app.include_router(registry_router(Registry(store)))
    app.include_router(registry_files_router(store))
    app.include_router(tianyan_router())

    if assets is None:
        assets = Path(__file__).resolve().parents[1] / "web" / "dist"
    if assets.is_dir():
        app.mount("/", StaticFiles(directory=assets, html=True), name="interface")
    return app
