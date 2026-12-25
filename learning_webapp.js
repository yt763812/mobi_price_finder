'use strict';
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
const labels={pending:'Не проверено',same_variant:'Та же модификация',same_model:'Та же модель, другая модификация',different_model:'Другая модель',uncertain:'Недостаточно информации'};
const reasons={target_top1:'Цель первая',target_top8:'Цель в топ-8',target_not_retrieved:'Цель вне топ-8',no_candidates:'Нет кандидатов',target_not_in_drafts:'Нет целевой группы'};
let state={cards:[],run_id:null,job_id:null,summary:{},owner:false},filtered=[],index=0,tab='queue',busy=false,ruleOffset=0,historyOffset=0;
function text(id,v){$(id).textContent=v??''}
function notify(msg,error=false){text('message',msg);$('message').className=error?'error':'success'}
function make(tag,value,cls){const node=document.createElement(tag);node.textContent=value??'';if(cls)node.className=cls;return node}
function card(){return filtered[index]}
function controls(){document.querySelectorAll('button').forEach(b=>b.disabled=busy);$('prev').disabled=busy||index===0;$('next').disabled=busy||index>=filtered.length-1;const c=card();const exact=document.querySelector('[data-label="same_variant"]');if(exact)exact.disabled=busy||!!c?.quality?.conflicts?.length}
async function api(action,data={}){
 if(!tg?.initData)throw new Error('Открой центр обучения из кнопки в Telegram.');
 const response=await fetch('/api/learning/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...data,initData:tg.initData}),cache:'no-store'});
 let payload;try{payload=await response.json()}catch{throw new Error('Сервер недоступен. Повтори попытку.')}
 if(!response.ok)throw new Error(payload.error||'Ошибка запроса');
 return payload;
}
async function work(fn){if(busy)return;busy=true;controls();notify('');try{await fn()}catch(e){notify(e.message,true)}finally{busy=false;controls()}}
function selectOptions(id,values){const el=$(id),old=el.value;el.replaceChildren(new Option('Все',''));for(const value of [...new Set(values.filter(Boolean))].sort((a,b)=>a.localeCompare(b,'ru')))el.add(new Option(value,value));if([...el.options].some(o=>o.value===old))el.value=old}
function resetRule(){['phrase','field','value','evidence'].forEach(id=>$(id).value='');$('ruleKind').value='model_alias';$('attributeFields').hidden=true}
function filter(keep){
 const q=$('search').value.toLocaleLowerCase().trim(),category=$('category').value,supplier=$('supplier').value,reason=$('reason').value,label=$('label').value;
 filtered=state.cards.filter(c=>(!category||c.category===category)&&(!supplier||c.supplier===supplier)&&(!reason||c.legacy_reason===reason)&&(!label||(label==='quality_conflict'?c.label==='same_variant'&&!!c.quality?.conflicts?.length:c.label===label))&&(!q||[c.target,c.name,c.target_color,c.supplier,c.pid,c.category].join(' ').toLocaleLowerCase().includes(q)));
 if(keep){const found=filtered.findIndex(c=>c.key===keep);if(found>=0)index=found}
 index=Math.max(0,Math.min(index,filtered.length-1));render();
}
function render(){
 const completed=state.cards.filter(c=>c.label!=='pending').length;
 text('total',state.cards.length);text('done',completed);text('pending',state.cards.length-completed);
 $('progress').style.width=(state.cards.length?100*completed/state.cards.length:0)+'%';
 text('run',state.run_id?'Сверка #'+state.job_id+' · тест v'+(state.summary.version||'?')+' · сохранённая выборка':'Сначала запусти тест распознавания в боте.');
 const c=card();$('card').hidden=!c;$('empty').hidden=!!c;text('position',c?'Карточка '+(index+1)+' из '+filtered.length:'0 карточек');
 text('decision',c?labels[c.label]:'');controls();if(!c)return;
 text('target',c.target);text('details',[c.category,'Цвет: '+(c.target_color||'не указан'),'Onliner ID: '+(c.pid||'—')].join(' · '));
 text('supplierName',c.supplier||'Поставщик не указан');text('original',c.name);text('delivery',c.days===null||c.days===undefined?'Доставка не указана':'Доставка: '+c.days+' раб. дн.');
 text('why','Предыдущий отказ: '+(c.legacy_reason||'—')+' · '+(reasons[c.status]||c.status||'—'));
 renderQuality(c);
 $('options').replaceChildren();for(const o of c.options||[]){const node=make('p',[o.brand,o.model].filter(Boolean).join(' '),'muted');$('options').append(node)}
 if(!(c.options||[]).length)$('options').append(make('p','Нет сохранённых кандидатов.','muted'));
 document.querySelectorAll('[data-label]').forEach(b=>{b.classList.toggle('selected',b.dataset.label===c.label);b.setAttribute('aria-pressed',String(b.dataset.label===c.label))});
 $('ruleArea').hidden=!(state.owner&&c.supplier_id&&c.target_model_id&&['same_variant','same_model'].includes(c.label)&&!(c.label==='same_variant'&&c.quality?.conflicts?.length));resetRule();
}
function referenceLabel(q){return ({saved_catalog:'Название из сохранённой сверки',current_catalog:'Название из текущего справочника',saved_shop:'Сохранённое название MobiStore',draft_model:'Черновая модель'})[q.reference_source]||'Эталонное название'}
function discrepancy(f){return f.label+': '+f.target+' ↔ '+f.supplier}
function renderQuality(c){
 const root=$('qualityBox'),q=c.quality;root.replaceChildren();root.hidden=!q;if(!q)return;
 root.className='quality-box'+(q.conflicts.length?' conflict':'');
 root.append(make('strong',q.conflicts.length?'Обнаружены явные различия':'Проверка характеристик'));
 root.append(make('p',referenceLabel(q)+': '+q.reference_title,'muted'));
 for(const f of q.conflicts)root.append(make('p',discrepancy(f),'error'));
 for(const f of q.warnings)root.append(make('p','Требует уточнения: '+discrepancy(f),'muted'));
 if(q.conflicts.length)root.append(make('p','Нельзя отметить ту же модификацию. Выбери другую модификацию или уточни данные.','note'));
 else root.append(make('p',q.comparable.length?'Явных технических конфликтов не найдено. Это не доказательство совпадения.':'Недостаточно явно сопоставимых характеристик.','note'));
}
async function loadQueue(){const keep=card()?.key;state=await api('queue');text('role',state.owner?'Владелец · решения и правила':'Менеджер · проверка карточек');$('app').hidden=false;selectOptions('category',state.cards.map(c=>c.category));selectOptions('supplier',state.cards.map(c=>c.supplier));selectOptions('reason',state.cards.map(c=>c.legacy_reason));filter(keep)}
async function decide(label){const c=card();if(!c)return;await work(async()=>{const result=await api('decide',{run_id:state.run_id,index:c.index,key:c.key,label,revision:c.revision});Object.assign(c,result);const old=index;if($('label').value&&$('label').value!==label){filter();index=Math.min(old,Math.max(0,filtered.length-1));render()}else render();notify(label==='pending'?'Возвращено на проверку.':'Решение сохранено.');})}
async function saveRule(){const c=card();if(!c)return;const data={run_id:state.run_id,index:c.index,key:c.key,revision:c.revision,kind:$('ruleKind').value,phrase:$('phrase').value.trim(),evidence:$('evidence').value.trim()};
 if(data.kind==='attribute'){data.field=$('field').value.trim();data.value=$('value').value.trim()}
 if(!data.phrase||data.evidence.length<8){notify('Укажи фразу и проверенное основание.',true);return}
 await work(async()=>{const r=await api('rule',data);resetRule();notify('Правило #'+r.id+' сохранено. Только диагностика.')})
}
function listRecord(root,title,details){const node=make('div','','record');node.append(make('strong',title));for(const d of details)node.append(make('p',d,'muted'));root.append(node);return node}
async function loadRules(){const r=await api('rules',{offset:ruleOffset});text('ruleStats','Активных: '+r.stats.active+' · псевдонимов: '+r.stats.aliases+' · связей: '+r.stats.attributes+' · отозвано: '+r.stats.revoked);const root=$('ruleList');root.replaceChildren();if(!r.items.length)root.append(make('p','Нет правил.','muted'));for(const x of r.items.slice(0,5)){const node=listRecord(root,'#'+x.id+' · '+(x.active?'Активно':'Отозвано'),[[x.brand,x.model].join(' '),x.supplier_id?(x.supplier||'Поставщик #'+x.supplier_id):'Общая связь',x.phrase+(x.kind==='attribute'?' → '+x.canonical_value:''),'Основание: '+x.evidence]);if(state.owner&&x.active){const b=make('button','Отозвать правило');b.addEventListener('click',()=>work(async()=>{if(!window.confirm('Отозвать правило #'+x.id+'? История сохранится.'))return;await api('revoke',{rule_id:x.id});await loadRules();notify('Правило отозвано.')}));node.append(b)}}$('rulePrev').hidden=ruleOffset===0;$('ruleNext').hidden=r.items.length<=5}
async function loadHistory(){const r=await api('history',{offset:historyOffset});const root=$('historyList');root.replaceChildren();if(!r.items.length)root.append(make('p','История пока пуста.','muted'));for(const x of r.items.slice(0,20)){const c=x.snapshot||{};listRecord(root,labels[x.label]||x.label,[c.target||'—',(c.supplier||'')+' · '+(c.name||''),'Версия '+x.revision+' · сотрудник '+x.actor_id+' · '+new Date(x.changed_at).toLocaleString('ru-RU')])}$('historyPrev').hidden=historyOffset===0;$('historyNext').hidden=r.items.length<=20}
function ratio(n,total){return total?String(Math.round(n*1000/total)/10).replace('.',',')+'%':'—'}
function countLine(root,title,n,total){
 const node=make('div','','analysis-line');node.append(make('span',title),make('strong',n+' · '+ratio(n,total)));
 const progress=make('div','','progress'),bar=make('div','');bar.style.width=(total?Math.min(100,n*100/total):0)+'%';progress.append(bar);node.append(progress);root.append(node)
}
const buckets={conflict:'Явное техническое различие',identity_review:'Проверить распознавание (доставка 0–2 дня)',commercial_stage:'Коммерческий этап по старой сверке',delivery_slow:'Доставка более 2 дней',delivery_unknown:'Срок доставки не указан',unknown_stage:'Причина не определена'};
function openQualityCase(key){
 if(busy)return;
 const c=state.cards.find(x=>x.key===key);
 if(!c){notify('Пара относится к другой сохранённой выборке. Она доступна здесь для анализа.',true);return}
 for(const id of ['search','category','supplier','reason','label'])$(id).value='';
 index=0;filter(key);openTab('queue');$('card').scrollIntoView({block:'start',behavior:'smooth'});
}
function renderQualityAnalytics(q){
 const count=q.counts||{},total=count.same_variant||0;
 text('qualityScope','Пары, отмеченные как «та же модификация»: '+total+' · с явными различиями: '+(count.conflicting||0)+' · без сопоставимых полей: '+(count.no_comparable_fields||0));
 const root=$('qualityCounts');root.replaceChildren();
 for(const [k,v] of Object.entries(buckets))countLine(root,v,count['bucket_'+k]||0,total);
 root.append(make('p','Предупреждения без явного конфликта: '+(count.warning_only||0),'muted'));
 const conflicts=$('qualityConflicts'),examples=$('qualityExamples'),reasonRoot=$('qualityReasons');
 conflicts.replaceChildren();examples.replaceChildren();reasonRoot.replaceChildren();
 for(const r of q.reasons||[])listRecord(reasonRoot,r.reason,Object.entries(r.counts).map(([k,n])=>(buckets[k]||k)+': '+n));
 const disputed=(q.examples||[]).filter(e=>e.bucket==='conflict');
 if(!disputed.length)conflicts.append(make('p','В доступных проверках явных различий не найдено.','muted'));
 for(const e of disputed){
  const node=listRecord(conflicts,e.target||'—',[e.supplier+' · '+e.name,referenceLabel(e.quality)+': '+e.quality.reference_title,...e.quality.conflicts.map(discrepancy)]);
  if(state.cards.some(c=>c.key===e.key)){const b=make('button','Перепроверить карточку');b.addEventListener('click',()=>openQualityCase(e.key));node.append(b)}
 }
 for(const e of (q.examples||[]).filter(e=>e.bucket!=='conflict')){
  const node=listRecord(examples,e.target||'—',[e.supplier+' · '+e.name,buckets[e.bucket]||e.bucket,'Старый отказ: '+(e.legacy_reason||'—')+' · доставка: '+(e.days==null?'не указана':e.days+' дн.')]);
  if(state.cards.some(c=>c.key===e.key)){const b=make('button','Открыть карточку');b.addEventListener('click',()=>openQualityCase(e.key));node.append(b)}
 }
 if(q.examples_total>(q.examples||[]).length)examples.append(make('p','Показаны только первые '+q.examples.length+' из '+q.examples_total+' пар.','muted'));
}
function renderBreakdown(id,groups){
 const root=$(id);root.replaceChildren();
 if(!groups.length){root.append(make('p','Нет решений.','muted'));return}
 for(const g of groups){const counts=Object.entries(labels).filter(([k])=>g.counts[k]).map(([k,v])=>v+': '+g.counts[k]);listRecord(root,g.name+' · '+g.total,counts)}
}
async function loadAnalytics(){
 const result=await api('analytics'),s=result.summary,c=s.all_counts;
 const total=Object.values(c).reduce((a,b)=>a+b,0),reviewed=total-(c.pending||0);
 text('analysisScope','Сохранённых пар: '+total+' · проверено: '+reviewed+(s.limited?' · подробная аналитика последних '+s.limit+' пар':' · по всем сохранённым решениям'));
 const root=$('analysisLabels');root.replaceChildren();
 for(const key of ['same_variant','same_model','different_model','uncertain','pending'])countLine(root,labels[key],c[key]||0,total);
 const r=s.retrieval,retrieval=$('analysisRetrieval');retrieval.replaceChildren();
 const positive=r.positive||0,known=positive-(r.positive_status_unknown||0);
 countLine(retrieval,'Та же модель: цель в топ-1',r.positive_top1||0,known);
 countLine(retrieval,'Та же модель: цель в топ-8',r.positive_top8||0,known);
 countLine(retrieval,'Другая модель: цель в топ-8',r.negative_in_top8||0,r.negative||0);
 retrieval.append(make('p','Подтверждённых пар одной модели: '+positive+'; разных моделей: '+(r.negative||0)+'. Для '+(r.positive_status_unknown||0)+' положительных пар статус поиска неизвестен.','muted'));
 renderBreakdown('analysisCategories',s.categories);renderBreakdown('analysisSuppliers',s.suppliers);renderBreakdown('analysisReasons',s.reasons);
 if(result.quality)renderQualityAnalytics(result.quality);
 const pRoot=$('proposalList');pRoot.replaceChildren();
 const blocked=result.blocked||{};
 text('proposalScope',s.limited?'Предложения отключены: превышен безопасный предел анализа.':'Предложений: '+result.proposals.length+' · исключено знакомых/неоднозначных фрагментов: '+(blocked.not_novel||0)+' · характеристик в названиях: '+(blocked.variant_noise||0)+' · конфликтующих: '+(blocked.review_conflict||0)+' · пересечений с правилами: '+(blocked.existing_rule||0)+' · скрыто: '+(blocked.dismissed||0)+' · исключено пар с техническим конфликтом: '+(blocked.quality_conflict||0));
 if(!result.proposals.length)pRoot.append(make('p','Нет достаточно обоснованных новых связей. Это нормально: проверенные решения сохранены.','muted'));
 const kinds={generation:'Поколение / альтернативное обозначение',color:'Цвет',model_alias:'Альтернативное название модели'};
 for(const [type,heading] of Object.entries(kinds)){
  const proposals=result.proposals.filter(p=>p.type===type);
  if(!proposals.length)continue;
  const group=make('details','','proposal-group');group.append(make('summary',heading+' · '+proposals.length));
  if(Object.keys(kinds).filter(k=>result.proposals.some(p=>p.type===k)).length===1)group.open=true;
  for(const p of proposals){
   const node=make('details','','proposal');
   const title=make('summary',[p.brand,p.target].filter(Boolean).join(' '));
   title.append(make('span',p.new_fragment+' → '+p.old_fragment+' · '+p.distinct_names+' разных строк','proposal-summary-note'));
   node.append(title,make('p',(p.supplier||'')+' · '+(p.category||''),'muted'),make('p','Фраза у поставщика','muted'),make('div',p.phrase,'proposal-phrase'),make('p','Проверенных пар: '+p.support_count+' · разных строк: '+p.distinct_names,'muted'));
   if(p.kind==='attribute')node.append(make('p','Предлагаемая связь: '+p.new_fragment+' → '+p.canonical_value+'. Сохраняется как отдельная характеристика, не подтверждает закупку.','note'));
   else node.append(make('p','Подсказка для поиска модели, не подтверждение комплектации.','note'));
   const detail=make('details','');detail.append(make('summary','Исходные подтверждения ('+p.support_count+')'));
   for(const e of p.examples)listRecord(detail,e.name,[e.target+' · '+(e.color||'цвет не указан'),labels[e.label]||e.label]);
   if(p.support_count>p.examples.length)detail.append(make('p','Показаны первые '+p.examples.length+' из '+p.support_count+' пар.','muted'));
   node.append(detail);
   if(state.owner){
    const select=make('select','');select.setAttribute('aria-label','Основание подтверждения');select.add(new Option('Выбери основание проверки',''));
    for(const [k,v] of Object.entries(result.proof_options||{}))select.add(new Option(v,k));
    const evidence=make('textarea','');evidence.maxLength=220;evidence.placeholder='Комментарий или ссылка на источник (необязательно)';evidence.setAttribute('aria-label','Комментарий к проверке');
    const approve=make('button',p.kind==='attribute'?'Подтвердить связь':'Подтвердить псевдоним','primary');
    approve.addEventListener('click',()=>work(async()=>{
     if(!select.value)throw new Error('Сначала выбери основание проверки.');
     if(!window.confirm('Сохранить эту проверенную связь только для данного поставщика и модели?'))return;
     const r=await api('approve_proposal',{proposal_id:p.id,proof_type:select.value,evidence:evidence.value.trim()});
     await loadAnalytics();notify('Правило #'+r.id+' сохранено. Закупочные цены не изменены.');
    }));
    const hide=make('button','Не подходит');
    hide.addEventListener('click',()=>work(async()=>{
     if(!window.confirm('Скрыть это предложение? Решения по товарам останутся без изменений.'))return;
     await api('dismiss_proposal',{proposal_id:p.id});await loadAnalytics();notify('Предложение скрыто.');
    }));
    const actions=make('div','','row');actions.append(approve,hide);node.append(select,evidence,actions);
   }
   group.append(node);
  }
  pRoot.append(group);
 }
}
let bulkOffset=0,bulkGroupOffset=0,bulkData=null;
const bulkStatuses={explicit_conflict:'Явное различие',condition_or_ambiguity:'Состояние / неоднозначность',needs_evidence:'Нужно техническое подтверждение',code_hypothesis:'Гипотеза заводского кода',technical_hypothesis:'Гипотеза технической связи'};
async function loadBulk(){
 const r=await api('bulk',{offset:bulkOffset,group_offset:bulkGroupOffset});bulkData=r;
 text('bulkScope',r.job_id?'Сверка #'+r.job_id+(r.current?'':' · устаревший результат, подтверждение недоступно'):'Запусти новую сверку Onliner для массовой диагностики.');
 const s=r.summary||{},counts=$('bulkCounts');counts.replaceChildren();
 for(const [k,v] of [['targets','Карточек с быстрыми поставщиками'],['cards_analyzed','Проанализировано карточек'],['cards_with_samples','Карточек с выборкой'],['without_samples','Без подходящей выборки'],['pairs_checked','Проверено пар'],['pairs_with_observed_code','Пар с кодом из каталога'],['pairs_with_linked_code','Пар с кодом из связанной группы'],['explicit_conflict','Пар с явными противоречиями'],['proposal_cards','Карточек с гипотезами'],['proposals_saved','Предложений сохранено'],['seconds','Секунд']])counts.append(make('p',v+': '+(s[k]??0)));
 if(s.research){const rs=s.research;counts.append(make('p','Поиск документации: '+({ok:'выполнен',no_api_key:'нужен ключ Exa, Tavily или Brave',quota_exhausted:'месячный лимит исчерпан',no_proposals:'нет гипотез',disabled:'отключён',provider_error:'ошибка поискового сервиса',error:'ошибка'}[rs.state]||rs.state)+' · запросов: '+(rs.queries||0)+' · найдено: '+(rs.found||0)+' · из кеша: '+(rs.cached||0),'muted'));if(rs.providers)counts.append(make('p','Запросы по сервисам: '+JSON.stringify(rs.providers)+'; за месяц: '+JSON.stringify(rs.monthly_usage||{}),'muted'));if(rs.document_rejections)counts.append(make('p','Отказы документов: '+JSON.stringify(rs.document_rejections),'muted'));}
 if(s.time_limit||s.target_limit)counts.append(make('p','Достигнут лимит диагностики; результат частичный.','note'));
 const groups=$('bulkGroups');groups.replaceChildren();
 for(const g of r.groups||[]){
  const d=make('details','','proposal-group');d.append(make('summary',g.category+' · '+g.reason+' · '+(bulkStatuses[g.status]||g.status)+' · '+g.cards+' карточек'));
  d.append(make('p','Пар: '+g.pairs+'; карточки могут входить в несколько групп.','muted'));
  for(const e of g.examples)listRecord(d,e.target+' · '+e.color,[e.supplier+': '+e.name,'Onliner ID '+e.pid,'Различия: '+(e.conflicts.join(', ')||'не найдены'),'Коды: '+(e.codes.join(', ')||'—'),'Из связанных записей: '+(e.linked_codes.join(', ')||'—')]);
  groups.append(d);
 }
 text('bulkProposalScope','Осталось предложений: '+r.total+' · показано '+r.proposals.length);
 const root=$('bulkProposals');root.replaceChildren();
 if(!r.proposals.length)root.append(make('p','Нет готовых гипотез для подтверждения. Остальные причины доступны в группах выше.','muted'));
 for(const p of r.proposals){
  const node=make('details','','proposal');node.append(make('summary',p.draft.model+' · '+p.draft.value+' · '+p.cards+' карточек'));
  node.append(make('p','Предлагаемая техническая связь: '+p.draft.selectors.join(', ')+' → '+p.draft.field+' = '+p.draft.value+'. Не заменяет память, цвет и комплектацию.','note'));
  if(p.research?.state==='found'){
   const link=make('a','Открыть найденный источник');link.href=p.research.source_url;link.target='_blank';link.rel='noopener noreferrer';
   node.append(make('p','Найден документ: '+p.research.title,'muted'),link,make('p',p.research.excerpt,'note'),make('p','Совпадение текста — подсказка. Проверь, что документ относится именно к модели и характеристике.','muted'));
  }else if(p.research)node.append(make('p','Подходящий документ пока не найден.','muted'));
  node.append(make('p','Записей из связанного каталога: '+p.evidence.length+'; черновых групп с этим кодом: '+p.catalog_model_count,'muted'));
  for(const e of p.evidence)listRecord(node,e.title,[e.source+' '+e.scope+'/'+e.external_id]);
  for(const e of p.examples)listRecord(node,e.target+' · '+e.color,[e.supplier+': '+e.name,'ID '+e.pid+' · '+e.reason]);
  if(p.blocked)node.append(make('p','Подтверждение заблокировано: недостаточный идентификатор модификации или найдено противоречие.','note'));
  if(p.research?.state==='contradicted')node.append(make('p',p.research.excerpt||'Противоречащий документ','note'));
  if(p.research?.reason)node.append(make('p','Причины отказа поиска: '+p.research.reason,'muted'));
  if(state.owner&&r.current&&!p.blocked){
   const label=make('label','');const cb=document.createElement('input');cb.type='checkbox';cb.style.width='auto';cb.dataset.proposal=p.id;label.append(cb,document.createTextNode(' Проверил связь по данным производителя'));
   const url=make('input','');url.type='url';url.maxLength=500;url.placeholder='HTTPS-ссылка производителя';url.dataset.source=p.id;if(p.research?.state==='found')url.value=p.research.source_url;
   const note=make('textarea','');note.maxLength=700;note.placeholder='Какая модель и код подтверждены в источнике';note.dataset.evidence=p.id;if(p.research?.state==='found')note.value=p.research.evidence;
   node.append(label,url,note);
  }
  root.append(node);
 }
 $('bulkApprove').hidden=!state.owner||!r.current||!r.proposals.length;
 $('bulkPrev').disabled=bulkOffset===0;$('bulkNext').disabled=bulkOffset+8>=r.total;
 $('bulkGroupPrev').disabled=bulkGroupOffset===0;$('bulkGroupNext').disabled=bulkGroupOffset+10>=r.groups_total;
}
async function approveBulk(){
 const items=[...document.querySelectorAll('#bulkProposals input[data-proposal]:checked')].map(cb=>({id:cb.dataset.proposal,source_url:document.querySelector('[data-source="'+cb.dataset.proposal+'"]').value.trim(),evidence:document.querySelector('[data-evidence="'+cb.dataset.proposal+'"]').value.trim()}));
 if(!items.length){notify('Выбери проверенные связи.',true);return}
 if(items.some(x=>!x.source_url.startsWith('https://')||x.evidence.length<8)){notify('Для каждой выбранной связи нужна ссылка и основание.',true);return}
 if(!window.confirm('Сохранить '+items.length+' отдельно проверенных технических фактов? Закупочные цены будут перепроверены при новой сверке.'))return;
 await work(async()=>{const r=await api('bulk_approve',{job_id:bulkData.job_id,items});bulkOffset=0;await loadBulk();notify('Сохранены факты: '+r.ids.join(', ')+'. Публикации нет.')});
}
$('bulkApprove').addEventListener('click',approveBulk);
$('bulkPrev').addEventListener('click',()=>work(async()=>{bulkOffset=Math.max(0,bulkOffset-8);await loadBulk()}));
$('bulkNext').addEventListener('click',()=>work(async()=>{if(bulkOffset+8<bulkData.total){bulkOffset+=8;await loadBulk()}}));
$('bulkGroupPrev').addEventListener('click',()=>work(async()=>{bulkGroupOffset=Math.max(0,bulkGroupOffset-10);await loadBulk()}));
$('bulkGroupNext').addEventListener('click',()=>work(async()=>{if(bulkGroupOffset+10<bulkData.groups_total){bulkGroupOffset+=10;await loadBulk()}}));

async function openTab(name){tab=name;for(const id of ['queue','colors','analytics','bulk','rules','history'])$(id).hidden=id!==name;document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.tab===name)));if(name==='colors')await loadColors();if(name==='analytics')await loadAnalytics();if(name==='bulk')await loadBulk();if(name==='rules')await loadRules();if(name==='history')await loadHistory()}
$('refresh').addEventListener('click',()=>work(async()=>{await loadQueue();await openTab(tab);notify('Данные обновлены.')}));
document.querySelectorAll('[data-tab]').forEach(b=>b.addEventListener('click',()=>work(()=>openTab(b.dataset.tab))));
document.querySelectorAll('[data-label]').forEach(b=>b.addEventListener('click',()=>decide(b.dataset.label)));
for(const id of ['search','category','supplier','reason','label'])$(id).addEventListener(id==='search'?'input':'change',()=>{index=0;filter()});
$('prev').addEventListener('click',()=>{if(index>0){index--;render()}});$('next').addEventListener('click',()=>{if(index<filtered.length-1){index++;render()}});
$('ruleKind').addEventListener('change',()=>$('attributeFields').hidden=$('ruleKind').value!=='attribute');$('saveRule').addEventListener('click',saveRule);
$('rulePrev').addEventListener('click',()=>work(async()=>{ruleOffset=Math.max(0,ruleOffset-5);await loadRules()}));$('ruleNext').addEventListener('click',()=>work(async()=>{ruleOffset+=5;await loadRules()}));
$('historyPrev').addEventListener('click',()=>work(async()=>{historyOffset=Math.max(0,historyOffset-20);await loadHistory()}));$('historyNext').addEventListener('click',()=>work(async()=>{historyOffset+=20;await loadHistory()}));
let colorData={items:[]}, colorIndex=0;
const colorStates={accepted:'Подтверждено',rejected:'Отклонено',pending:'Ожидает решения'};
async function loadColors(){
 colorData=await api('colors');
 renderColors();
}
function displayModel(value){
 const known={iphone:'iPhone',ipad:'iPad',airpods:'AirPods',honor:'HONOR',poco:'POCO',cmf:'CMF',jbl:'JBL',oneplus:'OnePlus',realme:'realme',xl:'XL',fe:'FE',anc:'ANC',qcy:'QCY'};
 return value.replace(/[a-z0-9]+/gi,w=>known[w.toLowerCase()]||w[0].toUpperCase()+w.slice(1));
}
function paletteInfo(box,g){
 const p=g.palette||{};
 const labels={saved:'Моя палитра',likely:'Вероятно, один цвет',verified:'Совпадение по модели',conflict:'Разные заводские цвета',ambiguous:'Неоднозначное сокращение',check:'Нужна проверка'};
 const node=make('div','','evidence '+g.level);
 node.append(make('strong',labels[g.level]||labels.check),make('p',g.note));
 if(p.colors?.length){
  node.append(make('p','Известные цвета · зависят от рынка · образцы приблизительные','muted'));
  const chips=make('div','','swatches');
  for(const name of p.colors){
   const el=make('span'),tone=p.swatches?.[name];
   if(tone){const dot=make('i');dot.style.backgroundColor=tone;el.append(dot)}
   el.append(document.createTextNode(name));chips.append(el);
  }
  node.append(chips);
 }
 for(const [url,label] of [[p.source,'Производитель'],[p.extra,'Местный каталог']]){
  if(!url?.startsWith('https://'))continue;
  const link=make('a',label);link.href=url;link.target='_blank';link.rel='noopener noreferrer';node.append(link);
 }
 box.append(node);
}
function renderColors(){
 const q=$('colorQuery').value.trim().toLowerCase(), mode=$('colorFilter').value;
 const all=colorData.items;
 const pending=g=>g.level!=='conflict'&&g.state==='pending'&&!g.resolved&&!g.covered;
 const list=all.filter(g=>{
  if(q&&!JSON.stringify(g).toLowerCase().includes(q))return false;
  return {pending:pending(g),safe:pending(g)&&g.allowed,check:pending(g)&&!g.allowed,
   likely:pending(g)&&g.level==='likely',saved:g.state==='palette',conflict:g.level==='conflict',wide:pending(g)&&g.wide,done:['accepted','rejected'].includes(g.state),resolved:g.resolved||g.covered,all:true}[mode];
 });
 const total=all.filter(g=>g.items.length).length, todo=all.filter(pending).length;
 const percent=total?Math.round((total-todo)*100/total):0;
 $('colorProgress').value=percent;
 text('colorStats',colorData.job_id?'Сверка №'+colorData.job_id+' · Разобрано '+(total-todo)+' из '+total+' ('+percent+'%) · Осталось '+todo:'Нет завершённой сверки');
 const root=$('colorBody');root.replaceChildren();
 colorIndex=list.length?(colorIndex+list.length)%list.length:0;
 text('colorPage',list.length?(colorIndex+1)+' / '+list.length:'');
 $('colorPrev').hidden=list.length<2;$('colorNext').hidden=list.length<2;
 const g=list[colorIndex];
 if(!g){root.append(make('p','Нет групп по выбранному фильтру.','muted'));return}
 const box=make('article','','panel');root.append(box);
 const wideScope='Все поставщики этой модели · тот же регион и сеть · все объёмы памяти';
 const scope=g.scope==='model'?wideScope:g.scope==='family'?'Поставщик «'+g.supplier+'» · все объёмы памяти этой модели в том же регионе и сети':'Все поставщики · только эта карточка и вариант';
 box.append(make('p',g.category+' · '+(g.state==='palette'?'Моя палитра':g.level==='conflict'?'Исключено из подбора':g.covered?'Действует общее правило':g.state!=='pending'?colorStates[g.state]:g.resolved?'Уже распознаётся':colorStates[g.state]),'muted'),make('h2',displayModel(g.model)),make('p',scope));
 const pair=make('div','','finish');
 for(const [label,value] of [['В прайсе',g.alt],['На карточке',g.color]]){
  const half=make('div');half.append(make('span',label,'muted'),make('strong',value));pair.append(half)
 }
 if(g.state!=='palette')box.append(pair);
 paletteInfo(box,g);
 if(colorData.owner && ['family','model'].includes(g.scope)){
  const edit=make('details'),input=make('textarea'),save=make('button','Сохранить палитру');
  const label=make('label','Дополнительные заводские цвета через запятую. Чтобы удалить дополнения, очистите поле и сохраните.');
  input.value=(g.palette?.added||[]).join(', ');
  input.placeholder='Например, Navy, Mint Green, White';
  label.append(input);
  edit.append(make('summary','Дополнить палитру модели'),make('p',wideScope+' · '+(g.market||'регион не указан'),'muted'),label,save);
  save.onclick=()=>work(async()=>{
   const colors=input.value.split(/[,;\n]/).map(s=>s.trim()).filter(Boolean);
   if(!window.confirm(displayModel(g.model)+' · '+wideScope+'\n'+(colors.join(', ')||'Удалить дополнения?')))return;
   await api('color_decide',{job_id:colorData.job_id,key:g.key,action:'palette',colors});
   await loadColors();notify('Палитра обновлена. Цены не публиковались.');
  });
  box.append(edit);
 }
 if(g.state==='palette')return;
 const details=make('details');details.open=true;
 details.append(make('summary','Карточек '+g.cards+' · Примеров '+g.items.length));
 for(const item of g.items){
  const line=make('div','','rule-row');
  line.append(make('strong',item.model+' · #'+item.pid),make('p',item.name),
    make('div',[item.supplier,item.price?item.price+' '+item.currency:''].filter(Boolean).join(' · '),'quote'),make('div','Доставка · '+item.days+' раб. дн.','delivery'));
  details.append(line);
 }
 if(g.items.length)box.append(details);else box.append(make('p','Правило из предыдущих решений.','muted'));
 if(!colorData.owner||g.covered||(g.level==='conflict'&&g.state==='pending')||(g.resolved&&g.state==='pending'))return;
 const actions=make('div','','decision');
 if(!g.allowed&&pending(g)&&g.level!=='conflict')box.append(make('p','Не удалось однозначно выделить оттенок или проверить правило. Подтверждение заблокировано.','note'));
 function button(label,action){
  const b=make('button',label,action==='accept'?'primary':'');
  b.onclick=()=>work(async()=>{
   const area=action==='model'?wideScope+'\nВ примерах: '+g.affected.join(', '):scope;
   if(!window.confirm(label+'?\n'+g.model+' · '+g.alt+' → '+g.color+'\n'+area))return;
   await api('color_decide',{job_id:colorData.job_id,key:g.key,action});
   await loadColors();notify('Решение сохранено. Цены не публиковались.');
  });actions.append(b);
 }
 if(g.wide)button('Один цвет для всех поставщиков модели','model');
 if(g.state!=='pending')button('Отменить решение','undo');
 else {if(g.allowed)button(g.scope==='family'?'Только для этого поставщика':'Один цвет для этой карточки','accept');button('Разные цвета','reject')}
 box.append(actions);
}
for(const id of ['colorQuery','colorFilter'])$(id).oninput=()=>{colorIndex=0;renderColors()};
$('colorNext').onclick=()=>{colorIndex++;renderColors()};
$('colorPrev').onclick=()=>{colorIndex--;renderColors()};

tg?.ready();tg?.expand();work(loadQueue);

