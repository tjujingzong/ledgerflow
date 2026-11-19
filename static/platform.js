/* Platform management uses the workbench's existing identity and visual system. */
let platformCatalog = {agents:[], capabilities:[]};
let documentCatalog = [];
const platformBody = data => JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,...data});

function makeDialog(title, body, footer='') {
  const dialog=document.createElement('dialog'); dialog.className='modal platform-modal';
  dialog.innerHTML=`<div class="modal-content"><div class="modal-header"><h3>${esc(title)}</h3><button type="button" class="close-btn" aria-label="关闭">${icon('close')}</button></div><div class="modal-body">${body}</div>${footer?`<div class="modal-footer">${footer}</div>`:''}</div>`;
  dialog.querySelector('.close-btn').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>dialog.remove()); document.body.appendChild(dialog); dialog.showModal(); return dialog;
}

function configurationDocument(item) {
  const value={...item}; ['revision','enabled','currentRevision','createdAt'].forEach(k=>delete value[k]); return value;
}

function affectedAgents(id) {
  return platformCatalog.agents.filter(a=>a.capabilities.includes(id)).map(a=>a.name).join('、')||'尚未分配';
}

window.loadPlatform = async function() {
  const box=$('platformGrid'),scope=query();
  box.innerHTML='<div class="panel empty-state"><p>正在读取配置</p></div>';
  try {
    platformCatalog=await api(`/platform?${scope}`); if(scope!==query())return;
    const {agents,capabilities}=platformCatalog;
    const row=(item,kind)=>`<article class="platform-row ${item.enabled?'':'is-disabled'}"><div class="platform-description"><div class="platform-row-title"><strong>${esc(item.name)}</strong><span class="tag ${item.enabled?'tag-on':''}">${item.enabled?'已启用':'已停用'}</span></div><small>${esc(item.id)} · 版本 ${item.revision}${item.type?` · ${{skill:'Skill',tool:'Tool',knowledge:'知识'}[item.type]}`:''}</small><p>${esc(kind==='agent'?item.prompt:item.description||item.instructions)}</p><small>${kind==='agent'?`${item.capabilities.length} 项能力 · ${item.model?esc(item.model):'跟随默认模型'} · ${item.delegates.length} 位可协作人员`:`使用范围：${esc(affectedAgents(item.id))}`}</small></div><div class="row-actions"><button class="action-button" data-config-edit="${kind}" data-id="${esc(item.id)}">编辑</button><button class="action-button" data-config-history="${kind}" data-id="${esc(item.id)}">版本</button><button class="action-button ${item.enabled?'action-danger':''}" data-config-toggle="${kind}" data-id="${esc(item.id)}">${item.enabled?'停用':'启用'}</button></div></article>`;
    box.innerHTML=`<div class="platform-scope-note">${icon('shield')}<p>${esc(platformCatalog.effectiveScope)}<br>协作仅使用主理与子 Agent 的共同只读权限；配置无法授予用户原本没有的企业权限。</p></div><section class="panel platform-card"><div class="panel-heading"><div><h2>职责 Agent</h2><span class="panel-meta">同一套流程，按职责组合能力</span></div><button class="button button-dark" id="createAgentBtn">新增 Agent ${icon('plus')}</button></div>${agents.map(a=>row(a,'agent')).join('')}</section><section class="panel platform-card"><div class="panel-heading"><div><h2>Skill 与知识</h2><span class="panel-meta">复用工具、办理指引与业务资料</span></div><div class="toolbar-actions"><button class="button button-light" id="createSkillBtn">新增 Skill</button><button class="button button-light" id="createKnowledgeBtn">新增知识</button></div></div>${capabilities.filter(c=>c.type!=='tool').map(c=>row(c,'capability')).join('')}</section><details class="panel platform-card"><summary class="tool-summary">工具注册表 · ${capabilities.filter(c=>c.type==='tool').length} 项可信实现</summary><p class="rail-note">Tool 的执行实现由程序注册；可以调整指引和启停，Skill 可以组合复用已有工具。</p>${capabilities.filter(c=>c.type==='tool').map(c=>row(c,'capability')).join('')}</details>`;
    $('createAgentBtn').onclick=()=>editConfiguration('agent');
    $('createSkillBtn').onclick=()=>editConfiguration('capability',null,'skill');
    $('createKnowledgeBtn').onclick=()=>editConfiguration('capability',null,'knowledge');
    box.querySelectorAll('[data-config-edit]').forEach(b=>b.onclick=()=>editConfiguration(b.dataset.configEdit,b.dataset.id));
    box.querySelectorAll('[data-config-history]').forEach(b=>b.onclick=()=>configurationHistory(b.dataset.configHistory,b.dataset.id));
    box.querySelectorAll('[data-config-toggle]').forEach(b=>b.onclick=async()=>{
      const kind=b.dataset.configToggle,item=(kind==='agent'?agents:capabilities).find(x=>x.id===b.dataset.id);
      try {await api(`/platform/${kind}/${item.id}`,{method:'PATCH',body:platformBody({enabled:!item.enabled,expected_revision:item.revision})}); await loadPlatform(); refreshChatControls();}
      catch(e){showToast(e.message,'error');}
    }); loaded();
  } catch(e) {if(scope===query())box.innerHTML=`<div class="panel empty-state"><p>${esc(e.message)}</p></div>`;}
};

