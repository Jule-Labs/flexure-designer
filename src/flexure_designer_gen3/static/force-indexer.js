"use strict";

const forceIndexer = (() => {
  const targets = {
    pitch_mm: ["Step from centre · mm", 2, .6, 6],
    effort_n: ["Push to leave centre · N", 8, .2, 200],
    depth_mm: ["Sheet thickness · mm", 3, .5, 30],
    hold_n: ["Min. return effort · N", 1, 0, 100],
    width_mm: ["Available width · mm",125,20,400],
    height_mm: ["Available height · mm",110,20,400],
    width_error_mm: ["Leaf width error · ± mm",0,0,.1],
    tolerance_mm: ["Step tolerance · ± mm",.1,.001,2],
    tolerance_n: ["Push tolerance · ± N",1.2,.001,100],
    min_leaf_mm: ["Thinnest leaf · mm",.25,.1,3],
    clearance_mm: ["Moving gap · mm",.5,.05,8],
    young_gpa: ["Elastic modulus · GPa",200,1,400],
    stress_mpa: ["Stress limit · MPa",600,1,3000],
  };
  const dims = {
    span_mm: ["Two leaf spans · mm",0,25,200], rise_mm: ["Rise · mm",0,.25,8],
    blade_t_mm: ["Leaf width · mm",0,.15,3], spacing_mm: ["Row spacing · mm",0,1,30],
    shuttle_mm: ["Shuttle width · mm",0,3,18], gap_mm: ["Frame gaps · mm",0,1,25],
    rail_mm: ["Moving rails · mm",0,2,25], frame_mm: ["Outer frame · mm",0,2,25],
    shoulder: ["Shoulder blend",0,0,1.5], camber: ["Crown / rise",0,0,.15],
  };
  const families = {wave:"S-curve",soft:"Gentle bend",arch:"High shoulder",wide:"Wider leaves",open:"Open frame"};
  const start = () => Object.fromEntries(Object.entries(targets).map(([id,f])=>[id,f[1]]));
  const n = (v,places=2) => Number.isFinite(v) ? Number(v.toFixed(places)).toString().replace("-","−") : "—";
  const make = (name, text="", cls="") => {
    const el = document.createElement(name);
    if (text) el.textContent=text;
    if (cls) el.className=cls;
    return el;
  };
  const svg = (parent,tag,attrs,text="") => {
    const el = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
    if (text) el.textContent=text;
    parent.append(el);
    return el;
  };
  let ui, query, brief=start(), geometry=null, family="wave", active=null, rows=[], busy=null;
  let touched=false, energy=false, measured=[], poseIndex=0, alternate=false, playing;
  let reportSource=null, plotLimit=0;
  function mount(panel) {
    panel.innerHTML=`
      <div class="fi-head">
        <h3>Three stops in one piece of sheet</h3>
        <p>Clamp the two outside edges. Push the orange pad up or down. The curved leaves store the energy to hold it in place. No separate spring or sliding guide.</p>
      </div>
      <div class="fd-layout fi-layout">
        <div class="fd-settings">
          <form id="fi-brief" class="fd-card">
            <h3>What should it feel like?</h3>
            <p class="fd-quiet">The step is one way from centre. Return effort is the push needed to leave an outer stop.</p>
            <div class="det-fields"></div>
            <details><summary>Material, tolerances &amp; cutting limits</summary>
              <p class="fd-quiet">The steel-like example uses 200 GPa and an illustrative 600 MPa limit. Set your own allowable stress. The modulus alone does not determine it.</p>
              <div class="det-fields"></div>
            </details>
            <div class="fd-actions">
              <button type="submit" class="fd-primary" id="fi-run">Compare five layouts</button>
              <button type="button" id="fi-reset">Original example</button>
              <button type="button" id="fi-wide">±15 µm example</button>
            </div>
            <p class="fd-quiet">Zero width error checks nominal dimensions. Enter the expected error in the finished width of each leaf to test both limits during selection.</p>
          </form>
          <form id="fi-edit" class="fd-card" hidden>
            <h3>Edit the selected layout</h3>
            <p class="fd-quiet">Keep the brief above. Change the dimensions below to check one design.</p>
            <div class="det-fields"></div>
            <label><input id="fi-closed" type="checkbox"> Tie the moving rails together</label>
            <details><summary>What changes the snap?</summary><p class="fd-quiet">Each leaf rises between its ends. Shoulder blend changes a straight slope (0) into an S-curve (1). The crown adds a small bow partway along the leaf. Removing it can let the leaf buckle in an unintended direction.</p></details>
            <button type="submit" id="fi-recheck">Check these dimensions</button>
          </form>
          <details class="fd-card fi-help">
            <summary>How the two cells work</summary>
            <p>The upper cell supports the blue frame. The lower cell carries the orange pad inside that frame. Moving down mainly switches the upper cell. Moving up mainly switches the lower one.</p>
            <p>At a resting point, the force crosses zero with a rising slope. Moving past a force peak can make the mechanism assist the drive. The model assumes a drive that can control position and brake.</p>
            <p>The first calculation treats the frame as rigid. The plate check bends the entire cut shape. The two directions can then behave differently.</p>
          </details>
        </div>
        <section class="fi-study">
          <div class="fi-progress"><p id="fi-status" role="status"></p><button id="fi-stop" type="button" hidden>Stop</button></div>
          <div id="fi-choices" hidden></div>
          <div id="fi-result" hidden>
            <div class="fd-card fi-view">
              <div class="fi-title"><h3 id="fi-title"></h3><span id="fi-stock"></span></div>
              <div class="fi-visual">
                <svg id="fi-plate" role="img" aria-label="One-piece indexer, cut frame and moving shuttles"></svg>
                <div class="fi-legend"><span>Fixed</span><span>Moving frame</span><span>Output</span></div>
              </div>
              <div class="fd-actions fi-controls">
                <button id="fi-up">Up</button><button id="fi-centre">Centre</button><button id="fi-down">Down</button>
                <button id="fi-play">Play motion</button>
              </div>
              <input id="fi-motion" type="range" min="0" step="1" aria-label="Move the pad along the beam solution">
              <output id="fi-readout"></output>
              <p class="fd-quiet">Beam motion at actual scale. Travel is positive down. The plate check below accounts for frame bending.</p>
              <details id="fi-other"><summary>Why can the centre look different?</summary>
                <p id="fi-extra"></p>
                <button id="fi-alternate">Show both cells switched</button>
              </details>
            </div>
            <div class="fd-card">
              <div class="fi-title"><h3>What the drive feels</h3><div class="fd-actions"><button id="fi-force">Force</button><button id="fi-energy">Energy</button></div></div>
              <svg id="fi-chart" role="img" viewBox="0 0 510 215"></svg>
              <div id="fi-key"></div><p class="fd-quiet" id="fi-caption"></p>
            </div>
            <div class="fd-card">
              <div class="fi-title"><h3>Check the actual outline</h3><button id="fi-verify">Run plate check</button></div>
              <p id="fi-basis" class="fd-quiet"></p>
              <div id="fi-metrics"></div>
              <div id="fi-evidence"></div>
              <p id="fi-job" role="status"></p>
              <button id="fi-cancel" hidden>Stop plate check</button>
              <details><summary>What still needs verification?</summary>
                <p>These are simulations of elastic, in-plane motion. Both outer vertical edges are fixed. The drive moves a circular patch on the orange pad vertically, with sideways motion free. Each direction starts at the unloaded centre. The beam model checks moving gaps. The plate calculation assumes no contact.</p>
                <p>Neither model establishes fatigue life, three-dimensional stability, dynamic capture, local corner strength or actual machining accuracy. The internal configuration with both cells switched has no independent plate check.</p>
              </details>
            </div>
            <section id="fi-sensitivity" class="fd-card">
              <h3>How sensitive is the cut?</h3>
              <p class="fd-quiet">Change the finished width of all eight leaves together. This quick beam check keeps the blank and stock fixed.</p>
              <div class="fd-actions"><label>Width error ± <input type="number" step="any" min=".001" max=".1" value=".015" id="fi-error"> mm</label><button id="fi-vary">Test both limits</button><button id="fi-apply">Compare with this error</button></div>
              <div id="fi-variations" aria-live="polite"></div>
            </section>
            <section class="fd-card">
              <h3>Review before machining</h3>
              <p class="fd-quiet" id="fi-pack-note"></p>
              <button id="fi-pack" type="button">Download workshop ZIP</button>
              <button id="fi-unverified" type="button" hidden>Download unverified outline</button>
              <p id="fi-download-status" role="status"></p>
            </section>
            <section id="fi-measured"></section>
          </div>
        </section>
      </div>`;
    query = name=>panel.querySelector("#fi-"+name);
    ui={panel,goal:query("brief"),edit:query("edit"),status:query("status"),result:query("result"),
       choices:query("choices"),plate:query("plate"),motion:query("motion"),chart:query("chart")};
    for (const [form,fields] of [[ui.goal,targets],[ui.edit,dims]]) {
      const blocks=form.querySelectorAll(".det-fields");
      Object.entries(fields).forEach(([key,[label, ,min,max]],i)=>{
        const input=make("input");
        Object.assign(input,{name:key,id:"fi-"+key,type:"number",min,max,step:"any",required:true});
        if(key==="width_error_mm") input.oninput=()=>input.setCustomValidity(
          input.valueAsNumber>0 && input.valueAsNumber<.001?"Use zero or at least 0.001 mm.":"");
        input.oninvalid=()=>{const d=input.closest("details");if(d)d.open=true;};
        const line=make("label",label);
        line.append(input);
        blocks[form===ui.goal && i>=7?1:0].append(line);
      });
      form.oninput = () => {
        stop();
        touched=true;
        const obj=form===ui.goal?brief:geometry;
        for (const key of Object.keys(form===ui.goal?targets:dims)) {
          const value=form.elements.namedItem(key).valueAsNumber;
          obj[key]=Number.isFinite(value)?value:null;
        }
        if (geometry) geometry.closed=query("closed").checked;
        resetEvidence();
        status(form===ui.goal?"The brief changed. Compare layouts again or recheck your current dimensions.":
          "Dimensions changed. Check them again before using the results.");
      };
    }
    ui.goal.onsubmit=e=>{e.preventDefault();run(Object.keys(families));};
    ui.edit.onsubmit=e=>{e.preventDefault();if(ui.goal.reportValidity()) run([family],true);};
    query("reset").onclick=()=>{restore();show();};
    query("wide").onclick=()=>{restore({brief:{width_error_mm:.015},family:"wide"});run(["wide"]);};
    query("apply").onclick=()=>{
      const error=query("error");
      if(!error.reportValidity()||!Number.isFinite(error.valueAsNumber)) return;
      brief.width_error_mm=error.valueAsNumber;
      run(Object.keys(families));
      ui.status.scrollIntoView({block:"center"});
    };
    query("cancel").onclick=query("stop").onclick=()=>{stop();status("Stopped. Completed results remain available.");};
    ui.motion.oninput=()=>{pause();setPosition(Number(ui.motion.value));};
    for (const [name,frac] of [["up",0],["centre",.5],["down",1]]) {
      query(name).onclick=()=>{pause();setPosition(Math.round(+ui.motion.max*frac));};
    }
    function scrub(event) {
      if(!active?.frames || !plotLimit) return;
      const point=new DOMPoint(event.clientX,event.clientY).matrixTransform(ui.chart.getScreenCTM().inverse());
      const travel=(point.x-266)*plotLimit/211;
      let nearest=0;
      active.frames.forEach(({point},i)=>{
        if(Math.abs(point[0]-travel)<Math.abs(active.frames[nearest].point[0]-travel)) nearest=i;
      });
      pause();
      setPosition(nearest);
    }
    ui.chart.onpointerdown=e=>{
      if(!e.isPrimary || e.button!==0) return;
      ui.chart.setPointerCapture(e.pointerId);
      scrub(e);
    };
    ui.chart.onpointermove=e=>{if(ui.chart.hasPointerCapture(e.pointerId)) scrub(e);};
    query("alternate").onclick=()=>{pause();setPosition(+ui.motion.max/2,!alternate);};
    query("play").onclick=play;
    query("force").onclick=()=>{energy=false;plot();};
    query("energy").onclick=()=>{energy=true;plot();};
    query("verify").onclick=verify;
    query("pack").onclick=()=>download("/pack","review","Open the workshop drawing and checklist first.");
    query("unverified").onclick=()=>download("/unverified","unverified","Read UNVERIFIED.txt first. The plate check has not verified this outline.");
    query("vary").onclick=vary;
    query("error").oninput=()=>{if(busy?.kind==="vary") stop();query("variations").replaceChildren();};
  }
  function pause() {
    cancelAnimationFrame(playing);
    playing=null;
    if (ui) query("play").textContent="Play motion";
  }
  function stop() {
    pause();
    const previous=busy;
    busy=null;
    previous?.controller.abort();
    if (!ui) return;
    if (previous?.kind==="verify" && !previous.done) query("job").textContent="Plate check stopped. No new result was applied.";
    query("stop").hidden=query("cancel").hidden=true;
    for (const id of ["run","recheck","vary","apply","verify"]) query(id).disabled=false;
    query("pack").disabled=!(active?.passed && active?.plate?.passed && !active?.plate?.provisional);
    query("unverified").disabled=!unverifiable(active);
    if(query("next")) query("next").disabled=false;
  }
  function startJob(kind) {
    stop();
    busy={controller:new AbortController(),kind};
    query("stop").hidden=false;
    query("cancel").hidden=kind!=="verify";
    for (const id of ["run","recheck","vary","apply","verify","pack","unverified"]) query(id).disabled=true;
    if(query("next")) query("next").disabled=true;
    return busy;
  }
  function resetEvidence() {
    active=null;
    reportSource=null;
    rows=[];
    ui.result.hidden=ui.choices.hidden=true;
    ui.choices.replaceChildren();
    query("measured").replaceChildren();
  }
  function status(text,state="") {
    ui.status.textContent=text;
    ui.status.dataset.state=state;
  }
  function fields() {
    ui.edit.hidden=!geometry;
    for(const [form,obj] of [[ui.goal,brief],[ui.edit,geometry]]) {
      if(!obj) continue;
      for(const [key,value] of Object.entries(obj)) {
        if (key==="closed") query("closed").checked=value;
        else {
          const field=form.elements.namedItem(key);
          field.value=value??"";
          if(key==="width_error_mm") field.oninput();
        }
      }
    }
  }
  function restore(saved) {
    stop();
    if (ui) resetEvidence();
    touched=Boolean(saved);
    family=Object.hasOwn(families,saved?.family)?saved.family:"wave";
    brief=start();
    geometry=null;
    for (const key of Object.keys(targets)) {
      const v=saved?.brief?.[key];
      if(Number.isFinite(v)||v===null) brief[key]=v;
    }
    const g=saved?.geometry;
    if (g && typeof g.closed==="boolean" && Object.keys(dims).every(k=>Number.isFinite(g[k])||g[k]===null)) {
      geometry={closed:g.closed};
      for (const k of Object.keys(dims)) geometry[k]=g[k];
    }
  }
  function capture() {return touched?structuredClone({brief,geometry,family}):null;}
  function show() {
    fields();
    if (active) return;
    if (!touched) run(["wave"]);
    else status(geometry?"Recheck these dimensions to refresh the plate and beam results.":"Compare the layouts to solve the current brief.");
  }
  function table(headers, lines) {
    const t=make("table","","fd-comparison");
    const tr=t.createTHead().insertRow();
    for (const h of headers) tr.append(make("th",h));
    const body=t.createTBody();
    for(const line of lines) {
      const row=body.insertRow();
      for(const v of line) {
        const cell=row.insertCell();
        if (v instanceof Node) cell.append(v);
        else cell.textContent=v;
      }
    }
    return t;
  }
  async function send(path,payload,job) {
    const response=await fetch("/api/builder/indexer"+path,{method:"POST",
      headers:{"Content-Type":"application/json"},signal:job.controller.signal,body:JSON.stringify(payload)});
    if(!response.ok) {
      const data=await response.json().catch(()=>({}));
      throw new Error(Array.isArray(data.detail)?data.detail[0].msg:data.detail||"The study could not run.");
    }
    return response;
  }
  const last = r=>r.plate?.levels?.at(-1);
  // Mirrors plate_missed in indexer_routes.py. A solved miss gets no outline at all.
  // A provisional (browser) pass gets none either: its next step is the desktop check.
  const missed = p=>p?.width_cases?p.width_cases.some(c=>c.plate?.finished&&!c.plate.passed):!!(p?.finished&&!p.passed);
  const unverifiable = r=>!!r?.passed && !r.plate?.passed && !missed(r.plate);
  function verdict(r) {
    if(!r.resolved) return "Unresolved";
    if(!r.passed) return r.width_check?"Width miss":"Beam miss";
    if(!r.plate) return "Beam only";
    if(r.plate.pending) return "Check widths";
    if(r.plate.provisional && r.plate.passed) return "Provisional (browser)";
    return r.plate.passed?"Meets both":r.plate.resolved?"Plate miss":"No plate verdict";
  }
  function rank(r) {
    if(!r.resolved) return 4;
    if(!r.passed) return 3;
    if(!r.plate||r.plate.pending||(r.plate.provisional&&r.plate.passed)) return 1;
    return r.plate.passed?0:2;
  }
  function choose() {
    return [...rows].sort((a,b)=>rank(a)-rank(b)||a.layout?.width_mm-b.layout?.width_mm)[0];
  }
  function choices() {
    ui.choices.hidden=rows.length<2;
    if(rows.length<2) return;
    const t=table(["Profile","Width","Leaf","Return¹","Checks"],rows.map(r=>{
      const button=make("button",families[r.family]);
      button.setAttribute("aria-pressed",String(active===r));
      button.onclick=()=>{stop();select(r);};
      const p=last(r);
      const hold=r.plate?(p?.up&&p?.down?Math.min(p.down.hold_n,p.up.hold_n):null):r.metrics?.hold_n;
      return [button,n(r.layout?.width_mm,1),n(r.geometry?.blade_t_mm,3),n(hold),verdict(r)];
    }));
    ui.choices.replaceChildren(t,make("p","Widths in mm. ¹ Lower nominal return effort in N. The narrowest passing plate is selected first.","fd-quiet"));
    if(rows.some(r=>rank(r)===1)){
      const button=make("button","Check finalists until one passes");
      button.id="fi-next";
      button.disabled=!!busy;
      button.onclick=async()=>{
        const pending=rows.filter(r=>rank(r)===1).sort((a,b)=>a.layout.width_mm-b.layout.width_mm);
        for(const row of pending){
          select(row);
          status("Checking "+families[row.family]+" on the cut plate…");
          if(!await verify() || row.plate?.passed) break;
        }
      };
      ui.choices.append(button,make("p","Tries unchecked layouts in order of width. Allow several minutes per layout. Stop at any time.","fd-quiet"));
    }
  }
  async function run(names,manual=false) {
    const planned=manual?structuredClone(geometry):null;
    const job=startJob("run");
    touched=true;
    resetEvidence();
    if (!manual) {geometry=null;fields();}
    try {
      for (const name of names) {
        status("Solving "+families[name]+" · "+(rows.length+1)+" of "+names.length+" · checking the leaves, free rotation and moving gaps…");
        const response=await send("",{brief,geometry:planned,family:name},job);
        const row=await response.json();
        if(job!==busy) return;
        rows.push(row);
        if (!active||!active.resolved) select(row,true);
        else choices();
      }
      select(choose());
    } catch (e) {
      if (busy===job) status(e.message,"miss");
    } finally {if (busy===job) stop();}
  }
  function summary() {
    const r=active;
    const msg=r.issues.length?r.issues.join(" "):r.plate?.reason||
      "The beam checks pass. Run the independent plate check before reviewing the drawing.";
    status(msg,rank(r)===0?"pass":rank(r)===1?"":"miss");
  }
  function select(row,partial=false) {
    pause();
    active=row;
    family=row.family;
    geometry=row.geometry?{...row.geometry}:null;
    fields();
    choices();
    if(!partial) summary();
    ui.result.hidden=!row.resolved;
    if(!row.resolved) return;
    reportSource={family,brief:{...brief},geometry:{...geometry}};
    measured=[];
    energy=false;
    const l=row.layout,g=row.geometry;
    query("title").textContent=(g.closed?"Closed":"Open")+" frame · "+families[family];
    query("stock").textContent=[l.width_mm,l.height_mm,brief.depth_mm].map(v=>n(v)).join(" × ")+" mm";
    ui.motion.max=row.frames.length-1;
    query("variations").replaceChildren();
    query("error").value=brief.width_error_mm||.015;
    if(row.width_check) variations(row.width_check,true);
    query("download-status").textContent=query("job").textContent="";
    query("extra").textContent="Both cells can switch and cancel each other’s travel. That gives three output levels but four internal resting configurations in the beam model. "+
      (row.alternate_centre_gap.min_gap_mm>=brief.clearance_mm?
        "The second centre clears the nominal gap. Whether a real part can reach it is unknown.":
        "The second centre fails the required gap.");
    query("other").open=false;
    setPosition(+ui.motion.max/2);
    evidence();
  }
  function evidence() {
    const r=active,p=r.plate,m=r.metrics,c=r.coarse, fine=last(r);
    const lines=[
      ["Target",n(brief.pitch_mm)+" ± "+n(brief.tolerance_mm),n(brief.effort_n)+" ± "+n(brief.tolerance_n),"≥ "+n(brief.hold_n)],
      ["Beam",n(m.pitch_mm,3),n(m.effort_n),n(m.hold_n)],
    ];
    if(p) for(const key of ["up","down"]) {
      const q=fine?.[key];
      lines.push([key==="up"?"Plate ↑":"Plate ↓",n(q?.pitch_mm,3),n(q?.effort_n),n(q?.hold_n)]);
    }
    query("metrics").replaceChildren(table(["Model","Step (mm)","Push (N)","Return (N)"],lines));
    query("basis").textContent=p?
      (p.label?p.label+". ":p.source==="fresh"?"Recomputed locally. ":"Recorded simulation for this exact cut outline, stock and drive. ")+p.reason:
      "The plate check bends the frame and leaves together. Allow 1–3 minutes per width. You can stop it.";
    if(r.width_check?.passed) query("basis").textContent+=" A full check runs three widths on two meshes each.";
    query("verify").textContent=p&&!p.pending?"Recompute plate":"Run plate check";
    const text=[];
    const gap=m.gap.min_gap_mm<c.gap.min_gap_mm?m.gap:c.gap;
    text.push(n(r.geometry.blade_t_mm,3)+" mm leaves · "+n(gap.min_gap_mm,3)+" mm smallest sampled gap between "+gap.pair+" at "+n(gap.at_mm,3)+" mm travel.");
    text.push("The design adds a "+n(r.geometry.rise_mm*r.geometry.camber*1000,1)+" µm bow midway along each leaf. Check that the cut preserves it independently of leaf width.");
    text.push("Peak beam stress "+n(Math.max(m.stress_mpa,c.stress_mpa),1)+" MPa · limit "+n(brief.stress_mpa)+" MPa.");
    if (fine) text.push("Plate stress up to "+n(fine.peak_stress_mpa,1)+" MPa at sampled points. Sharp corners remain mesh sensitive.");
    for (const item of p?.width_cases||[]) {
      const q=item.plate?.levels?.at(-1);
      const label="Plate "+(item.delta_mm>0?"+":"")+n(item.delta_mm,5)+" mm";
      if(q?.up && q?.down) {
        const range=key=>[q.up[key],q.down[key]].map(v=>n(v,3)).join(" / ");
        text.push(label+" (↑ / ↓) · step "+range("pitch_mm")+" mm · push "+range("effort_n")+" N · return "+range("hold_n")+" N.");
      }
    }
    for (const warning of p?.warnings||[]) text.push(warning);
    if (p && !p.resolved && !r.geometry.closed) text.push("The open rails can spread under load. Compare the S-curve with its lower tie fitted.");
    const more=make("details");
    more.append(make("summary","Mesh comparison and assumptions"),
      make("p","The two beam meshes use 16 and 32 elements per leaf. The gap check includes "+m.gap.samples+
        " poses on the finer mesh. Minimum stiffness against free rotation is "+n(m.rotation_nmm_rad/1000,3)+" N·m/rad."));
    for (const level of p?.levels||[]) more.append(make("p",level.nodes.toLocaleString()+" nodes · "+level.elements.toLocaleString()+
      " quadratic triangles · peak sampled stress "+n(level.peak_stress_mpa,1)+" MPa · energy-weighted 95th percentile "+n(level.stress_mpa,1)+" MPa."));
    more.append(make("p","In-plane plane stress with Poisson ratio 0.3. Plate stops and force peaks are interpolated between solved points. Both meshes must meet the limits. This is a static path, with no simulation of snap speed or capture."));
    query("evidence").replaceChildren(...text.map(t=>make("p",t)),more);
    query("pack").disabled=!!busy||rank(r)!==0;
    query("unverified").hidden=!unverifiable(r);
    query("unverified").disabled=!!busy||!unverifiable(r);
    query("pack-note").textContent=(rank(r)===0?
      "Includes a nominal DXF, annotated drawing, force data, design recipe and measurement template. Check corner radii, wire access, fixturing and clearances before cutting. "+
      (brief.width_error_mm?"Beam and plate checks include ±"+n(brief.width_error_mm,5)+" mm width error.":"Nominal widths only. Review cut sensitivity above."):
      (p?.provisional?"Workshop files need a plate check from the desktop app. Browser plate results are provisional."+
        (p.passed?" Open this project in the desktop app to check it and download the files.":""):
      "Workshop files require passing beam and plate checks for the same design.")+
      (unverifiable(r)?" The plate check has not run or did not finish, so only an unverified nominal outline is available.":""));
    const current=r;
    query("measured").replaceChildren();
    if (typeof indexerMeasure!=="undefined") indexerMeasure.mount(query("measured"),r,points=>{
      if (current!==active) return;
      measured=points;energy=false;plot();
    });
    plot();
  }
  function setPosition(index,other=false) {
    if(!active?.frames) return;
    alternate=other;
    poseIndex=index;
    ui.motion.value=index;
    const {point,leaves}=active.frames[index];
    const end=active.frames.at(-1),start=active.frames[0];
    const [y,force,,a]=point;
    const shift=other?end.point[3]:a;
    const g=active.geometry,l=active.layout,canvas=ui.plate;
    const top=g.rise_mm+g.shuttle_mm/2+g.gap_mm+g.frame_mm;
    const w=l.width_mm,h=l.height_mm;
    canvas.setAttribute("viewBox",[-w/2-5,-top-3,w+10,h+6].join(" "));
    canvas.replaceChildren();
    const scene=svg(canvas,"g",{transform:"scale(1 -1)"});
    const path=ring=>"M"+ring.join(" L")+"Z";
    for (const part of active.parts) {
      const dz=part.group==="output"?y:part.group==="fork"?shift:0;
      svg(scene,"path",{class:"fi-"+part.group,d:path(part.polygon)+part.holes.map(path).join(" "),
        "fill-rule":"evenodd",transform:"translate(0 "+(-dz)+")"});
    }
    const drawLeaves=(ring,offset)=>{
      for(const side of [-1,1]) for(const row of [0,g.spacing_mm]) {
        svg(scene,"path",{d:path(ring),class:"fi-leaf",transform:"translate(0 "+(-offset-row)+") scale("+side+" 1)"});
      }
    };
    drawLeaves(other?end.leaves[0]:leaves[0],0);
    drawLeaves(other?start.leaves[1]:leaves[1],other?shift:0);
    const drive=l.drive_xy[1]-y;
    svg(scene,"circle",{cx:0,cy:drive,r:1.15,fill:"var(--surface-2)"});
    for(const side of [-1,1]) {
      const x=side*w/2;
      for(let j=2;j<h;j+=3) svg(scene,"line",{x1:x,y1:top-j,x2:x+side*2,y2:top-j+1.6,stroke:"var(--text-secondary)","stroke-width":.27});
    }
    svg(scene,"line",{x1:-g.shuttle_mm,x2:g.shuttle_mm,y1:l.drive_xy[1],y2:l.drive_xy[1],
      stroke:"var(--text-primary)","stroke-dasharray":"1 .7","stroke-width":.22});
    const readout=other?"Both cells switched · output at centre · access unverified":
      n(y,3)+" mm output  ·  "+n(force,2)+" N drive  ·  "+n(shift,3)+" mm frame travel";
    query("readout").textContent=readout;
    ui.motion.setAttribute("aria-valuetext",readout);
    for(const [name,v] of [["up",0],["centre",.5],["down",1]]) query(name).setAttribute("aria-pressed",String(index===+ui.motion.max*v&&!other));
    query("alternate").textContent=other?"Return to the cut shape":"Show both cells switched";
    plot();
  }
  function play() {
    if(playing) {pause();return;}
    const startTime=performance.now();
    query("play").textContent="Pause";
    function tick(time) {
      const t=Math.min(1,(time-startTime)/7200);
      const ix=Math.round(+ui.motion.max*(1-Math.sin(2*Math.PI*t))/2);
      if(ix!==poseIndex||alternate) setPosition(ix);
      if(t<1) playing=requestAnimationFrame(tick);
      else pause();
    }
    playing=requestAnimationFrame(tick);
  }
  function plot() {
    const chart=ui.chart;
    chart.replaceChildren();
    query("force").setAttribute("aria-pressed",String(!energy));
    query("energy").setAttribute("aria-pressed",String(energy));
    const beam=active.curve.map(p=>[p[0],p[energy?2:1]]);
    const plate=energy?[]:[...(last(active)?.curve||[])].sort((a,b)=>a[0]-b[0]);
    const limits=energy?[]:(active.plate?.width_cases??[]).map(item=>
      [...(item.plate?.levels?.at(-1)?.curve??[])].sort((a,b)=>a[0]-b[0])).filter(line=>line.length);
    const data=energy?[]:measured;
    let xMax=0,yMax=0;
    for(const series of [beam,plate,data,...limits]) for(const [x,y] of series) {
      xMax=Math.max(xMax,Math.abs(x)); yMax=Math.max(yMax,Math.abs(y));
    }
    plotLimit=xMax;
    const X=x=>266+211*x/xMax;
    const Y=y=>energy?175-145*y/yMax:100-72*y/yMax;
    const axis=energy?"Stored energy from centre (mJ)":"Vertical force (N)";
    chart.setAttribute("aria-label",axis+" against downward travel in mm");
    svg(chart,"text",{x:51,y:15},axis);
    for(let i=-2;i<=2;i++) {
      const v=xMax*i/2,y=yMax*(energy?(i+2)/4:i/2);
      svg(chart,"line",{x1:55,x2:477,y1:Y(y),y2:Y(y),class:y===0?"fd-axis":"fd-grid"});
      svg(chart,"text",{x:49,y:Y(y)+3,"text-anchor":"end"},n(y));
      svg(chart,"text",{x:X(v),y:190,"text-anchor":"middle"},n(v));
    }
    svg(chart,"text",{x:266,y:209,"text-anchor":"middle"},"Downward output travel (mm)");
    const series=(points,color,dash="")=>{
      svg(chart,"path",{d:"M"+points.map(([x,y])=>[X(x),Y(y)]).join(" L"),stroke:color,fill:"none",
        "stroke-width":2,"stroke-dasharray":dash});
    };
    for (const line of limits) series(line,"var(--text-secondary)","2 3");
    series(beam,"var(--accent)",plate.length?"4 3":"");
    if(plate.length) series(plate,"var(--fi-teal)");
    if(data.length) series(data,"var(--fi-orange)");
    const shown=plate.length?last(active):null;
    if(!plate.length || active.plate?.resolved) {
      for(const x of [-(shown?.up?.pitch_mm??active.metrics.pitch_mm),0,shown?.down?.pitch_mm??active.metrics.pitch_mm]) {
        const height=energy&&x?beam[0][1]:0;
        svg(chart,"circle",{cx:X(x),cy:Y(height),r:3.8,fill:plate.length?"var(--fi-teal)":"var(--accent)"});
      }
    }
    if(!alternate) {
      const p=active.frames[poseIndex].point;
      svg(chart,"line",{x1:X(p[0]),x2:X(p[0]),y1:25,y2:176,stroke:"var(--text-secondary)","stroke-dasharray":"3 3"});
      svg(chart,"circle",{cx:X(p[0]),cy:Y(p[energy?2:1]),r:5,stroke:"var(--text-primary)",fill:"none"});
    }
    const key=query("key");
    key.replaceChildren(make("span","Beam model","fi-blue"));
    if(plate.length) key.append(make("span","Whole plate","fi-green"));
    if(limits.length) key.append(make("span","Plate at width limits","fi-grey"));
    if(data.length) key.append(make("span","Measured","fi-orange"));
    query("caption").textContent="Drag on the plot to move the pad. "+(energy?
      "Local valleys mark rests. Leaving centre takes "+n(active.metrics.barrier_mj)+" mJ. The outer barrier is "+n(active.metrics.return_barrier_mj)+" mJ. These are stored energies, not cycle losses.":
      "A rising zero crossing is a resting position. The force can change sign mid-move, so the drive also has to brake.");
  }
  async function verify() {
    const job=startJob("verify");
    const run=query("job");
    run.textContent="Starting the local plate check…";
    query("pack").disabled=true;
    try {
      const response=await send("/plate",reportSource,job);
      const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending="",done=false;
      while(!done) {
        const next=await reader.read();
        if(busy!==job) return;
        done=next.done;
        pending+=next.value||"";
        const lines=pending.split("\n");
        pending=lines.pop();
        for(const line of lines) {
          const event=JSON.parse(line);
          if(event.error) throw new Error(event.error);
          if(event.status) run.textContent=event.status;
          if(event.plate) {
            active.plate=event.plate;
            measured=[];
            run.textContent="New plate comparison complete.";
            choices();summary();evidence();
            job.done=true;
            return true;
          }
        }
      }
      throw new Error("The solver stopped before returning a comparison.");
    } catch(e) {
      if(busy===job) {
        run.textContent=e.message+(active.plate?" The previous comparison is still shown.":"");
        status("No new plate comparison was received.","miss");
      }
    } finally {if(busy===job) stop();}
  }
  async function vary() {
    const input=query("error");
    if(!input.reportValidity()||!Number.isFinite(input.valueAsNumber)) return;
    const job=startJob("vary"),target=query("variations");
    target.textContent="Checking thinner and thicker leaves…";
    try {
      const res=await send("/sensitivity?error_mm="+encodeURIComponent(input.value),reportSource,job);
      const data=await res.json();
      if(busy!==job) return;
      variations(data,input.valueAsNumber===brief.width_error_mm);
    } catch(e) {if(busy===job) target.textContent=e.message;}
    finally {if(busy===job) stop();}
  }
  function variations(data,required) {
      const target=query("variations");
      target.replaceChildren(table(["Leaf (mm)","Push (N)","Return (N)","MPa","Beam"],data.rows.map(x=>[
        n(x.blade_t_mm,4),n(x.effort_n),n(x.hold_n),n(x.stress_mpa,1),x.passed?"Met":"Miss"])));
      for(const row of data.rows) if(row.reason) target.append(make("p",row.reason,"fd-quiet"));
      target.append(make("p",(required?"Included in selection. ":"Preview only. Choose Compare with this error to make it a requirement. ")+
        "16 beam elements per leaf. The plate results above include frame bending. Local width variations remain untested.","fd-quiet"));
  }
  async function download(path,suffix,done) {
    const job=startJob("download");
    const note=query("download-status");
    note.textContent=suffix==="review"?"Preparing the reviewed outline and force data…":"Preparing the unverified outline…";
    try {
      const res=await send(path,reportSource,job);
      const file=await res.blob();
      if(busy!==job) return;
      const link=make("a");
      link.download="indexer-"+family+"-"+brief.depth_mm+"mm-"+suffix+".zip";
      link.href=URL.createObjectURL(file);link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),2000);
      note.textContent=done;
    } catch(e) {if(busy===job) note.textContent=e.message;}
    finally {if(busy===job) stop();}
  }
  return {mount, show, stop, capture, restore};
})();
