// Loaded only by the local review server. SQLite corrections require preview and confirmation.
window.catalogReview = (() => {
  let state, dialog, overview, error, busy = false;
  const make = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  function button(label, fn, cls = "") {
    const b = make("button", label, "mark-button " + cls);
    b.type = "button";
    b.onclick = fn;
    return b;
  }
  const openMarks = (target) => state.marks.filter(m => !m.resolved && (!target || target === m.target));
  function paint(b) {
    const target = b.dataset.mark;
    const count = state ? openMarks(target).length : 0;
    b.disabled = !state?.targets[target];
    b.parentNode?.querySelector(".direct-edit")?.toggleAttribute("hidden", !state?.canEdit || b.disabled);
    b.classList.toggle("marked", count > 0);
    b.textContent = count ? count === 1 ? "1 felmarkering" : count + " felmarkeringar" : "Markera fel";
  }
  function attach(parent, kind, key) {
    const b = button("", () => {
      const target = b.dataset.mark;
      if (openMarks(target).length) list(target);
      else edit(target);
    });
    b.dataset.mark = kind + ":" + key;
    const actions = make("div",null,"mark-actions");
    const direct = button("Redigera uppgift",()=>correction(b.dataset.mark),"direct-edit");
    direct.hidden = true;
    actions.append(b,direct);
    parent.append(actions);
    paint(b);
  }
  function refresh() {
    document.querySelectorAll("[data-mark]").forEach(paint);
    overview.textContent = "Felmarkeringar (" + openMarks().length + ")";
    overview.disabled = false;
    error.textContent = "";
  }
  async function request(payload) {
    const response = await fetch("./marks", payload ? {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...payload, revision: state.revision}),
    } : {});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Markeringarna kunde inte läsas.");
    if (payload?.action.startsWith("edit-")) return result;
    state = result;
    refresh();
  }
  function show(title) {
    const head = make("div", null, "mark-row");
    const h = make("h2", title);
    h.id = "marks-heading";
    head.append(h, button("Stäng", () => dialog.close()));
    dialog.replaceChildren(head);
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
  }
  async function save(payload, done) {
    if (busy) return;
    busy = true;
    dialog.inert = true;
    try {
      const result = await request(payload);
      done(result);
    } catch (e) {
      dialog.querySelector(".loading")?.remove();
      dialog.querySelector("[role=alert]")?.remove();
      const p = make("p", e.message, "mark-error");
      p.setAttribute("role", "alert");
      dialog.append(p);
    } finally {
      dialog.inert = false;
      busy = false;
    }
  }
  function correction(target, mark, back) {
    const ref = {target,id:mark?.id};
    show("Rätta uppgift");
    dialog.append(make("p","Läser uppgifter …","meta loading"));
    save({action:"edit-form",...ref},spec=>drawCorrection(ref,spec,mark,back));
  }
  function drawCorrection(ref,spec,mark,back,previous) {
    const item = state.targets[ref.target];
    show("Rätta uppgift");
    dialog.append(make("strong",item.title),make("p",item.context,"meta"));
    if(mark) dialog.append(make("p",mark.comment,"mark-comment report"));
    if(spec.variants.length>1) dialog.append(make("p","Gemensam kurs · ändringen gäller "+spec.variants.join(" och "),"report"));
    const form = make("form"), section = make("select"), fields=make("div");
    const selector=make("label","Uppgift");
    for (const key of Object.keys(spec.sections)) section.add(new Option(key,key));
    section.value=previous?.section || spec.selected || section.value;
    section.disabled=!!spec.selected;
    selector.append(section);
    function render() {
      fields.replaceChildren();
      for(const field of spec.sections[section.value]){
        const label=make("label",field.label+(field.type==="lines"?" · en per rad":""));
        let input;
        if(field.type==="bool" || field.type==="group"){
          input=make("select");
          if(field.type==="bool"){
            input.add(new Option("Ja","true"));input.add(new Option("Nej","false"));
          } else for(const group of spec.groups)input.add(new Option(group,group));
        }else if(["date","number","integer","required"].includes(field.type)){
          input=make("input");
          input.type=field.type==="required"?"text":field.type==="date"?"date":"number";
          input.required=field.type==="required";
          if(input.type==="number"){input.min="0";input.step=field.type==="integer"?"1":"any";}
        }else{
          input=make("textarea");input.rows=4;
        }
        input.name=field.path;
        const old=Array.isArray(field.value)?field.value.join("\n"):String(field.value??"");
        input.value=old;
        input.dataset.original=old;
        if(previous?.section===section.value && previous.values[field.path]!==undefined){
          input.value=previous.values[field.path];
        }else if(field.type==="group" && mark){
          const proposed=spec.groups.find(g=>g.toLowerCase()===mark.comment.trim().toLowerCase());
          if(proposed)input.value=proposed;
        }
        label.append(input);
        fields.append(label);
        if(field.type==="group")fields.append(make("p","Nuvarande kursgrupp · "+old,"meta"));
      }
    }
    section.onchange=render;
    render();
    const toolbar=make("div",null,"mark-row");
    const submit=button("Förhandsgranska",null,"primary");
    submit.type="submit";
    toolbar.append(button("Avbryt",back||(()=>dialog.close())),submit);
    form.append(selector,fields,toolbar);
    form.onsubmit=e=>{
      e.preventDefault();
      const values={};
      for(const input of fields.querySelectorAll("[name]")){
        if(input.value!==input.dataset.original)values[input.name]=input.value;
      }
      const proposal={...ref,section:section.value,values};
      save({action:"edit-preview",...proposal},preview=>{
        show("Kontrollera rättelsen");
        dialog.append(make("strong",item.title));
        const display=value=>{
          if(value==null || value==="")return "Saknas";
          if(typeof value==="boolean")return value?"Ja":"Nej";
          if(Array.isArray(value))return value.map(display).join("\n")||"Saknas";
          if(typeof value==="object")return Object.entries(value).filter(([k,v])=>v!=null && k!=="raw_text")
            .map(([k,v])=>k.replaceAll("_"," ")+" · "+display(v)).join("\n")||"Saknas";
          return String(value);
        };
        for(const c of preview.changes){
          const pair=make("div",null,"change-pair");
          for(const [caption,value] of [["Nuvarande",c.before],["Sparas",c.after]]){
            const col=make("div");
            col.append(make("b",caption),make("p",display(value)));
            pair.append(col);
          }
          dialog.append(make("h3",c.label+" · "+c.key),pair);
        }
        dialog.append(make("p","En ny version sparas lokalt. Antal markeringar som stängs · "+preview.resolves,"meta"));
        const actions=make("div",null,"mark-row");
        actions.append(button("Ändra",()=>drawCorrection(ref,spec,mark,back,proposal)),
          button("Bekräfta och spara",()=>save({action:"edit-save",...proposal,token:preview.token,confirmed:true},result=>{
            if ("BroadcastChannel" in window) {
              const updates = new BroadcastChannel("catalog-review");
              updates.postMessage("corrected");
              updates.close();
            }
            if(result.warning)window.alert(result.warning);
            location.reload();
          }),"primary"));
        dialog.append(actions);
      });
    };
    dialog.append(form);
  }
  function edit(target, mark, back) {
    const item = state.targets[target];
    show(mark ? "Redigera felmarkering" : "Markera fel");
    dialog.append(make("strong", item.title), make("p", item.context, "meta"));
    const form = make("form");
    const field = make("select");
    const comment = make("textarea");
    field.add(new Option("Välj fält", ""));
    for (const name of state.fields[item.kind]) field.add(new Option(name,name));
    field.required = true;
    field.value = mark?.field || "";
    comment.value = mark?.comment || "";
    comment.rows = 4;
    comment.maxLength = 2000;
    comment.required = true;
    comment.placeholder = "Beskriv felet och föreslå gärna en rättelse.";
    for (const [title,control] of [["Vad är fel?",field],["Kommentar",comment]]) {
      const label = make("label",title);
      label.append(control);
      form.append(label);
    }
    const actions = make("div",null,"mark-row");
    const submit = button("Spara markering",null,"primary");
    submit.type = "submit";
    actions.append(button("Avbryt",back || (() => dialog.close())),submit);
    form.append(make("p","Sparas lokalt för granskning. Katalogen ändras inte.","meta"),actions);
    form.onsubmit = event => {
      event.preventDefault();
      save({action:"save", target, id:mark?.id, field:field.value, comment:comment.value},
           back || (() => dialog.close()));
    };
    dialog.append(form);
    field.focus();
  }
  function list(target = null, resolved = false) {
    const item = target && state.targets[target];
    show(item ? item.title : "Felmarkeringar");
    if (item) dialog.append(make("p", item.context, "meta"));
    const toolbar = make("div",null,"mark-row");
    const again = () => list(target,resolved);
    toolbar.append(button(resolved ? "Visa öppna" : "Visa åtgärdade", () => list(target,!resolved)));
    if (item) toolbar.append(button("Markera fler fel",()=>edit(target,null,again),"primary"));
    dialog.append(toolbar);
    const marks = state.marks.filter(m => m.resolved===resolved && (!target || m.target===target));
    if (!marks.length) dialog.append(make("p",resolved ? "Inga åtgärdade markeringar." : "Inga öppna markeringar."));
    for (const mark of marks) {
      const box = make("section");
      const current = state.targets[mark.target];
      if (!item) {
        const name = make("strong",current?.title || mark.title);
        if (current?.kind==="courses") {
          const link = make("a");
          link.href = "#kurs/" + encodeURIComponent(current.key);
          link.onclick = () => dialog.close();
          link.append(name);
          box.append(link);
        } else box.append(name);
        box.append(make("p",current?.context || mark.context,"meta"));
        if (!current) box.append(make("p","Posten finns inte längre i förhandsvisningen.","meta"));
      }
      box.append(make("b",mark.field),make("p",mark.comment,"mark-comment"));
      const tools = make("div",null,"mark-row");
      if (current && !resolved) {
        if(state.canEdit)tools.append(button("Rätta uppgift",()=>correction(mark.target,mark,again),"primary"));
        tools.append(button("Redigera kommentar",()=>edit(mark.target,mark,again)));
      }
      tools.append(button(resolved ? "Öppna igen" : "Markera som åtgärdad", () =>
        save({action:resolved?"reopen":"resolve",id:mark.id},again)));
      box.append(tools);
      dialog.append(box);
    }
  }
  document.addEventListener("DOMContentLoaded",async () => {
    dialog = make("dialog",null,"marks-dialog");
    dialog.setAttribute("aria-labelledby","marks-heading");
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    document.body.append(dialog);
    const bar = make("div",null,"wrap mark-row marks-bar");
    overview = button("Felmarkeringar",()=>list());
    overview.disabled = true;
    error = make("span",null,"mark-error");
    error.setAttribute("role","alert");
    bar.append(make("span","Lokal förhandsvisning"),error,overview);
    document.querySelector(".masthead").after(bar);
    try {
      await request();
      if (new URLSearchParams(location.search).has("marks")) list();
    } catch (e) {
      error.textContent = e.message;
    }
    window.addEventListener("focus",async () => {
      if (!dialog.open && !busy) {
        try { await request(); } catch (e) { error.textContent = e.message; }
      }
    });
  });
  return {attach};
})();
