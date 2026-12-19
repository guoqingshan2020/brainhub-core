"""Real PostgreSQL in disposable databases, fictional sources, no cloud requests."""
import pytest
from test_postgres import pg as postgres_fixture, login, m3_book
from brainhub.platform.cloud_model import AuthorizedCloudModel
from brainhub.worker.runtime import TaskWorker

pg = postgres_fixture
pytestmark = pytest.mark.postgres


def test_versioned_structure_preview_is_scoped_paginated_and_parse_only(pg, tmp_path, monkeypatch):
    content = '# Assembly\n\n'+'\n\n'.join(f'Fictional assembly evidence number {i}.' for i in range(25))+'\n\n# Inspection\n\nFictional inspection evidence.'
    c, h, base, bid, _, _ = m3_book(pg, tmp_path, monkeypatch, content=content.encode())
    url=base+f'/books/{bid}/structure'
    assert c.get(url, headers=h).status_code == 409
    first=c.post(base+f'/books/{bid}/parse',headers=h,json={'payload':{}}).json()['data']['id']
    worker=TaskWorker(pg.worker_dsn,explicit_models_only=True)
    assert worker.run_once(first)=='succeeded'
    result=c.get(url,headers=h)
    assert result.status_code==200
    data=result.json()['data']
    assert data['chunks_total']==26 and len(data['items'])==20 and data['next_offset']==20
    assert len(data['structure']['sections'])==2
    document=data['document_id']
    assert 'source_blocks' not in data['structure']
    blocks_url=base+f'/books/{bid}/source-blocks?document_id={document}'
    blocks=c.get(blocks_url,headers=h).json()['data']
    assert blocks['total']==26 and blocks['next_offset']==20
    assert blocks['items'][0]['text']=='Fictional assembly evidence number 0.'
    beta_blocks,_=login(c,'fixture_beta')
    assert c.get(blocks_url,headers=beta_blocks).status_code in (403,404)
    assert c.get(blocks_url.replace(document,'00000000-0000-0000-0000-000000000001'),headers=h).status_code==404
    last=c.get(url+f'?document_id={document}&section_id=section-2',headers=h).json()['data']
    assert last['chunks_total']==1 and 'inspection' in last['items'][0]['content']
    assert len(c.get(url+f'?document_id={document}&offset=20',headers=h).json()['data']['items'])==6
    assert c.get(url+'?section_id=section-999',headers=h).status_code==404
    assert c.get(url+'?offset=-1',headers=h).status_code==422
    assert c.get(url+'?document_id=00000000-0000-0000-0000-000000000001',headers=h).status_code==404
    beta,_=login(c,'fixture_beta')
    assert c.get(url,headers=beta).status_code in (403,404)
    admin,_=login(c,'fixture_admin')
    assert c.get(url,headers=admin).status_code in (403,404)
    assert c.put(f'/api/v1/admin/workspaces/{pg.first["workspace_id"]}/model-policy',headers=admin,json={'cloud_enabled':True}).status_code==200
    options=c.get(base+f'/books/{bid}/distillation-options',headers=h).json()['data']
    cloud=c.post(base+f'/books/{bid}/distill',headers=h,json={'payload':{},'model_backend':'authorized-cloud','cloud_consent':True,'document_sha256':options['document_sha256']}).json()['data']['id']
    second=c.post(base+f'/books/{bid}/parse',headers=h,json={'payload':{}}).json()['data']['id']
    monkeypatch.setattr(AuthorizedCloudModel,'_post',lambda *_:pytest.fail('targeted parse must not call cloud'))
    assert worker.run_once(second)=='succeeded'
    assert c.get(base+f'/tasks/{cloud}',headers=h).json()['data']['status']=='queued'
    latest=c.get(url,headers=h).json()['data']
    assert latest['document_id']!=document
    assert c.get(url+f'?document_id={document}',headers=h).json()['data']==data
    assert pg.execute('SELECT count(*) FROM brainhub.parsed_documents')==[(2,)]
    assert pg.execute('SELECT count(*) FROM brainhub.model_reservations')==[(0,)]
