"""Read-only structure and bounded source preview within workspace RLS."""
from brainhub.platform.db import transaction
from brainhub.platform.errors import PlatformError, not_found
from brainhub.platform.resource_service import ResourceService


class StructureService(ResourceService):
    def preview(self, session, wid, bid, document_id=None, section_id=None, offset=0):
        with transaction(self.settings.business_dsn, 'app', session) as c:
            actor, _ = self._identity(c, session)
            self._ensure_workspace(c, actor, wid)
            if not c.execute('SELECT id FROM brainhub.books WHERE workspace_id=%s AND id=%s', (wid, bid)).fetchone():
                raise not_found()
            document = c.execute(
                """SELECT id,workspace_id,parser_version,created_at,structure FROM brainhub.parsed_documents
                WHERE workspace_id=%s AND book_id=%s AND (%s::uuid IS NULL OR id=%s)
                ORDER BY created_at DESC,id DESC LIMIT 1""",
                (wid, bid, document_id, document_id),
            ).fetchone()
            if not document:
                if document_id:
                    raise not_found()
                raise PlatformError(409, 'PARSE_REQUIRED', '请先完成书籍解析')
            structure = document['structure'] or {
                'status': 'legacy', 'sections': [], 'warnings': ['旧解析未记录结构，请重新解析生成新版本；已有草稿不变。'],
                'human_confirmed': False,
            }
            from brainhub.platform.book_workbench import effective_structure
            # The directory endpoint must not expose the entire raw inventory.
            structure = {k: v for k, v in structure.items() if k != 'source_blocks'}
            version,sections=effective_structure(c,document)
            if version:
                structure={**structure,'sections':sections,'human_confirmed':True,'status':'confirmed'}
            else:
                structure = {**structure, 'sections': sections}
                if any(s.get('range_adjustment') for s in sections):
                    structure['warnings'] = [*(structure.get('warnings') or []),
                        '同页章节边界已纳入父章节候选范围；可能与下一章重叠，请对照原文核对并保存确认。']
            filters = ['workspace_id=%s', 'document_id=%s']
            params = [wid, document['id']]
            if section_id:
                section = next((s for s in structure.get('sections', []) if s['id'] == section_id), None)
                if not section:
                    raise not_found()
                if section.get('range_precision') == 'physical-page':
                    filters.append("(locator->>'page_start')::int BETWEEN %s AND %s")
                    params += [section['page_start'], section['page_end']]
                else:
                    filters.append("(locator->>'paragraph_start')::int BETWEEN %s AND %s")
                    params += [section['paragraph_start'], section['paragraph_end']]
            where = ' AND '.join(filters)
            total = c.execute('SELECT count(*) AS n FROM brainhub.parsed_chunks WHERE '+where, params).fetchone()['n']
            chunks = c.execute(
                'SELECT ordinal,content,locator FROM brainhub.parsed_chunks WHERE '+where+' ORDER BY ordinal LIMIT 20 OFFSET %s',
                [*params, offset],
            ).fetchall()
            return {'document_id': document['id'], 'parser_version': document['parser_version'],
                    'structure_version':version,
                    'created_at': document['created_at'], 'structure': structure,
                    'selected_section': section_id, 'chunks_total': total, 'items': chunks,
                    'next_offset': offset+20 if offset+len(chunks) < total else None}
