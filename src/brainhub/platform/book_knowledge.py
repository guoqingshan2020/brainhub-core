"""Private knowledge units, human merge revisions and honest book coverage."""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from uuid import uuid4

from psycopg.types.json import Jsonb

from brainhub.platform.book_workbench import BookWorkbenchService, effective_structure
from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found


def unit_key(task, position, index):
    return f"{task}:{position}:{index}"


def semantic_pairs(units, vectors, threshold=0.85):
    if len(vectors) != len(units):
        raise ValueError("embedding cardinality")
    dimensions = {len(v) for v in vectors}
    if len(dimensions) > 1 or (vectors and not 8 <= len(vectors[0]) <= 4096):
        raise ValueError("embedding dimensions")
    normal = []
    for vector in vectors:
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in vector):
            raise ValueError("embedding values")
        norm = math.sqrt(sum(x * x for x in vector))
        if not norm or not math.isfinite(norm):
            raise ValueError("zero vector")
        normal.append([x / norm for x in vector])
    pairs = []
    for i, a in enumerate(units):
        for j in range(i + 1, len(units)):
            b = units[j]
            if a["kind"] != b["kind"]:
                continue
            score = sum(x * y for x, y in zip(normal[i], normal[j]))
            if score >= threshold:
                pairs.append(
                    {
                        "left": a["id"],
                        "right": b["id"],
                        "names": [a["name"], b["name"]],
                        "similarity": round(score, 4),
                    }
                )
    return sorted(pairs, key=lambda p: -p["similarity"])[:100]


