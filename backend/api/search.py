from __future__ import annotations

import csv
import io
import re

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from backend.core.database import db_session
from backend.models.schemas import SearchResponse
from backend.services.search_engine import search_pages

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("", response_model=SearchResponse)
def search_documents(
    q: str = Query(default=""),
    project_id: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    doc_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> SearchResponse:
    with db_session() as conn:
        return search_pages(
            conn,
            query=q,
            project_id=project_id or None,
            batch_id=batch_id or None,
            doc_type=doc_type or None,
            status=status or None,
            limit=limit,
            offset=offset,
        )


@router.get("/export")
def export_search_csv(
    q: str = Query(default=""),
    project_id: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    doc_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
):
    with db_session() as conn:
        res = search_pages(
            conn,
            query=q,
            project_id=project_id or None,
            batch_id=batch_id or None,
            doc_type=doc_type or None,
            status=status or None,
            limit=1000,
            offset=0,
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Match Score",
            "Sequence Code",
            "Document",
            "Page",
            "Total Pages",
            "Document Type",
            "Project",
            "Batch",
            "Matched Entities",
            "Snippet",
        ]
    )
    for item in res.results:
        plain_snippet = re.sub(r"</?mark[^>]*>", "", item.snippet)
        writer.writerow(
            [
                f"{item.match_score}%",
                item.sequence_code,
                item.original_filename,
                item.page_number,
                item.total_pages,
                item.doc_type,
                item.project_name,
                item.batch_name,
                "; ".join(item.matched_entities),
                plain_snippet,
            ]
        )

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="paperseek_search_results.csv"'},
    )
