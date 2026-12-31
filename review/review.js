const $ = id => document.getElementById(id);
const labels = {
  kursbenamning:"Kursnamn", canonical_kurskod:"Kurskod", canonical_kurskoder:"Kopplade kurskoder",
  kursgrupp:"Kursgrupp", alternativa_kurskoder:"Alternativa koder", befattningstaggar:"Befattningar",
  forkunskapskrav_strukturerad:"Förkunskapskrav", ger_behorighet_till:"Ger behörighet till",
  kursansvarig:"Kursansvarig", faststallande_datum:"Fastställd", katalogdatum:"Katalogdatum",
  innehall:"Innehåll", urval_raw:"Urval", genomforande_skola:"Genomförande", slutmal:"Slutmål",
  delmal:"Delmål", ovrigt:"Övrigt", review_note:"Kommentar", needs_human_review:"Kräver fortsatt kontroll",
  har_kursplan:"Har kursplan", ar:"År", ansvarig_enhet:"Ansvarig enhet", del_av_kurs:"Kursdel",
  delar:"Kursdelar",
  malgrupp:"Målgrupp", sista_ansokningsdag:"Sista ansökningsdag", ansokningsstatus:"Ansökningsstatus",
  raw_kurskod:"Kod i källan", datum_raw:"Datum i källan", ansokan_raw:"Ansökan i källan",
  kontakt_epost:"Kontakt", installd:"Inställt", dagar:"Dagar", timmar:"Timmar", raw_text:"Källtext",
  kurser:"Kurser", ovriga_krav:"Övriga krav", typ:"Villkor", benamning:"Benämning"
};
const title = k => labels[k] || k[0].toUpperCase()+k.slice(1).replaceAll("_"," ");
const hidden = ["session_id","import_keys","kallor","raw_kurskoder","olosta_kurskoder","needs_human_review"];
const eligible = item => !item.decision && !item.previous_review && !item.matches.length && !item.advice &&
  !Object.keys(item.flags).length && !item.candidate.needs_human_review;
const keyOf = row => row.session_id || row.canonical_kurskod;
const splitCodes = value => value.split("|").map(s=>s.trim().toUpperCase());
const validCodes = parts => !parts.includes("") && new Set(parts).size===parts.length;
const sameCodes = (code, parts) => {
  const other=splitCodes(code);
  return other.length===parts.length && other.every(part=>parts.includes(part));
};
const statusText = {accept:"Godkänd", reject:"Avvisad", keep:"Behåller befintlig", later:"Senare"};
const categories = {new:"Ny kursplan", unchanged:"Oförändrad kursplan", update:"Komplettering",
  conflict:"Motstridiga uppgifter", duplicate:"Möjlig dubblett"};
const done = item => ["accept","reject","keep"].includes(item.decision?.action);
const conflicts = item => item.part_match?.messages.length ? ["delar"] :
  [...new Set([...(item.advice?.conflicting_fields || []),item.calendar?.field].filter(Boolean))];
const partOffer = item => state.partOffers?.find(o=>o.group_ids.includes(item.id));
const flags = item => item.decision?.marks ?? [...new Set([...Object.keys(item.flags), ...(item.advice?.uncertain_fields || []), ...conflicts(item)])];
const format = value => typeof value === "object" && value !== null ? JSON.stringify(value,null,2) : String(value ?? "");
function reviewFields(row) {
  const entries = Object.entries(row);
  const start = entries.findIndex(([key]) => key === "startdatum");
  const end = entries.findIndex(([key]) => key === "slutdatum");
  if (end >= 0 && start > end) [entries[start], entries[end]] = [entries[end], entries[start]];
  return entries;
}
function missing(value) {
  if(value && typeof value==="object") return Object.values(value).every(missing);
  return value==null || (typeof value==="string" && !value.trim());
}
let state, selected, dirty = false, busy = false;

function el(tag, text, cls) {
  const node=document.createElement(tag);
  if(text !== undefined) node.textContent=text;
  if(cls) node.className=cls;
  return node;
}
function button(label, fn, cls) {
  const b=el("button",label,cls);
  b.onclick=fn;
  return b;
}
function compareWords(left,right,a,b) {
  const tokens=s=>s.match(/\s+|[\p{L}\p{N}]+|./gu)||[];
  const x=tokens(a), y=tokens(b);
  left.replaceChildren();right.replaceChildren();
  if(x.length*y.length>400000) {
    left.append(el("del",a));right.append(el("ins",b));return;
  }
  const lengths=Array.from({length:x.length+1},()=>new Uint32Array(y.length+1));
  for(let i=x.length-1;i>=0;i--) for(let j=y.length-1;j>=0;j--)
    lengths[i][j]=x[i]===y[j]?1+lengths[i+1][j+1]:Math.max(lengths[i+1][j],lengths[i][j+1]);
  let i=0,j=0;
  while(i<x.length || j<y.length) {
    if(x[i]===y[j]) {left.append(x[i++]);right.append(y[j++]);}
    else if(i===x.length || (j<y.length && lengths[i][j+1]>lengths[i+1][j])) right.append(el("ins",y[j++]));
    else left.append(el("del",x[i++]));
  }
}
function confirmLeave() {
  return !dirty || confirm("Lämna dina osparade ändringar?");
}
window.onbeforeunload = event => {
  if (dirty) { event.preventDefault(); event.returnValue = true; }
};

async function send(action, payload) {
  const response=await fetch(action==="upload"?"/upload":"/api",action==="upload"?{
    method:"POST",headers:{"Content-Type":"application/pdf","X-Filename":encodeURIComponent(payload.name),"X-Revision":state.revision},body:payload
  }:action?{
    method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify({revision:state.revision,action,...payload})
  }:{});
  const result=await response.json();
  if(!response.ok) throw new Error(result.error);
  // Keep recovered proposals in PDF order, including in existing drafts.
  result.package?.items.sort((a,b)=>(a.page ?? Infinity)-(b.page ?? Infinity));
  return result;
}

function displayImport(status) {
  $("file").textContent=state.current.name;
  $("position").textContent="IMPORT PÅGÅR";
  $("choose").hidden=$("mainAction").hidden=$("close").hidden=true;
  $("message").textContent="";
  $("importInfo").hidden=false;
  if($("progress").textContent!==status.stage) $("progress").textContent=status.stage;
  if(status.total) {
    $("meter").max=status.total;
    $("meter").value=status.completed;
  } else $("meter").removeAttribute("value");
  $("counts").textContent=status.courses==null?"":
    status.courses+(status.courses===1?" kurs":" kurser")+" · "+
    status.sessions+(status.sessions===1?" kurstillfälle":" kurstillfällen")+" hittills";
  $("elapsed").textContent="Tid "+Math.floor(status.elapsed/60)+":"+String(status.elapsed%60).padStart(2,"0");
}

async function importStatus() {
  const response=await fetch("/progress");
  if(!response.ok) return null;
  const status=await response.json();
  return status.draft===state.current.draft ? status : null;
}

async function prepareDocument(resume) {
  // A refresh should follow the running import without starting a second one.
  if(resume) {
    let status=await importStatus();
    while(status) {
      displayImport(status);
      await new Promise(resolve=>setTimeout(resolve,1000));
      status=await importStatus();
    }
    return send();
  }
  displayImport({stage:"Öppnar PDF-filen …",elapsed:0});
  let stopped=false, timer;
  async function poll() {
    try {
      const status=await importStatus();
      if(!stopped && status) displayImport(status);
    } catch {
      // The prepare request carries the final result or error.
    }
    if(!stopped) timer=setTimeout(poll,1000);
  }
  timer=setTimeout(poll,250);
  try {
    return await send("prepare",{});
  } finally {
    stopped=true;
    clearTimeout(timer);
  }
}