function editConfiguration(kind,id=null,newType='skill') {
  const item=id?(kind==='agent'?platformCatalog.agents:platformCatalog.capabilities).find(x=>x.id===id):null;
  const type=item?.type||newType,isAgent=kind==='agent';
  const choices=(values,selected,name)=>`<div class="capability-choices">${values.map(v=>`<label><input type="checkbox" name="${name}" value="${esc(v.id)}" ${selected.includes(v.id)?'checked':''}><span>${esc(v.name)}<small>${esc(v.id)}${v.enabled?'':' · 已停用'}</small></span></label>`).join('')||'<p>暂无可选项</p>'}</div>`;
  const form=`<form id="configurationForm"><p class="settings-note">${item?`编辑 v${item.revision}，保存为 v${item.revision+1}；旧版本保留供检查。`:'创建后可分配能力并在任务对话选择使用。'}</p><div class="rule-form-grid"><label class="form-field">编号<input name="id" value="${esc(item?.id||'')}" pattern="[a-z][a-z0-9_]{1,63}" required ${item?'readonly':''} placeholder="例如 payroll_review"></label><label class="form-field">名称<input name="name" value="${esc(item?.name||'')}" maxlength="80" required></label></div>${isAgent?`<label class="form-field">模型名称<input name="model" value="${esc(item?.model||'')}" placeholder="留空使用模型设置中的默认模型"></label><label class="form-field">职责与表达要求<textarea name="prompt" rows="4" maxlength="6000">${esc(item?.prompt||'')}</textarea></label><label class="form-field">授权能力</label>${choices(platformCatalog.capabilities,item?.capabilities||[],'capabilities')}<label class="form-field">允许协作的 Agent</label>${choices(platformCatalog.agents.filter(a=>a.id!==id),item?.delegates||[],'delegates')}<details><summary>任务预算</summary><div class="rule-form-grid"><label class="form-field">单轮最多步骤<input name="max_steps" type="number" min="1" max="12" value="${item?.max_steps||12}"></label><label class="form-field">输入字符上限<input name="context_chars" type="number" min="12000" max="60000" step="1000" value="${item?.context_chars||40000}"></label></div></details>`:`<label class="form-field">用途说明<input name="description" value="${esc(item?.description||'')}" maxlength="6000"></label><label class="form-field">${type==='knowledge'?'知识正文':'执行指引'}<textarea name="instructions" rows="6" maxlength="6000">${esc(item?.instructions||'')}</textarea></label>${type==='skill'?`<label class="form-field">组合工具</label>${choices(platformCatalog.capabilities.filter(c=>c.type==='tool'),item?.tools||[],'tools')}`:''}<label class="form-field">检索标签<input name="tags" value="${esc((item?.tags||[]).join('，'))}" placeholder="用逗号分隔"></label>`}<p id="configurationStatus" class="settings-status" role="status"></p><div class="editor-actions"><button class="button button-dark" type="submit">${item?'发布新版本':'创建配置'}</button></div></form>`;
  const dialog=makeDialog(`${item?'编辑':'新增'}${isAgent?' Agent':type==='knowledge'?'知识':type==='skill'?' Skill':'工具'}`,form);
  dialog.querySelector('form').onsubmit=async e=>{
    e.preventDefault(); const form=e.target,data=new FormData(form),document={id:data.get('id').trim(),name:data.get('name').trim()};
    if(isAgent)Object.assign(document,{prompt:data.get('prompt'),model:data.get('model').trim(),capabilities:data.getAll('capabilities'),delegates:data.getAll('delegates'),max_steps:Number(data.get('max_steps')),context_chars:Number(data.get('context_chars'))});
    else Object.assign(document,{type,description:data.get('description'),instructions:data.get('instructions'),tools:type==='tool'?item.tools:data.getAll('tools'),tags:data.get('tags').split(/[,，]/).map(t=>t.trim()).filter(Boolean)});
    form.querySelector('[type=submit]').disabled=true;
    try {await api(`/platform/${kind}`,{method:'POST',body:platformBody({document,expected_revision:item?.revision||0})});dialog.close();showToast('配置已发布，下一轮生效','success');loadPlatform();refreshChatControls();}
    catch(err){dialog.querySelector('#configurationStatus').textContent=err.message;form.querySelector('[type=submit]').disabled=false;}
  };
}

