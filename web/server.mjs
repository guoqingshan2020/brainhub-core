import {createServer, request as proxyRequest} from 'node:http';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const root=path.dirname(fileURLToPath(import.meta.url));
const allowed=new Map([['/','index.html'],['/src/main.js','src/main.js'],['/src/style.css','src/style.css'],['/src/events.js','src/events.js'],['/src/cards.js','src/cards.js'],['/src/design.js','src/design.js'],['/src/search.js','src/search.js'],['/src/sharing.js','src/sharing.js'],['/src/portability.js','src/portability.js'],['/src/admin.js','src/admin.js'],['/src/book-preview.js','src/book-preview.js'],['/src/book-source-reader.js','src/book-source-reader.js'],['/src/source-block-inspector.js','src/source-block-inspector.js'],['/src/book-knowledge.js','src/book-knowledge.js']]);
const csp="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'";
const api=new URL(process.env.BRAINHUB_API_ORIGIN||'http://127.0.0.1:8000');
if(!['127.0.0.1','localhost','[::1]'].includes(api.hostname)) throw new Error('Local development proxy must target localhost');
createServer(async(req,res)=>{
  const pathname=new URL(req.url,'http://localhost').pathname;
  if(pathname.startsWith('/api/v1/')){
    const target=proxyRequest({hostname:api.hostname,port:api.port||80,path:req.url,method:req.method,headers:{...req.headers,host:api.host}},response=>{
      res.writeHead(response.statusCode,{...response.headers,'X-Content-Type-Options':'nosniff'});response.pipe(res);
    });
    target.on('error',()=>{if(!res.headersSent)res.writeHead(502,{'Content-Type':'application/json'});res.end('{"error":{"message":"Local API unavailable"}}');});
    req.on('aborted',()=>target.destroy());res.on('close',()=>target.destroy());req.pipe(target);return;
  }
  if(req.method!=='GET'||!allowed.has(pathname)){res.writeHead(404);res.end();return;}
  const filename=allowed.get(pathname);
  const type=filename.endsWith('.js')?'text/javascript':filename.endsWith('.css')?'text/css':'text/html';
  res.writeHead(200,{'Content-Type':type+'; charset=utf-8','Content-Security-Policy':csp,'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'});
  res.end(await readFile(path.join(root,filename)));
}).listen(Number(process.env.PORT||5173),'127.0.0.1',()=>console.log('BrainHub local web listening (loopback only)'));