async function request(action, payload={}) {
  if(busy) return;
  busy=true;
  $("message").textContent=action==="upload"?"Laddar upp PDF-filen …":"Arbetar …";
  $("workspace").inert=true;
  $("document").inert=true;
  try {
    const result=action==="prepare"?state:await send(action,payload);
    if(!result.uploads) {
      $("mainAction").hidden=true;
      throw new Error("En äldre server körs. Starta om med python -m scripts.review_server och ladda om sidan.");
    }
    const previous=state?.package?.items;
    if(["upload","reopen","reextract","close","finish"].includes(action)) {
      $("filter").value="all";$("search").value="";selected=null;$("queue").open=false;
    }
    state=result;
    dirty=false;
    if(state.current && !state.package && (!action || ["upload","reextract","prepare"].includes(action))) {
      try {
        state=await prepareDocument(!action);
      } catch(error) {
        render(); // Keep the uploaded draft available for retry.
        throw error;
      }
    }
    $("message").textContent=action==="finish"?"Dokumentet är granskat. Katalogen har uppdaterats.":"";
    if(action==="save") {
      const items=state.package.items;
      if(payload.groupParts) selected=payload.id;
      const at=items.findIndex(i=>i.id===selected);
      const next=[...items.slice(at+1), ...items.slice(0,at)].find(i=>!i.decision && matches(i));
      if(next) selected=next.id;
      $("message").textContent="Beslut sparat";
      if(items[at].kind==="courses") {
        const changed=items.filter((i,n)=>i.kind==="sessions" && !i.decision &&
          format(previous[n].candidate.canonical_kurskoder)!==format(i.candidate.canonical_kurskoder));
        if(changed.length) $("message").textContent+=" · Uppdaterade kurskopplingar för "+changed.length+" väntande tillfällen.";
      }
    }
    render();
  } catch(e) { $("message").textContent=e.message; }
  finally { busy=false; $("document").inert=false; $("workspace").inert=false; }
}

function searchKey(value) {
  return value.toLowerCase().replace(/s(?=chef)/g,"").replace(/\s+/g,"");
}
function sessionPicker(target, candidates, matches, suggested) {
  const filter=el("input");
  filter.type="search";
  filter.placeholder="Filtrera befintliga kurstillfällen på kursnamn";
  filter.setAttribute("aria-label",filter.placeholder);
  const count=el("small");
  count.setAttribute("role","status");
  const bar=el("div",undefined,"sessionFilter");
  bar.append(filter,count);
  const entries=candidates.map(c=>{
    const key=keyOf(c);
    const prefix=key===suggested?"AI-förslag · ":matches.includes(key)?"★ ":"";
    const label=[c.kursbenamning,c.startdatum || c.ar,c.ort,c.region,c.malgrupp,key].filter(Boolean).join(" · ");
    return {key,name:searchKey(c.kursbenamning),label:prefix+label};
  });
  function update() {
    const selected=target.value;
    const query=searchKey(filter.value);
    const results=entries.filter(entry=>entry.name.includes(query));
    const options=[new Option("Lägg till som nytt kurstillfälle","")];
    // Keep an out-of-filter selection visible so searching never changes the saved target.
    const pinned=entries.find(entry=>entry.key===selected && !entry.name.includes(query));
    if(pinned) options.push(new Option("Valt · "+pinned.label,pinned.key));
    for(const entry of results) options.push(new Option(entry.label,entry.key));
    target.replaceChildren(...options);
    target.value=selected;
    count.textContent=results.length+" av "+entries.length+(pinned?" · valt tillfälle visas också":"");
  }
  filter.oninput=update;
  update();
  return {bar,update};
}
function matches(item) {
  const row=item.decision?.row || item.candidate;
  const fields=[row.kursbenamning,row.canonical_kurskod,item.audience?.code || row.raw_kurskod,row.malgrupp,...(row.canonical_kurskoder || row.raw_kurskoder || []),...(row.olosta_kurskoder || []),row.ort,item.source_link?.kursbenamning];
  if(!searchKey(fields.join(" ")).includes(searchKey($("search").value))) return false;
  const filter=$("filter").value;
  if(filter==="parts") return !!partOffer(item) || !!item.part_match;
  if(filter==="clean") return eligible(item);
  if(filter==="open") return !done(item);
  if(filter==="flags") return flags(item).length>0;
  if(filter==="conflicts") return !done(item) && conflicts(item).length>0;
  if(filter==="match") return item.matches.length>0;
  if(Object.hasOwn(categories,filter) && item.category) return item.category===filter;
  if(filter==="new" || filter==="newSessions") return !item.matches.length && item.kind===(filter==="new"?"courses":"sessions");
  return filter==="all" || filter===item.kind || filter===item.decision?.action;
}

async function previewRevision() {
  const revision=state.revision;
  try {
    const result=await send("impact",{});
    if(revision!==state.revision) return;
    const dialog=el("dialog"), list=el("section");
    dialog.className="impact";
    dialog.append(el("h2","Följder av omgranskningen"),
      el("p",result.effects.length+" poster påverkas i den granskade katalogen."));
    const removals=result.effects.filter(effect=>effect.op==="Tas bort").length;
    if(removals) dialog.append(el("p",removals+" poster tas bort om du slutför. Kontrollera listan nedan.","warning"));
    if(result.later.length) dialog.append(el("p","Senare dokument som räknats om · "+result.later.join(", ")));
    for(const effect of result.effects) {
      const d=el("details");
      d.append(el("summary",[effect.op,effect.title,effect.key].join(" · ")));
      for(const [k,[before,after]] of reviewFields(effect.fields)) {
        const row=el("div");
        row.append(el("b",title(k)),el("del",format(before)||"—"),el("ins",format(after)||"—"));
        d.append(row);
      }
      list.append(d);
    }
    dialog.append(list,button("Avbryt",()=>dialog.close()),button("Bekräfta och slutför",()=>{
      dialog.close();
      if(revision===state.revision) request("finish",{impact:result.token});
    }));
    dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
  } catch(error) {
    $("message").textContent=error.message;
  }
}

