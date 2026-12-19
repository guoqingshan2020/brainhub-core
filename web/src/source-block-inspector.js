// Local pending choices become a queued immutable snapshot, never in-place edits.
export function createSourceBlockInspector({h,button,actions,api,url,formDialog,current,documentId,structureVersion,reader,confirmAction,onDirty,go,reload}){
 const pending=new Map();let pinned=null,pinnedVersion=0,reasonText='';
 return function open(){
  const active=documentId();if(!active)return;
  if(!pending.size){pinned=active;pinnedVersion=structureVersion();}
  const doc=pinned,ui=formDialog('解析块检查','纳入/排除须填写原因并提交校正任务。Worker 成功后生成新解析快照，旧引用不变；新快照需要重新确认章节。'),list=h('div'),history=h('div'),status=h('p',null,{role:'status'}),noise=h('input',null,{type:'checkbox','aria-label':'仅看噪声候选'}),reason=h('textarea',null,{'aria-label':'校正原因',maxlength:'200'}),count=h('p');let serial=0,busy=false;
  reason.value=reasonText;reason.oninput=()=>{reasonText=reason.value;};
  function dirty(){count.textContent='待提交 '+pending.size+' 个决定（最多100个）';onDirty(pending.size>0);}
  const submit=button('提交纳入/排除校正',async()=>{
   if(busy)return;if(!pending.size){status.textContent='请先选择需要调整的块';return;}
   if(!reason.value.trim()){status.textContent='请填写校正原因';return;}
   if(documentId()!==doc||structureVersion()!==pinnedVersion){status.textContent='解析或章节版本已改变，请放弃待提交决定后重新核对';return;}
   if(!await confirmAction('提交原始块校正','创建新快照，不修改旧片段；任务完成后需加载新版本并重新确认章节。')||!current()||!ui.live())return;
   busy=true;submit.disabled=true;
   try{const task=await api(url+'/source-block-corrections',{method:'POST',body:{document_id:doc,structure_version:pinnedVersion,changes:[...pending.values()],reason:reason.value.trim()}});pending.clear();reasonText='';if(current())onDirty(false);if(!current()||!ui.live())return;reason.value='';dirty();status.textContent='校正已排队，尚未生效；请运行 Worker 并刷新修订记录。';history.replaceChildren(button('查看校正任务',()=>go('tasks/'+task.id)));}
   catch(error){if(current()&&ui.live())status.textContent=error.message;}
   finally{busy=false;submit.disabled=false;}
  });
  ui.form.onsubmit=event=>event.preventDefault();ui.form.append(h('label','仅看噪声候选'),noise,status,count,list,h('label','校正原因'),reason,actions(submit,button('放弃待提交决定',async()=>{if(busy)return;if(pending.size&&!await confirmAction('放弃本地决定','不会取消已经提交的校正任务。'))return;pending.clear();reasonText='';reason.value='';dirty();await load();}),button('刷新修订记录',showHistory),button('加载最新解析版本',async()=>{if(pending.size){status.textContent='请先提交或放弃待提交决定';return;}await reload();if(current())ui.close();}),button('关闭检查',ui.close)),history);
  const reasons={'repeated-header':'重复页眉','repeated-footer':'重复页脚','margin-page-number':'页边页码','printed-toc-candidate':'目录页候选'};
  async function load(offset=0){
   const request=++serial;status.textContent='加载原始块…';list.replaceChildren();
   try{const query=new URLSearchParams({document_id:doc,offset:String(offset),noise_only:String(Boolean(noise.checked))}),data=await api(url+'/source-blocks?'+query);if(!current()||!ui.live()||request!==serial)return;
    status.textContent='共 '+data.total+' 个原始块 · 当前快照 '+doc;
    for(const block of data.items){const loc=block.locator,article=h('article',null,{class:'summary-result'}),decision=h('p'),toggle=button('',()=>{if(busy)return;if(pending.has(block.id))pending.delete(block.id);else{if(pending.size>=100){status.textContent='一次最多调整100块';return;}pending.set(block.id,{block_id:block.id,sha256:block.sha256,included:Boolean(loc.excluded_from_distillation)});}paint();dirty();});
     function paint(){const choice=pending.get(block.id);decision.textContent=choice?'本地待提交：'+(choice.included?'纳入':'排除'):'未修改';toggle.textContent=choice?'撤销此块决定':loc.excluded_from_distillation?'纳入此块':'排除此块';}
     article.append(h('h4',block.id+' · '+(loc.block_type||'text')),h('p',(loc.excluded_from_distillation?'已排除出蒸馏片段':'已纳入蒸馏片段')+(loc.noise_reason?' · 机器识别：'+(reasons[loc.noise_reason]||loc.noise_reason):'')+' · '+(loc.page_start?'物理页 '+loc.page_start:'段落 '+loc.paragraph_start)),h('pre',block.text));if(block.truncated)article.append(h('p','此处为截断预览，原始块共 '+block.text_length+' 字符；完整内容请查看原文。'));if(loc.bbox)article.append(h('small','原文区域：'+loc.bbox.join(', ')));article.append(decision,toggle,button('定位该块原文',()=>{if(!current()||documentId()!==doc){status.textContent='解析版本已改变，请重新检查';return;}ui.close();return reader.showBlock(doc,block.id);}));paint();list.append(article);}
    if(offset)list.append(button('原始块首页',()=>load()));if(data.next_offset!==null)list.append(button('下一页原始块',()=>load(data.next_offset)));
   }catch(error){if(current()&&ui.live()&&request===serial)status.textContent=error.message;}
  }
  async function showHistory(offset=0){
   try{const data=await api(url+'/source-block-corrections?offset='+offset);if(!current()||!ui.live())return;history.replaceChildren(h('h3','校正修订与审计记录'));if(!data.items.length)history.append(h('p','暂无校正任务'));for(const item of data.items){const row=h('article',null,{class:'summary-result'});row.append(h('h4',(item.revision?'修订 '+item.revision:'未生成修订')+' · '+item.status),h('p','操作者 '+item.actor_id+' · '+item.created_at),h('p','基于 '+item.base_document_id+(item.document_id?' → '+item.document_id:'')),h('p','原因：'+item.reason),h('p',item.changes.map(c=>c.block_id+' '+(c.included?'纳入':'排除')).join('；')),button('查看校正任务',()=>go('tasks/'+item.id)));if(item.error_code)row.append(h('p',item.error_code));history.append(row);}if(offset)history.append(button('修订首页',()=>showHistory()));if(data.next_offset!==null)history.append(button('更多修订',()=>showHistory(data.next_offset)));}
   catch(error){if(current()&&ui.live())status.textContent=error.message;}
  }
  noise.onchange=()=>load();dirty();return load();
 };
}
