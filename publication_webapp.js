'use strict';
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
let snapshot=null,selected=new Set(),filtered=[],page=0,busy=false,tab='list',preview=null,expires=0,batch='',offset=0,journal=null;
const PAGE=30;
let journalRequest=0,journalSearchTimer=null,journalAppliedOffset=0;
function journalQuery(){return $('journalSearch').value.trim()}
function journalMatchCount(){return journal?.match_count??Object.values(journal?.states||{}).reduce((a,b)=>a+b,0)}
const states={queued:'В очереди',checking:'Проверяется',sending:'Отправляется',accepted:'Импорт принят',verified:'Опубликовано',blocked:'Заблокировано / отменено',uncertain:'Неопределённый результат',review_required:'Нужна проверка',import_error:'Ошибка импорта'};
const modes={new:'Добавить',update:'Обновить цены',same:'Без изменений',blocked:'Не отправлять'};
function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n}
function notify(text,error=false){$('message').textContent=text;$('message').className=error?'error':'muted'}
function controls(){
 document.querySelectorAll('button,input,select,textarea').forEach(x=>x.disabled=busy);
 $('prev').disabled=busy||page===0;$('next').disabled=busy||(page+1)*PAGE>=filtered.length;
 $('preview').disabled=busy||!selected.size||snapshot?.job?.state!=='completed';
 $('selectAll').disabled=busy||!filtered.some(selectable);
 $('runSync').disabled=busy||['queued','running'].includes(snapshot?.job?.state);
 $('checkCompetitor').disabled=busy||snapshot?.job?.state!=='completed'||!filtered.length;
 $('confirm').disabled=busy||!preview?.token||!$('agree').checked||Date.now()>expires;
 const journalPending=!journal||(journal.batch_id||'')!==batch||(journal.search||'')!==journalQuery()||journalAppliedOffset!==offset;
 $('logPrev').disabled=busy||journalPending||offset===0;$('logNext').disabled=busy||journalPending||offset+journal.page>=journalMatchCount();
 $('cancel').disabled=busy||!journal?.can_cancel;
 $('shopWithdraw').disabled=busy||!shopSelected.size;
}
async function api(action,data={}){
 if(!tg?.initData)throw new Error('Открой приложение из личного чата с ботом.');
 const r=await fetch('/api/publication/'+action,{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify({...data,initData:tg.initData})});
 let p;try{p=await r.json()}catch{throw new Error('Сервер недоступен. Обнови приложение.')}
 if(!r.ok)throw new Error(p.error||'Ошибка запроса');return p;
}
async function work(fn){if(busy)return;busy=true;controls();notify('');try{await fn()}catch(e){notify(e.message,true)}finally{busy=false;controls()}}
function stat(root,value,label){const n=el('div',null,'stat');n.append(el('strong',value),el('span',label));root.append(n)}
function money(root,fields){const n=el('div',null,'money');for(const [k,v] of fields){const cell=el('div',k);cell.append(el('strong',v==null?'—':v+' BYN'));n.append(cell)}root.append(n)}
function competitorNote(root,item){
 const c=item.competitor||{},status=c.status;
 const when=c.checked_at?new Date(c.checked_at):null;
 const date=when&&!Number.isNaN(when.getTime())?' · '+when.toLocaleString('ru-RU'):'';
 const note=el('div',null,'compare');
 if(status==='found'&&c.price!=null){
  const recommended=Number(item.recommended),price=Number(c.price);
  if(item.recommended!=null&&Number.isFinite(recommended)&&Number.isFinite(price)&&price>0){
   const diff=recommended-price;
   note.append(el('div',Math.abs(diff)<.005?'Рекомендованная цена совпадает с НВ Техно':'Рекомендованная '+(diff>0?'выше':'ниже')+' на '+Math.abs(diff).toFixed(2)+' BYN',diff>0.005?'higher':diff<-.005?'lower':'muted'));
  }
  if(c.promo!=null)note.append(el('div','НВ Техно по промокоду: '+c.promo+' BYN'));
  note.append(el('div',(c.complete?'Цена проверена':'Найденное предложение; ответ API неполный')+date,'muted'))
 }else{
  const labels={not_found:'Предложение не найдено в полном ответе API',key_unverified:'Карточка не подтверждена',not_checked:'Цена ещё не проверена',api_error:'API недоступен',unverified:'Предложение не подтверждено'};
  note.append(el('div','НВ Техно: '+(labels[status]||'Цена не проверена')+date,'muted'))
 }
 root.append(note)
}
function modelFamily(name){return String(name||'').replace(/\s+\d+\s*(?:GB|TB|ГБ|ТБ).*$/i,'').replace(/\s+(?:nano-SIM|eSIM|SIM\+eSIM).*$/i,'').trim()}
function setTab(name){tab=name;$('tabLocked').setAttribute('aria-selected',String(name==='locked'));$('tabShop').setAttribute('aria-selected',String(name==='shop'));for(const id of ['list','previewPanel','journal','shop','locked'])$(id).hidden=id!==name;$('tabList').setAttribute('aria-selected',String(name==='list'||name==='previewPanel'));$('tabJournal').setAttribute('aria-selected',String(name==='journal'));controls()}
function selectable(x){return !x.locked&&(!x.publication_state||x.publication_state==='blocked')&&($('status').value==='pending'?!!x.approval_digest:!!snapshot?.eligible?.some(y=>y.id===x.id))}
function selection(){const limit=snapshot?.max_batch||200,pending=$('status').value==='pending';$('selection').textContent='Выбрано '+selected.size+' / '+limit+' · найдено '+filtered.length+' · доступно к выбору '+filtered.filter(selectable).length;$('preview').textContent=(pending?'Согласовать выбранные (':'Проверить выбранные (')+selected.size+')';$('actionHint').textContent=pending?'Согласование не публикует товары. Спорные позиции проверяются индивидуально.':'Проверка не отправляет товары в Onlíner.';controls()}
function allItems(){return [...(snapshot?.eligible||[]),...(snapshot?.excluded||[]),...(snapshot?.pending_items||[])]}
function formatMinsk(value){
 if(!value)return 'нет данных';const t=new Date(value);
 if(Number.isNaN(t.getTime()))return 'нет данных';
 return new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Minsk',dateStyle:'short',timeStyle:'short'}).format(t);
}
function supplierInfo(root,item){
 if(!item.supplier)return;
 root.append(el('p','Поставщик: '+item.supplier+' · доставка '+(item.delivery??'—')+' дн.','muted'));
 const qty=item.stock_quantity;
 if(qty===null||qty===undefined)root.append(el('p','Количество не указано','muted'));
 else if(Number(qty)>0)root.append(el('p','Остаток по прайсу: '+qty+' шт.'+(Number(qty)<=2?' — мало':''),Number(qty)<=2?'error':'muted'));
 else root.append(el('p','Нет в наличии по прайсу','error'));
 root.append(el('p','Последний прайс: '+formatMinsk(item.supplier_updated)+' (Минск)','muted'));
 if(item.offer_updated)root.append(el('p','Дата закупочной цены: '+formatMinsk(item.offer_updated)+' (Минск)','muted'));
}
function cardStatus(root,item){
 const n=el('p',null,'muted');n.dataset.publicationId=String(item.id);root.append(n);updateCardStatus(n,item.publication_state,item.publication_detail)
}
function updateCardStatus(n,state,detail){
 n.hidden=!state;n.textContent=state?'Отправка: '+(states[state]||state)+(detail?' · '+detail:''):'';
}
function refreshModels(){
 const model=$('model').value,brand=$('brand').value;
 const models=[...new Set(allItems().filter(x=>!brand||x.brand===brand).map(x=>modelFamily(x.model)))].sort((a,b)=>a.localeCompare(b,'ru'));
 $('model').replaceChildren(new Option('Все модели',''),...models.map(x=>new Option(x,x)));
 if(models.includes(model))$('model').value=model;
}
function filter(reset=true){
 if(reset)page=0;const q=$('search').value.toLocaleLowerCase().trim(),model=$('model').value,excluded=$('status').value==='excluded';
 const rows=$('status').value==='fixed'?allItems().filter(x=>x.price_fixed):$('status').value==='all'?allItems():$('status').value==='profiles'?allItems().filter(x=>x.can_profile&&!x.profile):$('status').value==='locked'?[...(snapshot?.excluded||[]),...(snapshot?.pending_items||[])].filter(x=>x.locked):excluded?snapshot?.excluded||[]:$('status').value==='pending'?snapshot?.pending_items||[]:snapshot?.eligible||[];
 const base=rows.filter(x=>(!$('brand').value||x.brand===$('brand').value)&&(!$('kind').value||x.intent===$('kind').value)&&(!model||modelFamily(x.model)===model)&&(!q||[x.model,x.color,x.pid,x.product_id,x.offer_id,x.title,x.supplier,x.brand,x.category].join(' ').toLocaleLowerCase().includes(q)));
 const counts={found:0,not_found:0,unknown:0};
 for(const x of base)counts[x.catalog_presence in counts?x.catalog_presence:'unknown']++;
 const labels={'':'Все товары',found:'Есть на Onlíner',not_found:'Нет на Onlíner (не найдены)',unknown:'Требуют проверки'};
 for(const o of $('catalogPresence').options)o.textContent=labels[o.value]+' ('+(o.value?counts[o.value]:base.length)+')';
 filtered=base.filter(x=>!$('catalogPresence').value||(x.catalog_presence||'unknown')===$('catalogPresence').value);
 renderList()
}
function itemActions(root,item){
 const actions=el('div',null,'item-actions');
 if(item.can_lock){
  const lock=el('button',item.locked?'🔒 Разблокировать':'🔓 Заблокировать',item.locked?'locked':'');lock.type='button';
  lock.setAttribute('aria-label',(item.locked?'Разблокировать ':'Заблокировать ')+item.model+' '+item.color);
  lock.onclick=()=>work(async()=>{
   if(!item.locked&&item.publication_state&&['checking','sending','accepted','uncertain'].includes(item.publication_state)&&!window.confirm('Поставить замок? Уже начатый запрос Onlíner нельзя отозвать.'))return;
   const r=await api('lock',{job_id:snapshot.job.id,id:item.id,locked:!item.locked});
   await reloadAfterEdit(item.id);
   notify(r.locked?'Позиция заблокирована'+(r.cancelled?' · снято с очереди: '+r.cancelled:'')+(r.active==='checking'?' · остановится до отправки':r.active?' · уже начатая отправка не отзывается':'')+'.':'Замок снят. Позиция не добавляется в очередь сама.');
  });actions.append(lock);
 }
 if(item.can_profile){
  const details=el('details'),summary=el('summary',item.profile?'Изменить реквизиты':'Указать реквизиты нового товара');
  details.append(summary);const inputs={};
  if(!item.profile&&item.suggested_profile)details.append(el('p','Подставлен шаблон бренда. Проверь изготовителя, фактического импортёра и сервис по документам поставки перед подтверждением.','muted'));
  for(const [key,label] of Object.entries({producer:'Изготовитель и адрес',importer:'Импортёр и адрес',serviceCenters:'Сервисные центры',warranty:'Гарантия (месяцев)'})){
   const wrap=el('label',label,'muted'),input=el(key==='warranty'?'input':'textarea');
   input.style.width='100%';input.value=(item.profile||item.suggested_profile)?.[key]??'';if(key==='warranty'){input.type='number';input.min='0';input.max='120'}
   wrap.append(input);details.append(wrap);inputs[key]=input;
  }
  const save=el('button','Подтвердить реквизиты');save.type='button';
  const saveProfile=targets=>work(async()=>{
   if(!inputs.warranty.value.trim())throw new Error('Введи гарантию в месяцах.');
   const profile={producer:inputs.producer.value,importer:inputs.importer.value,serviceCenters:inputs.serviceCenters.value,warranty:Number(inputs.warranty.value)};
   const label=targets.length>1?'Подтверди, что изготовитель, импортёр, СЦ и гарантия подходят всем '+targets.length+' товарам бренда '+item.brand+' у поставщика '+item.supplier+'.':'Подтверждаешь, что реквизиты относятся именно к этому товару?';
   if(!window.confirm(label+' Публикации пока не будет.'))return;
   const r=await api('profile',{job_id:snapshot.job.id,id:item.id,profile,targets});await reloadAfterEdit(item.id);notify('Реквизиты сохранены: '+r.count+'. Шаблон доступен для следующих товаров.');
  });save.onclick=()=>saveProfile([item.id]);details.append(save);
  if(item.profile_scope&&item.cost!=null&&!item.locked){
   const key=JSON.stringify(item.profile_scope);
   const other=allItems().filter(x=>x.id!==item.id&&x.can_profile&&!x.locked&&!x.profile&&x.cost!=null&&JSON.stringify(x.profile_scope)===key);
   if(other.length){
    const targets=[item.id,...other.slice(0,199).map(x=>x.id)];
    const list=el('details');list.append(el('summary','Список '+targets.length+' товаров для одинаковых реквизитов'));
    const names=el('p',[item,...other.slice(0,199)].map(x=>x.model+' '+(x.color||'')).join('\n'),'muted');names.style.whiteSpace='pre-line';list.append(names);details.append(list);
    const group=el('button','Сохранить для '+targets.length+' товаров бренда и поставщика');group.type='button';group.onclick=()=>saveProfile(targets);details.append(group);
   }
  }
  actions.append(details);
 }
 if(item.editable){
  const form=el('div',null,'price-editor'),label=el('label','Своя цена, BYN','muted'),input=el('input');input.type='text';input.inputMode='decimal';input.value=item.manager_price??'';input.placeholder=item.recommended??'Цена';input.setAttribute('aria-label','Своя цена '+item.model+' '+item.color);
  const fix=el('input');fix.type='checkbox';fix.checked=!!item.price_fixed;const fixLabel=el('label',' Зафиксировать цену между сверками');fixLabel.prepend(fix);
  const save=el('button','Сохранить цену');save.type='button';
  const reset=el('button','Сбросить');reset.type='button';
  const savePrice=value=>work(async()=>{
   if(value!==null&&!/^\d{1,10}(?:[.,]\d{1,2})?$/.test(value))throw new Error('Введи цену BYN, максимум два знака после запятой.');
   if(!window.confirm(value===null?'Вернуть рекомендованную цену '+item.recommended+' BYN?':'Подтвердить свою цену '+value+' BYN? Публикации пока не будет.'))return;
   const r=await api('price',{job_id:snapshot.job.id,id:item.id,price:value,expected:item.manager_price,fixed:value!==null&&fix.checked});
   await reloadAfterEdit(item.id);
   notify('Цена сохранена: '+r.price+' BYN. '+(r.manager_price===null?'Рекомендованная цена восстановлена.':'Нужно отдельно подтвердить публикацию.'));
  });
  save.onclick=()=>savePrice(input.value.trim());reset.onclick=()=>savePrice(null);
  label.append(input);form.append(label,fixLabel,save);if(item.manager_price!==null)form.append(reset);actions.append(form);
 }
 if(item.locked)actions.append(el('p','Замок включён: публикация запрещена.','muted'));
 if(actions.childElementCount)root.append(actions);
}
async function reloadAfterEdit(cid){
 const status=$('status').value,model=$('model').value,oldPage=page,oldSelected=new Set(selected);
 await loadList(status);
 if([...$('model').options].some(o=>o.value===model))$('model').value=model;
 filter();page=Math.min(oldPage,Math.max(0,Math.ceil(filtered.length/PAGE)-1));
 const all=status==='pending'?snapshot.pending_items:snapshot.eligible;
 selected=new Set((all||[]).filter(x=>x.id!==cid&&oldSelected.has(x.id)&&selectable(x)).map(x=>x.id));
 renderList();
}
function priceChanges(root,item){
 if(item.price_fixed)root.append(el('p','🔒 Цена зафиксирована между сверками','tag'));
 for(const [label,oldValue,newValue] of [['Цена',item.old_price,item.price],['Промокод',item.old_promo,item.promo]]){
  if(oldValue==null||newValue==null||oldValue===''||newValue==='')continue;
  const old=Number(oldValue),next=Number(newValue),delta=next-old;
  if(!Number.isFinite(old)||!Number.isFinite(next)||Math.abs(delta)<.005)continue;
  const sign=delta>0?'+':'';
  root.append(el('p',label+': '+old.toFixed(2)+' → '+next.toFixed(2)+' BYN ('+sign+delta.toFixed(2)+' BYN'+(old>0?', '+sign+(delta/old*100).toFixed(2)+'%':'')+')',delta>0?'higher':'lower'));
 }
}
function procurementNote(root,item){
 const p=item.procurement;if(!p)return;
 const facts=p.facts||{},labels=[];
 if(facts.radio)labels.push(facts.radio.toUpperCase());
 if(typeof facts.nfc==='boolean')labels.push(facts.nfc?'NFC есть':'без NFC');
 if(labels.length)root.append(el('p','Характеристики карточки: '+labels.join(' · '),'muted'));
 if(!p.summary)return;
 root.append(el('p',p.summary,'error'));
 const c=p.counts||{},counts=[];
 if(Number.isInteger(c.model))counts.push('Модель: '+c.model);
 if(Number.isInteger(c.confirmed))counts.push('Совпали: '+c.confirmed);
 if(Number.isInteger(c.fast))counts.push('Доставка ≤ 2 дн.: '+c.fast);
 if(counts.length)root.append(el('p',counts.join(' · '),'muted'));
 if(!p.examples?.length&&!p.reasons?.length)return;
 const details=el('details',null,'muted');
 details.append(el('summary','Почему не выбрана закупка'));
 for(const r of p.examples||[]){
  const row=el('div',null,'record');
  row.append(el('p',[r.supplier,r.price&&r.currency?r.price+' '+r.currency:null,Number.isInteger(r.days)?'Доставка '+r.days+' раб. дн.':null].filter(Boolean).join(' · ')),el('p',r.name),el('p',r.reason,'error'));
  details.append(row);
 }
 if(p.reasons?.length)details.append(el('p','Причины по предложениям: '+p.reasons.map(r=>r.reason+' — '+r.count).join('; ')));
 root.append(details);
}
function renderList(){
 const root=$('items');root.replaceChildren();if(!filtered.length)root.append(el('p','Нет подходящих позиций.','muted'));
 const excluded=$('status').value==='excluded';
 for(const item of filtered.slice(page*PAGE,(page+1)*PAGE)){
  const row=el('div',null,'record'),main=el('div',null,'record-main'),content=el('div',null,'record-content');
  if(selectable(item)){const cb=el('input');cb.type='checkbox';cb.dataset.selectId=String(item.id);cb.checked=selected.has(item.id);cb.setAttribute('aria-label','Выбрать '+item.model+' '+item.color);cb.onchange=()=>{if(cb.checked){if(selected.size>=snapshot.max_batch){cb.checked=false;notify('Достигнут лимит партии.',true);return}selected.add(item.id)}else selected.delete(item.id);selection()};main.append(cb)}else{const cb=el('input');cb.type='checkbox';cb.disabled=true;cb.title=item.reason||item.review_reason||(item.locked?'Товар заблокирован':item.publication_state?'Статус: '+(states[item.publication_state]||item.publication_state):'Товар не готов к публикации; проверь согласование и реквизиты');cb.setAttribute('aria-label',cb.title);main.append(cb)}
  content.append(el('div',item.model+' · '+(item.color||''),'name'),el('p','productId '+item.pid+' · '+(item.brand||'—'),'muted'));content.append(el('p',({found:'Карточка Onlíner найдена',not_found:'Карточка Onlíner не найдена',unknown:'Карточка требует проверки'}[item.catalog_presence]||'Карточка требует проверки'),'muted'));supplierInfo(content,item);cardStatus(content,item);
  if(item.intent)content.append(el('span',item.intent==='update'?(Number(item.old_price)===Number(item.price)&&Number(item.old_promo||0)===Number(item.promo||0)?'Цена без изменений':'Обновление цены'):'Новое предложение','tag'));
  money(content,[['На Onlíner сейчас',item.old_price],['Закупка',item.cost],['Рекомендовано',item.recommended],['НВ Техно',item.competitor?.price],[item.manager_price!=null?'Своя цена':'Итоговая цена',item.price],['Промо',item.promo]]);
  if(item.retail_review?.length){
   const details=el('details',null,'muted');
   details.append(el('summary','А1 / МТС — закупка не подтверждена'));
   for(const r of item.retail_review){
    const line=el('div',null,'record');
    line.append(el('p',r.supplier+' · '+r.price+' '+r.currency),el('p',r.name),el('p',r.reason));
    if(r.url){try{const u=new URL(r.url);if(u.protocol==='https:'&&['shop.a1.by','shop.mts.by'].includes(u.hostname)){const a=el('a','Наличие и цена на сайте');a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';line.append(a)}}catch(_){}}
    details.append(line);
   }
   content.append(details);
  }
  if(item.retail_stock?.ok)content.append(el('p',item.retail_stock.policy==='online_minsk_v1'?'Минск · интернет-заказ подтверждён':'А1 / МТС · требуется новая сверка','muted'));
  procurementNote(content,item);priceChanges(content,item);competitorNote(content,item);itemActions(content,item);
  if(!selectable(item)&&!item.reason&&!item.review_reason)content.append(el('p',item.locked?'Публикация заблокирована':item.publication_state?'Недоступно: '+(states[item.publication_state]||item.publication_state):'Требуется согласование или проверка готовности товара','muted'));if(item.review_reason){if(item.procurement?.summary&&item.catalog_presence==='found'){const d=el('details',null,'muted');d.append(el('summary','Причина сверки ассортимента'),el('p',item.review_reason));content.append(d)}else content.append(el('p',item.review_reason,'muted'))}if(item.reason)content.append(el('p',item.reason,'error'));main.append(content);row.append(main);root.append(row)
 }
 $('page').textContent=(filtered.length?page+1:0)+' / '+Math.ceil(filtered.length/PAGE);selection()
}
async function loadList(preferred=null){
 snapshot=await api('list');selected=new Set();preview=null;
 $('scope').textContent=snapshot.job?'Сверка #'+snapshot.job.id+' · '+(snapshot.job.state==='completed'?'завершена':snapshot.job.state):'Нет завершённой сверки';
 if(snapshot.job?.state==='running'&&snapshot.job.stage)$('scope').textContent+=' · '+snapshot.job.stage;
 $('stats').replaceChildren();stat($('stats'),snapshot.eligible.length,'Готово');stat($('stats'),snapshot.pending,'Ожидают согласования');stat($('stats'),snapshot.excluded.length,'Исключено');stat($('stats'),[...snapshot.excluded,...snapshot.pending_items].filter(x=>x.locked).length,'Под замком');
 $('status').value=preferred||(snapshot.eligible.length?'eligible':snapshot.pending?'pending':'eligible');
 const currentBrand=$('brand').value;
 const brands=[...new Set(allItems().map(x=>x.brand).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'ru'));
 $('brand').replaceChildren(new Option('Все бренды',''),...brands.map(x=>new Option(x,x)));
 if(brands.includes(currentBrand))$('brand').value=currentBrand;
 refreshModels();
 filter();setTab('list')
}
function renderPreview(){
 $('previewStats').textContent='Сверка #'+preview.job_id+' · к отправке '+preview.count+' из '+preview.rows.length;
 $('previewRows').replaceChildren();$('profile').hidden=!preview.profile;$('profileFields').replaceChildren();
 if(preview.profile)for(const [k,v] of Object.entries(preview.profile))$('profileFields').append(el('p',({producer:'Изготовитель',importer:'Импортёр',serviceCenters:'Сервисные центры',warranty:'Гарантия (мес.)',deliveryTownTime:'Минск (дн.)',deliveryCountryTime:'РБ (дн.)',termHalva:'Халва (мес.)',comment:'Комментарий',currency:'Валюта',isCashless:'Безналичный расчёт',hasOnlinerPrime:'Onliner Prime',inStock:'В наличии',pricePromo:'Промо по умолчанию'}[k]||k)+': '+v,'muted'));
 for(const item of preview.rows){
  const n=el('div',null,'record');n.append(el('div',item.model+' · '+(item.color||''),'name'),el('p','productId '+item.pid+' · '+(modes[item.mode]||item.mode),'tag'));
  supplierInfo(n,item);
  money(n,[['Рекомендовано',item.recommended],['НВ Техно',item.competitor?.price],['Закупка',item.cost],['Старая цена',item.old_price],['Новая цена',item.price],['Старое промо',item.old_promo],['Новое промо',item.promo]]);
  priceChanges(n,item);competitorNote(n,item);
  if(item.mode==='new'&&item.profile){
   const details=el('details');details.append(el('summary','Реквизиты этого товара'));
   for(const [k,v] of Object.entries(item.profile))details.append(el('p',({producer:'Изготовитель',importer:'Импортёр',serviceCenters:'Сервисные центры',warranty:'Гарантия (мес.)',deliveryTownTime:'Минск (дн.)',deliveryCountryTime:'РБ (дн.)',termHalva:'Халва (мес.)',comment:'Комментарий',currency:'Валюта',isCashless:'Безналичный расчёт',hasOnlinerPrime:'Onliner Prime',inStock:'В наличии',pricePromo:'Промо по умолчанию'}[k]||k)+': '+v,'muted'));
   n.append(details);
  }
  if(item.reason)n.append(el('p',item.reason,'error'));$('previewRows').append(n)
 }
 $('agree').checked=false;$('confirm').textContent='Поставить в очередь ('+preview.count+')';setTab('previewPanel')
}
function progressText(active){
 if(!active)return 'Активных отправок нет';
 return (states[active.state]||active.state)+' · '+(active.stage_count>1?active.stage_count+' товаров на этом этапе':(active.title||('productId '+active.product_id)))+(active.detail?' — '+active.detail:'');
}
function progressCounts(totals){
 const total=Object.values(totals).reduce((a,b)=>a+b,0),finished=total-['queued','checking','sending','accepted','uncertain'].reduce((n,k)=>n+(totals[k]||0),0);
 return {total,finished,verified:totals.verified||0};
}
async function pollProgress(){
 const r=await api('progress'),{total,finished,verified}=progressCounts(r.states);
 $('liveProgress').hidden=!total;$('liveCount').textContent='Подтверждено Onlíner: '+verified+' из '+total+' · обработано '+finished;
 $('liveBar').firstElementChild.style.width=(total?finished/total*100:0)+'%';
 $('liveStage').textContent=progressText(r.active);
 const a=$('liveStats');a.replaceChildren();
 for(const [k,v] of [['Опубликовано',r.states.verified||0],['Ожидают',r.states.queued||0],['Проверяются',r.states.checking||0],['Отправляются',r.states.sending||0],['Импорт Onlíner',r.states.accepted||0],['Ошибки / проверка',(r.states.import_error||0)+(r.states.review_required||0)+(r.states.uncertain||0)],['Отменено / блок',r.states.blocked||0]])stat(a,v,k);
 const byId=new Map((r.items||[]).filter(x=>x.job_id===snapshot?.job?.id).map(x=>[x.id,x]));
 for(const item of allItems()){const st=byId.get(item.id);if(st){item.publication_state=st.state;item.publication_detail=st.detail;if(st.state!=='blocked')selected.delete(item.id)}}
 for(const node of document.querySelectorAll('[data-publication-id]')){const st=byId.get(Number(node.dataset.publicationId));if(st)updateCardStatus(node,st.state,st.detail)}
 if(tab==='list'){
  for(const cb of document.querySelectorAll('[data-select-id]')){const st=byId.get(Number(cb.dataset.selectId));if(st&&st.state!=='blocked'){cb.checked=false;cb.remove()}}
  selection();
 }
 $('liveProgress').dataset.batch=r.batch_id||'';
}
async function loadJournal(quiet=false){
 const requestedBatch=batch,requestedOffset=offset,requestedSearch=journalQuery(),request=++journalRequest;
 const result=await api('journal',{batch_id:batch||null,offset,search:requestedSearch});
 if(request!==journalRequest||requestedBatch!==batch||requestedOffset!==offset||requestedSearch!==journalQuery()||(quiet&&(busy||tab!=='journal')))return;
 journal=result;journalAppliedOffset=offset;$('batch').replaceChildren(new Option('Все отправки',''),...journal.batches.map(b=>new Option('Сверка #'+b.job_id+' · '+b.total+' поз. · '+new Date(b.created_at).toLocaleString('ru-RU'),b.batch_id)));
 if(batch&&!journal.batches.some(b=>b.batch_id===batch))$('batch').add(new Option('Выбранная партия',batch));$('batch').value=batch;
 const totals=journal.states,{total,finished,verified}=progressCounts(totals);
 $('journalScope').textContent=total?'Подтверждено Onlíner: '+verified+' из '+total+' · обработано '+finished:'Отправок нет';
 $('journalStage').textContent=[progressText(journal.active),journal.queue_health].filter(Boolean).join(' · ');
 $('progress').firstElementChild.style.width=(total?finished/total*100:0)+'%';$('journalStats').replaceChildren();for(const [k,v] of Object.entries(totals))stat($('journalStats'),v,states[k]||k);
 $('cancel').hidden=!journal.can_cancel;$('journalRows').replaceChildren();
 for(const r of journal.rows){const n=el('div',null,'record');n.append(el('div',r.title||('productId '+r.product_id),'name'),el('p','#'+r.id+' · '+r.product_id+' · '+(states[r.state]||r.state),'tag'));money(n,[['Было',r.old_price],['Отправляем',r.price],['Промо',r.promo]]);n.append(el('p',r.detail||'','muted'),el('p',new Date(r.updated_at).toLocaleString('ru-RU')+(r.import_id?' · импорт '+r.import_id:''),'muted'));$('journalRows').append(n)}
 const matched=journalMatchCount();$('journalCount').textContent='Найдено: '+matched+' / '+total;
 if(!matched)$('journalRows').append(el('p',requestedSearch?'По запросу ничего не найдено.':'Отправок нет.','muted'));
 $('logPage').textContent=(matched?Math.floor(offset/journal.page)+1:0)+' / '+Math.ceil(matched/journal.page);if(!quiet)setTab('journal');else controls()
}
$('runSync').onclick=()=>work(async()=>{if(!window.confirm('Запустить новую сверку всех товаров? Текущие предложения будут заменены, публикации не будет.'))return;const r=await api('run');await loadList();notify('Сверка #'+r.job_id+(r.created?' поставлена в очередь.':' уже выполняется.'))});
$('brand').onchange=()=>{selected.clear();$('model').value='';refreshModels();filter()};
$('kind').onchange=()=>{selected.clear();filter()};
$('catalogPresence').onchange=()=>{selected.clear();if($('catalogPresence').value){$('status').value='all';$('kind').value=''}filter()};
$('search').oninput=()=>filter();$('model').onchange=()=>filter();$('status').onchange=()=>{selected.clear();filter()};
$('selectAll').onclick=()=>{for(const x of filtered.filter(selectable)){if(selected.size>=snapshot.max_batch)break;selected.add(x.id)}renderList();if(filtered.some(x=>selectable(x)&&!selected.has(x.id)))notify('Выбраны первые '+snapshot.max_batch+' подходящих с учётом прежнего выбора. Остальные можно отправить следующей партией.')};
$('checkCompetitor').onclick=()=>work(async()=>{
 const items=filtered.slice(page*PAGE,(page+1)*PAGE);
 if(!items.length)return;
 notify('Проверяю предложения НВ Техно…');
 const r=await api('competitor',{job_id:snapshot.job.id,ids:items.map(x=>x.id)});
 const byId=new Map(r.rows.map(x=>[x.id,x.competitor]));
 for(const item of [...snapshot.eligible,...snapshot.excluded,...(snapshot.pending_items||[])])if(byId.has(item.id))item.competitor=byId.get(item.id);
 filter(false);
 const found=r.rows.filter(x=>x.competitor.status==='found').length;
 const pending=r.rows.filter(x=>x.competitor.status==='not_checked').length;
 notify('Найдено цен: '+found+' из '+items.length+(pending?'; ещё не проверено: '+pending+'. Можно повторить проверку.':'.'))
});
$('clear').onclick=()=>{selected.clear();renderList()};$('prev').onclick=()=>{page=Math.max(0,page-1);renderList()};$('next').onclick=()=>{page++;renderList()};
$('preview').onclick=()=>work(async()=>{
 if($('status').value==='pending'){
  const rows=(snapshot.pending_items||[]).filter(x=>selected.has(x.id)&&x.approval_digest);
  if(!rows.length||rows.length!==selected.size)throw new Error('Обнови список согласования.');
  if(!window.confirm('Согласовать '+rows.length+' выбранных товаров по показанным ценам? Публикации пока не будет.'))return;
  const r=await api('approve',{job_id:snapshot.job.id,entries:rows.map(x=>({id:x.id,digest:x.approval_digest}))});
  await loadList('eligible');notify('Согласовано: '+r.count+'. Теперь выбери товары для публикации.');return
 }
 notify('Читаю текущий прайс Onlíner…');preview=await api('preview',{job_id:snapshot.job.id,ids:[...selected]});expires=Date.now()+preview.ttl*1000;renderPreview();notify('Предпросмотр готов. Отправки не было.')});
$('agree').onchange=controls;$('back').onclick=()=>{preview=null;setTab('list')};
$('confirm').onclick=()=>work(async()=>{if(!preview?.token||!$('agree').checked||Date.now()>expires)throw new Error('Предпросмотр устарел. Повтори проверку.');if(!window.confirm('Поставить '+preview.count+' товаров в очередь отправки на Onlíner?'))return;
 const token=preview.token;preview.token=null;const r=await api('confirm',{token,patch_size:Number($('patchSize').value)});batch=r.batch_id;offset=0;$('journalSearch').value='';selected.clear();preview=null;await loadJournal();pollProgress().catch(()=>{});notify('Поставлено в очередь: '+r.count+'. Это ещё не подтверждённая публикация.')});
$('tabList').onclick=()=>work(loadList);$('tabJournal').onclick=()=>work(async()=>{offset=0;await loadJournal()});$('refresh').onclick=()=>work(tab==='locked'?loadLocked:tab==='shop'?loadShop:tab==='journal'?loadJournal:loadList);
$('journalSearch').oninput=()=>{
 offset=0;clearTimeout(journalSearchTimer);controls();$('journalCount').textContent='Поиск…';
 journalSearchTimer=setTimeout(()=>{
  if(tab!=='journal'||busy)return;
  const query=journalQuery(),requestedBatch=batch;
  loadJournal(true).catch(e=>{if(tab==='journal'&&!busy&&query===journalQuery()&&requestedBatch===batch){$('journalCount').textContent='Ошибка поиска: '+e.message;controls()}});
 },300);
};
$('batch').onchange=()=>work(async()=>{batch=$('batch').value;offset=0;await loadJournal()});$('logPrev').onclick=()=>work(async()=>{offset=Math.max(0,offset-journal.page);await loadJournal()});$('logNext').onclick=()=>work(async()=>{offset+=journal.page;await loadJournal()});
$('cancel').onclick=()=>work(async()=>{if(!batch||!window.confirm('Отменить ещё не отправленные позиции этой партии (в очереди и на проверке)? Уже отправленные не изменятся.'))return;const r=await api('cancel',{batch_id:batch});await loadJournal();notify('Отменено: '+r.cancelled)});
$('liveJournal').onclick=()=>work(async()=>{batch=$('liveProgress').dataset.batch||'';offset=0;$('journalSearch').value='';await loadJournal()});
let shopRows=[],shopSelected=new Set(),shopPage=0;
function renderShop(){
 const q=$('shopSearch').value.toLowerCase().trim();
 const rows=shopRows.filter(x=>[x.name,x.vendor,x.product_id,x.id].join(' ').toLowerCase().includes(q));
 $('shopCount').textContent='Найдено: '+rows.length+' · выбрано: '+shopSelected.size+' / 50';
 $('shopRows').replaceChildren();
 for(const x of rows.slice(shopPage*PAGE,(shopPage+1)*PAGE)){
  const label=el('label',null,'record row');const cb=el('input');cb.type='checkbox';cb.checked=shopSelected.has(x.id);
  cb.onchange=()=>{if(cb.checked&&shopSelected.size>=50){cb.checked=false;return}if(cb.checked)shopSelected.add(x.id);else shopSelected.delete(x.id);renderShop()};
  const content=el('div');content.append(el('strong',x.vendor+' '+x.name),el('p',x.price+' BYN · Onlíner ID '+x.product_id+' · предложение '+x.id,'muted'));if(x.locked)content.append(el('p','Заблокирован, но остаётся в продаже','error'));label.append(cb,content);$('shopRows').append(label)
 }
 controls();$('shopPrev').disabled=busy||shopPage===0;$('shopNext').disabled=busy||(shopPage+1)*PAGE>=rows.length;
}
async function loadShop(){
 setTab('shop');$('shopCount').textContent='Загрузка ассортимента…';
 let r;try{r=await api('shop')}catch(e){$('shopCount').textContent='Ошибка загрузки: '+e.message;throw e}shopRows=r.rows;shopSelected.clear();shopPage=0;setTab('shop');renderShop();
 $('shopLog').replaceChildren();for(const x of r.journal)$('shopLog').append(el('p',x.product_id+' · '+x.state+' · '+(x.detail||'')+' · '+new Date(x.created_at).toLocaleString('ru-RU'),'record'))
}
$('tabShop').onclick=()=>work(loadShop);
$('shopSearch').oninput=()=>{shopPage=0;renderShop()};
$('shopPrev').onclick=()=>{shopPage=Math.max(0,shopPage-1);renderShop()};
$('shopNext').onclick=()=>{shopPage++;renderShop()};
$('shopClear').onclick=()=>{shopSelected.clear();renderShop()};
$('shopWithdraw').onclick=()=>work(async()=>{
 const entries=shopRows.filter(x=>shopSelected.has(x.id)).map(x=>({id:x.id,product_id:x.product_id}));
 if(!entries.length||!window.confirm('Снять с продажи и заблокировать '+entries.length+' предложений?'))return;
 const r=await api('withdraw',{entries});await loadShop();
 notify(r.detail|| (r.state==='removed'?'Удаление подтверждено.':'Запрос принят. Обновите список для проверки.'),['error','blocked'].includes(r.state));
});
let lockedRows=[],lockedPage=0;
function renderLocked(){
 const q=$('lockedSearch').value.toLowerCase().trim();
 const rows=lockedRows.filter(x=>[x.name,x.product_id,x.offer_id].join(' ').toLowerCase().includes(q));
 $('lockedCount').textContent='Найдено: '+rows.length+' / '+lockedRows.length;
 $('lockedRows').replaceChildren();
 for(const x of rows.slice(lockedPage*PAGE,(lockedPage+1)*PAGE)){
  const n=el('div',null,'record');n.append(el('strong',x.name||'Товар '+x.product_id),el('p','Onlíner ID '+x.product_id+' · предложение '+(x.offer_id||'—'),'muted'),el('p','Последняя цена: '+(x.price?x.price+' BYN':'нет данных')+' · '+formatMinsk(x.locked_at),'muted'));
  if(!Array.isArray(x.active_offers))n.append(el('p','Наличие на Onlíner не проверено. Обновите список.','muted'));
  else if(!x.active_offers.length)n.append(el('p','Нет в действующем ассортименте Onlíner.','muted'));
  else{
   n.append(el('p','Заблокирован, но остаётся в продаже','error'));
   for(const offer of x.active_offers){
    const retry=el('button','Повторить снятие · '+offer.id+(offer.price?' · '+offer.price+' BYN':''));
    retry.onclick=()=>work(async()=>{
     if(!window.confirm('Снять с продажи предложение '+offer.id+'? Блокировка сохранится.'))return;
     const r=await api('withdraw',{entries:[{id:offer.id,product_id:offer.product_id}]});
     await loadLocked();notify(r.detail||'Обновите список для подтверждения снятия.', ['error','blocked'].includes(r.state));
    });n.append(retry);
   }
  }
  const b=el('button','Снять блокировку');b.onclick=()=>work(async()=>{
   if(!window.confirm('Снять блокировку товара '+x.product_id+'? Публикации не будет.'))return;
   await api('unlock',{product_id:x.product_id});await loadLocked();notify('Замок снят. Автоматической публикации нет.');
  });n.append(b);$('lockedRows').append(n);
 }
 $('lockedPrev').disabled=busy||lockedPage===0;$('lockedNext').disabled=busy||(lockedPage+1)*PAGE>=rows.length;
}
async function loadLocked(){
 setTab('locked');$('lockedCount').textContent='Загрузка…';
 try{const r=await api('locked');lockedRows=r.rows;lockedPage=0;renderLocked()}catch(e){$('lockedCount').textContent='Ошибка загрузки: '+e.message;throw e}
}
$('tabLocked').onclick=()=>work(loadLocked);
$('lockedSearch').oninput=()=>{lockedPage=0;renderLocked()};
$('lockedPrev').onclick=()=>{lockedPage=Math.max(0,lockedPage-1);renderLocked()};
$('lockedNext').onclick=()=>{lockedPage++;renderLocked()};
let polling=false;
async function tick(){
 if(tab==='previewPanel'&&preview&&Date.now()>expires)controls();
 if(busy||polling||document.hidden)return;
 polling=true;
 try{await pollProgress();if(tab==='journal'&&!busy)await loadJournal(true);else if(tab==='list'&&!busy&&['running','queued'].includes(snapshot?.job?.state))await loadList()}catch{ /* manual refresh remains available */ }
 finally{polling=false}
}
setInterval(tick,5000);
tg?.ready();tg?.expand();work(loadList).then(tick);


async function showDiagnostic(start=false){
 const r=await api('diagnostic',{start});
 const root=$('diagnosticResult');root.hidden=false;
 root.replaceChildren(el('div','Диагностика API через Worker','name'),el('p',({queued:'Ожидает Worker',running:'Проверяется',done:'Проверка завершена',idle:'Нет проверки'})[r.state]||r.state,'muted'));
 for(const x of r.result||[])root.append(el('p',x.stage+' · '+(x.ok?'OK':(x.error||'Ошибка')+(x.http?' HTTP '+x.http:''))+' · '+x.seconds+' сек.'));
}
$('diagnostic').onclick=()=>work(()=>showDiagnostic(true));
setInterval(()=>{if(!$('diagnosticResult').hidden&&!busy)showDiagnostic().catch(()=>{});},5000);