function renderSync(plan) {
  const panel=$("sync");
  panel.hidden=!plan;
  panel.replaceChildren();
  if(!plan) return;
  const heading=el("h2","Synkronisera katalogen");
  heading.id="syncTitle";
  panel.append(heading,el("p","Filerna i data/ har ändrats. Välj vilka värden som ska sparas lokalt innan du fortsätter. Övriga ändringar sammanförs automatiskt."));
  const choices={};
  const apply=button("Spara lokalt och fortsätt",()=>request("sync",{token:plan.token,choices}),"primary");
  apply.disabled=plan.conflicts.length>0;
  for(const conflict of plan.conflicts) {
    const box=el("fieldset");
    const field=conflict.field ? conflict.field.split(" · ").map(title).join(" · ") : "Hela posten";
    box.append(el("legend",conflict.title+" · "+field),el("small",conflict.key));
    const display=v=>v==null?(conflict.field?"Saknas":"Posten borttagen"):format(v);
    const old=el("details");
    old.append(el("summary","Tidigare gemensamt värde"),el("pre",display(conflict.previous)));
    box.append(old);
    const options=el("div",undefined,"syncOptions");
    for(const [key,label] of [["local","Min arbetskatalog"],["published","Från data/"]]) {
      const option=el("label");
      const input=el("input");
      input.type="radio";
      input.name=conflict.id;
      input.onchange=()=>{
        choices[conflict.id]=key;
        apply.disabled=Object.keys(choices).length!==plan.conflicts.length;
      };
      option.append(input,el("strong",label),el("pre",display(conflict[key])));
      options.append(option);
    }
    box.append(options);
    panel.append(box);
  }
  panel.append(apply);
}
function render() {
  $("importInfo").hidden=true;
  renderSync(state.sync);
  const {queue,current,catalog}=state;
  $("queue").hidden=!queue.length;
  $("queue").querySelector("ol").replaceChildren(...queue.map(entry=>{
    const li=el("li",entry.name+" ");
    if(!current && !state.sync) {
      const reopen=button("Granska igen",()=>request("reopen",{sha256:entry.sha256}));
      reopen.title="Öppna sparade förslag och beslut";
      const fresh=button("Läs in på nytt",()=>request("reextract",{sha256:entry.sha256}));
      fresh.title="Tolka den sparade PDF-filen med dagens importör och jämför med förra granskningen";
      li.append(reopen," ",fresh);
    }
    return li;
  }));
  $("position").textContent=current?.reextract?"NY INLÄSNING":current?.version?"GRANSKA IGEN":"LOKAL IMPORT";
  const info=$("evidenceInfo");
  info.replaceChildren();
  if(catalog.shared && !current && !state.sync && !queue.length) {
    info.append(el("p","Katalogen har lästs in från data/courses.json, data/relationships.json och data/sessions.json. Tidigare PDF-granskningar finns på den dator där de gjordes."));
  }
  if(state.backupWarning) info.append(el("p",state.backupWarning,"warning"));
  if(current?.reextract && state.package) {
    const items=state.package.items;
    const linked=items.filter(i=>i.previous_review).length;
    const missing=state.package.unmatched_reviews || [];
    info.append(el("p",linked+" förslag har en tidigare granskning · "+(items.length-linked)+
      " saknar säker träff. Granska förslagen på nytt. Stäng utkastet för att behålla förra granskningen."));
    if(missing.length) {
      const details=el("details"), list=el("ul");
      details.append(el("summary",missing.length+" tidigare poster saknar säker träff i den nya inläsningen","warning"));
      for(const row of missing) list.append(el("li",[row.name,row.date,row.code,statusText[row.action],
        row.page && "s. "+row.page].filter(Boolean).join(" · ")));
      details.append(list);
      info.append(details);
    }
  }
  const usage=state.package?.usage;
  if(usage) info.append(el("p",[
    state.package.observations.length+" källposter",usage.calls+" AI-anrop",
    usage.hits+" cacheträffar",(usage.input_tokens+usage.output_tokens)+" token"
  ].join(" · ")));
  if(state.package?.retrieval) {
    const p=state.package;
    const reused=p.items.filter(i=>i.reused && ["keep","accept"].includes(i.decision?.action)).length;
    const changed=p.items.filter(i=>i.changed_sections).length;
    info.append(el("p",[p.retrieval,reused+" återanvända",changed+" delvis ändrade",
      "Uppskattat sparad källtext ≈ "+Math.round(p.saved_chars/3.5)+" token (före jämförelse)"].join(" · ")));
  }
  const coverage=state.package?.coverage || [];
  if(coverage.length) {
    const box=el("details"), list=el("ul");
    const labels={unlocated:"Sidträff saknas",unpaired:"Saknar kopplat förslag",
      missing_syllabus:"Möjlig saknad kursplan",check_schedule_count:"Kontrollera antalet schemarader"};
    box.append(el("summary","Kontrollera källan · "+coverage.length+" möjliga avvikelser"));
    for(const c of coverage) {
      const li=el("li",[labels[c.kind],c.name,c.count&&"skillnad "+c.count].filter(Boolean).join(" · "));
      if(c.page) li.append(button("Sida "+c.page,()=>showPage(c.page)));
      list.append(li);
    }
    box.append(list);
    info.append(box);
  }
  info.hidden=!info.childElementCount;
  $("file").textContent=current?.name || "Välj en kurskatalog";
  $("choose").hidden=!!current || !!state.sync;
  $("close").hidden=!current;
  $("togglePDF").hidden=!state.package;
  if(!state.package) clearPage();
  $("preview").textContent="Granskad katalog · "+catalog.courses.length+" kurser · "+catalog.sessions.length+" tillfällen ↗";
  const items=state.package?.items || [];
  const count=items.filter(done).length;
  const syllabuses=items.filter(i=>i.kind==="courses").length;
  const pendingConflicts=items.filter(i=>!done(i) && conflicts(i).length).length;
  const unavailable=items.filter(i=>!done(i) && i.advice?.unavailable).length;
  $("progress").textContent=state.package?[count+" av "+items.length+" granskade",syllabuses+" kursplaner", (items.length-syllabuses)+" kurstillfällen",items.filter(i=>flags(i).length).length+" med markeringar",
    pendingConflicts && "Motsägelser att granska "+pendingConflicts,unavailable && "Utan AI-svar "+unavailable,state.package.origin].filter(Boolean).join(" · "):
    current?"Inläsningen är inte klar.":"Välj en PDF från datorn eller öppna ett granskat dokument igen.";
  $("meter").max=items.length||1;
  $("meter").value=count;
  const main=$("mainAction");
  if(state.sync) {
    $("file").textContent="Publicerade ändringar";
    $("progress").textContent=state.sync.conflicts.length+" konflikter att granska";
  }
  main.hidden=!current;
  main.textContent=state.package?"Slutför dokument":"Försök igen";
  main.disabled=!!state.package && count!==items.length;
  main.onclick=()=>{
    if(!confirmLeave()) return;
    if(current?.version && state.package) return previewRevision();
    if(state.package && !confirm("Spara godkända poster i arbetskatalogen och gå vidare?")) return;
    $("filter").value="all";
    $("search").value="";
    request(state.package?"finish":"prepare");
  };
  $("workspace").hidden=!state.package;
  $("bulk").hidden=true;
  if(state.package) renderItems();
}

let pageRequest, zoom=100;
function clearPage() {
  pageRequest?.abort();
  pageRequest=null;
  const image=$("pageImage");
  if(image.src) URL.revokeObjectURL(image.src);
  image.removeAttribute("src");
  image.hidden=true;
}