class BookKnowledgeService(BookWorkbenchService):
    def _state(self, c, actor, wid, bid, document_id, version, lock=False):
        self._ensure_workspace(c, actor, wid)
        if lock:
            c.execute("SELECT brainhub.lock_accessible_workspace(%s)", (wid,))
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,34))", (str(bid),))
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,22))", (str(document_id),))
        doc = c.execute(
            "SELECT id,workspace_id,structure FROM brainhub.parsed_documents WHERE workspace_id=%s AND book_id=%s AND id=%s",
            (wid, bid, document_id),
        ).fetchone()
        if not doc:
            raise not_found()
        current, sections = effective_structure(c, doc)
        if not version or current != version:
            raise PlatformError(409, "STRUCTURE_CHANGED", "请先确认并重新加载章节结构版本")
        tasks = c.execute(
            """SELECT DISTINCT ON (payload->>'section_id') id,status,payload,created_at
            FROM brainhub.tasks WHERE workspace_id=%s AND book_id=%s AND created_by=%s
            AND payload->>'document_id'=%s AND (payload->>'structure_version')::int=%s
            AND payload->>'purpose'='knowledge-extraction'
            ORDER BY payload->>'section_id',created_at DESC,id DESC""",
            (wid, bid, actor, str(document_id), version),
        ).fetchall()
        tids = [t["id"] for t in tasks if t["status"] == "succeeded"]
        nodes = c.execute(
            "SELECT task_id,position,metadata FROM brainhub.book_analysis_nodes WHERE workspace_id=%s AND task_id=ANY(%s::uuid[]) AND level=0 ORDER BY task_id,position LIMIT 2001",
            (wid, tids),
        ).fetchall()
        limited = len(nodes) > 2000
        nodes = nodes[:2000]
        reviews = c.execute(
            "SELECT * FROM brainhub.book_unit_reviews WHERE workspace_id=%s AND book_id=%s AND user_id=%s AND task_id=ANY(%s::uuid[])",
            (wid, bid, actor, tids),
        ).fetchall()
        reviewed = {unit_key(r["task_id"], r["position"], r["unit_index"]): r for r in reviews}
        task_map = {str(t["id"]): t for t in tasks}
        units = []
        for node in nodes:
            for index, unit in enumerate(node["metadata"].get("units", [])):
                key = unit_key(node["task_id"], node["position"], index)
                review = reviewed.get(key, {})
                units.append(
                    {
                        **unit,
                        "id": key,
                        "task_id": str(node["task_id"]),
                        "position": node["position"],
                        "unit_index": index,
                        "section_id": task_map[str(node["task_id"])]["payload"]["section_id"],
                        "review_status": review.get("status", "pending"),
                        "review_version": review.get("version", 0),
                        "review_reason": review.get("reason"),
                    }
                )
        merges = c.execute(
            """SELECT m.*,s.status,s.version FROM brainhub.book_unit_merges m
            JOIN brainhub.book_merge_states s ON s.merge_id=m.id AND s.workspace_id=m.workspace_id
            WHERE m.workspace_id=%s AND m.book_id=%s AND m.document_id=%s AND m.structure_version=%s
            AND m.user_id=%s ORDER BY m.created_at DESC,m.id DESC LIMIT 1001""",
            (wid, bid, document_id, version, actor),
        ).fetchall()
        if len(merges) > 1000:
            limited = True
        lookup = {u["id"]: u for u in units}
        for merge in merges:
            merge["effective_active"] = merge["status"] == "active" and all(
                (u := lookup.get(s["id"]))
                and u["review_status"] == "accepted"
                and u["review_version"] == s["review_version"]
                for s in merge["sources"]
            )
        return sections, tasks, nodes, units, merges[:1000], limited

    def units(self, session, wid, bid, document_id, version, offset=0):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            _, tasks, _, units, merges, limited = self._state(
                c, actor, wid, bid, document_id, version
            )
            for unit in units[offset : offset + 50]:
                history = c.execute(
                    "SELECT status,version,reason,created_at FROM brainhub.book_unit_review_events WHERE workspace_id=%s AND task_id=%s AND position=%s AND unit_index=%s ORDER BY version DESC LIMIT 51",
                    (wid, unit["task_id"], unit["position"], unit["unit_index"]),
                ).fetchall()
                unit["review_history"] = history[:50]
                unit["history_limited"] = len(history) > 50
            return {
                "items": units[offset : offset + 50],
                "total_loaded": len(units),
                "tasks": [
                    {"id": t["id"], "status": t["status"], "section_id": t["payload"]["section_id"]}
                    for t in tasks
                ],
                "merges": merges[:20],
                "merge_history_limited": len(merges) > 20,
                "limited": limited,
                "next_offset": offset + 50 if offset + 50 < len(units) else None,
            }

    def review_unit(self, session, wid, bid, document_id, version, ref, status, expected, reason):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            _, _, _, units, _, _ = self._state(c, actor, wid, bid, document_id, version, True)
            unit = next((u for u in units if u["id"] == ref), None)
            if not unit:
                raise not_found()
            if unit["review_version"] != expected:
                raise PlatformError(409, "REVIEW_CHANGED", "单元审核已变更，请刷新")
            c.execute(
                """INSERT INTO brainhub.book_unit_reviews(workspace_id,book_id,user_id,task_id,position,unit_index,status,version,reason)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(task_id,position,unit_index)
                DO UPDATE SET status=excluded.status,version=excluded.version,reason=excluded.reason,updated_at=now()""",
                (
                    wid,
                    bid,
                    actor,
                    unit["task_id"],
                    unit["position"],
                    unit["unit_index"],
                    status,
                    expected + 1,
                    reason,
                ),
            )
            self._audit(c, wid, actor, "book.unit." + status, unit["task_id"], expected + 1)
            c.execute(
                "INSERT INTO brainhub.book_unit_review_events(workspace_id,book_id,user_id,task_id,position,unit_index,status,version,reason) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    wid,
                    bid,
                    actor,
                    unit["task_id"],
                    unit["position"],
                    unit["unit_index"],
                    status,
                    expected + 1,
                    reason,
                ),
            )
            return {"status": status, "version": expected + 1}

    def merge(
        self,
        session,
        wid,
        bid,
        document_id,
        version,
        refs,
        expected_reviews,
        name,
        statement,
        reason,
    ):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            _, _, _, units, merges, limited = self._state(
                c, actor, wid, bid, document_id, version, True
            )
            if limited:
                raise PlatformError(
                    409, "KNOWLEDGE_SCOPE_LIMIT", "当前结果超限，不能安全判断合并范围"
                )
            lookup = {u["id"]: u for u in units}
            if len(set(refs)) != len(refs) or any(r not in lookup for r in refs):
                raise not_found()
            selected = [lookup[r] for r in refs]
            if set(expected_reviews) != set(refs) or any(
                expected_reviews[u["id"]] != u["review_version"] for u in selected
            ):
                raise PlatformError(409, "REVIEW_CHANGED", "合并来源审核版本已改变，请刷新后核对")
            if len({u["kind"] for u in selected}) != 1 or any(
                u["review_status"] != "accepted" for u in selected
            ):
                raise PlatformError(
                    409, "UNIT_REVIEW_REQUIRED", "只能合并同类型且逐条已接受的概念或命题"
                )
            if any(
                m["effective_active"] and any(s["id"] in refs for s in m["sources"]) for m in merges
            ):
                raise PlatformError(409, "UNIT_ALREADY_MERGED", "来源已有有效合并，需先撤销旧合并")
            evidence, conditions, exceptions = [], [], []
            for unit in selected:
                for key, out in (
                    ("evidence", evidence),
                    ("conditions", conditions),
                    ("exceptions", exceptions),
                ):
                    for value in unit[key]:
                        if value not in out:
                            out.append(value)
            merged = {
                "kind": selected[0]["kind"],
                "name": name,
                "statement": statement,
                "conditions": conditions,
                "exceptions": exceptions,
                "evidence": evidence,
                "status": "human-confirmed-private",
                "published": False,
            }
            sources = [
                {k: u[k] for k in ("id", "task_id", "position", "unit_index", "review_version")}
                for u in selected
            ]
            mid = uuid4()
            c.execute(
                "INSERT INTO brainhub.book_unit_merges(id,workspace_id,book_id,user_id,document_id,structure_version,unit,sources,reason) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (mid, wid, bid, actor, document_id, version, Jsonb(merged), Jsonb(sources), reason),
            )
            c.execute(
                "INSERT INTO brainhub.book_merge_states(workspace_id,merge_id,status,version) VALUES(%s,%s,'active',1)",
                (wid, mid),
            )
            self._audit(c, wid, actor, "book.unit.merged", mid)
            return {"id": mid, "version": 1, "unit": merged, "originals_unchanged": True}

    def revoke_merge(self, session, wid, bid, document_id, version, mid, expected):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            self._state(c, actor, wid, bid, document_id, version, True)
            result = c.execute(
                """UPDATE brainhub.book_merge_states s SET status='revoked',version=version+1,updated_at=now()
                FROM brainhub.book_unit_merges m WHERE m.id=s.merge_id AND m.workspace_id=s.workspace_id
                AND m.id=%s AND m.workspace_id=%s AND m.book_id=%s AND m.user_id=%s
                AND m.document_id=%s AND m.structure_version=%s AND s.version=%s AND s.status='active' RETURNING s.version""",
                (mid, wid, bid, actor, document_id, version, expected),
            ).fetchone()
            if not result:
                raise PlatformError(409, "MERGE_CHANGED", "合并已变更或不可访问，请刷新")
            self._audit(c, wid, actor, "book.unit.merge_revoked", mid, result["version"])
            return {"status": "revoked", "version": result["version"]}

    def suggestions(self, session, wid, bid, document_id, version):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            _, _, _, units, _, limited = self._state(c, actor, wid, bid, document_id, version)
        # Explicit offline CPU encoder only. No Ollama/cloud fallback or model download.
        from brainhub.platform.onnx_embedding import LocalOnnxEmbedding

        selected = [u for u in units if u["review_status"] != "rejected"][:200]
        if len(selected) < 2:
            return {"items": [], "method": "local-onnx-cosine", "limited": limited}
        try:
            model = LocalOnnxEmbedding()
            fingerprint = model.ensure_local()
            vectors = []
            texts = [
                u["name"]
                + "\n"
                + u["statement"]
                + "\n"
                + ";".join(u["conditions"] + u["exceptions"])
                for u in selected
            ]
            for start in range(0, len(texts), 20):
                vectors.extend(model.embed(texts[start : start + 20]))
            pairs = semantic_pairs(selected, vectors)
        except Exception:
            raise PlatformError(
                503, "LOCAL_EMBEDDING_NOT_READY", "本地向量模型不可用，不自动下载或切换云端"
            ) from None
        # Recheck session, access and pinned version after potentially expensive local inference.
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            _, _, _, latest_units, _, _ = self._state(c, actor, wid, bid, document_id, version)
            if [(u["id"], u["review_version"]) for u in latest_units] != [
                (u["id"], u["review_version"]) for u in units
            ]:
                raise PlatformError(409, "KNOWLEDGE_CHANGED", "计算期间知识单元已变更，请重新计算")
        return {
            "items": pairs,
            "method": "local-onnx-cosine",
            "model": model.model,
            "fingerprint": fingerprint,
            "threshold": 0.85,
            "calibrated": False,
            "scope": "first-200-current-private-units",
            "limited": limited or len(units) > 200,
            "semantic_equivalence": "requires-human-confirmation",
        }

    def coverage(self, session, wid, bid, document_id, version):
        with transaction(self.settings.business_dsn, "app", session) as c:
            actor, _ = self._identity(c, session)
            sections, tasks, nodes, units, merges, limited = self._state(
                c, actor, wid, bid, document_id, version
            )
            chunks = c.execute(
                "SELECT id,locator FROM brainhub.parsed_chunks WHERE workspace_id=%s AND document_id=%s ORDER BY ordinal LIMIT 50001",
                (wid, document_id),
            ).fetchall()
            limited = limited or len(chunks) > 50000
            chunks = chunks[:50000]
        parents = {n.get("parent_id") for n in sections}
        leaves = [n for n in sections if n["id"] not in parents and not n.get("excluded")]
        task_map = {t["payload"]["section_id"]: t for t in tasks}
        coordinates = {
            field: sorted(
                (ch["locator"][field + "_start"], str(ch["id"]))
                for ch in chunks
                if type(ch["locator"].get(field + "_start")) is int
            )
            for field in ("page", "paragraph")
        }
        positions = {field: [p for p, _ in points] for field, points in coordinates.items()}
        by_id = {field: {key: pos for pos, key in points} for field, points in coordinates.items()}
        units_by_section, processed_by_task = defaultdict(list), defaultdict(set)
        uncovered_by_task = defaultdict(int)
        for unit in units:
            units_by_section[unit["section_id"]].append(unit)
        for node in nodes:
            processed_by_task[str(node["task_id"])].update(
                node["metadata"].get("input_chunk_ids", [])
            )
            uncovered_by_task[str(node["task_id"])] += len(
                node["metadata"].get("uncovered_sources", [])
            ) + node["metadata"].get("skipped_inputs", 0)
        items = []
        for section in leaves:
            field = "page" if section["range_precision"] == "physical-page" else "paragraph"
            start, end = section[field + "_start"], section[field + "_end"]
            left, right = bisect_left(positions[field], start), bisect_right(positions[field], end)
            count = right - left
            task = task_map.get(section["id"])
            section_units = units_by_section[section["id"]]
            accepted = [u for u in section_units if u["review_status"] == "accepted"]
            cited = {
                e["chunk_id"]
                for u in accepted
                for e in u["evidence"]
                if start <= by_id[field].get(e["chunk_id"], -1) <= end
            }
            processed = processed_by_task[str(task["id"])] if task else set()
            processed_count = sum(start <= by_id[field].get(key, -1) <= end for key in processed)
            gaps = []
            for index in range(left, right):
                key = coordinates[field][index][1]
                if key not in cited:
                    gaps.append(key)
                if len(gaps) >= 50:
                    break
            items.append(
                {
                    "section_id": section["id"],
                    "title": section["title"],
                    "task_status": task["status"] if task else "not-started",
                    "chunks": count,
                    "processed_chunks": processed_count,
                    "accepted_evidence_chunks": len(cited),
                    "evidence_gaps": gaps,
                    "evidence_gaps_total": count - len(cited),
                    "units": len(section_units),
                    "concepts": sum(u["kind"] == "concept" for u in section_units),
                    "claims": sum(u["kind"] == "claim" for u in section_units),
                    "unextracted_inputs": uncovered_by_task[str(task["id"])] if task else 0,
                    "accepted": len(accepted),
                    "rejected": sum(u["review_status"] == "rejected" for u in section_units),
                    "pending": sum(u["review_status"] == "pending" for u in section_units),
                }
            )
        ownership = defaultdict(int)
        for field in coordinates:
            intervals = [
                n
                for n in leaves
                if n["range_precision"] == ("physical-page" if field == "page" else "paragraph")
            ]
            events = sorted(
                [(n[field + "_start"], 1) for n in intervals]
                + [(n[field + "_end"] + 1, -1) for n in intervals]
            )
            cursor, active = 0, 0
            for position, key in coordinates[field]:
                while cursor < len(events) and events[cursor][0] <= position:
                    active += events[cursor][1]
                    cursor += 1
                ownership[key] += active
        return {
            "document_id": document_id,
            "structure_version": version,
            "sections": items,
            "excluded_sections": [n["id"] for n in sections if n.get("excluded")],
            "unassigned_chunks": sum(not ownership[str(ch["id"])] for ch in chunks),
            "ambiguous_chunks": sum(ownership[str(ch["id"])] > 1 for ch in chunks),
            "effective_merges": sum(m["effective_active"] for m in merges),
            "limited": limited,
            "semantic_coverage": None,
            "semantic_acceptance": "not-established",
            "warning": "处理率和证据涉及率不是知识命题覆盖率；证据空缺不直接等同遗漏。需人工核对完整性与知识价值。",
        }
