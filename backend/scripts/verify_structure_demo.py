"""Exercise the student writing endpoints using a temporary account, real KB and no private drafts."""
import argparse
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from tempfile import mkdtemp

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND.parent / 'scripts')]
FIELDS = dict(title='基于时序预测的运维指标异常检测', discipline='计算机科学与技术',
              direction='时间序列预测与运维异常检测', completed_work='面向服务器运维指标异常检测，采用时间序列预测与残差分析识别异常，并通过告警平台展示异常时段。',
              requirements='算法效果评估和告警平台测试是否适合分章？')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--live', action='store_true', help='Authorize up to six Qwen calls (no provider retries).')
    mode.add_argument('--local', action='store_true', help='Use the installed loopback model only (no external requests).')
    p.add_argument('--outcome',action='append',choices=('algorithm','application','hybrid'),help='Restrict outcomes (repeatable)')
    p.add_argument('--reader-probe',action='store_true',help='With --local: checkpoint one real catalog batch instead of generating')
    p.add_argument('--page', action='store_true', help='Exercise built UI, real KB, isolated student and local model.')
    args = p.parse_args()
    if args.page and (not args.local or args.reader_probe or args.outcome):
        p.error('--page requires --local without --outcome or --reader-probe')
    if args.reader_probe and not args.local:
        p.error('--reader-probe requires --local')
    logging.disable(logging.CRITICAL)
    from serve_agent_acceptance import create_app
    from blueprints.writing_requirements import writing_requirements_bp
    output = Path(mkdtemp(prefix='structure-demo-', dir=BACKEND/'temp'))
    app = create_app(output,'http://127.0.0.1:1')
    # Exercise the installed public catalog, but keep login, history and uploads isolated.
    for name in ('KNOWLEDGE_CATALOG_DB','PAPER_REFERENCE_DB','KNOWLEDGE_PAPER_DIR','AGENT_KNOWLEDGE_DIR'):
        app.config.pop(name, None)
    app.config['WRITING_ADVICE_HISTORY_DB'] = str(output/'history.sqlite3')
    app.config.update(WRITING_DRAFT_DB=str(output/'draft.sqlite3'),WRITING_ATTACHMENT_FOLDER=str(output/'attachments'))
    app.register_blueprint(writing_requirements_bp)
    server = None
    calls = []
    local = None
    if args.live or args.local:
        from local_model_credentials import read_dashscope_key
        from dotenv import dotenv_values
        from agent_core_service import AgentCoreHandler
        from openjiuwen.core.foundation.llm import Model
        if args.local:
            # Local CPU/GPU inference is slower. Only this isolated acceptance process uses these budgets.
            from agent import writing_advice_core
            from services import writing_advice
            writing_advice_core.WRITING_MODEL_SECONDS = 360
            writing_advice_core.WRITING_REPAIR_SECONDS = 180
            writing_advice.WRITING_CORE_SECONDS = 560
            files = BACKEND/'instance/models/outline-local'
            exe, = (files/'llama-b6800-win-vulkan').rglob('llama-server.exe')
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0))
                port = sock.getsockname()[1]
            local = subprocess.Popen([str(exe),'-m',str(files/'Qwen3-4B-Instruct-2507-Q4_K_M.gguf'),'--host','127.0.0.1',
                '--port',str(port),'--alias','local-outline','-ngl','28','-c','12288','-np','1','-b','128','--no-webui'],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            import atexit
            def stop_local():
                if local.poll() is None:
                    local.terminate()
                    local.wait(timeout=20)
            atexit.register(stop_local)
            for _ in range(100):
                if local.poll() is not None:
                    raise RuntimeError('Local model failed to start')
                conn=HTTPConnection('127.0.0.1',port,timeout=2)
                try:
                    conn.request('GET','/health')
                    if conn.getresponse().status==200:
                        break
                except OSError:
                    pass
                finally:
                    conn.close()
                time.sleep(1)
            else:
                raise RuntimeError('Local model not ready')
            key,model,base='local-only','local-outline',f'http://127.0.0.1:{port}/v1'
            if args.reader_probe:
                from services.paper_reference_index import PaperReferenceIndex
                from services.reference_reading import local_reader, read_one
                with app.app_context():
                    store=PaperReferenceIndex()
                    paper=next(p for p in store.curated_papers() if p['title']=='基于预训练模型的运维指标预测及异常发现研究')
                    with store.connect() as db:
                        digest=db.execute('SELECT sha256 FROM reference_pdf_sources WHERE document_id=?',(paper['id'],)).fetchone()[0]
                    result=read_one(store,paper['id'],digest,
                        lambda packet:local_reader(('127.0.0.1',port,'/v1/chat/completions',model),packet),1)
                    print('Verified real reading batch:',result,flush=True)
                if not args.outcome:
                    return
        else:
            key = os.getenv('DASHSCOPE_API_KEY') or read_dashscope_key(BACKEND.parent) or dotenv_values(BACKEND/'.env').get('DASHSCOPE_API_KEY')
            model,base='qwen-plus','https://dashscope.aliyuncs.com/compatible-mode/v1'
        if not key:
            raise RuntimeError('No configured model credential')
        os.environ.update(DASHSCOPE_API_KEY=key, MODEL_NAME=model, MODEL_PROVIDER='OpenAI',
                          API_BASE=base, AGENT_INTERNAL_TOKEN=secrets.token_hex(24))
        original = Model.invoke
        async def bounded(self,*a,**kw):
            if len(calls)>=6:
                raise RuntimeError('Acceptance budget exhausted')
            calls.append(1)
            result = await original(self,*a,**kw)
            if args.local:
                (output/f'local-response-{len(calls)}.json').write_text(result.content,encoding='utf-8')
            try:
                data=json.loads(result.content)
                print('Output keys:',list(data),'chapters:',len(data.get('chapters',[])),
                      'references:',len(data.get('references',[])),flush=True)
            except (TypeError,ValueError,AttributeError):
                print('Output not a JSON object',flush=True)
            return result
        Model.invoke = bounded
        server = ThreadingHTTPServer(('127.0.0.1',0),AgentCoreHandler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:' + str(server.server_port)
    report = []
    try:
        if args.page:
            from flask import abort, request, send_from_directory
            from werkzeug.serving import make_server
            front = BACKEND.parent/'front/dhu-Journal-app'
            dist = front/'dist'
            assert (dist/'index.html').is_file(), 'Build the student UI first'
            @app.before_request
            def student_login_page():
                if request.method=='GET' and request.path=='/login':
                    return send_from_directory(dist,'index.html')
            @app.route('/', defaults={'asset':''})
            @app.route('/<path:asset>')
            def spa(asset):
                if asset.startswith('api/'):
                    abort(404)
                return send_from_directory(dist,asset if asset and (dist/asset).is_file() else 'index.html')
            web = make_server('127.0.0.1',0,app,threaded=True)
            threading.Thread(target=web.serve_forever,daemon=True).start()
            try:
                subprocess.run(['node',str(front/'scripts/test_chapter_profiles_local.cjs')],
                               env=dict(os.environ, CHAPTER_TEST_URL=f'http://127.0.0.1:{web.server_port}',
                                        CHAPTER_TEST_OUT=str(output), CHAPTER_TEST_FIELDS=json.dumps(FIELDS)),
                               check=True,timeout=900)
            finally:
                web.shutdown()
                web.server_close()
            return
        client = app.test_client()
        assert client.post('/api/login',json={'username':'acceptance_student','password':'acceptance-only-password'}).status_code==200
        for kind in (dict.fromkeys(args.outcome) if args.outcome else ('algorithm','application','hybrid')):
            fields = {**FIELDS,'outcome_type':kind}
            root = '/api/writing-requirements/advice'
            res = client.post(root+'/preview',json={'fields':fields,'retrieval_mode':'research'})
            if res.status_code!=200:
                raise RuntimeError('Preview failed: '+str(res.json))
            preview = res.json['data']
            refs = preview.get('reference_structures',[])
            from agent.writing_advice_core import _evidence_options
            item = dict(outcome=kind, papers=[s['title'] for s in refs], headings=[len(s['headings']) for s in refs],
                        excerpts=len(preview['sources']), evidence_ids=[r['id'] for r in _evidence_options(preview['sources'])])
            report.append(item)
            print(json.dumps(item,ensure_ascii=False),flush=True)
            assert all(r['content_kind']=='paper_reference' for r in preview['sources'])
            if server:
                assert refs and item['excerpts'], 'No grounded demo reference to send'
                res = client.post(root+'/generate',json={'fields':fields,'consent':True,'preview_token':preview['preview_token']})
                item['http'] = res.status_code
                if res.status_code==200:
                    result = res.json['data']
                    item['chapters'] = [r['title'] for r in result['advice']['outline']]
                    item['cited'] = len(result['advice']['evidence'])
                    item['three_levels'] = all(ch['children'] and all(sec['children'] for sec in ch['children']) for ch in result['advice']['outline'])
                else:
                    item['error'] = res.json.get('code')
                print(json.dumps(item,ensure_ascii=False),flush=True)
    finally:
        if server:
            server.shutdown()
            server.server_close()
        (output/'report.json').write_text(json.dumps(dict(calls=len(calls),results=report),ensure_ascii=False,indent=2),encoding='utf-8')
        print('Report:',output/'report.json','model calls:',len(calls),flush=True)
    if server and not all(item.get('three_levels') and item.get('cited') for item in report):
        raise SystemExit(1)


if __name__=='__main__':
    main()
