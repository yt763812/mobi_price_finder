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
function render(result){
  let active=result.state==="running"||result.state==="busy";
  $("run").disabled=active;
  if(active){status(result.stage==="market"?"Проверка рынка и наличия…":"Сканирование прайсов…");if(!timer)timer=setInterval(poll,2500);return}
  if(timer){clearInterval(timer);timer=null}
  if(result.state==="failed"){status(result.error);return}
  if(result.state!=="completed"){status("Готов к запуску.");return}
  report=result;status("Диагностика завершена. Отчёт не изменяет цены Onlíner.");
  $("report").hidden=false;
  $("matched").textContent=result.summary.matched_products;
  $("deals").textContent=result.summary.results.opportunity||0;
  let all=result.summary.matched_products,unchecked=result.summary.results.not_checked||0;
  $("coverage").textContent="Сверка №"+result.summary.job_id+" · проверка рынка начата для "+(all-unchecked)+" из "+all+" совпавших товаров. Полные и неполные ответы разделены.";
  items();
}
function items(){
  if(!report)return;
  const root=$("items");root.replaceChildren();
  const shown=report.rows.filter(r=>$("filter").value==="all"||r.status==="opportunity");
  if(!shown.length){root.append(el("p","В выбранной группе нет товаров.","empty"));return}
  for(const r of shown){
    const item=el("article",undefined,"item");
    item.append(el("div",r.model+(r.color?" · "+r.color:""),"name"));
    item.append(el("span",labels[r.status]||r.status,"tag"+(r.status==="opportunity"?" success":"")));
    const a=el("a",r.supplier);
    try{const u=new URL(r.supplier_url);if(u.protocol==="https:"&&["shop.a1.by","shop.mts.by"].includes(u.hostname)){a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";}}catch{}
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
  for(const id of ["halva","delivery","undercut","offset"]){const n=$(id);if(!n.value||!n.checkValidity()){n.reportValidity();return}}
  $("run").disabled=true;
  const data={halva:$("halva").value,delivery:$("delivery").value,undercut:$("undercut").value,offset:$("offset").value};
  try{render(await request("run",data))}catch(e){status(e.message);$("run").disabled=false}
});
$("filter").addEventListener("change",items);
$("export").addEventListener("click",()=>{
  if(!report)return;
  const fields=["status","product_id","model","color","supplier","supplier_url","purchase","market_regular","market_promo","market","sale","minimum_price_conservative","commission","acquiring","halva","delivery","profit_before_tax","margin_percent","markup_percent","target_markup_percent","target_profit","bot_recommended_byn","purchase_vat_added","exchange_rate","market_checked_at","stock_checked_at","stock_reason"];
  const cell=(x,key)=>{let s=String(x??"");if(["model","color","supplier","stock_reason"].includes(key)&&/^\s*[=+\-@]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'};
  const text="\uFEFF"+[fields.join(";"),...report.rows.map(r=>fields.map(k=>cell(r[k],k)).join(";"))].join("\r\n");
  const url=URL.createObjectURL(new Blob([text],{type:"text/csv;charset=utf-8"}));
  const link=el("a");link.href=url;link.download="retail-opportunities-"+report.summary.job_id+".csv";document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
});
poll();