async function showPage(number) {
  const pdf="/source?v="+state.current.sha256;
  const url="/page?v="+state.current.sha256+"&page="+number;
  if(pageRequest?.url===url) return;
  clearPage();
  const controller=new AbortController();
  pageRequest={url,abort:()=>controller.abort()};
  $("original").href=pdf;
  $("original").download=state.current.name;
  $("pageNumber").value=number;
  $("pageCount").textContent="…";
  $("prevPage").disabled=$("nextPage").disabled=$("pageNumber").disabled=true;
  $("pageStatus").textContent="Läser sidan …";
  try {
    const response=await fetch(url,{signal:controller.signal});
    if(!response.ok) throw new Error();
    const blob=await response.blob();
    if(controller.signal.aborted) return;
    const count=Number(response.headers.get("X-Page-Count"));
    $("pageCount").textContent=count;
    $("pageNumber").max=count;
    $("pageNumber").disabled=false;
    $("prevPage").disabled=number<=1;
    $("nextPage").disabled=number>=count;
    $("pageStatus").textContent="";
    const image=$("pageImage");
    image.alt="PDF · sida "+number;
    image.src=URL.createObjectURL(blob);
    image.hidden=false;
    $("pageView").scrollTo(0,0);
  } catch(error) {
    if(controller.signal.aborted) return;
    pageRequest=null;
    $("pageStatus").replaceChildren("Kunde inte visa sidan. ",button("Försök igen",()=>showPage(number)));
  }
}
$("prevPage").onclick=()=>showPage(Number($("pageNumber").value)-1);
$("nextPage").onclick=()=>showPage(Number($("pageNumber").value)+1);
$("pageNumber").onchange=event=>{
  const field=event.target;
  const number=Math.min(Number(field.max),Math.max(1,Math.round(Number(field.value))));
  field.value=number;
  showPage(number);
};
function setZoom(value) {
  zoom=value;
  $("pageImage").style.width=zoom+"%";
  $("zoomOut").disabled=zoom<=100;
  $("zoomIn").disabled=zoom>=300;
}
$("zoomOut").onclick=()=>setZoom(zoom-25);
$("zoomIn").onclick=()=>setZoom(zoom+25);
setZoom(100);

function renderItems() {
  const items=state.package.items.filter(matches);
  const clean=items.filter(eligible);
  $("bulk").hidden=!clean.length;
  $("bulk").textContent="Godkänn "+clean.length+" utan markeringar";
  $("bulk").onclick=()=>{
    if(confirmLeave() && confirm("Godkänn "+clean.length+" nya poster utan markeringar i urvalet?")) {
      request("bulk",{ids:clean.map(item=>item.id)});
    }
  };
  const current=items.find(i=>i.id===selected) || items[0];
  selected=current?.id;
  const list=$("items");
  list.replaceChildren();
  for(const item of items) {
    const row=item.decision?.row || item.candidate;
    const b=button("",()=>{
      if(!confirmLeave()) return;
      selected=item.id;
      renderItems();
      if(innerWidth<760) $("panel").scrollIntoView();
    });
    const session=item.kind==="sessions";
    const kind=session?"Kurstillfälle":"Kursplan";
    const status=partOffer(item)?"Kan slås ihop":statusText[item.decision?.action] || (conflicts(item).length?"Motsägelse":item.matches.length?"Jämför":"");
    const caption=item.reused && ["keep","accept"].includes(item.decision?.action)?"Återanvänd · "+kind:
      item.changed_sections && !item.decision?"Ändrade avsnitt":!item.decision && item.category?categories[item.category]:
      status?kind+" · "+status:session?"Nytt kurstillfälle":"Ny kursplan";
    b.append(el("small",[caption,row.canonical_kurskod || item.audience?.code || row.raw_kurskod,row.startdatum,item.page && "s. "+item.page].filter(Boolean).join(" · ")),
      el("strong",row.kursbenamning));
    if(row.malgrupp) b.append(el("small",row.malgrupp));
    if(state.current.reextract && !item.decision) {
      const prior=item.previous_review;
      const count=Object.keys(prior?.changes || {}).length;
      b.append(el("small",prior?"Förra gången · "+statusText[prior.action]+(count?" · "+count+(count===1?" skillnad":" skillnader"):""):
        "Ingen säker träff i förra granskningen"));
    }
    if(flags(item).length) b.classList.add("marked");
    if(item===current) b.setAttribute("aria-current","true");
    list.append(b);
  }
  dirty=false;
  $("panel").replaceChildren();
  showPage(current?.page || 1);
  if(current) {
    renderPanel(current);
    list.querySelector('[aria-current]').scrollIntoView({block:"nearest"});
    $("panel").scrollTop=0;
  } else $("panel").append(el("p","Inga förslag i den här vyn."));
}

