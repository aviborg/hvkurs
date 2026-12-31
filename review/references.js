// Render a single course picker for each prerequisite or progression target.
function courseChoices() {
  const choices = new Map();
  for (const course of state.catalog.courses) choices.set(course.canonical_kurskod, course.kursbenamning);
  for (const item of state.package.items) {
    if (item.kind !== "courses" || ["reject","keep"].includes(item.decision?.action)) continue;
    const c = item.decision?.row || item.candidate;
    const promote = item.decision?.action==="accept" && item.decision.promote;
    if(promote) choices.delete(item.decision.target);
    const code = promote ? c.canonical_kurskod : item.decision?.target || c.canonical_kurskod;
    if (code && !choices.has(code)) choices.set(code, c.kursbenamning);
  }
  return choices;
}

function referenceLabel(ref, choices) {
  const code = ref.kurskod || ref.canonical_kurskod;
  const name = ref.kursbenamning || choices.get(code);
  return [name, code].filter(Boolean).join(" · ");
}

function sessionCodes(row) {
  return [...row.canonical_kurskoder,...(row.olosta_kurskoder || [])];
}

function sessionLinkEditor(row, choices, audience) {
  const box=el("div",undefined,"references session-links");
  const labels=new Map();
  const names=new Map();
  const aliases=new Map();
  for(const [code,name] of choices) {
    labels.set(referenceLabel({kurskod:code},choices),code);
    const key=name.toLowerCase();
    names.set(key,names.has(key)?null:code);
  }
  for(const c of state.catalog.courses) {
    for(const alias of c.alternativa_kurskoder) aliases.set(alias,c.canonical_kurskod);
  }
  const combined=new Map([...choices.keys()].filter(k=>k.includes("|")).map(k=>[splitCodes(k).sort().join("|"),k]));
  const parsed=text=>{
    const value=text.trim();
    if(!value) return [];
    const key=labels.get(value) || names.get(value.toLowerCase()) || value.split(" · ").at(-1);
    return splitCodes(key).map(c=>aliases.get(c) || c);
  };
  const lines=el("div",undefined,"references");
  const note=el("small");
  note.setAttribute("role","status");
  const values=()=>[...lines.querySelectorAll("input")].flatMap(input=>parsed(input.value));
  function describe() {
    const codes=values();
    const combinedCode=combined.get([...codes].sort().join("|"));
    const waiting=codes.filter(code=>!choices.has(code));
    note.classList.toggle("waiting",!!waiting.length && !combinedCode);
    if(!validCodes(codes)) note.textContent="Ange olika kurskoder på båda sidor om |.";
    else if(audience && codes.length===1 && waiting[0]===audience.code)
      note.textContent="Ny kurs för målgruppen · "+row.malgrupp+". Skapas när granskningen slutförs.";
    else if(combinedCode) note.textContent="Kombinerad kurs · "+choices.get(combinedCode);
    else if(codes.length===1 && /^[A-ZÅÄÖ]{3}[A-ZÅÄÖ0-9]{8,9}$/.test(waiting[0]||"") && /\d/.test(waiting[0]))
      note.textContent="Ny kurs utan kursplan · "+waiting[0]+". Skapas när granskningen slutförs om kursnamnet inte redan finns.";
    else if(waiting.length) note.textContent="Väntar på kursplan · "+waiting.join(", ")+". Koden kontrolleras igen efter nästa import.";
    else note.textContent=codes.length?codes.map(c=>choices.get(c)).join(" + "):"Ingen kursplan vald.";
  }
  function add(code="") {
    const line=el("div",undefined,"picker");
    const input=el("input");
    input.setAttribute("aria-label","Kopplade kurskoder");
    input.setAttribute("list","course-options");
    input.autocomplete="off";
    input.placeholder="Sök på kursnamn eller skriv kurskod";
    input.value=code?referenceLabel({kurskod:code},choices):"";
    input.oninput=()=>{dirty=true;describe();};
    input.onpaste=event=>{
      const text=event.clipboardData.getData("text");
      if(!/[\r\n]/.test(text)) return;
      event.preventDefault();
      input.value=text.trim().split(/\r?\n/).join(" | ");
      input.dispatchEvent(new Event("input"));
    };
    line.append(input,button("Ta bort",()=>{
      line.remove();
      if(!lines.children.length) add();
      dirty=true;
      describe();
    }));
    lines.append(line);
    return input;
  }
  box.append(lines,button("+ Lägg till kurs",()=>add().focus()),note);
  box.reset=source=>{
    lines.replaceChildren();
    const codes=sessionCodes(source);
    const group=combined.get([...codes].sort().join("|"));
    if(group) add(group);
    else if(codes.length) codes.forEach(code=>add(code));
    else add();
    describe();
  };
  box.read=()=>{
    const codes=values();
    if(!validCodes(codes)) throw new Error("Ange varje kurskod en gång och undvik tomma koder.");
    return codes;
  };
  box.reset(row);
  return box;
}

function partsSummary(parts) {
  return parts.map((p,i)=>[p.benamning||"Del "+(i+1),p.dagar && p.dagar+" dagar",p.vecka && "v. "+p.vecka,
    [p.startdatum,p.slutdatum].filter(Boolean).join(" – "),p.datum_raw].filter(Boolean).join(" · ")).join("\n");
}

