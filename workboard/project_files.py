"""Local originals shared by a project within a legal work area."""

import json
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field

from .store import LEDGER_RECORDS_ONLY, StoreError, _folder


Identifier = Annotated[int, Field(gt=0, le=2**63 - 1)]


def _project_folders(db, project_id, kind):
    rows = db.execute(f"""
        SELECT records.*, 1 AS dedicated FROM project_file_roots AS root
        JOIN records ON records.id=root.record_id WHERE root.project_id=:id AND root.kind=:kind
        UNION ALL
        SELECT records.*, 0 AS dedicated FROM project_record_links AS link
        JOIN records ON records.id=link.record_id WHERE link.project_id=:id AND records.kind=:kind
            AND {LEDGER_RECORDS_ONLY}
        ORDER BY dedicated DESC, id
    """, {"id": project_id, "kind": kind}).fetchall()
    # Keep the single-folder collection convention. A case may be closed or moved
    # independently, so litigation imports always use the project-owned folder.
    primary_id = rows[0]["id"] if rows and (rows[0]["dedicated"] or (kind == "collection" and len(rows) == 1)) else None
    return primary_id, rows


def _main_folder_data(project, kind):
    data = dict(kind=kind, date="", contract_type=None, company=project["company"],
                title=project["title"], amount=None, sales="",
                contract_number=project["project_number"], subject=project["subject"])
    try:
        _folder(data)
    except StoreError:
        # Projects accept titles and company names longer than a portable directory name.
        data.update(company="", title=f"项目{project['id']}", contract_number="", subject="")
    return data


def project_files_router(store, kind):
    router = APIRouter(prefix=f"/api/projects/{{project_id}}/{kind}-files")

    @router.get("")
    def files(project_id: Identifier):
        with store._session() as db:
            store._project_row(db, project_id)
            root = store._root(db)
            if root is None:
                return {"primary_record_id": None, "folders": []}
            store._settle(db)
            primary_id, rows = _project_folders(db, project_id, kind)
            folders = []
            for row in rows:
                record_id = row["id"]
                store._scan(db, row, root)
                view = store._file_view(db, store._row(db, record_id, file_access=True), root)
                folders.append({"record_id": record_id, "path": view["path"], "available": view["available"],
                                "issue": view["issue"], "files": view["files"]})
            return {"primary_record_id": primary_id, "folders": folders}

    @router.post("/primary")
    def prepare_primary(project_id: Identifier):
        with store._session() as db:
            project = store._project_row(db, project_id)
            root = store._required_root(db)
            store._settle(db)
            primary_id, _ = _project_folders(db, project_id, kind)
            if primary_id is not None:
                return {"record_id": primary_id}

            token = f"{kind}-root:{project_id}"
            pending = db.execute("SELECT details FROM pending WHERE token=?", (token,)).fetchone()
            if pending:
                op = json.loads(pending["details"])
                store._retry_create(db, root, token, op, allow_suffix=True)
            else:
                op = store._stage_create(db, root, token, _main_folder_data(project, kind), "{}", allow_suffix=True,
                                         file_project_id=project_id)
            return {"record_id": store._finish(db, token, op, True)}

    return router