function renderPanel(item) {
  const panel=$("panel");
  const source={...item.candidate,...item.part_match?.latest};
  const row=structuredClone(item.decision?.row || item.candidate);
  const marks=new Set(item.decision?.marks ?? [...Object.keys(item.flags), ...(item.advice?.uncertain_fields || [])]);
  const choices=courseChoices();
  $("course-options").replaceChildren(...[...choices.keys()].map(kurskod=>{
    const label=referenceLabel({kurskod},choices);
    return new Option(label,label);
  }));
  const pageLink=page=>button("Visa PDF · sida "+page,()=>{
    if($("workspace").classList.contains("no-pdf")) $("togglePDF").click();
    showPage(page);
    $("pdf").scrollIntoView({block:"nearest"});
  });
  const head=el("div",undefined,"tools");
  head.append(el("small",item.kind==="courses"?"KURSPLAN":"KURSTILLFÄLLE"),...(item.pages||[item.page||1]).map(pageLink));
  panel.append(head,el("h2",row.kursbenamning));
  const offer=partOffer(item);
  const grouping=!!(item.group_ids || item.part_match);
  if(offer && !item.group_ids) {
    panel.append(button("Granska som ett kurstillfälle",()=>{
      if(!confirmLeave()) return;
      dirty=false;
      panel.replaceChildren();
      renderPanel(offer);
      panel.scrollTop=0;
    },"primary"));
  }
  if(grouping) {
    const notice=el("div",undefined,"resultInfo");
    notice.append(el("strong","Ett kurstillfälle med "+source.delar.length+" delar"));
    if(item.group_ids) notice.append(el("p","Godkännande ersätter "+item.group_ids.length+
      " separata förslag och deras beslut i utkastet. Avbryt för att behålla dem."));
    if(item.part_match) {
      const count=item.part_match.ids.length;
      notice.append(el("p",count===1?"Det tidigare kurstillfället uppdateras när dokumentet slutförs.":
        count+" tidigare kurstillfällen slås ihop när dokumentet slutförs. Källorna behålls."));
      for(const message of item.part_match.messages) notice.append(el("p",message,"warning"));
    }
    panel.append(notice);
  }
  if(item.category) panel.append(el("strong",categories[item.category]));
  if(item.schedule_evidence) panel.append(el("p",item.schedule_evidence,"resultInfo"));
  const schedule=el("div");
  if(item.kind==="sessions") {
    if(item.audience) {
      panel.append(el("p","Målgrupp · "+row.malgrupp+" · "+item.audience.code,"resultInfo"));
      for(const [code,label] of Object.entries(item.audience.alternatives)) {
        const other=state.package.items.find(i=>i.audience?.group===item.audience.group && i.audience.code===code);
        const note=el("p","Annan målgrupp · ");
        const text=label+" · "+code;
        if(other) note.append(button(text,()=>{
          if(!confirmLeave()) return;
          if(!matches(other)) {
            $("filter").value="all";
            $("search").value="";
          }
          selected=other.id;
          renderItems();
        }));
        else note.append(text);
        panel.append(note);
      }
    }
    panel.append(schedule);
    if(item.schedule_group) panel.append(el("p","Kursgrupp enligt schemats rubrik · "+item.schedule_group,"resultInfo"));
    if(item.calendar?.derived && !item.calendar.field) {
      panel.append(el("p","Vecka "+item.calendar.derived+" enligt datumen · tryckt vecka "+source.vecka,"resultInfo"));
    }
    if(item.suggested_dates) {
      const {startdatum,slutdatum}=item.suggested_dates;
      const correction=el("div",undefined,"warning");
      correction.append(el("p",item.calendar?.reason || "Årtalet avviker från kursveckan. Kontrollera förslaget mot källan."),
        button("Använd "+startdatum+" – "+slutdatum,()=>{
          for(const [key,value] of Object.entries(item.suggested_dates)) {
            if(item.calendar?.field && key!==item.calendar.field) continue;
            const input=inputs.get(key);
            if(!input || input.readOnly) continue;
            input.value=value;
            input.dispatchEvent(new Event("input",{bubbles:true}));
            const field=input.closest(".field");
            field.classList.remove("unchanged");
            field.hidden=false;
          }
        }));
      panel.append(correction);
    }
    const links=(item.audience ? sessionCodes(row) : row.canonical_kurskoder).map(code=>referenceLabel({kurskod:code},choices));
    panel.append(el("p",links.length?"Kurskoppling · "+links.join(" | "):"Kontrollera kursnamn och kopplade kurskoder. En ny kurs kan registreras utan kursplan.",
      links.length?"resultInfo":"warning"));
  }
  if(item.reuse_source) panel.append(el("p","Identisk källtext · "+item.reuse_source.document+(item.reuse_source.page?" · s. "+item.reuse_source.page:"")));
  if(item.changed_sections) panel.append(el("p","Ändrade avsnitt · "+item.changed_sections.map(k=>labels[k]||k).join(", ")));
  if(item.examples?.length) {
    const examples=el("details");
    examples.append(el("summary","Liknande tidigare poster · "+item.examples.length));
    for(const e of item.examples) {
      examples.append(el("strong",e.title+" · "+(statusText[e.action]||"Katalog")));
      examples.append(el("p",[e.document,e.page && "s. "+e.page,e.key].filter(Boolean).join(" · ")));
      if(e.excerpt) examples.append(el("blockquote",e.excerpt));
      if(e.changes?.length) examples.append(el("p","Tidigare ändringar · "+e.changes.map(k=>labels[k]||k).join(", ")));
    }
    panel.append(examples);
  }
  if(item.excerpt) panel.append(el("blockquote",item.excerpt));
  if(item.inferred) {
    for(const [index,fields] of Object.entries(item.inferred)) {
      const values=reviewFields(fields).map(([field,value])=>field+" "+value);
      panel.append(el("p",[(row.delar?.length?"Del "+(Number(index)+1):""),"Beräknat från kursvecka",...values].filter(Boolean).join(" · "),"warning"));
    }
  }
  if(item.prior && Object.keys(item.prior).length) {
    const details=el("details");
    details.append(el("summary","Underlag från tidigare granskningar"));
    for(const [key,old] of Object.entries(item.prior)) {
      details.append(el("p",[key,old.page&&"sida "+old.page,...old.changed].filter(Boolean).join(" · ")));
      if(old.excerpt) details.append(el("blockquote",old.excerpt));
    }
    panel.append(details);
  }
  if(row.review_note) panel.append(el("p",row.review_note,"warning"));
  const catalog=item.part_match?[item.part_match.before]:state.catalog[item.kind];
  const target=el("select");
  target.setAttribute("aria-label","Jämför med befintlig post");
  const sessions=item.kind==="sessions";
  const byKey=new Map(catalog.map(c=>[keyOf(c),c]));
  const suggested=sessions && byKey.has(item.advice?.match) ? item.advice.match : null;
  const ranked=new Set([suggested,...item.matches,...byKey.keys()]);
  const candidates=[...ranked].filter(id=>byKey.has(id)).map(id=>byKey.get(id));
  let picker;
  if(sessions && !item.part_match && catalog.length) {
    picker=sessionPicker(target,candidates,item.matches,suggested);
  } else {
    target.add(new Option(sessions?"Lägg till som nytt kurstillfälle":"Lägg till som ny kursplan",""));
    for(const c of candidates) {
      const key=keyOf(c);
      target.add(new Option((item.matches.includes(key)?"★ ":"")+[c.kursbenamning,key,c.startdatum,c.ort].filter(Boolean).join(" · "),key));
    }
  }
  const rawCodes=[...new Set((source.raw_kurskoder || []).map(s=>s.trim().toUpperCase()).filter(Boolean))];
  const exact=catalog.find(c=>keyOf(c)===keyOf(row) ||
    (item.kind==="courses" && row.canonical_kurskod.includes("|") && sameCodes(keyOf(c),splitCodes(row.canonical_kurskod))));
  const multiple=rawCodes.length>1 && !row.canonical_kurskod.includes("|");
  const sameTitle=candidates.filter(c=>c.kursbenamning.trim().toLowerCase()===source.kursbenamning.trim().toLowerCase());
  const byName=item.kind==="courses" && sameTitle.length===1 && item.matches.includes(keyOf(sameTitle[0]))?sameTitle[0]:null;
  const preferred=exact || byName;
  const prior=item.previous_review;
  if(prior) {
    const box=el("div",undefined,"resultInfo");
    box.append(el("strong","Förra granskningen av samma PDF · "+statusText[prior.action]));
    const keys=Object.keys(prior.changes || {});
    if(prior.action==="accept") {
      box.append(el("p",keys.length?"Skillnader mot den nya inläsningen · "+keys.map(title).join(", "):
        "Inga skillnader i de jämförda fälten."));
      if(prior.alias) box.append(el("p","Du valde att spara alias."));
      if(prior.promote) box.append(el("p","Du valde att ändra huvudkod."));
      if(prior.cleared.length) box.append(el("p","Du tog bort · "+prior.cleared.map(title).join(", ")));
    }
    if(prior.action!=="reject" && !item.part_match && catalog.length) {
      const option=[...target.options].find(o=>o.value===prior.target);
      if(option) box.append(button("Välj som förra gången · "+option.textContent,()=>{
        if(target.value===prior.target) return;
        if(picker) {picker.bar.querySelector("input").value="";picker.update();}
        target.value=prior.target;
        target.dispatchEvent(new Event("change"));
      }));
    }
    panel.append(box);
  }
  const keep=button("Behåll befintlig",()=>{
    if(confirm("Behåll "+target.selectedOptions[0].text+" utan ändringar? Inga fält eller alias från förslaget sparas."))
      request("save",{id:item.id,decision:{action:"keep",target:target.value}});
  });
  const initial=item.part_match?.ids[0] ?? item.decision?.target ?? suggested ?? item.advice?.target ?? (preferred && !multiple ? keyOf(preferred) : "");
  target.value=byKey.has(initial)?initial:"";
  target.disabled=!!item.part_match;
  if(catalog.length || Object.keys(item.flags).length) {
    const tools=el("div",undefined,"tools");
    if(picker) tools.append(picker.bar);
    if(catalog.length) tools.append(target);
    if(!grouping) tools.append(button("AI-bedömning",()=>{
      if(confirmLeave()) {dirty=false;request("advise",{id:item.id,target:target.value});}
    }));
    panel.append(tools);
  }
  const matchHint=el("p",suggested
    ? "Kontrollera datum, ort och målgrupp för AI-förslaget innan du godkänner."
    : byName && !exact && !multiple
    ? "Samma kursnamn med annan kod. Kontrollera nivå och innehåll före sammanslagning."
    : exact && !multiple
    ? "Samma kod finns redan. Kontrollera ändringarna innan du godkänner."
    : "★ Möjlig träff i listan. Välj posten för att jämföra och slå ihop.","warning");
  if(item.matches.length && !item.part_match) panel.append(matchHint);
  const combinationHint=el("p",undefined,"combination");
  combinationHint.hidden=true;
  panel.append(combinationHint);
  if(item.advice) panel.append(el("p", [item.advice.automatic?"Automatisk AI-jämförelse":"AI-bedömning",item.advice.match,item.advice.reason].filter(Boolean).join(" · "),"warning"));
  const confirmed=el("input");
  confirmed.type="checkbox";
  if(conflicts(item).length) {
    const notice=el("div",undefined,"conflict");
    notice.append(el("strong","Motstridiga uppgifter · "+conflicts(item).map(title).join(", ")),
      el("p","Kontrollera resultatet för varje markerat fält. Bekräfta ditt val längst ned innan du godkänner."));
    panel.append(notice);
  }
  const table=el("div");
  const inputs=new Map();
  const alias=el("input");
  alias.type="checkbox";
  alias.checked=item.decision ? !!item.decision.alias : !!item.alias_pairs;
  alias.onchange=()=>{dirty=true;};
  const cleared=new Set(item.decision?.cleared || []);
  const promote=el("input");
  promote.type="checkbox";
  const promotion=el("label",undefined,"resultInfo");
  const primary=el("small");
  promotion.append(promote," Använd den angivna kurskoden som huvudkod",primary);
  function showPrimary() {
    const code=inputs.get("canonical_kurskod")?.value.trim().toUpperCase();
    const existing=target.value;
    promotion.hidden=!existing || !code || code.includes("|") || code===existing;
    if(!promotion.hidden) {
      primary.textContent="Huvudkod · "+(promote.checked?code:existing)+"    Alias · "+(promote.checked?existing:code);
    }
  }
  function syncGroup() {
    const input=inputs.get("kursgrupp");
    if(!input || !state.groupRules) return;
    const values={
      canonical_kurskod: !target.hidden && target.value && !promote.checked ? target.value : inputs.get("canonical_kurskod").value,
      kursbenamning: inputs.get("kursbenamning").value
    };
    const rule=state.groupRules.find(r=>values[r.field].trimStart().toUpperCase().startsWith(r.prefix));
    const field=input.closest(".field");
    const hint=field.querySelector(".groupHint");
    hint.textContent=rule?.hint || item.group_correction || (item.chapter ? "Från kapitlet "+item.chapter : "");
    if(rule && !input.readOnly) input.dataset.manual=item.fallback_group || input.value;
    if(rule || input.readOnly) {
      input.value=rule?.group || input.dataset.manual;
      if(input.value!==source.kursgrupp) {
        field.classList.remove("unchanged");
        field.hidden=false;
      }
    }
    input.readOnly=!!rule;
    field.querySelectorAll("button.copy").forEach(b=>b.disabled=!!rule);
  }
  promote.onchange=()=>{dirty=true;showPrimary();syncGroup();};
  function showCombination() {
    const code=inputs.get("canonical_kurskod");
    if(!code) return;
    showPrimary();
    const parts=splitCodes(code.value);
    const combined=parts.length>1;
    const separate=combined && !sameCodes(target.value,parts);
    combinationHint.hidden=!combined;
    matchHint.hidden=separate;
    target.hidden=separate;
    syncGroup();
    table.classList.toggle("single",separate || !target.value);
    table.classList.toggle("separate",separate);
    table.querySelector(".headings span:last-child").textContent="Sparas vid godkännande";
    if(!combined) return;
    const names=parts.map(part=>choices.get(part) || part);
    combinationHint.textContent=!validCodes(parts)
      ? "Ange olika kurskoder på båda sidor om |."
      : "Kombinerad kursplan för "+names.join(" + ")+". De enskilda kursplanerna behålls.";
    const existing=catalog.find(c=>sameCodes(keyOf(c),parts));
    if(separate && existing) combinationHint.append(" ",button("Jämför med befintlig kombination",()=>{
      try {readInputs();} catch(e) { $("message").textContent=e.message; return; }
      target.value=target.dataset.last=keyOf(existing);
      dirty=true;
      draw();
    }));
  }
  const allFields=el("input");
  allFields.type="checkbox";
  const toggle=el("label");
  toggle.append(allFields," Visa även oförändrade fält");
  allFields.onchange=()=>{
    for(const field of table.querySelectorAll(".unchanged")) field.hidden=!allFields.checked;
  };
  function syncYear() {
    const year=inputs.get("ar"), date=inputs.get("startdatum")?.value;
    if(!year) return;
    year.readOnly=/^\d{4}-\d{2}-\d{2}$/.test(date);
    if(year.readOnly) year.value=date.slice(0,4);
  }
  function showParts() {
    const editor=inputs.get("delar");
    if(!editor) return;
    const parts=editor.read();
    schedule.replaceChildren();
    if(parts.length) {
      const list=el("ol");
      for(const part of parts) list.append(el("li",[part.benamning,part.dagar && part.dagar+" dagar",
        [part.startdatum,part.slutdatum].filter(Boolean).join(" – ")||part.datum_raw,
        part.vecka && "v. "+part.vecka].filter(Boolean).join(" · ")));
      schedule.append(el("strong",parts.length===1?"1 kursdel":parts.length+" kursdelar"),list);
    }
    for(const key of ["startdatum","slutdatum"]) {
      const input=inputs.get(key);
      if(!input) continue;
      const dates=parts.filter(p=>!(p.dagar && !p.startdatum && !p.slutdatum && !p.vecka &&
        /distans|självstudier/i.test(p.benamning))).map(p=>p[key]);
      const derived=input.readOnly;
      input.readOnly=dates.length>0 && dates.every(d=>/^\d{4}-\d{2}-\d{2}$/.test(d));
      const field=input.closest(".field");
      field.querySelectorAll("button.copy").forEach(button=>button.disabled=input.readOnly);
      field.querySelector(".derivedDate").hidden=!input.readOnly;
      if(input.readOnly) input.value=dates.sort().at(key==="startdatum"?0:-1);
      else if(derived) input.value="";
    }
    syncYear();
  }
  function draw() {
    keep.hidden=item.kind!=="courses" || !target.value;
    table.replaceChildren();
    inputs.clear();
    const old=catalog.find(c=>keyOf(c)===target.value);
    table.classList.toggle("single",!old);
    if(old) {
      table.append(toggle,el("p",item.part_match?"Kontrollera kursdelarna. Det gröna fältet visar vad som sparas.":"Det gröna fältet visar vad som sparas. Utgångspunkten är "+state.current.name+
        (item.kind==="courses"?". Saknas en uppgift i kursplanen behålls det tidigare värdet.":". Det valda tillfället uppdateras."),"resultInfo"));
      if(item.kind==="courses") {
        promote.checked=item.decision ? !!item.decision.promote : !old.alternativa_kurskoder.includes(row.canonical_kurskod);
      }
    }
    const heading=el("div",undefined,"field headings");
    heading.append(el("span","Markera fält"),el("span",old?"Granskad post":""),
                   el("span","Sparas vid godkännande"));
    table.append(heading);
    for(const [key,currentValue] of reviewFields(row)) {
      if(hidden.includes(key) || (item.kind==="sessions" && key==="canonical_kurskod")) continue;
      const retain=old && item.kind==="courses" && state.syllabusFields?.includes(key) &&
        !missing(old[key]) && missing(source[key]);
      const value=retain && !cleared.has(key) && missing(currentValue)?old[key]:currentValue;
      const field=el("div",undefined,"field");
      const changed=old && format(old[key])!==format(source[key]);
      const previousChange=Object.hasOwn(prior?.changes || {},key);
      if(old && !previousChange && !(grouping && key==="delar") && !changed && format(old[key])===format(value) && !marks.has(key) && !conflicts(item).includes(key) && !["canonical_kurskod","canonical_kurskoder","raw_kurskod"].includes(key)) {
        field.classList.add("unchanged");
        field.hidden=!allFields.checked;
      }
      const marker=button(title(key),()=>{
        if(marks.has(key)) marks.delete(key); else marks.add(key);
        mark();
        dirty=true;
      });
      const mark=()=>{
        marker.setAttribute("aria-pressed",String(marks.has(key)));
        field.classList.toggle("uncertain",marks.has(key));
      };
      mark();
      const label=el("div");
      label.append(marker);
      if(key==="startdatum" || key==="slutdatum") {
        label.append(el("small","Beräknas från Kursdelar","derivedDate"));
      }
      if(key==="ar") label.append(el("small","Följer startdatum när det finns."));
      if(key==="kursgrupp") label.append(el("small",item.group_rule || item.group_correction || (item.chapter ? "Från kapitlet "+item.chapter : ""),"groupHint"));
      if(old && key==="alternativa_kurskoder") label.append(el("small","Tidigare alias behålls."));
      if(conflicts(item).includes(key)) {
        field.classList.add("disputed");
        label.append(el("strong","Motsägelse","tag"));
      }
      if(old && item.kind==="courses" && state.syllabusFields?.includes(key) && !missing(old[key])) {
        const files=state.catalog.retained?.[target.value]?.[key] || old.kallor;
        if(missing(source[key])) {
          const keep=el("div",undefined,"retain");
          keep.append(el("small","Saknas i senaste PDF. Tidigare källa · "+(files.join(", ") || "data/courses.json")));
          const remove=el("input");
          remove.type="checkbox";
          remove.checked=cleared.has(key);
          remove.onchange=()=>{
            if(remove.checked) cleared.add(key); else cleared.delete(key);
            const input=inputs.get(key);
            input.restore(remove.checked ? source[key] : old[key]);
            input.inert=remove.checked;
            dirty=true;
          };
          const option=el("label");
          option.append(remove," Ta bort befintligt värde");
          keep.append(option);
          label.append(keep);
        } else if(state.catalog.retained?.[target.value]?.[key]) {
          label.append(el("small","Tidigare uppgift från "+files.join(", ")));
        }
      }
      if(item.flags[key]) label.append(el("small",item.flags[key]));
      function previousComparison(display,restore) {
        if(!previousChange) return;
        const previous=prior.changes[key];
        const compare=el("div",undefined,"reviewDiff");
        const before=el("div",undefined,"version"), after=el("div",undefined,"version");
        const left=el("div",undefined,"diff-old"), right=el("div",undefined,"diff-new");
        compareWords(left,right,display(previous)||"—",display(source[key])||"—");
        before.append(el("small","Förra granskningen av samma PDF"),left);
        after.append(el("small","Ny inläsning"),right);
        if(restore) {
          const pick=value=>{
            if(retain) {
              const remove=label.querySelector(".retain input");
              remove.checked=missing(value);
              remove.dispatchEvent(new Event("change"));
            }
            restore(structuredClone(value));
            dirty=true;
            confirmed.checked=false;
          };
          before.append(button("Använd granskat värde",()=>pick(previous),"copy"));
          if(!retain) after.append(button("Använd ny inläsning",()=>pick(source[key]),"copy"));
        }
        compare.append(before,after);
        field.append(compare);
      }
      function present(editor,display,restore) {
        inputs.set(key,editor);
        editor.restore=restore;
        editor.retained=!!retain;
        editor.inert=retain && cleared.has(key);
        if(!changed || ["canonical_kurskod","alternativa_kurskoder","review_note"].includes(key)) {
          field.append(label,el("div",old?display(old[key]) || "—":"","before"),editor);
          previousComparison(display,restore);
          table.append(field);
          return;
        }
        field.classList.add("comparison");
        const earlier=el("div",undefined,"diff-old");
        const newer=el("div",undefined,"diff-new");
        compareWords(earlier,newer,display(old[key]) || "—",display(source[key]) || "—");
        const pick=v=>{
          if(retain) {
            cleared.delete(key);
            label.querySelector("input").checked=false;
            editor.inert=false;
          }
          restore(v);
          dirty=true;
          confirmed.checked=false;
        };
        const left=el("div",undefined,"version");
        left.append(el("small","Tidigare granskat"),earlier,button("Använd tidigare",()=>pick(old[key]),"copy"));
        const right=el("div",undefined,"version");
        right.append(el("small","Senaste PDF"),newer);
        if(!retain) right.append(button("Använd senaste",()=>pick(source[key]),"copy"));
        const final=el("div",undefined,"resultField");
        const resultLabel=el("strong","Sparas vid godkännande");
        if(retain) {
          const remove=label.querySelector("input");
          const describe=()=>{resultLabel.textContent=remove.checked?"Tas bort vid godkännande":"Sparas vid godkännande";};
          remove.addEventListener("change",describe);
          left.addEventListener("click",describe);
          describe();
        }
        final.append(resultLabel,editor);
        const merge=item.advice?.target===target.value && item.advice?.merges?.[key];
        if(merge && !conflicts(item).includes(key)) {
          const suggestion=el("details");
          suggestion.append(el("summary","AI-förslag · sammanfoga"),el("p",merge),
            button("Använd förslag",()=>pick(merge),"copy"));
          final.append(suggestion);
        }
        field.append(label,left,right,final);
        previousComparison(display,restore);
        table.append(field);
      }
      if(key==="raw_kurskod") {
        label.append(el("small","Från PDF-filen. Ändra kopplingen under Kopplade kurskoder."));
        const printed=el("textarea");
        printed.readOnly=true;
        printed.setAttribute("aria-label",title(key));
        printed.value=source[key] || "";
        printed.rows=Math.max(1,printed.value.split("\n").length);
        printed.placeholder="Ingen kod angiven i källan";
        field.append(label,el("div",old?old[key] || "—":"","before"),printed);
        previousComparison(format);
        table.append(field);
        continue;
      }
      if(key==="canonical_kurskoder") {
        const editor=sessionLinkEditor(row,choices,item.audience);
        if(!item.alias_pairs && item.advice?.course_codes?.length) editor.append(button("Använd AI-förslag · "+item.advice.course_codes.join(" | "),()=>{
          editor.reset({canonical_kurskoder:item.advice.course_codes.flatMap(splitCodes)});dirty=true;
        }));
        const raw=(source.raw_kurskod||"").replace(/\\[rn]|\s/gi,"").toUpperCase();
        if(item.alias_pairs) {
          const option=el("label");
          option.append(alias," Spara föreslagna alias vid godkännande");
          const pairs=el("div",undefined,"requirement");
          pairs.append(option);
          for(const [code,target] of Object.entries(item.alias_pairs)) {
            pairs.append(el("small",code+" → "+referenceLabel({kurskod:target},choices)));
          }
          editor.append(pairs);
          editor.addEventListener("input",event=>{
            if(event.target!==alias) alias.checked=false;
          });
        } else if(/^[\p{L}\d]{12}$/u.test(raw) && /\d/.test(raw) && !choices.has(raw)) {
          const option=el("label");
          option.append(alias," Spara "+raw+" som alias för den valda kursen");
          editor.append(option);
        }
        present(editor,codes=>codes.map(kurskod=>referenceLabel({kurskod},choices)).join("\n"),
          codes=>editor.reset({canonical_kurskoder:codes}));
        continue;
      }
      if(["ger_behorighet_till","forkunskapskrav_strukturerad"].includes(key)) {
        const editor=referenceEditor(value,choices);
        present(editor,v=>referenceSummary(v,choices),editor.reset);
        continue;
      }
      if(key==="delar") {
        const editor=partsEditor(value);
        editor.addEventListener("input",()=>{dirty=true;showParts();});
        present(editor,partsSummary,editor.reset);
        continue;
      }
      const simpleList=Array.isArray(value);
      const display=v=>simpleList?v.join("\n"):format(v);

      const editor=el(typeof value==="boolean"?"select":"textarea");
      if(typeof value==="boolean") {
        editor.add(new Option("Ja","true"));
        editor.add(new Option("Nej","false"));
      }
      if(simpleList) {
        editor.dataset.list="true";
        editor.placeholder="En post per rad";
      }
      editor.setAttribute("aria-label",title(key));
      editor.value=display(value);
      const resize=()=>{editor.rows=Math.min(10,editor.value.split("\n").reduce((n,s)=>n+Math.max(1,Math.ceil(s.length/42)),0));};
      resize();
      editor.oninput=()=>{dirty=true;resize();};
      if(key==="startdatum") editor.addEventListener("input",syncYear);
      if(key==="kursbenamning") editor.addEventListener("input",syncGroup);
      if(key==="canonical_kurskod") {
        label.append(el("small","Kombinerad kurs: KOD1 | KOD2"));
        editor.addEventListener("input",()=>{
          showCombination();
          if(editor.value.includes("|") && editor.value!==source[key]) {
            marks.delete(key);
            mark();
          }
        });
        if(rawCodes.length>1) label.append(button("Kombinera källkoder",()=>{
          editor.value=rawCodes.join(" | ");
          editor.dispatchEvent(new Event("input"));
          editor.focus();
        },"copy"),el("small",rawCodes.join(" | ")));
      }
      present(editor,display,v=>{
        editor.value=display(v);
        editor.dispatchEvent(new Event("input",{bubbles:true}));
      });
      if(old && key==="canonical_kurskod") table.append(promotion);
    }
    showParts();
    showCombination();
  }
  target.onchange=()=>{
    if(!confirmLeave()) { target.value=target.dataset.last; return; }
    picker?.update();
    confirmed.checked=false;
    cleared.clear();
    target.dataset.last=target.value;
    dirty=true;draw();
  };
  target.dataset.last=target.value;
  draw();
  panel.append(table);
  if(grouping || conflicts(item).length) {
    const acknowledgement=el("label",undefined,"conflict confirmConflict");
    acknowledgement.append(confirmed,grouping?" Jag har kontrollerat datumen och vill spara delarna som ett kurstillfälle.":
      " Jag har granskat motsägelserna och valt vilka uppgifter som ska sparas.");
    panel.append(acknowledgement);
    table.addEventListener("input",()=>{confirmed.checked=false;});
    table.addEventListener("click",event=>{if(event.target.closest("button")) confirmed.checked=false;});
  }
  function readInputs() {
    for(const [key,input] of inputs) {
      if(input.read) {
        row[key]=input.read();
        if(key==="canonical_kurskoder") delete row.olosta_kurskoder;
        continue;
      }
      if(!input.dataset.list && input.value===format(row[key])) continue;
      const value=input.value.trim();
      const type=typeof source[key];
      try {
        if(input.dataset.list) row[key]=value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
        else if(source[key]===null || type==="string") row[key]=value || null;
        else row[key]=JSON.parse(value);
      } catch {
        input.focus();
        throw new Error("Kontrollera formatet för "+title(key));
      }
    }
  }
  function save(action) {
    try {
      if(action!=="reject") readInputs();
      const selectedTarget=target.hidden?"":target.value;
      if(action!=="reject") {
        const code=item.kind==="courses"?row.canonical_kurskod:row.canonical_kurskoder.join("|");
        if(code?.includes("|")) {
          if(item.kind==="courses" && !state.combinedCourses) throw new Error("Starta om granskningsservern och ladda om sidan för att använda kombinerade kurser.");
          const parts=splitCodes(code);
          if(!validCodes(parts)) throw new Error("Ange olika kurskoder på båda sidor om |.");
          if(item.kind==="courses") row.canonical_kurskod=parts.join(" | ");
          else row.canonical_kurskoder=parts;
        }
      }
      if(action==="accept") {
        if((grouping || conflicts(item).length) && !confirmed.checked) {
          confirmed.focus();
          throw new Error(grouping?"Bekräfta kursdelarna och datumen.":"Bekräfta att du har granskat motsägelserna.");
        }
        for(const [key,input] of inputs) {
          if(selectedTarget && input.retained && missing(row[key]) && !cleared.has(key)) {
            throw new Error(title(key)+" är tomt. Välj Ta bort befintligt värde eller Använd tidigare.");
          }
        }
        if(item.kind==="courses" && selectedTarget && (item.flags.canonical_kurskod || item.flags.kursbenamning)) {
          const previous=catalog.find(c=>keyOf(c)===selectedTarget);
          if(!confirm("Ersätt kursplanen för "+previous.kursbenamning+" ("+selectedTarget+") med "+row.kursbenamning+"? Kontrollera att nivå och kursdel stämmer.")) return;
        }
        if(!marks.size && row.review_note===source.review_note) row.review_note=null;
        row.needs_human_review=!!(marks.size || row.review_note);
      }
      const deleted=selectedTarget?[...cleared].filter(key=>missing(row[key])):[];
      const useCode=item.kind==="courses" && !!selectedTarget && !promotion.hidden && promote.checked;
      request("save",{id:item.id,groupParts:!!item.group_ids,decision:{action,row,target:selectedTarget,marks:[...marks],cleared:deleted,alias:alias.checked,confirmed:confirmed.checked,promote:useCode}});
    } catch(e) { $("message").textContent=e.message; }
  }
  const actions=el("div",undefined,"actions");
  if(item.group_ids) actions.append(button("Avbryt",()=>{if(confirmLeave()) renderItems();}));
  else actions.append(button("Avvisa",()=>save("reject")),keep,button("Spara till senare",()=>save("later")));
  actions.append(button(grouping?"Godkänn sammanslagning":"Godkänn",()=>save("accept"),"primary"));
  panel.append(actions);
}
$("choose").onclick=()=>$("upload").click();
$("upload").onchange=()=>{
  const file=$("upload").files[0];
  if(file) request("upload",file);
  $("upload").value="";
};
$("close").onclick=()=>{if(confirm("Stäng utkastet och kasta ändringarna sedan senaste slutförandet?")) request("close");};
$("togglePDF").onclick=()=>{
  const hide=$("workspace").classList.toggle("no-pdf");
  $("togglePDF").textContent=hide?"Visa PDF":"Dölj PDF";
};
for(const id of ["search","filter"]) {
  $(id).oninput=()=>{if(state?.package && confirmLeave()) renderItems();};
}
// A correction in the preview changes the revision required for the next upload.
if ("BroadcastChannel" in window) {
  const updates = new BroadcastChannel("catalog-review");
  updates.onmessage = event => {
    if(event.data==="corrected" && state && !state.current && !dirty) request();
  };
}
request();