function partsEditor(parts) {
  const box=el("div",undefined,"references");
  const rows=el("div",undefined,"references");
  const changed=()=>box.dispatchEvent(new Event("input",{bubbles:true}));
  function add(part={}) {
    const line=el("fieldset",undefined,"requirement part");
    const legend=el("legend","Kursdel");
    line.append(legend);
    for(const key of ["benamning","dagar","vecka","startdatum","slutdatum","datum_raw"]) {
      const label=el("label",title(key));
      const input=el("input");
      input.name=key;
      input.value=part[key]||"";
      if(key==="dagar") {input.type="number";input.min=1;input.step=1;}
      if(key==="startdatum" || key==="slutdatum") {
        input.type="date";
        if(part[key] && !input.value) {
          input.type="text";
          input.value=part[key];
        }
      }
      label.append(input);
      line.append(label);
    }
    line.append(button("Ta bort kursdel",()=>{line.remove();changed();}));
    rows.append(line);
    return line.querySelector("input");
  }
  box.append(rows,button("+ Lägg till kursdel",()=>{add().focus();changed();}));
  box.read=()=>Array.from(rows.children,line=>Object.fromEntries(
    Array.from(line.querySelectorAll("input"),input=>[input.name,
      input.type==="number" && input.value ? input.valueAsNumber : input.value.trim()||null])
  )).filter(part=>Object.values(part).some(Boolean));
  function load(values) {
    rows.replaceChildren();
    values.forEach(add);
  }
  box.reset=values=>{load(values);changed();};
  load(parts);
  return box;
}

function referenceSummary(value, choices) {
  if (Array.isArray(value)) {
    return value.map(ref => [referenceLabel(ref, choices), ref.villkor].filter(Boolean).join(" — ")).join("\n");
  }
  return [
    ...value.kurser.map(g => g.alternativ.map(r => referenceLabel(r, choices)).join(g.typ === "OR" ? " eller " : " och ")),
    ...value.ovriga_krav, value.raw_text
  ].filter(Boolean).join("\n");
}

function referenceEditor(initial, choices) {
  const box = el("div", undefined, "references");
  const targets = Array.isArray(initial);
  const codes = new Map([...choices].map(([kurskod]) => [referenceLabel({kurskod}, choices), kurskod]));
  let draft;
  const changed = () => { dirty = true; };
  function editList(list, index, change) {
    list.splice(index, 1);
    change?.();
    changed();
    draw();
  }
  function picker(list, index, onRemove) {
    const ref = list[index];
    const line = el("div", undefined, "picker");
    const input = el("input");
    input.setAttribute("list", "course-options");
    input.setAttribute("aria-label", targets ? "Fortsättningskurs" : "Förkunskapskurs");
    input.placeholder = "Sök kod eller skriv kursnamn";
    input.value = referenceLabel(ref, choices);
    input.oninput = () => {
      const text = input.value.trim();
      const suffix = text.split(" · ").at(-1).toUpperCase();
      const code = codes.get(text) || (choices.has(suffix) && suffix);
      delete ref.kurskod;
      delete ref.canonical_kurskod;
      delete ref.kursbenamning;
      if (code) ref.kurskod = code;
      else ref.kursbenamning = text;
      changed();
    };
    const remove = button("Ta bort", () => editList(list, index, onRemove));
    line.append(input, remove);
    if (targets) {
      const condition = el("input");
      condition.placeholder = "Villkor (valfritt)";
      condition.setAttribute("aria-label", "Villkor");
      condition.value = ref.villkor || "";
      condition.oninput = () => { ref.villkor = condition.value.trim() || null; changed(); };
      line.append(condition);
    }
    return line;
  }
  function draw() {
    box.replaceChildren();
    if (targets) {
      box.append(el("small", "Webbplatsen visar länkar utifrån nästa kurs förkunskapskrav. Här kan du ange villkor för länkarna."));
      draft.forEach((ref, i) => box.append(picker(draft, i)));
      box.append(button("+ Fortsättningskurs", () => {
        draft.push({kursbenamning:"", villkor:null});
        changed();
        draw();
      }));
      return;
    }
    draft.kurser.forEach((group, i) => {
      const section = el("div", undefined, "requirement");
      const mode = el("select");
      mode.setAttribute("aria-label", "Kravgrupp " + (i + 1));
      mode.add(new Option("Alla krävs (och)", "AND"));
      mode.add(new Option("Minst en krävs (eller)", "OR"));
      mode.value = group.typ;
      mode.onchange = () => { group.typ = mode.value; changed(); };
      section.append(mode);
      group.alternativ.forEach((ref, index) => section.append(picker(group.alternativ, index, () => {
        if (!group.alternativ.length) draft.kurser.splice(i, 1);
      })));
      section.append(button("+ Kurs i gruppen", () => {
        group.alternativ.push({kursbenamning:""});
        changed();
        draw();
      }));
      box.append(section);
    });
    box.append(button("+ Ny kravgrupp", () => {
      draft.kurser.push({typ:"AND",alternativ:[{kursbenamning:""}]});
      changed();
      draw();
    }));
    for (const key of ["ovriga_krav","raw_text"]) {
      const label = el("label", key === "raw_text" ? "Källtext" : "Övriga krav, ett per rad");
      const input = el("textarea");
      input.value = key === "raw_text" ? draft.raw_text || "" : draft.ovriga_krav.join("\n");
      input.rows = Math.max(2, input.value.split("\n").length);
      input.oninput = () => {
        draft[key] = key === "raw_text" ? input.value.trim() || null : input.value.split("\n").map(v => v.trim()).filter(Boolean);
        changed();
      };
      label.append(input);
      box.append(label);
    }
  }
  box.reset = value => { draft = structuredClone(value); draw(); };
  box.read = () => {
    const all = targets ? draft : draft.kurser.flatMap(g => g.alternativ);
    if (all.some(ref => !(ref.kurskod || ref.canonical_kurskod || ref.kursbenamning))) {
      throw new Error("Välj en kurs, skriv ett namn eller ta bort den tomma raden.");
    }
    return draft;
  };
  box.reset(initial);
  return box;
}