async function configurationHistory(kind,id) {
  try {
    const data=await api(`/platform/${kind}/${id}/history?${query()}`);
    const dialog=makeDialog('配置版本',data.versions.map(v=>`<section class="version-entry"><h4>v${v.revision} ${v.revision===v.currentRevision?'· 当前版本':''}</h4><p>${esc(v.prompt||v.instructions||v.description||'')}</p><small>${esc(v.createdAt)}</small>${v.revision!==v.currentRevision?`<button class="action-button" data-restore="${v.revision}">以此内容发布新版本</button>`:''}</section>`).join(''));
    dialog.querySelectorAll('[data-restore]').forEach(b=>b.onclick=async()=>{
      const v=data.versions.find(v=>v.revision===Number(b.dataset.restore));
      try{await api(`/platform/${kind}`,{method:'POST',body:platformBody({document:configurationDocument(v),expected_revision:v.currentRevision})});dialog.close();loadPlatform();showToast('已发布恢复版本','success');}catch(e){showToast(e.message,'error');}
    });
  }catch(e){showToast(e.message,'error');}
}

window.loadDocuments = async function() {
  const box=$('documentsGrid'),scope=query();box.innerHTML='<div class="panel empty-state"><p>正在读取资料</p></div>';
  try {
    const result=await api(`/documents?${scope}`);if(scope!==query())return;documentCatalog=result.documents;
  box.innerHTML=documentCatalog.length?documentCatalog.map(d=>`<article class="panel document-card ${d.enabled?'':'is-disabled'}"><div class="document-card-title">${icon(d.format==='xlsx'||d.format==='csv'?'invoice':'rules')}<div><h2>${esc(d.name)}</h2><small>v${d.version} · ${d.visibility==='company'?'企业共享':'仅上传者可见'}</small></div><span class="tag ${d.enabled?'tag-on':''}">${d.enabled?'已启用':'已停用'}</span></div><div class="document-metadata"><span>${d.chunkCount} 个来源片段</span><span>${d.tables.length} 张结构化表</span></div>${d.tables.length?`<div class="file-schema">${d.tables.map(t=>`<p><strong>${esc(t.name)}</strong> · ${t.rowCount} 行<br><span>${esc(t.headers.join(' / '))}</span></p>`).join('')}</div>`:''}${d.warnings.length?'<p class="rail-note">含解析提示，查看原文了解数据边界。</p>':''}<div class="row-actions"><button class="action-button" data-doc-read="${esc(d.id)}">查看原文</button><button class="action-button" data-doc-chat="${esc(d.id)}" ${d.enabled?'':'disabled'}>在对话中使用</button>${d.ownerId===state.currentUser?`<button class="action-button" data-doc-update="${esc(d.id)}">更新版本</button><button class="action-button ${d.enabled?'action-danger':''}" data-doc-toggle="${esc(d.id)}">${d.enabled?'停用':'启用'}</button>`:''}</div><details class="document-fingerprint"><summary>来源记录</summary><p>上传者 ${esc(d.ownerId)} · ${esc(d.createdAt)}</p><p>${esc(d.id)}</p><p>SHA-256 ${esc(d.sha256)}</p><a href="/api/documents/${encodeURIComponent(d.id)}/download?${query()}">下载当前版本</a></details></article>`).join(''):'<div class="panel empty-state"><p>上传一份资料开始。文件会保留原文位置，同名更新需明确指定版本。</p><small>支持 .xlsx、.csv、.docx、文字型 .pdf，每份最多 20 MB</small></div>';
    box.querySelectorAll('[data-doc-read]').forEach(b=>b.onclick=()=>openDocument(b.dataset.docRead));
    documentCatalog.forEach((d,index)=>{
      if(d.format!=='pdf'||d.ocr?.status==='completed')return;
      const card=box.querySelectorAll('.document-card')[index], actions=card?.querySelector('.row-actions');
      if(!actions)return;
      const button=document.createElement('button');button.type='button';button.className='action-button';button.textContent='运行OCR';
      button.onclick=async()=>{const text=prompt('可选：粘贴OCR文字（留空将尝试本地适配器）');const confidence=prompt('OCR置信度 0–1（可留空）：');try{const body={user_id:state.currentUser,company_id:state.currentCompany};if(text)body.text=text;if(confidence)body.confidence=Number(confidence);const result=await api(`/documents/${d.id}/ocr`,{method:'POST',body:JSON.stringify(body)});showToast(result.ocr.reviewCaseId?'OCR完成，已进入人工复核':'OCR完成','success');loadDocuments();}catch(e){showToast(e.message,'error');}};
      actions.appendChild(button);
    });
    box.querySelectorAll('[data-doc-ocr]').forEach(b=>b.onclick=async()=>{const text=prompt('可选：粘贴OCR文字（留空将尝试本地适配器）');const confidence=prompt('OCR置信度 0–1（可留空）：');try{const body={user_id:state.currentUser,company_id:state.currentCompany};if(text)body.text=text;if(confidence)body.confidence=Number(confidence);const result=await api(`/documents/${b.dataset.docOcr}/ocr`,{method:'POST',body:JSON.stringify(body)});showToast(result.ocr.reviewCaseId?'OCR完成，已进入人工复核':'OCR完成','success');loadDocuments();}catch(e){showToast(e.message,'error');}});
    box.querySelectorAll('.document-card').forEach((card,index)=>{
      if(!documentCatalog[index].tables.length||!documentCatalog[index].enabled)return;
      const button=document.createElement('button');button.type='button';button.className='action-button';
      button.textContent='字段与质量';button.onclick=()=>openDocumentSchema(documentCatalog[index].id);
      card.querySelector('.row-actions').appendChild(button);
    });
    box.querySelectorAll('[data-doc-chat]').forEach(b=>b.onclick=()=>useDocument(b.dataset.docChat));
    box.querySelectorAll('[data-doc-update]').forEach(b=>b.onclick=()=>updateDocument(b.dataset.docUpdate));
    box.querySelectorAll('[data-doc-toggle]').forEach(b=>b.onclick=async()=>{
      const d=documentCatalog.find(x=>x.id===b.dataset.docToggle);
      try{await api(`/documents/${d.id}`,{method:'PATCH',body:platformBody({enabled:!d.enabled,expected_version:d.version})});loadDocuments();}catch(e){showToast(e.message,'error');}
    }); loaded();
  }catch(e){if(scope===query())box.innerHTML=`<div class="panel empty-state"><p>${esc(e.message)}</p></div>`;}
};

