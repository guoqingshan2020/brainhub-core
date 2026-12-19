"""Same-snapshot, same-scope ruled-table context; fail closed on missing cells."""

import json


def attach_table_context(chunks, structure, scope):
    regions = {
        r.get("id"): r
        for r in (structure or {}).get("layout", {}).get("regions", [])
        if r.get("kind") == "table"
    }
    remaining = 2600
    for chunk in chunks:
        rid = chunk["locator"].get("table_region_id")
        if not rid:
            continue
        context = {"region_id": rid, "status": "unavailable", "reason": "REGION_NOT_FOUND"}
        region = regions.get(rid)
        if region:
            peers = [p for p in scope if p["locator"].get("table_region_id") == rid]
            rows = region.get("rows", [])
            evidence = []
            complete = bool(rows) and sum(len(r) for r in rows) <= 100
            for row in rows if complete else []:
                for cell in row:
                    if not cell:
                        continue
                    peer = next((p for p in peers if cell in p["content"]), None)
                    if not peer:
                        complete = False
                        break
                    evidence.append(
                        {
                            "chunk_id": str(peer["id"]),
                            "quote": cell,
                            "locator": {"table_region_id": rid, "page_start": region["page"]},
                        }
                    )
                if not complete:
                    break
            context.update(reason="CELLS_OUTSIDE_SCOPE_OR_UNRESOLVED")
            if complete and evidence:
                candidate = {
                    "region_id": rid,
                    "status": "unverified",
                    "rows": rows,
                    "evidence": evidence,
                    "cross_page_headers": "not-established",
                }
                size = len(json.dumps(candidate, ensure_ascii=False))
                if size <= remaining:
                    context = candidate
                    remaining -= size
                else:
                    context["reason"] = "TABLE_CONTEXT_BUDGET"
        chunk["table_context"] = context


def load_table_context(c, chunks, document, start, end):
    if not any(p["locator"].get("table_region_id") for p in chunks):
        return
    # Range is pinned by the task, not by user-supplied region IDs.
    peers = c.execute(
        "SELECT id,content,locator FROM brainhub.parsed_chunks WHERE workspace_id=%s AND document_id=%s AND ordinal>=%s AND ordinal<%s AND locator->>'table_region_id'=ANY(%s) ORDER BY ordinal LIMIT 201",
        (
            document["workspace_id"],
            document["id"],
            start,
            end,
            list(
                {
                    p["locator"]["table_region_id"]
                    for p in chunks
                    if p["locator"].get("table_region_id")
                }
            ),
        ),
    ).fetchall()
    attach_table_context(chunks, document["structure"], peers if len(peers) <= 200 else [])
    if len(peers) > 200:
        for chunk in chunks:
            if "table_context" in chunk:
                chunk["table_context"] = {"status": "unavailable", "reason": "TABLE_SCOPE_LIMIT"}
