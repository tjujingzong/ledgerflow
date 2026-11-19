const state = { currentUser: 'U001', currentCompany: 'C001', currentMonth: '2026-09' };
const chatState = { sessionId: null, contextKey: null, starting: null, busy: false, progress: null, outcome: null };
const $ = (id) => document.getElementById(id);
const period = () => { const [year, month] = state.currentMonth.split('-').map(Number); return { year, month }; };
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const icon = name => `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"></use></svg>`;
let dashboardRequest = 0, chatWelcomeHTML = '';
const money = (value) => `¥${Number(value || 0).toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
async function api(endpoint, options = {}) {
  const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 30000);
  try { const res = await fetch(`/api${endpoint}`, { ...options, signal: controller.signal, headers: {'Content-Type':'application/json', ...(options.headers || {})} });
    const body = await res.json().catch(() => ({})); if (!res.ok) throw new Error(body.error || `请求失败（${res.status}）`); return body;
  } finally { clearTimeout(timer); }
}
async function apiForm(endpoint, form) { const res=await fetch(`/api${endpoint}`,{method:'POST',body:form}); const body=await res.json().catch(()=>({})); if(!res.ok)throw new Error(body.error||`请求失败（${res.status}）`); return body; }
function showToast(message, type='info') { const el=document.createElement('div'); el.className=`toast ${type}`; el.textContent=message; $('toastContainer').appendChild(el); while($('toastContainer').children.length>2)$('toastContainer').firstChild.remove(); setTimeout(()=>el.remove(),3500); }
function query(kind) { const {year,month}=period(); return `company_id=${state.currentCompany}&user_id=${state.currentUser}&month=${month}&year=${year}`; }
function setActiveTab(tab) { document.querySelectorAll('.nav-item').forEach(x=>(x.classList.toggle('active',x.dataset.tab===tab),x.dataset.tab===tab?x.setAttribute('aria-current','page'):x.removeAttribute('aria-current'))); document.querySelectorAll('.page').forEach(x=>x.classList.toggle('active',x.id===`page-${tab}`)); setMobileNavigation(false); window.scrollTo({top:0,behavior:"instant"}); }
function navigate(tab) { setActiveTab(tab); const labels={dashboard:'总览',chat:'任务对话',invoicing:'发票台账',transactions:'银行流水',rules:'规则版本',memories:'记忆与上下文',logs:'执行轨迹',platform:'Agent 与能力',documents:'资料库',reviews:'复核与更正'}; document.title=`${labels[tab]} · 账脉 LedgerFlow`; if(tab==='dashboard')loadDashboard(); if(tab==='invoicing')loadInvoices(); if(tab==='transactions')loadTransactions(); if(tab==='rules')loadRules(); if(tab==='memories')loadMemories(); if(tab==='logs')loadLogs(); if(tab==='platform')loadPlatform(); if(tab==='documents')loadDocuments(); if(tab==='reviews')loadReviews(); if(tab==='chat')initChatSession().catch(()=>{}); }
function syncContext(){
  const [year,month]=state.currentMonth.split('-');
  const company=state.currentCompany==='C001'?'甲企业':'乙企业';
  $('contextLabel').textContent=`${company} · ${year} 年 ${month} 月`;
  $('heroPeriod').textContent=`${year}.${month}`;
  $('chatContextLabel').textContent=`${company} · ${year}.${month}`;
  $('operatorName').textContent=state.currentUser==='U001'?'测试用户一':'测试用户二';
  $('operatorAvatar').textContent=$('userChip').textContent=state.currentUser==='U001'?'U1':'U2';
  $('userChip').title=`${$('operatorName').textContent} · ${state.currentUser}`;
}
function loaded(){ $('dataState').textContent='当前数据已载入'; }
function renderCompliance(data){
  const source=data.sourceRule||data.ruleName||'当前账期无适用规则';
  $('complianceMeta').textContent=!data.totalCount?'暂无发票':data.warning?'需核对规则':data.violationCount?`${data.violationCount} 项待处理`:'已核验';
  $('complianceResult').innerHTML=`<div class="compliance-overview"><div class="compliance-stat"><strong>${esc(data.totalCount)}</strong><small>发票总数</small></div><div class="compliance-stat"><strong>${esc(data.filledCount)}</strong><small>已填写用途</small></div><div class="compliance-stat"><strong>${esc(data.violationCount)}</strong><small>规则缺口</small></div></div><div class="compliance-detail">${!data.totalCount?'当前账期没有发票记录':data.warning?`<strong>请核对：</strong>${esc(data.warning)}`:data.violationCount?`<strong>待处理发票：</strong>${data.violations.map(row=>esc(row.id||row['发票编号'])).join('、')}`:'按本期适用规则，未发现用途填写缺口'}${data.explanation?`<p>${esc(data.explanation)}</p>`:''}<span class="source-note">依据：${esc(source)}</span></div>`;
  $('nextActionTitle').textContent=!data.totalCount?'本期暂无发票':data.warning?'核对适用规则':data.violationCount?`处理 ${data.violationCount} 项用途缺口`:'本期用途核验已通过';
  $('nextActionCopy').textContent=!data.totalCount?'切换账期查看已有发票，或进入对话查询银行收支':data.warning?data.warning:data.violationCount?'进入发票台账查看待补录记录，填写用途后重新核验':'可以继续查询收支，或检查其他账期';
  $('nextActionRule').textContent=source;
}
async function loadDashboard(){
  const request=++dashboardRequest,q=query();
  $('dataState').textContent='正在读取数据';
  ['invoiceTotal','invoiceCount','bankIncome','bankExpense','bankNet','missingCount','heroProgress','heroTotal'].forEach(id=>$(id).textContent='—');
  $('heroStatus').textContent='正在读取';$('heroStatus').className='status-pill';
  $('heroCopy').textContent='正在读取当前账期';$('purposeProgress').style.width='0%';
  $('purposeMeter').setAttribute('aria-valuenow','0');
  $('invoiceList').innerHTML='<div class="empty-state"><p>正在读取发票</p></div>';
  $('complianceMeta').textContent='正在读取';
  $('complianceResult').innerHTML='<div class="empty-state"><p>正在读取核验结果</p></div>';
  $('nextActionTitle').textContent='读取核验结果';$('nextActionCopy').textContent='根据当前企业、账期与生效规则给出建议';$('nextActionRule').textContent='读取规则依据';
  try{
    const [summary,invoices,compliance]=await Promise.all([api(`/summary?${q}`),api(`/invoices?${q}`),api(`/compliance?${q}`)]);
    if(request!==dashboardRequest||q!==query())return;
    $('invoiceTotal').textContent=money(summary.invoiceTotal);$('invoiceCount').textContent=summary.invoiceCount;
    $('bankIncome').textContent=money(summary.bankIncome);$('bankExpense').textContent=money(summary.bankExpense);
    $('bankNet').textContent=money(summary.bankIncome-summary.bankExpense);$('missingCount').textContent=invoices.missingPurpose;
    const filled=invoices.count-invoices.missingPurpose,percentage=invoices.count?Math.round(filled/invoices.count*100):0;
    $('heroProgress').textContent=filled;$('heroTotal').textContent=invoices.count;
    $('heroCopy').textContent=invoices.count?`已填 ${filled} 张，待填 ${invoices.missingPurpose} 张`:'当前账期没有发票记录';
    $('heroStatus').textContent=!invoices.count?'暂无发票':invoices.missingPurpose?`${invoices.missingPurpose} 张待填写`:'用途已填齐';
    $('heroStatus').className=`status-pill ${!invoices.count?'':invoices.missingPurpose?'is-pending':'is-complete'}`;
    $('purposeProgress').style.width=`${percentage}%`;$('purposeMeter').setAttribute('aria-valuenow',percentage);
    $('purposeMeter').setAttribute('aria-valuetext',`已填写 ${filled} 张，共 ${invoices.count} 张`);
    $('purposeMeter').classList.toggle('is-empty',!invoices.count);
    const recent=[...invoices.items].sort((a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id)).slice(0,5);
    $('invoiceList').innerHTML=recent.length?recent.map(invoiceRow).join(''):'<div class="empty-state"><p>当前账期没有发票记录</p></div>';
    renderCompliance(compliance);loaded();
  }catch(error){
    if(request!==dashboardRequest||q!==query())return;
    $('dataState').textContent='数据读取失败';$('heroStatus').textContent='未能读取';$('heroCopy').textContent=error.message;
    $('nextActionTitle').textContent='检查工作空间';$('nextActionCopy').textContent=error.message;$('nextActionRule').textContent='';
    $('complianceMeta').textContent='未能读取';$('complianceResult').innerHTML=`<div class="empty-state"><p>${esc(error.message)}</p></div>`;
    $('invoiceList').innerHTML=`<div class="empty-state"><p>${esc(error.message)}</p></div>`;
    showToast(`总览加载失败：${error.message}`,'error');
  }
}
function invoiceRow(i){ return `<div class="ledger-row"><span class="ledger-id">${esc(i.id)}</span><div class="ledger-main"><strong>${esc(i.project)}</strong><small>${esc(i.date)} · ${esc(i.seller)}</small></div><span class="ledger-amount">${money(i.amount)}</span></div>`; }
async function loadInvoices(){ const q=query();$('dataState').textContent='正在读取数据';$('invoiceTable').querySelector('tbody').innerHTML='<tr><td colspan="7" class="empty-state">正在读取发票</td></tr>';try { const data=await api(`/invoices?${q}`);if(q!==query())return;loaded(); const only=$('onlyMissingPurpose').checked; const rows=only?data.items.filter(x=>!x.hasPurpose):data.items; $('invoiceTableSummary').textContent=`显示 ${rows.length} / ${data.count} 张 · 待补录 ${data.missingPurpose} 张`; $('invoiceTable').querySelector('tbody').innerHTML=rows.length?rows.map(i=>`<tr><td><code>${esc(i.id)}</code></td><td>${esc(i.date)}</td><td>${esc(i.seller)}</td><td>${esc(i.project)}</td><td class="align-right">${money(i.amount)}</td><td>${i.purpose?esc(i.purpose):'<span class="purpose-empty">待补录</span>'}</td><td><button class="action-button" data-invoice="${esc(i.id)}" data-field="purpose">${i.purpose?'修改用途':'补录用途'}</button> <button class="action-button" data-invoice="${esc(i.id)}" data-field="remark">修改备注</button></td></tr>`).join(''):'<tr><td colspan="7" class="empty-state">当前筛选没有记录。</td></tr>'; document.querySelectorAll('[data-invoice]').forEach(x=>x.addEventListener('click',()=>editPurpose(x.dataset.invoice,x.dataset.field))); }catch(e){if(q!==query())return;$('dataState').textContent='数据读取失败';$('invoiceTable').querySelector('tbody').innerHTML=`<tr><td colspan="7" class="empty-state">${esc(e.message)}</td></tr>`;$('invoiceTableSummary').textContent='未能读取';showToast(`台账加载失败：${e.message}`,'error');} }
async function loadTransactions(){ const q=query();$('dataState').textContent='正在读取数据';$('transactionTable').querySelector('tbody').innerHTML='<tr><td colspan="6" class="empty-state">正在读取流水</td></tr>';try { const data=await api(`/bank?${q}`);if(q!==query())return;loaded(); const filter=$('transactionFilter').value; const rows=filter==='all'?data.items:data.items.filter(x=>x.direction===filter); $('transactionTableSummary').textContent=`共 ${data.count} 笔 · 收入 ${money(data.totalIncome)} · 支出 ${money(data.totalExpense)}`; $('transactionTable').querySelector('tbody').innerHTML=rows.length?rows.map(x=>`<tr><td><code>${esc(x.id)}</code></td><td>${esc(x.date)}</td><td class="${x.direction==='income'?'direction-income':'direction-expense'}">${x.direction==='income'?'收入':'支出'}</td><td>${esc(x.counterparty)}</td><td>${esc(x.remark||'—')}</td><td class="align-right">${x.direction==='income'?'+':'-'}${money(x.amount)}</td></tr>`).join(''):'<tr><td colspan="6" class="empty-state">当前筛选没有流水。</td></tr>'; }catch(e){if(q!==query())return;$('dataState').textContent='数据读取失败';$('transactionTable').querySelector('tbody').innerHTML=`<tr><td colspan="6" class="empty-state">${esc(e.message)}</td></tr>`;$('transactionTableSummary').textContent='未能读取';showToast(`流水加载失败：${e.message}`,'error');} }
async function checkCompliance(){
  const button=$('checkComplianceBtn'),q=query();button.disabled=true;
  $('complianceMeta').textContent='正在核验';
  try{const data=await api(`/compliance?${q}`);if(q!==query())return;renderCompliance(data);loaded();showToast('用途核验完成','success');}
  catch(error){if(q===query()){$('complianceMeta').textContent='核验失败';showToast(`核验失败：${error.message}`,'error');}}
  finally{button.disabled=false;}
}
async function editPurpose(invoiceId,field='purpose'){ const fieldName=field==='purpose'?'用途':'备注'; const value=window.prompt(`为 ${invoiceId} 填写${fieldName}：`); if(!value||!value.trim())return; const {year,month}=period(); try { const task=(await api('/tasks',{method:'POST',body:JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,kind:field,request_key:`ui_${crypto.randomUUID()}`,params:{invoice_id:invoiceId,value:value.trim(),month,year}})})).task; const change=task.change; if(!window.confirm(`变更预览\n${invoiceId} ${fieldName}：${change.before||'（未填写）'} → ${change.after}\n\n确认保存？`)){await api(`/tasks/${task.id}/cancel`,{method:'POST',body:JSON.stringify({user_id:state.currentUser})});showToast('已取消，未修改数据');return;} await api(`/tasks/${task.id}/confirm`,{method:'POST',body:JSON.stringify({user_id:state.currentUser})}); showToast('已保存，并完成回读核对','success'); loadInvoices(); loadDashboard(); }catch(e){showToast(`保存失败：${e.message}`,'error');} }
async function loadRules(){const q=query();$('dataState').textContent='正在读取数据';$('rulesGrid').innerHTML='<div class="panel empty-state"><p>正在读取规则版本</p></div>';try{const rules=await api(`/rules?${q}`);if(q!==query())return;loaded();$('rulesGrid').innerHTML=rules.length?rules.map(r=>`<article class="rule-card"><div class="rule-card-head"><div><h3>${esc(r.name)}</h3><span class="rule-version">${esc(r.id)} · v${esc(r.version)}</span></div><span class="tag ${r.enabled?'tag-on':''}">${esc(r.status)}</span></div><p>${esc(r.content)}</p><div class="rule-tags"><span class="tag">生效 ${esc(r.effectiveDate)}</span><span class="tag">适用 ${esc(r.companies.join('、'))}</span></div><div class="rule-card-actions"><button class="action-button" data-rule-edit="${esc(r.id)}" data-rule-version="${esc(r.version)}">编辑规则</button><button class="action-button ${r.enabled?'action-danger':''}" data-rule-toggle="${esc(r.id)}" data-rule-version="${esc(r.version)}" data-rule-enabled="${r.enabled}">${r.enabled?'停用版本':'启用版本'}</button></div></article>`).join(''):'<div class="panel empty-state"><p>当前企业还没有规则版本。</p></div>';document.querySelectorAll('[data-rule-edit]').forEach(x=>x.addEventListener('click',()=>openRuleEditor(rules.find(r=>r.id===x.dataset.ruleEdit&&r.version===x.dataset.ruleVersion))));document.querySelectorAll('[data-rule-toggle]').forEach(x=>x.addEventListener('click',()=>toggleRule(x.dataset.ruleToggle,x.dataset.ruleVersion,x.dataset.ruleEnabled==='true')));}catch(e){if(q!==query())return;$('dataState').textContent='数据读取失败';$('rulesGrid').innerHTML=`<div class="panel empty-state"><p>${esc(e.message)}</p></div>`;showToast(`规则加载失败：${e.message}`,'error');}}
function openRuleEditor(rule){const editing=Boolean(rule);$('ruleModalTitle').textContent=editing?'编辑规则':'新增规则';$('ruleForm').dataset.mode=editing?'edit':'create';$('ruleForm').dataset.originalId=editing?rule.id:'';$('ruleForm').dataset.originalVersion=editing?rule.version:'';$('ruleId').value=editing?rule.id:'';$('ruleVersion').value=editing?rule.version:'1.0';$('ruleName').value=editing?rule.name:'';$('ruleEffectiveDate').value=editing?rule.effectiveDate:`${state.currentMonth}-01`;$('ruleCompanies').value=editing?rule.companies.join(','):state.currentCompany;$('ruleContent').value=editing?rule.content:'';$('ruleStatus').textContent=editing?`当前状态：${rule.status}`:'新规则默认启用';$('ruleModal').showModal();}
async function saveRule(e){e.preventDefault();const form=$('ruleForm');const id=$('ruleId').value.trim(),version=$('ruleVersion').value.trim(),name=$('ruleName').value.trim(),content=$('ruleContent').value.trim(),companies=$('ruleCompanies').value.split(',').map(x=>x.trim()).filter(Boolean);if(!id||!version||!name||!content||!companies.length){showToast('请完整填写规则编号、版本、名称、企业和正文','warning');return;}const editing=form.dataset.mode==='edit';const endpoint=editing?`/rules/${encodeURIComponent(form.dataset.originalId)}/${encodeURIComponent(form.dataset.originalVersion)}`:'/rules';const method=editing?'PUT':'POST';$('ruleStatus').textContent='正在保存…';try{const data=await api(endpoint,{method,body:JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,id,version,name,companies,effectiveDate:$('ruleEffectiveDate').value,content,status:editing?undefined:'启用'})});$('ruleModal').close();showToast(editing?'规则版本已更新':'新规则已创建','success');loadRules();}catch(err){$('ruleStatus').textContent='保存失败';showToast(`保存规则失败：${err.message}`,'error');}}
async function toggleRule(id,version,enabled){const action=enabled?'停用':'启用';if(!confirm(`确定${action}《${id}》v${version}？`))return;try{await api(`/rules/${encodeURIComponent(id)}/${encodeURIComponent(version)}/status`,{method:'PATCH',body:JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,enabled:!enabled})});showToast(`规则版本已${action}`,'success');loadRules();}catch(e){showToast(`更新规则状态失败：${e.message}`,'error');}}
let memoryItems=[];
async function loadReviews(){
  const reviewBox=$('reviewList'), correctionBox=$('correctionList');
  if(!reviewBox||!correctionBox)return;
  reviewBox.innerHTML='<div class="empty-state"><p>正在读取复核队列</p></div>';
  correctionBox.innerHTML='<div class="empty-state"><p>正在读取更正任务</p></div>';
  try{
    const [reviews,corrections]=await Promise.all([api(`/reviews?${query()}`),api(`/corrections?${query()}`)]);
    reviewBox.innerHTML=reviews.reviews.length?reviews.reviews.map(r=>`<article class="log-card"><div class="log-card-head"><strong>${esc(r.title)}</strong><span class="tag ${r.status==='resolved'?'tag-on':''}">${esc(r.statusLabel)}</span></div><p>${esc(r.reason)}</p><small>${esc(r.kind)} · ${esc(r.source)} · ${esc(r.updated_at)}</small><div class="row-actions">${r.status==='pending'?`<button class="action-button" data-review-action="start" data-review-id="${esc(r.case_id)}">开始处理</button>`:''}${r.status!=='resolved'&&r.status!=='rejected'?`<button class="action-button" data-review-action="resolve" data-review-id="${esc(r.case_id)}">标记已解决</button><button class="action-button action-danger" data-review-action="reject" data-review-id="${esc(r.case_id)}">驳回</button>`:''}</div></article>`).join(''):'<div class="empty-state"><p>当前没有人工复核任务。</p></div>';
    correctionBox.innerHTML=corrections.corrections.length?corrections.corrections.map(c=>`<article class="log-card"><div class="log-card-head"><strong>${esc(c.original_invoice_id)} → ${esc(c.correction_invoice_id||'待新建')}</strong><span class="tag">${esc(c.status)}</span></div><p>${esc(c.reason)}</p><small>更正单 ${esc(c.case_id)} · ${esc(c.updated_at)}</small><div class="row-actions">${c.status==='open'?`<button class="action-button" data-correction-action="return" data-correction-id="${esc(c.case_id)}">退回原单</button><button class="action-button" data-correction-action="reopen" data-correction-id="${esc(c.case_id)}">重新打开</button><button class="action-button" data-correction-action="create_correction" data-correction-id="${esc(c.case_id)}">新建更正单</button>`:''}${c.status==='correction_created'?`<button class="action-button" data-correction-action="approve" data-correction-id="${esc(c.case_id)}">批准更正</button><button class="action-button action-danger" data-correction-action="reject" data-correction-id="${esc(c.case_id)}">驳回</button>`:''}</div></article>`).join(''):'<div class="empty-state"><p>还没有票据更正任务。可在发票台账选择待复核票据。</p></div>';
    reviewBox.querySelectorAll('[data-review-action]').forEach(b=>b.onclick=async()=>{try{await api(`/reviews/${b.dataset.reviewId}/${b.dataset.reviewAction}`,{method:'POST',body:JSON.stringify({})});loadReviews();}catch(e){showToast(e.message,'error');}});
    correctionBox.querySelectorAll('[data-correction-action]').forEach(b=>b.onclick=async()=>{try{await api(`/corrections/${b.dataset.correctionId}/${b.dataset.correctionAction}`,{method:'POST',body:JSON.stringify({})});loadReviews();loadInvoices();}catch(e){showToast(e.message,'error');}});
  }catch(e){reviewBox.innerHTML=`<div class="empty-state"><p>${esc(e.message)}</p></div>`;correctionBox.innerHTML='';}
}
function openMemoryEditor(item=null){
  const form=$('addMemoryModal').querySelector('form');form.dataset.memoryId=item?.id||'';
  $('memoryModalTitle').textContent=item?'更正记忆':'新增记忆';
  if($('memoryExpireDays'))$('memoryExpireDays').value=item?.expiresAt?Math.max(1,Math.ceil((Date.parse(item.expiresAt)-Date.now())/86400000)):30;
  if($('memoryTopic')){$('memoryTopic').value='';$('memoryTopic').disabled=Boolean(item);}
  $('memoryContent').value=item?.content||'';$('memoryImportance').value=item?.importance??.5;
  $('importanceValue').value=item?.importance??.5;$('memoryTags').value=(item?.tags||[]).join(',');
  $('memoryType').value=item?.type||'preference';$('memoryType').disabled=Boolean(item);
  $('addMemoryModal').showModal();
}
async function loadMemories(){
  const q=query();$('memoriesList').innerHTML='<div class="panel empty-state"><p>正在读取记忆</p></div>';
  try{const data=await api(`/memories?${q}`);if(q!==query())return;memoryItems=data;loaded();
    $('memoriesList').innerHTML=data.length?data.map(m=>`<article class="memory-card"><div class="memory-card-top"><div><p>${m.type==='task_state'?esc(taskDescription(JSON.parse(m.content))):esc(m.content)}</p><div class="memory-meta"><span>${esc(({task_state:'任务进度',preference:'长期偏好',context:'企业上下文'})[m.type])}</span><span>${new Date(m.createdAt).toLocaleDateString('zh-CN')}</span>${(m.tags||[]).map(t=>`<span class="tag">${esc(t)}</span>`).join('')}</div></div><div class="memory-actions">${m.type==='task_state'?'<button class="action-button" data-open-task>继续任务</button>':`<button class="action-button" data-edit-memory="${esc(m.id)}">更正</button><button class="memory-delete" data-memory="${esc(m.id)}">删除</button>`}</div></div></article>`).join(''):'<div class="panel empty-state"><p>还没有与当前企业相关的记忆。</p></div>';
    document.querySelectorAll('[data-memory]').forEach(x=>x.addEventListener('click',()=>deleteMemory(x.dataset.memory)));
    document.querySelectorAll('[data-edit-memory]').forEach(x=>x.addEventListener('click',()=>openMemoryEditor(data.find(m=>m.id===x.dataset.editMemory))));
    document.querySelectorAll('[data-open-task]').forEach(x=>x.addEventListener('click',()=>{navigate('chat');$('chatInput').value='继续上次未完成的任务，请展示当前进度和预览。';}));
  }catch(e){$('memoriesList').innerHTML=`<div class="panel empty-state"><p>${esc(e.message)}</p></div>`;showToast(e.message,'error');}
}
async function deleteMemory(id){if(!confirm('删除这条记忆？'))return;try{await api(`/memories/${id}?user_id=${state.currentUser}`,{method:'DELETE'});loadMemories();showToast('记忆已删除','success')}catch(e){showToast(e.message,'error')}}
async function addMemory(e){
  e.preventDefault();const content=$('memoryContent').value.trim();if(!content)return;
  const id=e.target.dataset.memoryId;
  try{await api(id?`/memories/${id}`:'/memories',{method:id?'PUT':'POST',body:JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,content,type:$('memoryType').value,importance:Number($('memoryImportance').value),tags:$('memoryTags').value.split(',').map(x=>x.trim()).filter(Boolean),expireDays:Number($('memoryExpireDays')?.value||30),topic:$('memoryTopic')?.value.trim()||null})});
    $('addMemoryModal').close();loadMemories();showToast(id?'记忆已更正':'记忆已保存','success');
  }catch(e){showToast(`保存失败：${e.message}`,'error');}
}
function prettyTrace(value){if(value===null||value===undefined||value==='')return '—';if(typeof value==='string'){try{return JSON.stringify(JSON.parse(value),null,2)}catch(_){return value}}try{return JSON.stringify(value,null,2)}catch(_){return String(value)}}
function traceEvent(event){if(event.kind==='context')return `<div class="trace-event trace-context"><div class="trace-marker">${icon('rules')}</div><div class="trace-event-body"><div class="trace-event-head"><strong>${esc(event.title||'上下文')}</strong><span>${esc(({plan:'计划',execute:'执行',verify:'核验'})[event.stage]||'计划')}</span></div><pre>${esc(prettyTrace(event.content))}</pre></div></div>`;if(event.kind==='tool')return `<div class="trace-event trace-tool"><div class="trace-marker">${icon('tool')}</div><div class="trace-event-body"><div class="trace-event-head"><strong>${esc(event.name||'工具调用')}</strong><span>${esc(event.timestamp||event.stage||'execute')}</span></div><div class="trace-label">参数</div><pre>${esc(prettyTrace(event.parameters))}</pre><div class="trace-label">结果${event.error?' · 失败':''}</div><pre class="${event.error?'trace-error':''}">${esc(prettyTrace(event.error||event.result))}</pre></div></div>`;const roleLabel={user:'用户输入',assistant:'模型回复',tool:'工具返回',system:'系统'}[event.role]||event.role;return `<div class="trace-event trace-${esc(event.role||'message')}"><div class="trace-marker">${icon(event.role==='user'?'user':event.role==='assistant'?'chat':'info')}</div><div class="trace-event-body"><div class="trace-event-head"><strong>${esc(roleLabel)}</strong><span>${esc(({plan:'计划',execute:'执行',verify:'核验'})[event.stage]||event.stage||'')}</span></div><div class="trace-content markdown-body">${event.role==='assistant'?renderMarkdown(event.content||''):esc(event.content||'').replace(/\n/g,'<br>')}</div></div></div>`}
function renderStages(stages){
  if(!stages?.length)return '';
  const names={plan:'计划',execute:'执行',verify:'核验'};
  return `<div class="trace-stages"><h4>执行进度</h4><ol>${stages.map(event=>{
    const time=event.timestamp?.split('T')[1]?.slice(0,8)||'';
    return `<li class="${event.status==='failed'?'stage-failed':''}"><time>${esc(time)}</time><span>${esc(names[event.stage]||event.stage)}</span><strong>${esc(event.label)}</strong></li>`;
  }).join('')}</ol></div>`;
}
function renderMetrics(metrics){if(!metrics||!Object.keys(metrics).length)return '';const model=metrics.model||{};const phases=metrics.phases||{};const tools=metrics.toolCalls||[];return `<section class="trace-metrics"><h4>运行指标</h4><div class="metric-inline"><span>总耗时 <b>${esc(metrics.durationMs??'—')} ms</b></span><span>模型请求 <b>${esc(model.requestCount??'—')}</b></span><span>重试 <b>${esc(model.retryCount??0)}</b></span><span>Token <b>${esc(model.totalTokens??'未返回')}</b></span><span>阶段 <b>计划 ${esc(phases.plan??'—')} · 执行 ${esc(phases.execute??'—')} · 核验 ${esc(phases.verify??'—')} ms</b></span></div>${tools.length?`<details><summary>工具耗时</summary><ul>${tools.map(t=>`<li>${esc(t.name)} · ${esc(t.durationMs)} ms · ${t.success?'完成':'失败'}</li>`).join('')}</ul></details>`:''}</section>`}
function renderRecord(record){const events=record.events||[];return `<details class="trace-card"><summary><div class="trace-summary-main"><strong>${esc(record.id)}</strong><span>${esc(new Date(record.createdAt).toLocaleString('zh-CN',{hour12:false}))}</span></div><div class="trace-summary-meta"><span>${esc(record.messageCount)} 条消息</span><span>${esc(record.toolCount)} 次工具调用</span><span>${record.rules?.length||0} 条规则依据</span><b>展开详情</b></div></summary><div class="trace-detail"><div class="trace-detail-head"><span>${esc(record.userId)} · ${esc(record.companyId)} · 会话 ${esc(record.sessionId)}</span><span>阶段：计划 → 执行 → 核验</span></div>${renderMetrics(record.metrics)}${renderStages(record.stages)}${renderModelInputs(record.modelInputs)}<div class="trace-timeline">${events.length?events.map(traceEvent).join(''):'<div class="empty-state"><p>这条记录没有可展开的事件。</p></div>'}</div></div></details>`}
async function loadLogs(){const q=query();$('dataState').textContent='正在读取数据';$('logsList').innerHTML='<div class="panel empty-state"><p>正在读取执行轨迹</p></div>';try{const data=await api(`/records?${q}`);if(q!==query())return;loaded();$('logsList').innerHTML=data.length?data.map(renderRecord).join(''):'<div class="panel empty-state"><p>还没有执行轨迹。</p></div>'}catch(e){if(q!==query())return;$('dataState').textContent='数据读取失败';$('logsList').innerHTML=`<div class="panel empty-state"><p>${esc(e.message)}</p></div>`;showToast(`轨迹加载失败：${e.message}`,'error')}}
async function loadSettings(){
  const status=$('settingsStatus');
  if(status) status.textContent='正在读取…';
  try{
    const data=await api('/settings');
    $('settingsApiBase').value=data.apiBase||'';
    $('settingsModel').value=data.model||'';
    $('settingsApiKey').value='';
    $('settingsKeyStatus').textContent=data.configured?`已配置 ${data.apiKeyMasked}`:'未配置';
    $('settingsPersist').checked=Boolean(data.persisted);
    if(status) status.textContent=data.persisted?'已读取本机 .env 配置':'已读取当前服务配置';
  }catch(e){
    if(status) status.textContent='读取失败';
    showToast(`读取模型设置失败：${e.message}`,'error');
  }
}
async function saveSettings(e){
  e.preventDefault();
  const status=$('settingsStatus');
  const apiBase=$('settingsApiBase').value.trim();
  const model=$('settingsModel').value.trim();
  const apiKey=$('settingsApiKey').value.trim();
  if(!apiBase||!model){showToast('请填写 API 地址和模型名称','warning');return;}
  status.textContent='正在应用…';
  try{
    const data=await api('/settings',{method:'POST',body:JSON.stringify({user_id:state.currentUser,api_base:apiBase,model,api_key:apiKey,persist:$('settingsPersist').checked})});
    $('settingsApiBase').value=data.apiBase||apiBase;
    $('settingsModel').value=data.model||model;
    $('settingsApiKey').value='';
    $('settingsKeyStatus').textContent=data.configured?`已配置 ${data.apiKeyMasked}`:'未配置';
    status.textContent=data.persisted?'已应用并保存到 .env':'已应用到当前服务';
    showToast(data.persisted?'模型设置已更新，并保存到 .env':'模型设置已更新','success');
  }catch(err){status.textContent='应用失败';showToast(`应用模型设置失败：${err.message}`,'error');}
}
async function testSettings(){
  const status=$('settingsStatus');
  const apiBase=$('settingsApiBase').value.trim();
  const model=$('settingsModel').value.trim();
  const apiKey=$('settingsApiKey').value.trim();
  if(!apiBase||!model){showToast('请先填写 API 地址和模型名称','warning');return;}
  status.textContent='正在连接模型…';
  $('testSettingsBtn').disabled=true;
  try{
    const data=await api('/settings/test',{method:'POST',body:JSON.stringify({user_id:state.currentUser,api_base:apiBase,model,api_key:apiKey})});
    status.textContent='连接成功';
    showToast(data.message||'连接成功，模型接口可用','success');
  }catch(err){status.textContent='连接失败';showToast(`模型连接失败：${err.message}`,'error');}
  finally{$('testSettingsBtn').disabled=false;}
}
function renderMarkdown(source){
  if(!window.marked||!window.DOMPurify)return `<p>${esc(source).replace(/\n/g,'<br>')}</p>`;
  const clean=DOMPurify.sanitize(marked.parse(String(source||''),{gfm:true,breaks:true}),{
    USE_PROFILES:{html:true},FORBID_TAGS:['img','style','form','input','button','iframe','video','audio'],
    FORBID_ATTR:['style','id','name']
  });
  const template=document.createElement('template');template.innerHTML=clean;
  template.content.querySelectorAll('a').forEach(link=>{link.target='_blank';link.rel='noopener noreferrer';});
  template.content.querySelectorAll('table').forEach(table=>{const wrap=document.createElement('div');wrap.className='markdown-table';table.replaceWith(wrap);wrap.appendChild(table);});
  template.content.querySelectorAll('pre').forEach(pre=>{const button=document.createElement('button');button.type='button';button.className='copy-code';button.textContent='复制';button.setAttribute('aria-label','复制代码');pre.prepend(button);});
  return template.innerHTML;
}
async function initChatSession(force=false){
  const key=`${state.currentUser}:${state.currentCompany}:${state.currentMonth}`;
  if(!force&&chatState.sessionId&&chatState.contextKey===key)return chatState.sessionId;
  if(chatState.starting){await chatState.starting;if(!force&&chatState.contextKey===key)return chatState.sessionId;}
  chatState.starting=(async()=>{
    const {year,month}=period();
    const r=await api('/chat/start',{method:'POST',body:JSON.stringify({user_id:state.currentUser,company_id:state.currentCompany,month,year,agent_id:$('chatAgent')?.value||'ledger'})});
    chatState.sessionId=r.sessionId;chatState.contextKey=key;renderTaskProgress(r.progress,null);if(window.refreshChatControls)setTimeout(refreshChatControls,0);return r.sessionId;
  })();
  try{return await chatState.starting;}catch(e){showToast(`任务会话初始化失败：${e.message}`,'error');throw e;}finally{chatState.starting=null;}
}
function outcomeLabel(status){return ({waiting_input:'等待补充信息',waiting_confirmation:'等待确认，尚未保存',cancelled:'任务已取消',failed:'任务未完成',completed:'本轮处理完成'})[status]||'回答完成';}
function taskDescription(p){return `${p.goal||'未完成任务'}${p.year&&p.month?` · ${p.year} 年 ${p.month} 月`:''}${p.pendingInvoices?.length?` · 待办 ${p.pendingInvoices.join('、')}`:''}${p.priorityInvoiceId?` · 优先 ${p.priorityInvoiceId}`:''}`;}
function renderTaskProgress(progress,outcome){
  chatState.progress=progress;chatState.outcome=outcome;
  const box=$('taskProgress');if(!progress||!Object.keys(progress).length){box.innerHTML='';return;}
  if((progress.batchId||progress.requestedChanges?.length)&&window.renderBatchProgress){renderBatchProgress(progress,outcome);return;}
  const preview=outcome?.preview,change=preview?.change;
  const restored=progress.taskId&&progress.presentedSession!==chatState.sessionId;
  box.innerHTML=`<section class="rail-card durable-task"><div class="rail-heading"><h3>${progress.taskId?'待确认变更':'任务进度'}</h3><span class="task-state-label">${esc(outcomeLabel(progress.status))}</span></div><p class="task-goal">${esc(progress.goal||'处理当前任务')}</p>${progress.month?`<p class="rail-note">${esc(progress.companyId)} · ${esc(progress.year)}.${esc(String(progress.month).padStart(2,'0'))}</p>`:''}${progress.pendingInvoices?.length?`<p class="task-pending">待办 ${progress.pendingInvoices.length} 项<br>${progress.pendingInvoices.map(i=>`<span class="task-invoice ${i===progress.priorityInvoiceId?'is-priority':''}">${esc(i)}${i===progress.priorityInvoiceId?' · 优先':''}</span>`).join('')}</p>`:''}${change?`<dl class="change-preview"><dt>${esc(change.invoiceId)} · ${change.field==='purpose'?'用途':'备注'}</dt><dd class="change-before">${esc(change.before||'原值未填写')}</dd><dd class="change-after">${esc(change.after)}</dd></dl><p class="rail-note">尚未保存，请核对变更内容。</p>`:progress.taskId?'<p class="rail-note">已找回待确认变更。先恢复并查看预览，再确认保存。</p>':''}<div class="task-buttons">${change&&!restored?'<button type="button" class="button button-dark" data-task-action="confirm">确认保存</button><button type="button" class="button button-light" data-task-action="cancel">取消变更</button>':'<button type="button" class="button button-light" data-resume-task>继续任务</button>'}</div></section>`;
  box.querySelector('[data-resume-task]')?.addEventListener('click',()=>{$('chatInput').value='继续上次未完成的任务，请先展示当前进度和变更预览。';$('chatForm').requestSubmit();});
  box.querySelectorAll('[data-task-action]').forEach(button=>button.addEventListener('click',()=>approveTask(button.dataset.taskAction)));
}
async function approveTask(action){
  if(chatState.busy||!chatState.progress?.taskId)return;
  setChatBusy(true);
  try{
    const result=await api(`/chat/${chatState.sessionId}/approval`,{method:'POST',body:JSON.stringify({user_id:state.currentUser,task_id:chatState.progress.taskId,action})});
    appendChat('user',action==='confirm'?'确认保存本次预览':'取消本次预览');appendChat('bot',result.reply);
    renderTaskProgress(result.progress,result.outcome);$('planHint').textContent=outcomeLabel(result.outcome?.status);
    if(!result.success)showToast(result.reply,'error');
  }catch(error){showToast(error.message,'error');}finally{setChatBusy(false);}
}
function renderModelInputs(inputs){
  if(!inputs?.length)return '';
  return `<section class="input-snapshots"><h4>逐次模型输入 · ${inputs.length} 次请求</h4><p class="rail-note">包含当时的系统提示、消息、规则、记忆、工具定义和裁剪结果，可还原模型所见上下文。</p>${inputs.map((input,i)=>`<details class="input-snapshot"><summary>请求 ${i+1} · ${input.phase==='plan'?'任务规划':'回答生成'} · ${esc(input.model)}<small>${esc(input.budget?.inputChars)} / ${esc(input.budget?.maxChars)} 字符 · 移除 ${input.budget?.droppedMessages||0} 条历史</small></summary><pre>${esc(prettyTrace(input))}</pre></details>`).join('')}</section>`;
}
function appendChat(role,text){
  $('chatMessages').querySelector('.chat-welcome')?.remove();
  const row=document.createElement('div');row.className=`chat-message ${role}`;
  row.innerHTML=`<div class="chat-avatar">${role==='user'?'你':'脉'}</div><div class="chat-content"><div class="chat-time">${role==='user'?'你':'账脉'} · ${new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})}</div><div class="message-bubble markdown-body">${role==='user'?`<p>${esc(text).replace(/\n/g,'<br>')}</p>`:renderMarkdown(text)}</div></div>`;
  $('chatMessages').appendChild(row);$('chatMessages').scrollTop=$('chatMessages').scrollHeight;return row;
}
function updateTaskPlan(stage,failed=false,complete=false){
  const index={plan:0,execute:1,verify:2}[stage]??0;
  $('planHint').textContent=complete?'本轮结果已归档':failed?'请求未完成，查看回复了解详情':'正在处理当前问题';
  document.querySelectorAll('.plan-list li').forEach((item,i)=>{item.classList.toggle('active',i===index&&!complete&&!failed);item.classList.toggle('done',i<index||complete);item.classList.toggle('failed',i===index&&failed);});
}
document.addEventListener('click',async event=>{
  const button=event.target.closest('.copy-code');if(!button)return;
  const code=button.closest('pre').querySelector('code');if(!code)return;
  try{await navigator.clipboard.writeText(code.textContent);button.textContent='已复制';setTimeout(()=>{if(button.isConnected)button.textContent='复制';},1600);}
  catch(_){showToast('复制失败，请选中代码后手动复制','error');}
});
function setChatBusy(busy){
  chatState.busy=busy; document.querySelectorAll('#taskProgress button').forEach(b=>b.disabled=busy);
  ['sendChatBtn','clearChatBtn','companySelect','monthPicker','userSelect','chatAgent','chatSessionPicker','chatUploadBtn','recoverRunBtn'].forEach(id=>{if($(id))$(id).disabled=busy;});
  $('sendChatBtn').innerHTML=busy?'<span>处理中</span>':`<span>发送</span>${icon('send')}`;
  $('chatForm').setAttribute('aria-busy',String(busy));
}
function setMobileNavigation(open){
  const mobile=matchMedia('(max-width:760px)').matches,wasOpen=document.body.classList.contains('nav-open');
  document.body.classList.toggle('nav-open',mobile&&open);
  $('workspaceNav').inert=mobile&&!open;
  $('mainContent').inert=mobile&&open;
  $('mobileMenuBtn')?.setAttribute('aria-expanded',String(mobile&&open));
  if(mobile&&open)$('workspaceNav').querySelector('.nav-item.active').focus();
  else if(mobile&&wasOpen)$('mobileMenuBtn')?.focus();
}
document.addEventListener('DOMContentLoaded',()=>{
  const button=document.createElement('button');button.id='mobileMenuBtn';button.className='icon-button mobile-menu';
  button.type='button';button.setAttribute('aria-label','打开导航');button.setAttribute('aria-controls','workspaceNav');
  button.innerHTML=icon('menu');
  document.querySelector('.mobile-brand').prepend(button);
  button.addEventListener('click',()=>setMobileNavigation(!document.body.classList.contains('nav-open')));
  $('navBackdrop').addEventListener('click',()=>setMobileNavigation(false));
  document.addEventListener('keydown',event=>{if(event.key==='Escape')setMobileNavigation(false);});
  matchMedia('(max-width:760px)').addEventListener('change',()=>setMobileNavigation(false));
  setMobileNavigation(false);
});
function renderExecutionReceipt(event){
  if(!event.tool)return;
  const names={analyze_finance:'财务明细分析',inspect_document_schema:'字段与质量检查',analyze_document:'资料统计',compare_documents:'跨表核对',validate_document_rows:'逐行公式核验',search_documents:'资料检索',read_document:'原文读取',check_invoice_compliance:'用途规则核验'};
  let receipts=document.querySelector('.execution-receipts');
  if(!receipts){receipts=document.createElement('div');receipts.className='execution-receipts';receipts.innerHTML='<p>已核对的操作</p>';document.querySelector('.plan-list')?.parentElement.appendChild(receipts);}
  const result=event.result||{},row=document.createElement('div');row.className='execution-receipt';
  const count=result.matchedCount??result.summary?.count;
  const detail=event.error?'请查看执行记录中的异常':count!=null?`匹配 ${count} 条记录`:result.value!=null?`计算结果 ${result.value}`:'参数与结果已保留，可打开本次执行记录';
  row.innerHTML=`${icon(event.error?'info':'check')}<div>${esc(names[event.tool]||event.tool)}<small>${esc(detail)}</small></div>`;
  receipts.appendChild(row);
}
async function sendChat(e){
  e.preventDefault();if(chatState.busy)return;
  const pendingKey=`ledgerflow.pending.${state.currentUser}:${state.currentCompany}:${state.currentMonth}`;
  const pending=JSON.parse(localStorage.getItem(pendingKey)||'null');
  if(pending&&!e.recovery){showToast('上次回复尚未核对，请先点击“恢复回复”查看真实状态','warning');return;}
  const input=$('chatInput'),text=e.recovery?pending?.message:input.value.trim();if(!text)return;
  setChatBusy(true);if(!e.recovery)appendChat('user',text);input.value='';
  const row=appendChat('bot','');row.classList.add('is-streaming');
  const content=row.querySelector('.chat-content'),bubble=row.querySelector('.message-bubble');
  const feedback=document.createElement('div');feedback.className='chat-feedback';feedback.setAttribute('role','status');
  const label=document.createElement('span');label.textContent='正在连接账脉…';
  const elapsed=document.createElement('time');feedback.append(label,elapsed);content.insertBefore(feedback,bubble);
  const started=Date.now();const ticker=setInterval(()=>{elapsed.textContent=`${Math.floor((Date.now()-started)/1000)} 秒`;},1000);
  const controller=new AbortController();let watchdog;
  const resetWatchdog=()=>{clearTimeout(watchdog);watchdog=setTimeout(()=>controller.abort(),180000);};
  let markdown='',frame=null,done=false,failed=false,streamError='',currentStage='plan';
  function paint(){frame=null;const box=$('chatMessages');const pinned=box.scrollHeight-box.scrollTop-box.clientHeight<130;bubble.innerHTML=renderMarkdown(markdown);if(pinned)box.scrollTop=box.scrollHeight;}
  function schedule(){if(frame===null)frame=requestAnimationFrame(paint);}
  updateTaskPlan('plan');
  document.querySelector('.execution-receipts')?.remove();
  try{
    if(e.recovery&&pending?.session_id){chatState.sessionId=pending.session_id;chatState.contextKey=`${state.currentUser}:${state.currentCompany}:${state.currentMonth}`;}
    await initChatSession();resetWatchdog();
    const payload=e.recovery?pending:{user_id:state.currentUser,session_id:chatState.sessionId,message:text,request_key:crypto.randomUUID()};
    localStorage.setItem(pendingKey,JSON.stringify(payload));
    const run=payload.runId?{runId:payload.runId}:await api('/runs',{method:'POST',body:JSON.stringify(payload)});
    payload.runId=run.runId;localStorage.setItem(pendingKey,JSON.stringify(payload));
    const response=await fetch(`/api/runs/${run.runId}/events?user_id=${state.currentUser}`,{signal:controller.signal});
    if(!response.ok){const body=await response.json().catch(()=>({}));throw new Error(body.error||`请求失败（${response.status}）`);}
    if(!response.body||!response.headers.get('content-type')?.includes('text/event-stream'))throw new Error('接口没有返回回复流，请刷新页面后重试。');
    await LedgerSSE.consume(response.body.getReader(),event=>{
      resetWatchdog();
      if(event.type==='status'){currentStage=event.stage;label.textContent=event.label;updateTaskPlan(event.stage,event.status==='failed');$('planHint').textContent=event.label;renderExecutionReceipt(event);}
      if(event.type==='answer_start'){markdown='';schedule();}
      if(event.type==='delta'){markdown+=event.text;label.textContent='正在生成回答…';schedule();}
      if(event.type==='error'){failed=true;streamError=event.message;label.textContent=event.message;}
      if(event.type==='done'){
        localStorage.removeItem(pendingKey);
        done=true;failed=!event.success;markdown=event.reply||markdown;renderTaskProgress(event.progress,event.outcome);schedule();
        if(event.recordId){const link=document.createElement('button');link.type='button';link.className='trace-link';link.textContent='查看本次执行记录';link.addEventListener('click',async()=>{navigate('logs');await loadLogs();const record=Array.from(document.querySelectorAll('.trace-card')).find(el=>el.querySelector('.trace-summary-main strong')?.textContent===event.recordId);if(record){record.open=true;record.scrollIntoView({behavior:'smooth',block:'start'});}});content.appendChild(link);}
        if(window.renderSourceLinks)renderSourceLinks(content,event.sources||[]);
      }
    });
    if(!done){const status=await api(`/runs/${run.runId}?user_id=${state.currentUser}`);if(status.run.status!=='running')localStorage.removeItem(pendingKey);throw new Error(streamError||'连接已中断。任务和结果已保留，请点击“恢复回复”。');}
    label.textContent=failed?'本次请求未完成，请查看回复与执行记录':outcomeLabel(chatState.outcome?.status);
    updateTaskPlan('verify',failed,!failed);$('planHint').textContent=outcomeLabel(chatState.outcome?.status);
  }catch(err){
    failed=true;controller.abort();const message=err.name==='AbortError'?'回复连接超时，任务已保留，请点击“恢复回复”。':err.message;
    label.textContent=message;feedback.classList.add('is-error');updateTaskPlan(currentStage,true);
    if(!markdown)markdown=message;
  }finally{
    clearTimeout(watchdog);clearInterval(ticker);if(frame!==null)cancelAnimationFrame(frame);paint();
    row.classList.remove('is-streaming');feedback.classList.toggle('is-error',failed);elapsed.textContent=`${Math.floor((Date.now()-started)/1000)} 秒`;
    setChatBusy(false);input.focus();
  }
}
document.addEventListener('DOMContentLoaded',()=>{
  chatWelcomeHTML=$('chatMessages').innerHTML;
  syncContext();loadDashboard();initChatSession().catch(()=>{});
  $('createReviewBtn')?.addEventListener('click',async()=>{
    const title=prompt('复核事项标题：'); if(!title)return;
    const reason=prompt('需要会计确认的原因：'); if(!reason)return;
    try{await api('/reviews',{method:'POST',body:JSON.stringify({kind:'manual',title,reason,source:'user'})});showToast('已加入人工复核队列','success');loadReviews();}catch(e){showToast(e.message,'error');}
  });
  document.querySelectorAll('.nav-item').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.tab)));
  document.addEventListener('click',event=>{
    const destination=event.target.closest('[data-go]');if(destination)navigate(destination.dataset.go);
    const suggestion=event.target.closest('.suggestion');if(suggestion){$('chatInput').value=suggestion.dataset.prompt;$('chatInput').focus();}
  });
  function changeContext(){
    $('dataState').textContent='正在读取数据';syncContext();
    $('chatMessages').innerHTML=chatWelcomeHTML;renderTaskProgress(null,null);
    document.querySelectorAll('.plan-list li').forEach(item=>item.classList.remove('active','done','failed'));
    $('planHint').textContent='发送问题后显示执行进度';
    navigate(document.querySelector('.nav-item.active').dataset.tab);
  }
  $('companySelect').addEventListener('change',event=>{state.currentCompany=event.target.value;changeContext();});
  $('monthPicker').addEventListener('change',event=>{if(/^\d{4}-(0[1-9]|1[0-2])$/.test(event.target.value)){state.currentMonth=event.target.value;changeContext();}});
  $('userSelect').addEventListener('change',event=>{state.currentUser=event.target.value;changeContext();});
  $('refreshBtn').addEventListener('click',()=>navigate(document.querySelector('.nav-item.active').dataset.tab));
  document.addEventListener('keydown',event=>{
    if(event.altKey&&!event.ctrlKey&&!event.metaKey&&['1','2','3','4'].includes(event.key)){
      event.preventDefault();navigate(['dashboard','chat','invoicing','transactions'][Number(event.key)-1]);
    }
    if(event.key==='Tab'&&document.body.classList.contains('nav-open')){
      const buttons=[...$('workspaceNav').querySelectorAll('button:not([disabled])')],first=buttons[0],last=buttons.at(-1);
      if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
      else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
    }
  });
  $('settingsBtn').addEventListener('click',()=>{$('settingsModal').showModal();loadSettings();});
  $('settingsForm').addEventListener('submit',saveSettings);$('testSettingsBtn').addEventListener('click',testSettings);
  $('closeSettingsBtn').addEventListener('click',()=>$('settingsModal').close());
  $('addRuleBtn').addEventListener('click',()=>openRuleEditor());$('ruleForm').addEventListener('submit',saveRule);
  $('closeRuleModal').addEventListener('click',()=>$('ruleModal').close());
  $('checkComplianceBtn').addEventListener('click',checkCompliance);
  $('onlyMissingPurpose').addEventListener('change',loadInvoices);$('transactionFilter').addEventListener('change',loadTransactions);
  $('chatForm').addEventListener('submit',sendChat);
  $('clearChatBtn').addEventListener('click',()=>{
    if(!confirm('新建对话并清空当前页面中的消息？'))return;
    $('chatMessages').innerHTML=chatWelcomeHTML;
    document.querySelectorAll('.plan-list li').forEach(item=>item.classList.remove('active','done','failed'));
    $('planHint').textContent='发送问题后显示执行进度';initChatSession(true).catch(()=>{});
  });
  $('addMemoryBtn').addEventListener('click',()=>openMemoryEditor());
  $('addMemoryModal').querySelector('form').addEventListener('submit',addMemory);
  $('memoryImportance').addEventListener('input',event=>$('importanceValue').value=event.target.value);
  $('addMemoryModal').querySelector('.close-btn').addEventListener('click',()=>$('addMemoryModal').close());
  $('exportInvoiceBtn').addEventListener('click',async()=>{try{const data=await api(`/invoices?${query()}`);exportCSV(data.items,`invoices_${state.currentCompany}_${state.currentMonth}.csv`);}catch(error){showToast(error.message,'error');}});
  $('exportBankBtn').addEventListener('click',async()=>{try{const data=await api(`/bank?${query()}`);exportCSV(data.items,`bank_${state.currentCompany}_${state.currentMonth}.csv`);}catch(error){showToast(error.message,'error');}});
});
function exportCSV(rows,name){if(!rows.length){showToast('没有可导出的数据','warning');return}const keys=Object.keys(rows[0]);const csv='\ufeff'+[keys.join(','),...rows.map(r=>keys.map(k=>JSON.stringify(r[k]??'')).join(','))].join('\n');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));a.download=name;a.click();URL.revokeObjectURL(a.href);}

document.addEventListener('DOMContentLoaded',()=>{
  $('documentFile')?.addEventListener('change',e=>{const file=e.target.files?.[0];const label=$('documentFileName');if(label)label.textContent=file?file.name:'选择资料文件';e.target.closest('.file-picker')?.classList.toggle('has-file',Boolean(file));});
  $('documentUploadForm')?.addEventListener('submit',async e=>{e.preventDefault();const file=$('documentFile').files[0];if(!file)return;const form=new FormData();form.append('file',file);form.append('visibility',$('documentVisibility').value);form.append('user_id',state.currentUser);form.append('company_id',state.currentCompany);try{await apiForm('/documents/upload',form);showToast('资料已上传并建立版本','success');e.target.reset();const label=$('documentFileName');if(label)label.textContent='选择资料文件';$('documentFile')?.closest('.file-picker')?.classList.remove('has-file');loadDocuments();}catch(err){showToast(`上传失败：${err.message}`,'error');}});
});