function locationLabel(locator={}) {
  if(locator.page)return `第 ${locator.page} 页`;
  if(locator.sheet)return `${locator.sheet} · 第 ${locator.row} 行`;
  if(locator.table)return `${typeof locator.table==='number'?`表格 ${locator.table}`:locator.table}${locator.row?` · 第 ${locator.row} 行`:''}`;
  if(locator.paragraph)return `第 ${locator.paragraph} 段`;
  if(locator.row)return `第 ${locator.row} 行`;
  return '来源片段';
}

async function openDocumentSchema(id) {
  try {
    const data=await api(`/documents/${encodeURIComponent(id)}/schema?${query()}`);
    makeDialog('字段与数据质量',`<p>${esc(data.document.name)} · v${data.document.version}</p><p class="rail-note">质量统计排除明确合计行。候选含义用于检查字段，多个金额或日期口径需要明确选择。</p>${data.tables.map(t=>`<section><h4>${esc(t.name)} · ${t.detailRowCount} 条明细${t.headerRow?` · 表头第 ${t.headerRow} 行`:''}</h4><div class="table-scroll"><table class="data-table"><thead><tr><th>原文列名</th><th>类型</th><th>空值</th><th>唯一率</th><th>候选含义</th></tr></thead><tbody>${t.columns.map(c=>`<tr><td>${esc(c.name)}</td><td>${esc({number:'数字',date:'日期',text:'文本',empty:'空列'}[c.inferredType]||c.inferredType)}</td><td>${(c.nullRate*100).toFixed(1)}%</td><td>${(c.uniqueRate*100).toFixed(1)}%</td><td>${esc(c.canonicalCandidates.map(k=>data.contract[k]?.label||k).join(' / ')||'使用原文列名')}</td></tr>`).join('')}</tbody></table></div></section>`).join('')}`);
  } catch(e){showToast(e.message,'error');}
}

