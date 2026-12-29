"use strict";
const tg=window.Telegram?.WebApp;
tg?.ready(); tg?.expand();
const $=id=>document.getElementById(id);
let report=null, timer=null, inFlight=false;
const labels={opportunity:"Подтверждено",below_minimum:"Ниже минимума",stock_unverified:"Наличие не подтверждено",stock_not_checked:"Наличие не проверено",incomplete_market:"Неполный ответ рынка",no_competitors:"Нет конкурентов",key_unverified:"Карточка не подтверждена",own_identity_unverified:"Не удалось исключить свой магазин",market_error:"Ошибка рынка",market_access_blocked:"API ограничил доступ",not_checked:"Не проверено"};
const money=x=>x===undefined||x===null||x===""?"—":Number(x).toLocaleString("ru-BY",{minimumFractionDigits:2,maximumFractionDigits:2})+" р.";
const el=(tag,text,cls)=>{let n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
function status(text){$("status").textContent=text}
async function request(path,data={}) {
  if(!tg?.initData)throw Error("Открой раздел из Telegram.");
  const r=await fetch("/api/retail-opportunities/"+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...data,initData:tg.initData})});
  const result=await r.json();if(!r.ok)throw Error(result.error||"Ошибка сервера");return result;
}
const sourceLabels={fresh:"Актуальный прайс",stale:"Прайс устарел",empty:"Прайс пуст",missing:"Источник не настроен",duplicate:"Дубли источника"};
const reasonLabels={unsafe_warning:"Неоднозначные условия/характеристики",invalid_url:"Некорректная ссылка",condition_or_price:"Состояние или цена",delivery_unconfigured:"Не задан срок поставки в боте",delivery_too_long:"Срок поставки более 2 рабочих дней",identity_unparsed:"Не распознаны категория/цвет",tablet_identity_unparsed:"Комплект планшета: недостаточно явных характеристик",catalog_tablet_identity_unparsed:"Комплект планшета: недостаточно явных характеристик",catalog_not_found:"Карточка не найдена",catalog_ambiguous:"Неоднозначная карточка",catalog_brand_unknown:"Бренд не определён",catalog_section_unknown:"Категория не определена",variant_rejected:"Не совпали характеристики",catalog_error:"Ошибка каталога",catalog_access_blocked:"Каталог ограничил доступ",catalog_timeout:"Истекло время проверки каталога"};
function showSources(sources,summary={}){
  if(!Array.isArray(sources)){$("sources").hidden=true;return}
  $("sources").hidden=false;
  $("source-items").replaceChildren();
  for(const s of sources){
    const item=el("article",undefined,"item");
    item.append(el("div",(({"shop.a1.by":"А1","shop.mts.by":"МТС","stox.by":"Stox","www.amd.by":"AMD"}[s.network]||s.network)+(s.pilot&&["shop.a1.by","shop.mts.by"].includes(s.network)?" — отдельный прайс":"")),"name"));
    item.append(el("span",sourceLabels[s.status]||s.status,"tag"+(s.status==="fresh"?" success":"")));
    item.append(el("p","В базе: "+s.stored+" · свежих цен: "+s.fresh));
    if(s.scope)item.append(el("p","Пилот: "+s.scope,"muted"));
    const date=s.last_price_import_at?new Date(s.last_price_import_at).toLocaleString("ru-BY",{timeZone:"Europe/Minsk"}):"нет данных";
    item.append(el("p","Последний импорт: "+date,"muted"));
    if(s.delivery_workdays===null && s.status!=="missing" && !s.pilot)item.append(el("p","Срок поставки не задан в настройках поставщика.","muted"));
    if(s.last_run){
      const label=s.last_run.status==="success"?"успешно":s.last_run.status==="running"?"выполняется":"ошибка";
      const reason=s.last_run.reason==="network"?" — сайт не ответил":s.last_run.reason==="access"?" — доступ ограничен":s.last_run.reason?" — проверка/импорт не завершены":"";
      item.append(el("p","Последний плановый сбор: "+label+reason,"muted"));
    }
    $("source-items").append(item);
  }
  $("reasons").textContent=Object.entries(reasonLabels).filter(([k])=>summary[k]>0).map(([k,label])=>label+": "+summary[k]).join(" · ");
}
function render(result){
  let active=result.state==="running"||result.state==="busy";
  $("run").disabled=active;
  $("daily").disabled=active;
  if(active){
    $("report").hidden=true;
    if(result.sources)showSources(result.sources);
    const p=result.progress, bar=$("progress");
    bar.hidden=!p||!p.total;
    if(p?.total){bar.max=p.total;bar.value=p.done}
    const label=result.stage==="market"?"Проверка рынка и наличия":result.stage==="catalog"?"Поиск точных карточек Onlíner":"Чтение прайсов";
    status(label+(p?.total?" — "+p.done+" из "+p.total:"…"));
    if(!timer)timer=setInterval(poll,2500);return
  }
  $("progress").hidden=true;
  if(timer){clearInterval(timer);timer=null}
  if(result.state==="failed"){if(result.sources)showSources(result.sources);status(result.error);return}
  if(result.state!=="completed"){status("Готов к запуску.");return}
  report=result;const summary=result.summary;
  showSources(summary.sources,summary);
  if(summary.mode==="catalog" && (summary.retail_rows||0)===0)status("Нет свежих цен. Поиск рынка не выполнялся.");
  else if(summary.rate_missing)status("Нет актуального курса БСБ. Расчёт рынка не выполнялся.");
  else if(summary.catalog_access_blocked)status("Каталог ограничил доступ. Не повторяй запрос сразу.");
  else if(summary.partial)status("Проверка неполная: лимит времени, доступ к API или ошибки. Отчёт содержит только полученные результаты.");
  else status("Диагностика завершена. Отчёт не изменяет цены Onlíner.");
  if(result.scheduled&&result.local_day)status("Плановый отчёт за "+result.local_day+". Цены и наличие перед закупкой перепроверь.");
  $("report").hidden=false;
  $("matched").textContent=result.summary.matched_products;
  $("deals").textContent=result.summary.results.opportunity||0;
  let all=summary.matched_products,checked=summary.market_attempted??0;
  $("coverage").textContent=summary.mode==="catalog"?
    "Свежих строк: "+(summary.retail_rows||0)+" · подходящих: "+(summary.eligible_offers||0)+" · проверено по каталогу: "+(summary.catalog_attempted||0)+" из "+(summary.batch_offers||0)+" · рынок: "+checked+" из "+all+" точных совпадений.":
    "Сверка №"+summary.job_id+" · проверка рынка: "+checked+" из "+all+" совпавших товаров.";
  if(summary.results.stock_unverified>0)$("coverage").textContent+=" · потенциально выгодных (наличие/срок требуют проверки): "+summary.results.stock_unverified;
  const rejected=summary.rejected_examples||[];
  $("rejected").hidden=!rejected.length;
  $("rejected-items").replaceChildren(...rejected.map(r=>{
    const item=el("article",undefined,"item");
    item.append(el("div",r.name,"name"),el("p",reasonLabels[r.reason]||r.reason,"muted"));
    if(r.searched_model&&r.searched_model!==r.name)item.append(el("p","Искали: "+r.searched_model,"muted"));
    for(const n of r.nearby||[]){item.append(el("p","В каталоге: "+n.title+(n.reasons?.length?" — "+n.reasons.join(", "):""),"muted"))}
    return item
  }));
  items();
}
function items(){
  if(!report)return;
  const root=$("items");root.replaceChildren();
  const shown=report.rows.filter(r=>$("filter").value==="all"||($("filter").value==="potential"?r.status==="stock_unverified"||r.status==="opportunity":r.status==="opportunity"));
  if(!shown.length){root.append(el("p","В выбранной группе нет товаров.","empty"));return}
  for(const r of shown){
    const item=el("article",undefined,"item");
    item.append(el("div",r.model+(r.color?" · "+r.color:""),"name"));
    item.append(el("span",labels[r.status]||r.status,"tag"+(r.status==="opportunity"?" success":"")));
    const a=el("a",r.supplier);
    try{const u=new URL(r.supplier_url);if(u.protocol==="https:"&&["shop.a1.by","shop.mts.by","stox.by","www.amd.by"].includes(u.hostname)){a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";}}catch{}
    item.append(el("p","", "muted"));item.lastChild.append(a);
    const nums=el("div",undefined,"numbers");
    for(const [label,value] of [["Закупка",r.purchase],["Рынок",r.market],["Продажа",r.sale]]){
      const cell=el("div");cell.append(el("small",label),el("span",money(value)));nums.append(cell);
    }
    item.append(nums);
    if(r.profit_before_tax!==undefined){item.append(el("p","Прибыль до налогов: "+money(r.profit_before_tax)+" · маржа "+r.margin_percent+"%","success"));item.append(el("p","Наценка по формуле: "+r.target_markup_percent+"% · цена действующего бота: "+money(r.bot_recommended_byn)+" · безопасный минимум: "+money(r.minimum_price_conservative),"muted"));}
    if(r.stock_reason)item.append(el("p",r.stock_reason,"muted"));
    root.append(item);
  }
}
async function poll(){if(inFlight)return;inFlight=true;try{render(await request("status"))}catch(e){status(e.message);if(timer){clearInterval(timer);timer=null}$("run").disabled=false}finally{inFlight=false}}
$("run").addEventListener("click",async()=>{
  for(const id of ["halva","delivery","undercut"]){const n=$(id);if(!n.value||!n.checkValidity()){n.reportValidity();return}}
  $("run").disabled=true;
  const data={halva:$("halva").value,delivery:$("delivery").value,undercut:$("undercut").value,offset:0,mode:$("mode").value,source:$("source").value};
  try{render(await request("run",data))}catch(e){status(e.message);$("run").disabled=false}
});
$("daily").addEventListener("click",async()=>{
  try{
    const r=await request("daily");
    if(r.state==="idle"){status("Плановых отчётов ещё нет. Поиск выполняется после 10:00 по Минску при актуальном курсе БСБ.");return}
    if(r.state==="running"){status("Плановый поиск ещё выполняется. Открой отчёт немного позже.");return}
    render(r);
  }catch(e){status(e.message)}
});
$("filter").addEventListener("change",items);
$("export").addEventListener("click",()=>{
  if(!report)return;
  const fields=["status","product_id","model","color","supplier","supplier_url","purchase","market_regular","market_promo","market","sale","minimum_price_conservative","commission","acquiring","halva","delivery","profit_before_tax","margin_percent","markup_percent","target_markup_percent","target_profit","bot_recommended_byn","purchase_vat_added","exchange_rate","market_checked_at","stock_checked_at","stock_reason"];
  const cell=(x,key)=>{let s=String(x??"");if(["model","color","supplier","stock_reason"].includes(key)&&/^\s*[=+\-@]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'};
  const text="\uFEFF"+[fields.join(";"),...report.rows.map(r=>fields.map(k=>cell(r[k],k)).join(";"))].join("\r\n");
  const url=URL.createObjectURL(new Blob([text],{type:"text/csv;charset=utf-8"}));
  const link=el("a");link.href=url;link.download="retail-opportunities-"+(report.summary.job_id||"catalog")+".csv";document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
});
poll();
