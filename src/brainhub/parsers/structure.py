"""Deterministic outline candidates. Never infer printed page offsets or use a model."""
import re

MAX_SECTIONS = 2000
HEADING = re.compile(r"^(?:第[一二三四五六七八九十百零〇\d]+[章节篇部]\s*\S.*|Chapter\s+\d+\b.*|\d+(?:\.\d+){0,3}\s+[^\d\s].*)$", re.I)


def contain_candidate_page_ranges(sections):
    """Copy unconfirmed candidates and include descendants on shared boundary pages.

    Do not apply to human revisions: invalid edits must still fail validation.
    Physical-page overlap is honest; this does not infer paragraph ownership.
    """
    result = [dict(section) for section in sections]
    stack = []
    parents = []
    for index, node in enumerate(result):
        while stack and result[stack[-1]]["level"] >= node["level"]:
            stack.pop()
        parents.append(stack[-1] if stack else None)
        stack.append(index)
    for index in range(len(result) - 1, -1, -1):
        parent_index = parents[index]
        if parent_index is None:
            continue
        child, parent = result[index], result[parent_index]
        if (child.get("range_precision", "physical-page") != "physical-page"
                or parent.get("range_precision", "physical-page") != "physical-page"):
            continue
        start, end = child.get("page_start"), child.get("page_end")
        parent_start, parent_end = parent.get("page_start"), parent.get("page_end")
        if (all(type(value) is int for value in (start, end, parent_start, parent_end))
                and parent_start <= start <= end and end > parent_end):
            parent.setdefault("candidate_original_page_end", parent_end)
            parent["page_end"] = end
            parent["range_adjustment"] = "include-descendant-boundary-page"
    return result


def pdf_outline(document):
    warnings = ["PDF 页码为物理页码；未校准印刷页码。", "章节范围按页关联，同页章节可能重叠；不代表逐段精准归属。"]
    rows = document.get_toc(simple=True)
    entries = []
    for level, title, page in rows[:MAX_SECTIONS]:
        if isinstance(title, str) and title.strip() and 1 <= page <= len(document):
            entries.append({"title": title.strip()[:200], "level": max(1, min(level, 6)),
                            "page_start": page, "source": "pdf-bookmark"})
    if entries and any(a["page_start"] > b["page_start"] for a, b in zip(entries, entries[1:])):
        warnings.append("书签目标页非顺序排列，未将其用作章节范围。")
        entries = []
    if not entries:
        warnings.append("未发现可用书签；正文标题仅为规则识别候选，需人工核对。")
        seen = set()
        for page_number, page in enumerate(document, 1):
            lines = [line.strip() for line in page.get_text("text", sort=True).splitlines() if line.strip()]
            # A printed TOC page must not become a series of body chapters.
            if any(re.fullmatch(r"目\s*录|contents|table of contents", line, re.I) for line in lines[:5]):
                continue
            for line in lines:
                if (not 3 <= len(line) <= 100 or not HEADING.fullmatch(line)
                        or re.search(r"[.．·…]{2,}|\s\d+\s*$", line) or line in seen):
                    continue
                seen.add(line)
                level = 1
                if re.match(r"第.+节", line):
                    level = 2
                elif re.match(r"\d+(?:\.\d+)+\s", line):
                    level = min(4, len(line.split()[0].split('.')))
                entries.append({"title": line[:200], "level": level,
                                "page_start": page_number, "source": "body-heading-candidate"})
                if len(entries) >= MAX_SECTIONS:
                    break
            if len(entries) >= MAX_SECTIONS:
                break
    if len(rows) > MAX_SECTIONS or len(entries) >= MAX_SECTIONS:
        warnings.append("章节候选达到 2000 条上限，结构可能不完整。")
    for i, entry in enumerate(entries):
        following = next((e for e in entries[i+1:] if e['level'] <= entry['level']), None)
        entry['page_end'] = max(entry['page_start'], following['page_start'] - 1) if following else len(document)
    return contain_candidate_page_ranges(entries), warnings


def build_structure(parts, *, pdf_entries=None, warnings=None, page_count=None):
    entries = []
    if pdf_entries is not None:
        entries = contain_candidate_page_ranges(pdf_entries)
    else:
        active = []
        for number, part in enumerate(parts, 1):
            path = part.get('heading_path', [])
            common = 0
            while common < min(len(path), len(active)) and active[common]['title'] == path[common]:
                common += 1
            for level in range(common, len(path)):
                entry = {'title': path[level][:200], 'level': level+1, 'paragraph_start': number,
                         'paragraph_end': number, 'source': 'document-heading'}
                entries.append(entry)
                active = active[:level] + [entry]
            active = active[:len(path)]
            for entry in active:
                entry['paragraph_end'] = number
        if len(entries) > MAX_SECTIONS:
            entries = entries[:MAX_SECTIONS]
            warnings = [*(warnings or []), '章节候选达到 2000 条上限，结构可能不完整。']
    stack = []
    for i, entry in enumerate(entries):
        entry['id'] = f'section-{i+1}'
        while stack and stack[-1]['level'] >= entry['level']:
            stack.pop()
        entry['parent_id'] = stack[-1]['id'] if stack else None
        entry['heading_path'] = [s['title'] for s in stack] + [entry['title']]
        entry['status'] = 'unverified'
        entry['range_precision'] = 'physical-page' if pdf_entries is not None else 'paragraph'
        stack.append(entry)
    return {'version': 'document-structure-v1', 'status': 'candidates' if entries else 'not-detected',
            'sections': entries, 'warnings': warnings or [], 'page_count': page_count,
            'paragraphs_total': len(parts), 'ocr_enabled': False,
            'noise_filtering': 'not-applied', 'human_confirmed': False}