window.openDocument = async function(id,version=null,chunkId=null) {
  const q=query()+`${version?`&version=${version}`:''}${chunkId?`&chunk_id=${encodeURIComponent(chunkId)}`:''}`;
  try{
    const data=await api(`/documents/${id}?${q}`);
    const render=chunks=>chunks.map(c=>`<section class="source-chunk"><span>${esc(locationLabel(c.locator))} · ${esc(c.chunkId)}</span><p>${esc(c.text)}</p></section>`).join('');
    const dialog=makeDialog(data.document.name,`<p class="source-version">v${data.document.version} · ${data.historical?'历史版本，仅作回溯':'当前版本'} · ${data.totalChunks} 个片段</p>${data.document.warnings.map(w=>`<p class="parse-warning">${esc(w.note)}</p>`).join('')}<div id="sourceChunks">${render(data.chunks)}</div>`,data.nextOffset<data.totalChunks?'<button class="button button-light" id="sourceMore">继续读取原文</button>':'');
    let offset=data.nextOffset;
    dialog.querySelector('#sourceMore')?.addEventListener('click',async e=>{
      e.target.disabled=true;
      try{const next=await api(`/documents/${id}?${q}&offset=${offset}`);dialog.querySelector('#sourceChunks').insertAdjacentHTML('beforeend',render(next.chunks));offset=next.nextOffset;e.target.hidden=offset>=next.totalChunks;}catch(err){showToast(err.message,'error');}finally{e.target.disabled=false;}
    });
  }catch(e){showToast(e.message,'error');}
};

