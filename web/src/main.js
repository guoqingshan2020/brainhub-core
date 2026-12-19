import {consumeEvents} from './events.js';
import {createCardPages} from './cards.js';
import {ROLE_META,PAGE_META,statePresentation} from './design.js';
import {createSearchPages} from './search.js';
import {createSharingPages} from './sharing.js';
import {createPortabilityPages} from './portability.js';
import {createBookPreview} from './book-preview.js';
import {createAdminPages} from './admin.js';
const root=document.querySelector('#app');
let token=null, workspace=null, stream=null, viewId=0, roles=[], spaces=[], dirtyCheck=null, renderedHash=location.hash, activeRole=null, passwordRequired=false;
const h=(tag,text,attributes={})=>{const element=document.createElement(tag);if(text!==null&&text!==undefined)element.textContent=text;for(const [key,value]of Object.entries(attributes))element.setAttribute(key,value);return element;};
const button=(text,run,variant='')=>{const element=h('button',text,{class:('btn '+variant).trim()});element.type='button';element.onclick=()=>Promise.resolve().then(run).catch(report);return element;};
const report=error=>{const region=document.querySelector('#notice');if(region){region.textContent=error.message||'Request failed';region.focus();}};
async function api(path,options={}){
 const headers={'X-BrainHub-Client':'web',...(token&&token!=='cookie-session'?{Authorization:`Bearer ${token}`}:{})};
 if(options.body!==undefined&&!(options.body instanceof ArrayBuffer)){headers['Content-Type']='application/json';options.body=JSON.stringify(options.body);}
 const response=await fetch('/api/v1'+path,{...options,headers:{...headers,...options.headers}});
 if(response.status===204)return null;
 const result=await response.json();
 if(!response.ok){if(response.status===401&&token){token=null;workspace=null;roles=[];spaces=[];login();}const error=new Error(result.error?.message||'Request failed');error.status=response.status;error.code=result.error?.code;throw error;}
 return result.data;
}
const descriptions={工作台:'从书籍到知识卡片，每一步都保留来源与人工审核。',我的书籍:'管理私人资料，上传后解析，再按需发起蒸馏。',任务:'跟踪解析与蒸馏进度，查看执行记录。',待审候选:'AI 生成结果不是已发布知识，请逐条核对来源。',私人卡片:'管理知识修订、证据与共享申请。'};
function navItems(){
 const role=selectedRole();if(!role)return [];if(role==='user'&&!workspace)return [['账号','settings','⚙','账号与配额',accountPage]];
 return ROLE_META[role].groups.flatMap(([group,items])=>items.map(([key,icon,label])=>[group,key,icon,label,()=>designRoute(key)]));
}
function selectedRole(){return roles.includes(activeRole)&&ROLE_META[activeRole]?activeRole:roles.find(role=>ROLE_META[role])||null;}
function auxiliaryItems(){const items=[];if(selectedRole()==='user'&&workspace)for(const [key,label,run]of [['candidates','待审 Inbox',candidates],['imports','Markdown 导入',importPage],['zip','ZIP 导入 / Diff',zipImportPage],['archives','归档任务',archivesPage]])items.push(['',key,'',label,run]);if(selectedRole()==='admin')items.push(['','governance','','治理审批',governancePage]);if(['admin','ops'].includes(selectedRole()))items.push(['','operations','','运行元数据',operations]);return items;}
function designRoute(key){const handlers={users:adminPages.users,workspaces:adminPages.workspaces,home,books,tasks,cards,search,shared:library,submissions,exports:exportsPage,settings:accountPage,queue:selectedRole()==='reviewer'?reviews:()=>pendingDesign(key),audit:selectedRole()==='auditor'?audit:()=>pendingDesign(key)};return (handlers[key]||(()=>pendingDesign(key)))();}
async function route(){
 if(!token)return;
 if(passwordRequired)return adminPages.password(true);
 if(!await mayLeave()){history.replaceState(null,'',renderedHash);return;}
 viewId++;if(stream)stream.abort();stream=null;
 if(location.hash==='#reviews'&&selectedRole()==='reviewer')history.replaceState(null,'','#queue');
 const hashPath=location.hash.slice(1).split('?')[0],[key,id,mode,...extra]=hashPath.split('/');
 if(key==='tasks'&&id&&spaces.length>1){const resolved=await api('/tasks/'+encodeURIComponent(id)+'/workspace');const allowed=spaces.find(w=>w.id===resolved.workspace_id);if(!allowed)throw new Error('任务所属空间未授权');workspace=allowed;}
 const requestedSpace=new URLSearchParams(location.hash.split('?')[1]||'').get('workspace');if(requestedSpace){const allowed=spaces.find(w=>w.id===requestedSpace);if(!allowed)throw new Error('工作空间未授权');workspace=allowed;}
 const items=navItems(),item=[...items,...auxiliaryItems()].find(item=>item[1]===key)||items[0];
 if(!item)throw new Error('没有可用页面');
 if(key!==item[1])history.replaceState(null,'','#'+item[1]);
 if(id&&item[1]===key&&['users','workspaces'].includes(key)){if(mode||extra.length)throw new Error('无效的管理详情地址');return key==='users'?adminPages.user(id):adminPages.workspace(id);}
 if(id&&item[1]===key&&['shared','submissions'].includes(key)){if(mode||extra.length)throw new Error('无效的共享详情地址');return key==='shared'?sharingPages.sharedDetail(id):sharingPages.submissionDetail(id);}
 if(id&&item[1]===key&&key==='search'){if(extra.length||!mode)throw new Error('无效的检索详情地址');return searchPages.detail(id,mode);}
 if(id&&item[1]===key&&['books','tasks','cards'].includes(key)){
 if(!/^[0-9a-f-]{36}$/i.test(id))throw new Error('无效的详情地址');
 if(extra.length||(mode&&!((key==='cards'&&['edit','evidence','history','relations'].includes(mode))||(key==='books'&&mode==='preview'))))throw new Error('无效的详情地址');
 if(key==='cards')return ({edit:cardPages.edit,evidence:cardPages.evidence,history:cardPages.history,relations:cardPages.relations}[mode]||cardPages.detail)(id);
 if(key==='books'&&mode==='preview')return bookPreviewPage(id);
 if(key==='tasks')return taskDetail(id);
 const generation=viewId,book=await api(base()+'/books/'+id);if(generation!==viewId)return;return bookDetail(book);
 }
 await item[4]();
}
function go(key){if(workspace&&spaces.length>1&&/^(books|tasks|cards|search|submissions|candidates)(\/|\?|$)/.test(key))key+=(key.includes('?')?'&':'?')+'workspace='+encodeURIComponent(workspace.id);if(location.hash==='#'+key)return route();location.hash='#'+key;}
window.addEventListener('hashchange',()=>route().catch(report));
window.addEventListener('beforeunload',event=>{if(dirtyCheck?.()){event.preventDefault();event.returnValue='';}});
async function mayLeave(){return !dirtyCheck?.()||await confirmAction('离开编辑页面','当前修改尚未保存，离开后将丢失。确认放弃未保存内容？');}
function badge(value){const [label,tone]=statePresentation(value);return h('span',label,{class:('pill badge '+tone).trim()});}
function empty(text){return h('p',text,{class:'empty-state'});}
function sourceLabel(generation){
 if(!generation)return '生成来源未记录';
 const method=generation.method||generation.generation_method||'';
 if(method==='authorized-cloud-v1')return `云模型总结 · ${generation.model||'模型未记录'}`;
 if(/ollama/.test(method))return `本地模型 · ${generation.model||method}`;
 if(/extract/.test(method))return '本地抽取（非模型总结）';
 return `生成方式：${method||'未记录'}${generation.model?' · '+generation.model:''}`;
}
function tablePanel(main,items,columns,{searchKeys=[],statusKey='status',limit=100}={}){
 const panel=h('section',null,{class:'panel'}),toolbar=h('div',null,{class:'toolbar'}),query=h('input',null,{type:'search',placeholder:'搜索当前加载记录','aria-label':'搜索当前加载记录'}),filter=h('select',null,{'aria-label':'筛选状态'}),summary=h('p','',{class:'muted','aria-live':'polite'}),wrap=h('div',null,{class:'table-scroll'}),table=h('table'),thead=h('thead'),head=h('tr'),body=h('tbody'),footer=h('div',null,{class:'pagination'});let page=0;
 filter.append(h('option','全部状态',{value:''}));for(const status of [...new Set(items.map(item=>item[statusKey]).filter(Boolean))])filter.append(h('option',statePresentation(status)[0],{value:status}));
 for(const column of columns)head.append(h('th',column[0],{scope:'col'}));thead.append(head);table.append(thead,body);wrap.append(table);toolbar.append(query,filter);panel.append(toolbar,summary,wrap,footer);main.append(panel);
 function draw(){const matched=items.filter(item=>(!filter.value||item[statusKey]===filter.value)&&(!query.value||searchKeys.some(key=>String(item[key]||'').toLocaleLowerCase().includes(query.value.toLocaleLowerCase()))));const pages=Math.max(1,Math.ceil(matched.length/10));page=Math.min(page,pages-1);body.replaceChildren();
 for(const item of matched.slice(page*10,page*10+10)){const row=h('tr');for(const [,render]of columns){const cell=h('td'),value=render(item);cell.append(typeof value==='string'?h('span',value):value);row.append(cell);}body.append(row);}
 if(!matched.length){const row=h('tr'),cell=h('td','没有匹配记录',{colspan:String(columns.length),class:'empty-state'});row.append(cell);body.append(row);}
 summary.textContent=`已加载 ${items.length} 条，匹配 ${matched.length} 条；筛选和分页仅作用于已加载记录。${items.length>=limit?'已达接口上限，可能还有更多记录。':''}`;
 const prev=button('上一页',()=>{page--;draw();}),next=button('下一页',()=>{page++;draw();});prev.disabled=page===0;next.disabled=page===pages-1;footer.replaceChildren(h('span',`第 ${page+1} / ${pages} 页`),prev,next);
 }query.oninput=filter.onchange=()=>{page=0;draw();};draw();return panel;
}
function actions(...buttons){const group=h('div',null,{class:'row-actions'});group.append(...buttons);return group;}
async function confirmAction(title,message){
 return new Promise(resolve=>{const previous=document.activeElement,dialog=h('dialog',null,{'aria-labelledby':'confirm-title'}),form=h('form',null,{method:'dialog'}),cancel=button('取消',()=>finish(false)),accept=button('确认',()=>finish(true));
 function finish(value){dialog.close();dialog.remove();previous?.focus();resolve(value);}accept.classList.add('primary');form.append(h('h2',title,{id:'confirm-title'}),h('p',message),actions(cancel,accept));dialog.append(form);dialog.addEventListener('cancel',event=>{event.preventDefault();finish(false);});document.body.append(dialog);dialog.showModal();cancel.focus();});
}
function pageActions(main,...buttons){main.pageActions.append(...buttons);}
function statCard(label,value,note,icon){const card=h('article',null,{class:'card stat'}),body=h('div');body.append(h('div',label,{class:'label'}),h('div',String(value),{class:'num'}),h('div',note,{class:'delta'}));card.append(body,h('div',icon,{class:'stat-icon','aria-hidden':'true'}));return card;}
function frame(title){
 if(stream)stream.abort();stream=null;viewId++;
 dirtyCheck=null;renderedHash=location.hash;
 root.replaceChildren();
 const main=h('main',null,{id:'main-content',tabindex:'-1',class:token?'content':'login-panel'});
 if(!token){root.append(main);main.append(h('div','B',{class:'logo'}),h('h1','BrainHub'),h('p','让阅读成为可追溯的知识积累',{class:'muted'}));}
 else{
 const app=h('div',null,{class:'app'}),side=h('aside',null,{class:'sidebar'}),brand=h('div',null,{class:'brand'}),nav=h('nav',null,{'aria-label':'主导航'}),shell=h('div',null,{class:'main main-shell'}),top=h('header',null,{class:'topbar'}),role=selectedRole(),meta=ROLE_META[role];
 const brandText=h('div');brandText.append(h('strong','BrainHub'),h('small','KNOWLEDGE DISTILLATION'));brand.append(h('span','B',{class:'logo'}),brandText);side.append(brand);
 const rolebox=h('div',null,{class:'rolebox'}),selector=h('select',null,{id:'authorized-role','aria-label':'当前身份'});for(const item of roles.filter(value=>ROLE_META[value]))selector.append(h('option',ROLE_META[item].name,{value:item}));selector.value=role;selector.onchange=async()=>{const next=selector.value;if(!roles.includes(next)||!ROLE_META[next]){selector.value=role;return;}if(!await mayLeave()){selector.value=role;return;}dirtyCheck=null;activeRole=next;history.replaceState(null,'','#'+navItems()[0][1]);route().catch(report);};rolebox.append(h('label','当前身份',{for:'authorized-role'}),selector);
 if(workspace&&role==='user'){const select=h('select',null,{id:'workspace-select','aria-label':'切换工作空间'});for(const space of spaces)select.append(h('option',space.name,{value:space.id}));select.value=workspace.id;select.onchange=async()=>{const target=spaces.find(space=>space.id===select.value);if(!target){select.value=workspace.id;return;}if(!await mayLeave()){select.value=workspace.id;return;}dirtyCheck=null;workspace=target;route().catch(report);};rolebox.append(h('label','工作空间',{for:'workspace-select'}),select);}side.append(rolebox);let group='',groupNav=null;
 const key=location.hash.slice(1).split('?')[0].split('/')[0],parent={imports:'exports',zip:'exports',archives:'exports',candidates:'cards',governance:'users',operations:role==='ops'?'opsHome':'adminHome'}[key]||key;
 for(const [section,key,icon,label]of navItems()){if(group!==section){nav.append(h('div',section,{class:'nav-label'}));groupNav=h('div',null,{class:'nav'});nav.append(groupNav);group=section;}const link=h('a',null,{href:'#'+key,class:'nav-link'});link.append(h('span',icon,{class:'ico','aria-hidden':'true'}),h('span',label));if(parent===key)link.setAttribute('aria-current','page');groupNav.append(link);}
 side.append(nav,h('p','BrainHub V3.0 · 开发环境\n私人空间隔离 · 共享须审核',{class:'side-bottom'}));const crumb=h('div','BrainHub / ',{class:'crumb'});crumb.append(h('b',title));top.append(crumb);
 const controls=h('div',null,{class:'top-actions'});controls.append(h('span','V3.0 · 开发环境',{class:'env'}),h('span',meta?.name||'未知身份',{class:'role-name'}),h('div',meta?.avatar||'?',{class:'avatar','aria-label':'当前身份头像'}));
 controls.append(button('修改密码',()=>adminPages.password()));
 controls.append(button('退出',async()=>{if(!await mayLeave())return;await api('/auth/logout',{method:'POST'});token=null;workspace=null;roles=[];spaces=[];activeRole=null;passwordRequired=false;login();},'small'));top.append(controls);shell.append(top,main);app.append(side,shell);const skip=h('a','跳转到主要内容',{href:'#main-content',class:'skip-link'});skip.onclick=event=>{event.preventDefault();main.focus();};root.append(skip,app);
 }
 main.append(h('div','',{id:'notice',role:'alert',tabindex:'-1'}));const heading=h('div',null,{class:'page-head'}),headingText=h('div'),[key,id]=location.hash.slice(1).split('?')[0].split('/'),meta=!id&&PAGE_META[key];if(meta)headingText.append(h('div',meta[0],{class:'eyebrow'}));headingText.append(h(token?'h1':'h2',meta?meta[1]:title));const description=meta?meta[2]:descriptions[title];if(description)headingText.append(h('p',description));main.pageActions=h('div',null,{class:'actions'});main.headingText=headingText;heading.append(headingText,main.pageActions);main.append(heading);return main;
}
async function home(){
 const main=frame('工作台'),generation=viewId,loading=empty('正在加载当前工作空间…');main.append(loading);
 const [bookPage,taskPage,cardPage,submissionPage]=await Promise.all([api(base()+'/books?limit=100'),api(base()+'/tasks?limit=100'),api(base()+'/cards'),api(base()+'/submissions')]);if(generation!==viewId)return;loading.remove();
 pageActions(main,button('⌕ 搜索知识',()=>go('search')),button('＋ 添加书籍',()=>go('books'),'primary'));main.append(h('p','当前为已加载数据概览，不是全量统计。配额与最近动态接口未接入，不显示推测数值。',{class:'implementation-note'}));
 const stats=h('section',null,{class:'grid stats','aria-label':'已加载数据概览'});for(const [label,value,icon]of [['已加载书籍',bookPage.items.length,'▤'],['已加载蒸馏任务',taskPage.items.length,'◷'],['已加载私人卡片',cardPage.items.length,'▧'],['已加载共享申请',submissionPage.items.length,'◇']])stats.append(statCard(label,value,'仅当前接口返回记录，非全量',''+icon));main.append(stats);
 const first=h('div',null,{class:'grid two'}),recent=h('section',null,{class:'card'}),activity=h('section',null,{class:'card'});recent.append(sectionTitle('最近蒸馏任务',button('查看全部 →',()=>go('tasks'),'small')));for(const task of taskPage.items.slice(0,3)){const row=h('div',null,{class:'list-row'}),text=h('div',null,{class:'row-main'});const book=bookPage.items.find(book=>book.id===task.book_id);text.append(h('b',task.title||({parse:'资料解析',distill:'知识蒸馏'}[task.kind]||task.kind)),h('small',`${book?.title||'来源书籍未返回'} · ${task.created_at||'时间未返回'}`),h('progress',null,{value:String(task.progress),max:'100','aria-label':'任务进度'}));row.append(h('div','AI',{class:'file-ico'}),text,badge(task.status),button('详情',()=>go('tasks/'+task.id),'small'));recent.append(row);}if(!taskPage.items.length)recent.append(empty('暂无任务，先上传并解析一本书籍。'));activity.append(sectionTitle('最近动态',h('span','仅本人可见')),empty('最近动态接口未接入，暂无可展示数据。'));first.append(recent,activity);
 const second=h('div',null,{class:'grid two'}),knowledge=h('section',null,{class:'card'}),quota=h('section',null,{class:'card'});knowledge.append(sectionTitle('最近编辑的知识卡片',button('全部卡片 →',()=>go('cards'),'small')));for(const card of [...cardPage.items].sort((a,b)=>String(b.updated_at||'').localeCompare(String(a.updated_at||''))).slice(0,2)){const row=h('div',null,{class:'list-row'}),text=h('div',null,{class:'row-main'});text.append(h('b',card.title),h('small',card.updated_at||'更新时间未返回'));row.append(h('div','卡',{class:'file-ico'}),text,button('详情',()=>go('cards/'+card.id),'small'));knowledge.append(row);}if(!cardPage.items.length)knowledge.append(empty('暂无卡片。AI 候选须经人工核对后发布。'));quota.append(sectionTitle('空间使用情况',h('span','个人配额')));for(const name of ['文件存储','本月模型用量','并发任务']){const row=h('div',null,{class:'quota-row'}),label=h('div',null,{class:'quota-title'});label.append(h('span',name),h('span','未接入'));row.append(label,h('div',null,{class:'quota-track','aria-hidden':'true'}));quota.append(row);}second.append(knowledge,quota);main.append(first,h('div','',{class:'section-gap'}),second,h('p','权限提示：当前工作台只展示本人的私人空间；共享知识通过独立审核副本访问。',{class:'role-note'}));
}
function sectionTitle(title,right){const head=h('div',null,{class:'section-title'});head.append(h('h3',title));if(right)head.append(right);return head;}
function detailHeading(main,eyebrow){const items=[...main.headingText.children];main.headingText.replaceChildren(h('div',eyebrow,{class:'eyebrow'}),...items);}
function keyValues(panel,rows){for(const [label,value]of rows){const row=h('div',null,{class:'kv'});row.append(h('b',label),typeof value==='string'?h('span',value):value);panel.append(row);}}
function detailBox(title){const box=h('section',null,{class:'detail-box'});box.append(h('h3',title));return box;}
async function pendingDesign(key){
 const meta=PAGE_META[key],main=frame(meta[1]);main.append(h('p','页面已按原型纳入导航，业务界面和数据尚未完成集成。本页不计为功能交付。',{class:'implementation-note'}));
 const blocks={reviewHome:['待处理申请','审核准则'],queue:['申请队列','审核管理'],reviewHistory:['本人审核记录'],adminHome:['平台业务概况','管理员职责边界'],users:['用户列表','账号操作'],workspaces:['空间列表','成员与容量元数据'],sharedAdmin:['共享发布版本','内容治理'],models:['模型供应商与路由','配额策略'],adminTasks:['任务队列','执行元数据'],audit:['审计事件','查询条件'],opsHome:['服务状态','运维告警'],health:['服务健康列表','最近检查'],backups:['备份对象与保留策略','最近校验'],auditHome:['重点审计事项','风险事件'],accessReview:['受控访问工单','授权范围与期限']};
 const grid=h('div',null,{class:'grid two'});for(const name of blocks[key]||[]){const panel=h('section',null,{class:'card'});panel.append(sectionTitle(name),empty('未接入，不显示演示记录。'));grid.append(panel);}main.append(grid);
 if(selectedRole()==='admin'&&['users','models'].includes(key))pageActions(main,button('打开现有治理审批工具',()=>go('governance')));
 if(['admin','ops'].includes(selectedRole())&&['adminHome','adminTasks','opsHome','health'].includes(key))pageActions(main,button('打开现有运行元数据工具',()=>go('operations')));
}
async function exportsPage(){
 const main=frame('导入与导出'),grid=h('div',null,{class:'grid two'}),out=h('section',null,{class:'card'}),input=h('section',null,{class:'card'});out.append(sectionTitle('导出选项',h('span','按权限过滤')));for(const [name,options]of [['导出范围',['已发布私人知识卡片']],['格式',['Markdown + 附件 ZIP']],['来源定位',['遵循导出包服务端策略']]]){const field=h('div',null,{class:'field'}),select=h('select',null,{'aria-label':name,disabled:''});for(const text of options)select.append(h('option',text));field.append(h('label',name),select);out.append(field);}const create=button('创建导出任务',()=>{});create.disabled=true;create.setAttribute('title','批量导出任务接口未接入');out.append(create,h('p','批量范围、JSON 包及导出任务未接入。已发布单卡下载可在卡片详情执行。',{class:'implementation-note'}),button('选择已发布卡片',()=>go('cards')));
 input.append(sectionTitle('导入知识包',h('span','冲突预览')),h('p','导入创建新待审修订，不覆盖已发布正文。请选择已接入的受控导入流程。'),actions(button('Markdown 预检与导入',()=>go('imports')),button('ZIP 差异与冲突预览',()=>go('zip'))),h('p','进入子页选择文件、查看预检与差异，确认后仅创建待审内容；输入变更必须重新预检。',{class:'implementation-note'}));grid.append(out,input);main.append(grid,h('p','首期不做本地 Git 自动双向同步，外部编辑通过受控导入提案写回数据库。',{class:'role-note'}));pageActions(main,button('查看归档任务',()=>go('archives')));
}
async function accountPage(){const main=frame('账号与配额'),generation=viewId,me=await api('/auth/me');if(generation!==viewId)return;const grid=h('div',null,{class:'grid two'}),account=h('section',null,{class:'card'}),quota=h('section',null,{class:'card'});account.append(sectionTitle('账号信息'));for(const [label,value]of [['用户 ID',me.user_id||'未返回'],['当前角色',roles.map(role=>ROLE_META[role]?.name||role).join('、')],['默认工作空间',workspace?.name||'未返回']]){const row=h('div',null,{class:'kv'});row.append(h('b',label),h('span',value));account.append(row);}const security=button('修改本人密码',()=>adminPages.password());account.append(security);quota.append(sectionTitle('个人配额'));for(const name of ['文件存储','月 Token','并发任务']){const row=h('div',null,{class:'kv'});row.append(h('b',name),h('span','未接入'));quota.append(row);}grid.append(account,quota);main.append(grid,h('p','邮箱、最近登录、MFA 设置和实际配额尚未接入，不显示样例值。',{class:'implementation-note'}));}
function login(){
 const main=frame('登录'), form=h('form'), user=h('input',null,{name:'login_name',placeholder:'登录名',autocomplete:'username',required:''}),pass=h('input',null,{name:'password',type:'password',placeholder:'密码',autocomplete:'current-password',required:''});
 const submit=h('button','登录');submit.type='submit';form.append(h('label','登录名'),user,h('label','密码'),pass,submit);main.append(form,h('p','使用受保护的限时会话，刷新可恢复；退出或改密后失效，不保存浏览器永久令牌。'));
 form.onsubmit=async event=>{event.preventDefault();submit.disabled=true;try{const data=await api('/auth/login',{method:'POST',body:{login_name:user.value,password:pass.value}});token=data.access_token;pass.value='';const me=await api('/auth/me');roles=me.roles;passwordRequired=Boolean(me.must_change_password);if(passwordRequired)return adminPages.password(true);
  if(roles.includes('user')){spaces=(await api('/workspaces')).items;workspace=spaces[0]||null;if(!workspace)activeRole=roles.find(r=>r!=='user')||'user';}try{await route();}catch(error){frame('页面加载失败');report(error);}}catch(error){token=null;workspace=null;roles=[];spaces=[];login();report(error);}finally{submit.disabled=false;}};
}
const base=()=>`/workspaces/${workspace.id}`;
async function books(){
 const main=frame('我的书籍'),generation=viewId;pageActions(main,button('＋ 上传资料',openCreateBook,'primary'));main.append(h('p','隐私范围：仅当前私人工作空间。先建立书籍记录，再在详情中上传并执行服务端校验。',{class:'notice'}));
 const page=await api(base()+'/books?limit=100');if(viewId!==generation)return;
 tablePanel(main,page.items,[['书籍 / 资料',book=>book.title],['文件信息',()=> '文件与目录信息未接入'],['解析状态',()=> '未接入（业务状态不代表解析结果）'],['最近任务',()=> '未接入'],['更新时间',book=>book.updated_at||'未记录'],['操作',book=>actions(badge(book.status),button('详情',()=>go('books/'+book.id)),button('预览',()=>go('books/'+book.id+'/preview')))]],{searchKeys:['title']});
}
function formDialog(title,description){const previous=document.activeElement,dialog=h('dialog',null,{'aria-labelledby':'form-dialog-title'}),form=h('form'),error=h('p','',{role:'alert'});let closed=false;const close=()=>{closed=true;dialog.close();dialog.remove();previous?.focus();};dialog.append(h('h2',title,{id:'form-dialog-title'}),h('p',description),error,form);dialog.addEventListener('cancel',event=>{event.preventDefault();close();});document.body.append(dialog);dialog.showModal();return {dialog,form,error,close,live:()=>!closed};}
function openCreateBook(){const generation=viewId,path=base(),ui=formDialog('上传资料','先建立书籍记录，随后进入详情选择文件。仅支持已获授权且不含敏感信息的资料。'),title=h('input',null,{id:'new-book-title',required:'',maxlength:'300',placeholder:'书籍 / 资料名称'}),submit=h('button','创建并选择文件',{class:'btn primary'});submit.type='submit';ui.form.append(h('label','书籍 / 资料名称',{for:'new-book-title'}),title,actions(button('取消',ui.close),submit));title.focus();ui.form.onsubmit=async event=>{event.preventDefault();if(submit.disabled||!ui.live())return;if(generation!==viewId){ui.error.textContent='页面或空间已切换，请关闭后重新操作。';return;}const name=title.value.trim();if(!name){ui.error.textContent='请输入书籍名称。';return;}submit.disabled=true;try{const book=await api(path+'/books',{method:'POST',body:{title:name}});if(!ui.live()||generation!==viewId)return;ui.close();go('books/'+book.id);}catch(error){ui.error.textContent=error.message;}finally{submit.disabled=false;}};}
async function openTask(){const generation=viewId,path=base(),ui=formDialog('新建蒸馏任务','仅处理当前私人空间的书籍。模型由服务端配置；创建蒸馏前会再次确认外发与费用风险。');ui.form.append(h('p','正在读取当前空间书籍…'));try{const page=await api(path+'/books?limit=100');if(!ui.live()||generation!==viewId){ui.close();return;}ui.form.replaceChildren();const book=h('select',null,{id:'task-book','aria-label':'来源书籍'});for(const item of page.items)book.append(h('option',item.title,{value:item.id}));if(page.items.length)book.value=page.items[0].id;const submit=h('button','下一步：确认蒸馏',{class:'btn primary'});submit.type='submit';submit.disabled=!page.items.length;ui.form.append(h('label','来源书籍',{for:'task-book'}),book,h('p',page.items.length>=100?'仅加载前 100 本，可从对应书籍详情创建任务。':'下一步选择本地或云模型；云模型需要空间许可及本书明确授权。',{class:'muted'}),actions(button('取消',ui.close),submit));book.focus();ui.form.onsubmit=async event=>{event.preventDefault();if(submit.disabled||!ui.live())return;if(generation!==viewId){ui.error.textContent='页面或空间已切换，请重新打开。';return;}if(!page.items.some(item=>item.id===book.value)){ui.error.textContent='请选择当前空间的书籍。';return;}submit.disabled=true;const id=book.value;ui.close();await createTask(id,'distill');};}catch(error){if(ui.live())ui.error.textContent=error.message;}}
async function bookDetail(book){
 const main=frame(book.title),generation=viewId,path=base(),file=h('input',null,{type:'file',accept:'.txt,.md,.pdf,.docx','aria-label':'选择书籍文件'}),progress=h('p','请选择文件（最大 32 MiB）。'),upload=button('上传并校验',async()=>{
   const selected=file.files[0];if(!selected)throw new Error('请选择文件');if(selected.size>32*1024*1024)throw new Error('文件超过 32 MiB');upload.disabled=true;
   try{progress.textContent='计算文件 Hash…';const content=await selected.arrayBuffer(),digest=await crypto.subtle.digest('SHA-256',content),sha256=Array.from(new Uint8Array(digest)).map(b=>b.toString(16).padStart(2,'0')).join('');
   if(generation!==viewId)return;const session=await api(path+`/books/${book.id}/uploads`,{method:'POST',body:{filename:selected.name,content_type:selected.type||'application/octet-stream',expected_size:selected.size,expected_sha256:sha256}});
   if(generation!==viewId)return;progress.textContent='上传中…';await api(path+`/uploads/${session.id}/content`,{method:'PUT',body:content,headers:{'Content-Type':'application/octet-stream'}});
   if(generation!==viewId)return;progress.textContent='服务端 Hash、检疫与文档结构校验中…';const completed=await api(path+`/uploads/${session.id}/complete`,{method:'POST',body:{}});progress.textContent=`上传已验证：${completed.size_bytes} 字节。${completed.validation==='clamav+structural-v1'?'已通过 ClamAV 和文档结构校验。':'仅完成结构校验，不代表可信防病毒扫描通过。'}`;
   }finally{upload.disabled=false;}
 });detailHeading(main,'LIBRARY / BOOK DETAIL');const download=button('下载原文件',()=>{});download.disabled=true;download.setAttribute('title','原文件下载接口尚未接入');pageActions(main,button('返回书籍列表',()=>go('books')),button('预览',()=>go('books/'+book.id+'/preview')),download,button('发起蒸馏',()=>createTask(book.id,'distill'),'primary'));
 const grid=h('div',null,{class:'detail-grid'}),left=h('div'),metadata=detailBox('资料概览'),panel=detailBox('解析与管理'),related=detailBox('关联蒸馏任务');keyValues(metadata,[['书籍名称',book.title],['业务状态',badge(book.status)],['修订版本：',String(book.version??'未记录')],['更新时间',book.updated_at||'未记录'],['文件 / 大小 / 校验','文件元数据读取未接入'],['解析状态','请加载下方解析快照查看；业务状态不代表解析成功'],['存储位置','私人对象存储（不暴露对象键）']]);bookStructurePanel(metadata,book);
 const relatedBody=h('div');relatedBody.append(empty('点击加载当前已加载集内的关联任务；不读取其它空间。'));const loadRelated=button('加载关联任务',async()=>{if(generation!==viewId)return;loadRelated.disabled=true;try{const page=await api(path+'/tasks?limit=100');if(generation!==viewId)return;relatedBody.replaceChildren();const items=page.items.filter(task=>task.book_id===book.id);if(!items.length)relatedBody.append(empty('当前加载集无关联任务。'));for(const task of items){const row=h('div',null,{class:'list-row'}),body=h('div',null,{class:'row-main'});body.append(h('b',task.kind==='distill'?'知识蒸馏':'文档解析'),h('small',task.id));row.append(body,badge(task.status),button('详情',()=>go('tasks/'+task.id)));relatedBody.append(row);}relatedBody.append(h('p','仅前 100 条任务中的当前书籍记录，不是全量关联查询。',{class:'muted'}));}finally{loadRelated.disabled=false;}});related.append(loadRelated,relatedBody);
 panel.append(h('p','原始文件与解析文本仅当前私人空间可见。支持 TXT、Markdown、PDF、DOCX。',{class:'muted'}),file,upload,progress,button('开始解析',()=>createTask(book.id,'parse')));panel.append(button('文档预览',()=>go('books/'+book.id+'/preview')));for(const name of ['编辑元数据','删除资料']){const control=button(name,()=>{});control.disabled=true;control.setAttribute('title','对应授权接口尚未接入');panel.append(control);}left.append(metadata,h('div','',{class:'section-gap'}),related);grid.append(left,panel);main.append(grid);
}
async function createTask(id,kind){
 const generation=viewId,path=base();
 if(kind!=='distill'){const task=await api(path+`/books/${id}/${kind}`,{method:'POST',body:{payload:{}}});if(generation===viewId)go('tasks/'+task.id);return;}
 const options=await api(path+`/books/${id}/distillation-options`);if(generation!==viewId)return;
 const ui=formDialog('选择蒸馏模型与资料授权','结果仅进入待审 Inbox，不会自动发布。'),model=h('select',null,{'aria-label':'蒸馏模型'}),local=h('option','本地模型（不发送至云服务）',{value:'local-ollama'});model.append(local);
 if(options.cloud_enabled)model.append(h('option','百炼 qwen-plus（云端）',{value:'authorized-cloud'}));model.value='local-ollama';
 const consent=h('input',null,{type:'checkbox','aria-label':'确认云端处理授权'}),label=h('label'),notice=h('p','云端会将本书解析片段发送至阿里云百炼，用于生成知识草稿并产生费用。请确认有处理权限，且资料不含项目、账号、个人信息等敏感内容。撤销只阻止后续批次，无法收回已发送内容。'),submit=h('button','确认创建任务',{class:'btn primary'});submit.type='submit';label.append(consent,h('span','我确认有权处理本书，并允许将当前版本发送到上述云服务。'));
 if(Number.isInteger(options.chunks_total)){ui.form.append(h('p',`全文 ${options.chunks_total} 个分块，约 ${options.batches_total} 批；预算预占约 ${options.reservation_tokens_total} tokens（不是实际账单）。每日上限 ${options.daily_token_limit}，今日已预占 ${options.today_reserved_tokens}。`));if(options.reservation_tokens_total>options.daily_token_limit-options.today_reserved_tokens)ui.form.append(h('p','当前预算不足以保证一次完成全文：可能在中途因配额停止，需要跨日重试或由管理员独立调整配额。不会自动提额或绕过预算。',{class:'notice'}));}
 ui.form.append(h('label','蒸馏模型'),model,notice,label,actions(button('取消',ui.close)),h('p',options.cloud_enabled?'授权绑定本次任务与当前文档版本；重试仍重新检查权限。':'此空间未开放云模型，请联系系统管理员或运维。'),submit);let busy=false;
 ui.form.onsubmit=async event=>{event.preventDefault();if(busy||generation!==viewId||!ui.live())return;if(model.value==='authorized-cloud'&&!consent.checked){ui.error.textContent='必须明确勾选本书的云端处理授权。';return;}busy=true;submit.disabled=true;try{const task=await api(path+`/books/${id}/distill`,{method:'POST',body:{payload:{},model_backend:model.value,cloud_consent:model.value==='authorized-cloud'&&consent.checked,document_sha256:options.document_sha256}});ui.close();if(generation===viewId)go('tasks/'+task.id);}catch(error){if(ui.live())ui.error.textContent=error.message;}finally{busy=false;submit.disabled=false;}};
}
async function tasks(){
 const main=frame('任务'),generation=viewId;pageActions(main,button('刷新',tasks),button('＋ 新建蒸馏任务',openTask,'primary'));const page=await api(base()+'/tasks?limit=100');if(generation!==viewId)return;
 const stats=h('div',null,{class:'grid stats'});for(const [label,value,icon]of [['已加载任务',page.items.length,'◷'],['处理中',page.items.filter(item=>item.status==='running').length,'↻'],['已完成',page.items.filter(item=>item.status==='succeeded').length,'✓'],['失败',page.items.filter(item=>item.status==='failed').length,'!']])stats.append(statCard(label,value,'仅当前已加载记录，不是全量统计',icon));main.append(stats);
 tablePanel(main,page.items,[['任务',task=>{const cell=h('div');cell.append(h('strong',task.kind==='distill'?'知识蒸馏':task.kind==='parse'?'文档解析':task.kind),h('small',task.id));return cell;}],['来源书籍',task=>task.book_id||'未记录'],['进度',task=>{const cell=h('div');cell.append(h('span',`${task.progress??0}%`),h('progress',null,{max:'100',value:String(task.progress??0),'aria-label':'任务进度'}));return cell;}],['状态',task=>badge(task.status)],['创建时间',task=>task.created_at||'未记录'],['操作',task=>button('查看详情',()=>go('tasks/'+task.id))]],{searchKeys:['kind','id','book_id']});
}
function bookStructurePanel(container,book){
 const generation=viewId,path=base(),output=h('section',null,{class:'panel'}),load=button('加载目录与解析预览',()=>read()),state=h('p','按需读取解析快照，不会调用模型。');let documentId=null,serial=0;
 container.append(output);output.append(h('h3','目录、章节与正文预览'),load,state);
 async function read(section=null,offset=0,latest=false){
  const request=++serial;if(generation!==viewId)return;load.disabled=true;state.textContent='加载解析结构…';
  const query=new URLSearchParams();if(documentId&&!latest)query.set('document_id',documentId);if(section)query.set('section_id',section);if(offset)query.set('offset',String(offset));
  try{const data=await api(path+`/books/${book.id}/structure`+(query.size?'?'+query:''));if(generation!==viewId||request!==serial)return;documentId=data.document_id;const structure=data.structure||{},sections=structure.sections||[],sourceNames={'pdf-bookmark':'PDF 自带书签','body-heading-candidate':'正文标题候选','document-heading':'文档标题样式'},choices=h('select',null,{'aria-label':'章节范围'}),preview=h('div');choices.append(h('option','全部正文片段',{value:''}));for(const item of sections){const range=item.page_start?`物理页 ${item.page_start}–${item.page_end}`:`段落 ${item.paragraph_start}–${item.paragraph_end}`;choices.append(h('option',`${'　'.repeat(Math.min(6,item.level-1))}${item.title} · ${range} · ${sourceNames[item.source]||item.source} · 待核对`,{value:item.id}));}choices.value=section||'';choices.onchange=()=>read(choices.value||null);output.replaceChildren(h('h3','目录、章节与正文预览'),load,state);state.textContent=`解析版本 ${documentId} · ${data.parser_version||'未记录'} · ${sections.length} 个章节候选 · 当前范围 ${data.chunks_total} 个片段`;output.append(h('p','章节候选尚未人工确认。PDF 范围按物理页关联，不代表同页内容的精确章节归属；页眉页脚和目录噪声尚未自动排除。',{class:'callout'}));for(const warning of structure.warnings||[])output.append(h('p',warning,{class:'muted'}));if(!sections.length)output.append(empty(structure.status==='legacy'?'旧解析没有结构信息。请使用“开始解析”生成新快照，原草稿仍绑定旧版本。':'未识别到章节结构，不会用分块编号冒充章节。'));output.append(choices,button('读取最新解析版本',()=>read(null,0,true)));const controls=actions();if(offset)controls.append(button('上一页片段',()=>read(section,Math.max(0,offset-20))));if(data.next_offset!==null&&data.next_offset!==undefined)controls.append(button('下一页片段',()=>read(section,data.next_offset)));output.append(controls,preview);for(const chunk of data.items||[]){const article=h('article'),locator=chunk.locator||{};article.append(h('h4',`片段 ${chunk.ordinal+1}`),h('small',Object.entries(locator).map(([key,value])=>`${key}: ${Array.isArray(value)?value.join(' / '):String(value)}`).join(' · ')),h('pre',chunk.content));preview.append(article);}if(!data.items?.length)preview.append(empty('该范围没有可提取正文。'));}
  catch(error){if(generation===viewId&&request===serial){state.textContent=error.code==='PARSE_REQUIRED'?'尚无解析结果，请先上传并开始解析。':error.message;}}
  finally{if(generation===viewId&&request===serial)load.disabled=false;}
 }
}
async function taskDetail(id){
 const main=frame('任务详情'),generation=viewId,path=base(),status=h('p','加载中…'),meter=h('progress',null,{max:'100',value:'0','aria-label':'任务进度'}),events=h('ol'),cancel=button('取消任务',async()=>{if(!await confirmAction('取消任务','取消请求可能在当前模型调用完成后才生效。')||generation!==viewId)return;await api(path+`/tasks/${id}/cancel`,{method:'POST'});if(generation===viewId)await refresh();}),retry=button('重试',async()=>{if(!await confirmAction('重试任务','服务端将按当前配置重新执行；若使用云模型，资料会外发并产生费用。仅对已获授权且不含敏感信息的资料重试。')||generation!==viewId)return;await api(path+`/tasks/${id}/retry`,{method:'POST'});if(generation===viewId)await taskDetail(id);});
 cancel.disabled=true;retry.disabled=true;detailHeading(main,'DISTILLATION / TASK DETAIL');const revokeCloud=button('撤销云处理授权',async()=>{if(!await confirmAction('撤销云处理授权','只阻止后续批次，无法收回已发送内容。')||generation!==viewId)return;await api(path+`/tasks/${id}/revoke-cloud`,{method:'POST'});if(generation===viewId)await refresh();});revokeCloud.disabled=true;pageActions(main,button('返回任务列表',()=>go('tasks')),cancel,retry,revokeCloud);const stats=h('div',null,{class:'grid stats'}),grid=h('div',null,{class:'detail-grid'}),left=h('div'),stages=detailBox('任务执行阶段'),products=detailBox('任务产物'),logs=detailBox('执行日志'),metadata=detailBox('任务元数据');stages.append(status,meter,h('p','仅显示服务端进度；尚无阶段契约，不按百分比推断解析、蒸馏或证据对齐已完成。',{class:'implementation-note'}));products.append(button('查看本任务草稿与证据',()=>go('candidates?task='+encodeURIComponent(id))),button('查看工作空间待审 Inbox',()=>go('candidates')));const coverageInfo=h('p'),batchRows=h('div');products.append(coverageInfo,h('h3','最近 20 个已提交批次'),batchRows,h('p','仅展示已提交结果；当前模型请求尚未返回的内容不可见。片段已处理不代表知识质量已通过审核。',{class:'muted'}));logs.append(h('h3','事件时间线'),events);left.append(stages,h('div','',{class:'section-gap'}),products,h('div','',{class:'section-gap'}),logs);grid.append(left,metadata);main.append(stats,grid);
 async function refresh(){if(generation!==viewId)return null;const task=await api(path+`/tasks/${id}`);if(generation!==viewId)return null;status.replaceChildren(badge(task.status));meter.value=task.progress??0;stats.replaceChildren(statCard('任务状态',statePresentation(task.status)[0],'服务端业务状态','◷'),statCard('执行进度',`${task.progress??0}%`,'服务端报告值','↻'),statCard('已生成候选卡片',String(task.coverage?.candidates_total??0),'仅本次任务，仍需人工审核','▧'),statCard('执行耗时','未接入','不推测模型执行时长','⌛'));const coverage=task.coverage||{};coverageInfo.textContent=coverage.chunks_total?`已处理 ${coverage.chunks_processed} / ${coverage.chunks_total} 个片段 · 已完成 ${coverage.batches_completed} / ${coverage.batches_total} 批 · 已生成 ${coverage.candidates_total??0} 张草稿`:'暂无已提交批次；排队中或首批尚未完成。';batchRows.replaceChildren();for(const batch of coverage.recent_batches||[]){const skipped=batch.skipped_source_indices||[];batchRows.append(h('p',`第 ${batch.batch_index+1} 批 · 片段 ${batch.chunk_start??'?'}–${batch.chunk_end??'?'}（从 0 开始，右端不含） · 草稿 ${batch.count??0} 张 · 跳过 ${skipped.length} 个 · 输入/输出 tokens ${batch.prompt_tokens??'未记录'}/${batch.completion_tokens??'未记录'}${skipped.length?' · 无合格证据的批内片段编号：'+skipped.join(', '):''}`));}metadata.replaceChildren(h('h3','任务元数据'));keyValues(metadata,[['任务 ID',task.id||id],['来源书籍',task.book_id||'未记录'],['创建时间',task.created_at||'未记录'],['执行次数',String(task.attempt??'未记录')],['策略 / 模型路由',task.model_backend||'历史默认策略'],['可见范围','私人工作空间'],['错误码',task.error_code||'无错误码']]);if(task.book_id)metadata.append(button('打开来源书籍',()=>go('books/'+task.book_id)));cancel.disabled=!['queued','running'].includes(task.status);retry.disabled=!['failed','cancelled'].includes(task.status);revokeCloud.disabled=task.model_backend!=='authorized-cloud';return task;}
 let cursor=0;const append=event=>{if(generation!==viewId||event.sequence<=cursor)return;cursor=event.sequence;events.append(h('li',`${event.sequence} · ${event.event_type} · ${event.progress??''}%`));};
 logs.append(button('读取已保存事件',async()=>{if(generation!==viewId)return;const page=await api(path+`/tasks/${id}/events?after=${cursor}`);if(generation!==viewId)return;page.items.forEach(append);if(!cursor)logs.append(empty('服务端暂无事件记录。'));}));
 const initial=await refresh();if(!initial||generation!==viewId||['succeeded','failed','cancelled'].includes(initial.status))return;const controller=new AbortController();stream=controller;
 async function watch(){
   while(!controller.signal.aborted&&generation===viewId){
    try{
     const response=await fetch('/api/v1'+path+`/tasks/${id}/events/stream`,{headers:{'X-BrainHub-Client':'web',...(token!=='cookie-session'?{Authorization:`Bearer ${token}`}:{}),'Last-Event-ID':String(cursor)},signal:controller.signal});
     if(!response.ok)throw new Error('stream unavailable');
     const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';
     try{while(!controller.signal.aborted&&generation===viewId){const chunk=await reader.read();if(chunk.done)break;buffer=consumeEvents(buffer+decoder.decode(chunk.value,{stream:true}),event=>{if(event.type==='access_revoked'){controller.abort();report(new Error('会话或任务访问权限已撤销'));return;}if(event.data.sequence)append(event.data);});if(await refresh()===null)return;}}finally{reader.cancel().catch(()=>{});}
    }catch(error){if(controller.signal.aborted||generation!==viewId)return;try{const page=await api(path+`/tasks/${id}/events?after=${cursor}`);page.items.forEach(append);}catch(failure){if(generation===viewId)report(failure);return;}}
    const task=await refresh();if(!task||['succeeded','failed','cancelled'].includes(task.status))return;
    await new Promise(resolve=>{const timeout=setTimeout(resolve,2000);controller.signal.addEventListener('abort',()=>{clearTimeout(timeout);resolve();},{once:true});});
   }
 }
 watch().catch(error=>{if(generation===viewId)report(error);});
}
async function candidates(offset=0){
 const main=frame('待审候选'),generation=viewId,taskId=new URLSearchParams(location.hash.split('?')[1]||'').get('task'),query=new URLSearchParams();if(taskId)query.set('task_id',taskId);if(offset)query.set('offset',String(offset));const page=await api(base()+'/candidates'+(query.size?'?'+query:''));if(generation!==viewId)return;
 pageActions(main,button('刷新草稿',()=>candidates(offset)),...(taskId?[button('返回来源任务',()=>go('tasks/'+taskId)),button('查看全部待审 Inbox',()=>go('candidates'))]:[]));if(taskId)main.append(h('p','仅显示本次蒸馏任务已提交的草稿；任务进行中可刷新查看新结果。'));if(offset)main.append(button('上一页',()=>candidates(Math.max(0,offset-100))));if(page.next_cursor)main.append(button('下一页',()=>candidates(Number(page.next_cursor))));
  main.append(h('p','生成来源以每条记录为准；请核对原文证据和总结内容，未经人工审核不得发布。',{class:'callout'}));
 if(!page.items.length)main.append(h('p','暂无候选，请先上传、解析并生成待审摘录。'));
 for(const candidate of page.items){const article=h('article',null,{class:'panel'}),grid=h('div',null,{class:'evidence-grid'}),body=h('section'),sources=h('section');article.append(h('h3',candidate.title),badge(candidate.status),h('small',sourceLabel(candidate.generation)));body.append(h('h4','待审正文'),h('pre',candidate.body));sources.append(h('h4','来源证据'));for(const evidence of candidate.evidence||[]){const locator=evidence.locator||{};sources.append(h('blockquote',evidence.quote),h('small',Object.entries(locator).map(([key,value])=>`${key}: ${String(value)}`).join(' · ')));}if(!candidate.evidence?.length)sources.append(empty('没有绑定证据，不能视为已核验。'));grid.append(body,sources);article.append(grid,button('保存为私人待审卡片',async()=>{await api(base()+'/cards',{method:'POST',headers:writeHeaders(),body:{revision_id:candidate.id}});await cards();}));main.append(article);}
}
const cardPages=createCardPages({h,button,frame,api,base,badge,actions,empty,tablePanel,confirmAction,writeHeaders,report,go,pageActions,
 scope:()=>({path:base(),view:viewId}),current:ctx=>Boolean(token)&&ctx.view===viewId,
 guard:check=>{dirtyCheck=check;},evidencePage,historyPage,relationPage,
 download:async(id,ctx)=>{const response=await fetch('/api/v1'+ctx.path+`/cards/${id}/download`,{headers:{'X-BrainHub-Client':'web',...(token!=='cookie-session'?{Authorization:`Bearer ${token}`}:{})}});if(!response.ok)throw new Error('下载失败或权限已撤销');const blob=await response.blob();if(ctx.view!==viewId||!token)return;const url=URL.createObjectURL(blob),link=h('a','',{href:url,download:'brainhub-card.zip'});document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
});
login();
function writeHeaders(version){return {'Idempotency-Key':crypto.randomUUID(),...(version?{'If-Match':`"${version}"`}:{})};}
async function cards(){
 return cardPages.list();
}
const searchPages=createSearchPages({h,button,frame,api,go,pageActions,detailHeading,detailBox,keyValues,empty,confirmAction,report,scope:()=>({path:base(),view:viewId}),current:ctx=>Boolean(token)&&ctx.view===viewId});
async function search(){return searchPages.list();}
const sharingPages=createSharingPages({h,button,frame,api,go,pageActions,detailHeading,detailBox,keyValues,empty,badge,tablePanel,confirmAction,writeHeaders,report,scope:()=>({path:workspace?base():null,view:viewId}),current:ctx=>Boolean(token)&&ctx.view===viewId});
async function library(cursor=null){return sharingPages.library(cursor);}
async function submissions(cursor=null){return sharingPages.submissions(cursor);}
async function reviews(cursor=null){
 const main=frame('审核冻结快照'),generation=viewId,page=await api('/reviews'+(cursor?'?cursor='+encodeURIComponent(cursor):''));if(generation!==viewId)return;if(cursor)main.append(button('首页',()=>reviews()));if(page.next_cursor)main.append(button('下一页',()=>reviews(page.next_cursor)));
 main.append(h('p','仅可见冻结内容；领取后由该审核员处理。退回不修改旧快照，用户需重新提交。'));
 for(const submission of page.items){const article=h('article'),note=h('textarea','',{'aria-label':'审核意见',maxlength:'2000'});article.append(h('h3',submission.snapshot.title),h('small',submission.status),h('pre',submission.snapshot.body),note,button('审核历史',()=>reviewHistoryPage(submission.id)));
 for(const evidence of submission.snapshot.evidence)article.append(h('blockquote',evidence.quote),h('small',JSON.stringify(evidence.locator)));
 for(const [action,label]of [['claim','领取'],['renew','续期'],['release','释放领取'],['approve','批准发布'],['return','退回修改'],['reject','拒绝']])article.append(button(label,async()=>{await api(`/reviews/${submission.id}/${action}`,{method:'POST',headers:{'If-Match':`"${submission.version}"`},body:{note:note.value}});await reviews();}));main.append(article);}
}
async function operations(){const main=frame('运行元数据'),generation=viewId,overview=await api('/operations/health'),page=await api('/operations/tasks');if(generation!==viewId)return;main.append(button('归档缺口',async()=>{main.append(h('pre',JSON.stringify(await api('/operations/archive-gaps'),null,2)));}),h('pre',JSON.stringify(overview,null,2)),h('p','只读元数据工作台；不提供私人正文、对象键或支持人员冒用。'));for(const task of page.items)main.append(h('pre',JSON.stringify(task,null,2)));}
async function audit(){const main=frame('审计元数据'),generation=viewId,page=await api('/audit/events');if(generation!==viewId)return;main.append(button('治理审批审计',async()=>main.append(h('pre',JSON.stringify(await api('/audit/governance'),null,2)))));main.append(h('p','当前仅覆盖已接入 domain_events 的操作，尚非全平台完整审计。'));for(const event of page.items)main.append(h('pre',JSON.stringify(event,null,2)));}
const bookPreviewPage=createBookPreview({h,button,frame,api,go,actions,empty,badge,formDialog,confirmAction,report,scope:()=>({path:base(),view:viewId}),current:ctx=>Boolean(token)&&ctx.view===viewId,guard:check=>{dirtyCheck=check;}});
const adminPages=createAdminPages({h,button,frame,api,go,tablePanel,pageActions,detailHeading,detailBox,keyValues,statCard,badge,actions,empty,formDialog,confirmAction,writeHeaders,report,scope:()=>({view:viewId,roles:[...roles]}),current:ctx=>Boolean(token)&&ctx.view===viewId,loggedOut:()=>{token=null;workspace=null;roles=[];spaces=[];activeRole=null;passwordRequired=false;login();}});
async function governancePage(){return adminPages.approvals();}
const portabilityPages=createPortabilityPages({h,button,frame,api,go,pageActions,detailHeading,detailBox,keyValues,empty,badge,tablePanel,confirmAction,writeHeaders,report,guard:check=>{dirtyCheck=check;},scope:()=>({path:base(),view:viewId}),current:ctx=>Boolean(token)&&ctx.view===viewId});
async function importPage(){return portabilityPages.markdown();}

function evidencePage(card){go('cards/'+card.id+'/evidence');}
function historyPage(card){go('cards/'+card.id+'/history');}

async function reviewHistoryPage(id){const main=frame('审核历史'),page=await api(`/reviews/${id}/history`);for(const event of page.items)main.append(h('p',event.action+' · '+event.created_at),h('pre',event.note));}
async function archivesPage(){return portabilityPages.archives();}
function relationPage(card){go('cards/'+card.id+'/relations');}
async function zipImportPage(){return portabilityPages.zip();}

// Cookie contains the secret HttpOnly; this readable marker only triggers restoration.
if((document.cookie||'').split(';').some(v=>v.trim()==='brainhub_session_present=1'))Promise.resolve().then(async()=>{
 token='cookie-session';try{const me=await api('/auth/me');roles=me.roles;passwordRequired=Boolean(me.must_change_password);if(passwordRequired)return adminPages.password(true);if(roles.includes('user')){spaces=(await api('/workspaces')).items;workspace=spaces[0]||null;}try{await route();}catch(error){frame('页面加载失败');report(error);}}catch(error){token=null;workspace=null;roles=[];spaces=[];login();report(error);}
});
