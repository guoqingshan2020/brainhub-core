// Original files only: PDF raster pages or original Markdown lines, never chunk cards.
export function createBookSourceReader({h,button,actions,api,url,current}){
 const root=h('div',null,{class:'book-source-reader'});let serial=0,documentId=null,section=null,zoom=100;
 async function load(extra={}){
  const request=++serial,query=new URLSearchParams({document_id:documentId,...extra});root.replaceChildren(h('p','正在读取书籍原文…',{role:'status'}));
  try{const data=await api(url+'/source-preview?'+query);if(!current()||request!==serial)return;
   const controls=actions(),paper=h('div',null,{class:'original-paper'});root.replaceChildren(controls,paper);
   if(data.format==='pdf'){
    const jump=h('input',null,{type:'number',min:'1',max:String(data.page_count),'aria-label':'跳转物理页'});jump.value=String(data.page);
    const previous=button('上一页',()=>load({page:data.page-1})),next=button('下一页',()=>load({page:data.page+1}));previous.disabled=data.page<=1;next.disabled=data.page>=data.page_count;
    controls.append(previous,h('span',`物理页 ${data.page} / ${data.page_count}`),next,jump,button('跳转',()=>{const page=Number(jump.value);if(!Number.isInteger(page)||page<1||page>data.page_count)throw new Error('页码超出范围');return load({page});}));
    if(section?.page_start)controls.append(h('span',`所选章节：物理页 ${section.page_start}–${section.page_end}`));
    const image=h('img',null,{src:'data:image/png;base64,'+data.png_base64,alt:`书籍原文件第 ${data.page} 个物理页`,class:'pdf-original zoom-'+zoom});paper.append(image);
    controls.append(button('缩小',()=>{zoom=Math.max(75,zoom-25);image.setAttribute('class','pdf-original zoom-'+zoom);}),button('放大',()=>{zoom=Math.min(200,zoom+25);image.setAttribute('class','pdf-original zoom-'+zoom);}));
    root.append(h('small',data.highlight_bbox?'橙色区域为所选原始块；高亮只作用于预览，不修改原文件。':'此处为原 PDF 页面的本地渲染，保留排版、图片与表格；物理页不一定等于印刷页码。'));
   }else if(data.format==='markdown'){
    controls.append(h('span',`Markdown / TXT 原文 · 第 ${data.line_start}–${data.line_end} 行 / ${data.line_count} 行`));
    if(data.previous_line)controls.append(button('上一段原文',()=>load({line:data.previous_line})));
    if(data.next_line)controls.append(button('下一段原文',()=>load({line:data.next_line})));
    let inCode=Boolean(data.starts_in_code),focus=null;const lines=data.text.split('\n');
    lines.forEach((line,index)=>{if(index===lines.length-1&&!line)return;const number=data.line_start+index,fence=/^\s*(```|~~~)/.test(line),heading=!inCode&&/^(#{1,6})\s/.exec(line),node=h('pre',line||' ',{class:'original-line'+(inCode||fence?' original-code':'')+(heading?' original-heading':'')+(number===data.focus_line?' source-focus':''),'data-source-line':String(number)});paper.append(node);if(number===data.focus_line)focus=node;if(fence)inCode=!inCode;});
    if(data.highlight_lines)for(const node of paper.children){const number=Number(node.getAttribute?.('data-source-line')||node.attributes?.['data-source-line']);if(number>=data.highlight_lines[0]&&number<=data.highlight_lines[1])node.classList.add('source-block-highlight');}
    focus?.scrollIntoView?.({block:'nearest'});root.append(h('small','直接显示原文件行，保留 Markdown 标记与代码；不执行 HTML、脚本或外部图片。'));
   }else throw new Error('原文预览格式不受支持');
  }catch(error){if(current()&&request===serial)root.replaceChildren(h('p',error.message,{role:'alert'}),button('重试读取原文',()=>load(extra)));}
 }
 return {root,showBlock(doc,blockId){documentId=doc;section=null;return load({block_id:blockId});},show(doc,node){documentId=doc;section=node;const range=node?.range_precision==='physical-page'?{page:node.page_start}:{paragraph:node?.paragraph_start||1};return load(range);}};
}