function updateDocument(id) {
  const d=documentCatalog.find(x=>x.id===id);
  const dialog=makeDialog('更新资料版本',`<p>更新「${esc(d.name)}」v${d.version}。原文和历史版本保留；本次上传不会覆盖其他人的文件。</p><form id="updateDocumentForm"><label class="form-field">新版本文件<input type="file" name="file" accept=".xlsx,.csv,.docx,.pdf" required></label><div class="editor-actions"><button class="button button-dark" type="submit">上传并发布 v${d.version+1}</button></div><p class="settings-status" role="status"></p></form>`);
  dialog.querySelector('form').onsubmit=async e=>{
    e.preventDefault();const form=new FormData(e.target);form.append('user_id',state.currentUser);form.append('company_id',state.currentCompany);form.append('document_id',id);form.append('expected_version',d.version);form.append('visibility',d.visibility);
    try{await apiForm('/documents/upload',form);dialog.close();loadDocuments();showToast('资料版本已更新','success');}catch(err){dialog.querySelector('.settings-status').textContent=err.message;}
  };
}

async function useDocument(id) {
  const d=documentCatalog.find(x=>x.id===id);if(!d)return;
  navigate('chat');await initChatSession();
  await api(`/chat/${chatState.sessionId}/configuration`,{method:'PUT',body:platformBody({agent_id:$('chatAgent').value,attachments:[id]})});
  $('chatAttachmentNote').hidden=false;$('chatAttachmentNote').textContent=`本会话重点资料：${d.name} · v${d.version}`;
  $('chatInput').value=`请分析《${d.name}》中的`; $('chatInput').focus();
}

window.refreshChatControls = async function() {
  const scope=query();
  try{
    const [platform,sessions]=await Promise.all([api(`/platform?${scope}`),api(`/chat/sessions?${scope}`)]);if(scope!==query())return;
    const current=$('chatAgent').value||'ledger';
    $('chatAgent').innerHTML=platform.agents.filter(a=>a.enabled).map(a=>`<option value="${esc(a.id)}">${esc(a.name)} · v${a.revision}</option>`).join('');
    if([...$('chatAgent').options].some(o=>o.value===current))$('chatAgent').value=current;
    $('chatSessionPicker').innerHTML='<option value="">选择历史会话</option>'+sessions.sessions.map(s=>`<option value="${esc(s.session_id)}" ${s.session_id===chatState.sessionId?'selected':''}>${esc((s.title||'新建会话').slice(0,32))} · ${esc(s.current_month||'未设账期')}</option>`).join('');
    const pending=localStorage.getItem(`ledgerflow.pending.${state.currentUser}:${state.currentCompany}:${state.currentMonth}`);
    $('recoverRunBtn').classList.toggle('has-pending',!!pending);
  }catch(e){showToast(e.message,'error');}
};

window.renderSourceLinks = function(container,sources) {
  if(!sources.length)return;
  const box=document.createElement('div');box.className='source-links';
  sources.forEach(s=>{const b=document.createElement('button');b.type='button';b.className='source-link';b.textContent=`${s.name||'原始资料'} · v${s.version} · ${locationLabel(s.locator)}`;b.onclick=()=>openDocument(s.documentId,s.version);box.appendChild(b);});container.appendChild(box);
};

