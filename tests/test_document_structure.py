"""Fictional source-only structure tests; no network or real books."""
from brainhub.parsers.structure import build_structure, pdf_outline, contain_candidate_page_ranges
from brainhub.parsers.documents import parse_document


class Page:
    def __init__(self, text):
        self.text = text

    def get_text(self, *args, **kwargs):
        return self.text


class Document(list):
    def __init__(self, pages, toc=()):
        super().__init__(Page(p) for p in pages)
        self.toc = toc

    def get_toc(self, **kwargs):
        return self.toc


def test_shared_boundary_page_includes_last_descendants_in_all_ancestors():
    entries, _ = pdf_outline(Document(['x'] * 6, [
        (1, 'Fictional A', 1), (2, 'Fictional detail', 2),
        (3, 'Fictional last detail', 4), (1, 'Fictional B', 4),
    ]))
    assert [n['page_end'] for n in entries] == [4, 4, 4, 6]
    result = build_structure([], pdf_entries=entries, page_count=6)
    assert not result['human_confirmed']
    assert result['sections'][0]['range_adjustment'] == 'include-descendant-boundary-page'
    assert result['sections'][0]['candidate_original_page_end'] == 3


def test_legacy_candidate_range_projection_is_immutable_and_idempotent():
    old = [
        {'id': 'section-1', 'level': 1, 'page_start': 1, 'page_end': 3},
        {'id': 'section-2', 'level': 2, 'page_start': 4, 'page_end': 4},
        {'id': 'section-3', 'level': 1, 'page_start': 4, 'page_end': 6},
    ]
    fixed = contain_candidate_page_ranges(old)
    assert old[0]['page_end'] == 3 and fixed[0]['page_end'] == 4
    assert contain_candidate_page_ranges(fixed) == fixed
    paragraph = [{'level': 1, 'range_precision': 'paragraph', 'paragraph_start': 1, 'paragraph_end': 3}]
    assert contain_candidate_page_ranges(paragraph) == paragraph


def test_bookmarks_hierarchy_and_physical_page_ranges():
    entries, warnings = pdf_outline(Document(['x']*6, [(1,'Start',1),(2,'Detail',2),(1,'End',5),(1,'External',-1)]))
    result = build_structure([], pdf_entries=entries, warnings=warnings, page_count=6)
    first, child, last = result['sections']
    assert (first['page_start'], first['page_end']) == (1,4)
    assert (child['page_start'], child['page_end']) == (2,4)
    assert child['parent_id'] == first['id']
    assert last['page_end'] == 6
    assert all(s['source'] == 'pdf-bookmark' and s['status']=='unverified' for s in result['sections'])
    assert not result['human_confirmed']


def test_body_heading_candidates_ignore_printed_toc_and_leaders():
    pages=['目录\n第一章 虚构装配\n第二章 虚构检验',
           '第一章 虚构装配\n1.1 干燥条件\n正文句子不是标题。',
           '第二章 虚构检验...... 7\nChapter 2 Inspection\n1.1 干燥条件']
    entries, _ = pdf_outline(Document(pages))
    assert [e['title'] for e in entries] == ['第一章 虚构装配','1.1 干燥条件','Chapter 2 Inspection']
    assert entries[0]['page_start'] == 2
    assert entries[0]['source'] == 'body-heading-candidate'


def test_out_of_order_bookmarks_do_not_create_false_ranges():
    entries, warnings = pdf_outline(Document(['plain','plain'], [(1,'Later',2),(1,'Earlier',1)]))
    assert not entries
    assert any('非顺序' in w for w in warnings)


def test_markdown_structure_tracks_paragraph_ranges_without_guessing(tmp_path):
    source=tmp_path/'fiction.md'
    source.write_text('Intro paragraph.\n\n# Assembly\n\nDry the carton.\n\n## Check\n\nCheck it.\n\n# Finish\n\nStore it.',encoding='utf-8')
    parsed=parse_document(source)
    root, child, last = parsed['structure']['sections']
    assert (root['paragraph_start'],root['paragraph_end']) == (2,3)
    assert child['heading_path'] == ['Assembly','Check']
    assert last['paragraph_start'] == 4
    assert parsed['structure']['noise_filtering']=='not-applied'


def test_unstructured_text_is_not_called_chapters(tmp_path):
    source=tmp_path/'fiction.txt'
    source.write_text('Fictional paragraph with no heading.',encoding='utf-8')
    assert parse_document(source)['structure']['status']=='not-detected'