window.renderBatchProgress = function(progress,outcome) {
  const batch=outcome?.batch,restored=progress.presentedSession!==chatState.sessionId;
  const changes=batch?.changes||progress.batchChanges||progress.requestedChanges?.map(c=>({invoiceId:c.invoice_id,field:c.field,before:null,after:c.value||'等待补充内容'}))||[];
  $('taskProgress').innerHTML=`<section class="rail-card durable-task"><div class="rail-heading"><h3>批量变更</h3><span class="task-state-label">v${progress.batchRevision} · 尚未保存</span></div><p>${esc(progress.goal||'核对本次批次')}</p>${changes.map(c=>`<dl class="change-preview"><dt>${esc(c.invoiceId)} · ${c.field==='purpose'?'用途':'备注'}</dt><dd class="change-before">${esc(c.before||'未填写')}</dd><dd class="change-after">${esc(c.after)}</dd></dl>`).join('')}<p class="rail-note">局部更正保留其他项目。整批保存前再次核验原值和规则。</p>${progress.pendingInvoices?.length?`<p class="task-pending">完整待办：${progress.pendingInvoices.map(esc).join('、')}</p>`:''}<div class="task-buttons">${batch&&!restored?'<button class="button button-dark" data-batch-action="confirm">确认整批保存</button><button class="button button-light" data-batch-action="cancel">取消本批</button>':'<button class="button button-light" data-batch-action="resume">恢复并查看预览</button>'}</div></section>`;
  $('taskProgress').querySelectorAll('[data-batch-action]').forEach(b=>b.onclick=()=>{
    $('chatInput').value={confirm:`确认保存刚才展示的整个批次，版本${progress.batchRevision}。`,cancel:'取消当前整个批次，保留其他待办。',resume:'恢复当前批次，请先展示最新预览。'}[b.dataset.batchAction];$('chatForm').requestSubmit();
  });
};

document.addEventListener('DOMContentLoaded',()=>{
  const memoryBody=$('addMemoryModal').querySelector('.modal-body');
  memoryBody.insertAdjacentHTML('beforeend','<div class="rule-form-grid"><label class="form-field">有效天数<input id="memoryExpireDays" type="number" min="1" max="365" value="30" required></label><label class="form-field">主题（可选）<input id="memoryTopic" maxlength="80" placeholder="同一主题的新内容覆盖旧内容"></label></div>');
  $('clearChatBtn').addEventListener('click',()=>{$('chatAttachmentNote').hidden=true;$('chatInput').value='';setTimeout(refreshChatControls,300);});
  refreshChatControls();
  document.querySelector('[data-tab=chat]').addEventListener('click',refreshChatControls);
  ['companySelect','userSelect','monthPicker'].forEach(id=>$(id).addEventListener('change',()=>{ $('chatAttachmentNote').hidden=true;refreshChatControls();}));
  $('chatAgent').addEventListener('change',async()=>{
    try{await initChatSession();await api(`/chat/${chatState.sessionId}/configuration`,{method:'PUT',body:platformBody({agent_id:$('chatAgent').value})});showToast('办理职责已切换，下一轮生效','success');}
    catch(e){showToast(e.message,'error');}
  });
  $('chatSessionPicker').addEventListener('change',async e=>{
    if(!e.target.value)return;
    try{
      const data=await api(`/chat/${e.target.value}?user_id=${state.currentUser}`);
      chatState.sessionId=data.sessionId;chatState.contextKey=`${state.currentUser}:${state.currentCompany}:${state.currentMonth}`;
      $('chatMessages').innerHTML='';data.messages.forEach(m=>appendChat(m.role==='user'?'user':'bot',m.content));
      $('chatAgent').value=data.agentId;renderTaskProgress(data.progress,null);
      $('chatAttachmentNote').hidden=!data.attachments?.length;$('chatAttachmentNote').textContent=`已关联 ${data.attachments?.length||0} 份资料`;
    }catch(err){showToast(err.message,'error');}
  });
  $('chatUploadBtn').onclick=()=>{navigate('documents');$('documentFile').focus();};
  $('recoverRunBtn').onclick=async()=>{
    const key=`ledgerflow.pending.${state.currentUser}:${state.currentCompany}:${state.currentMonth}`;
    if(localStorage.getItem(key)){sendChat({preventDefault(){},recovery:true});return;}
    try{
      const {runs}=await api(`/runs?${query()}`);
      const last=runs.find(r=>r.session_id===chatState.sessionId);
      if(!last){showToast('本会话没有待恢复的执行','info');return;}
      localStorage.setItem(key,JSON.stringify({runId:last.run_id,session_id:last.session_id,message:last.input,user_id:state.currentUser}));
      sendChat({preventDefault(){},recovery:true});
    }catch(e){showToast(e.message,'error');}
  };
});
