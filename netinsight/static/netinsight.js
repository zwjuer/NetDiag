"use strict";
const ui = id => document.getElementById(id);
const graphCache = {};
async function getInsight(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error("数据暂不可用");
  return response.json();
}
function graph(id, config, findings) {
  const ids = [...new Set(config.edges.flat())];
  const elements = ids.map(id => ({data:{id, type:config.hosts[id] ? "host":"switch"}}));
  for (const [source,target] of config.edges) elements.push({data:{id:source+":"+target,source,target}});
  for (const element of elements) {
    const fault = findings.some(item => item === element.data.id || item.split("/")[0] === element.data.id);
    if (fault) element.classes = "fault";
  }
  graphCache[id]?.destroy();
  const cy = cytoscape({container:ui(id),elements,layout:{name:"breadthfirst",roots:ids.includes("s1") ? "#s1" : undefined,padding:35},
    style:[
      {selector:"node",style:{"label":"data(id)","background-color":"#55cdb5",color:"#e8f3fb","font-size":13,"text-valign":"bottom","text-margin-y":6}},
      {selector:"node[type = 'host']",style:{"background-color":"#79aef2","shape":"round-rectangle"}},
      {selector:"edge",style:{"line-color":"#5d829b",width:2,"curve-style":"bezier"}},
      {selector:"node.fault",style:{"background-color":"#ff6c70"}},
      {selector:"edge.fault",style:{"line-color":"#ff6c70",width:4}},
      {selector:":selected",style:{"border-width":3,"border-color":"#f4cd74"}}
    ]});
  graphCache[id]=cy;
  if(id==="full-cy") cy.on("tap","node,edge", e => {
    const target=e.target, data=target.data();
    ui("full-cy-detail").textContent=target.isNode() ?
      data.id+" · "+(config.hosts[data.id] || "交换机")+" · 邻接 "+target.neighborhood("node").map(n=>n.id()).join("、") :
      data.source+" ↔ "+data.target;
  });
}
async function overview() {
  const route=location.hash.slice(1) || "overview";
  if (!["overview","topology"].includes(route)) return;
  try {
    const [config,runs]=await Promise.all([getInsight("/api/config"),getInsight("/api/runs")]);
    if ((location.hash.slice(1)||"overview")!==route) return;
    const latest=runs.find(item=>item.phase==="completed");
    const full=latest ? await getInsight("/api/runs/"+latest.id) : null;
    const results=full?.result;
    const faults=results?.findings?.map(f=>f.location) || (results?.location ? [results.location] : []);
    if(route==="topology") return graph("full-cy",config,faults);
    graph("overview-cy",config,faults);
    ui("overview-metrics").replaceChildren();
    for(const [label,value] of [["拓扑节点",new Set(config.edges.flat()).size],["配置链路",config.edges.length],["最近定位异常",faults.length],["模型已配置",[config.models.small,config.models.large].filter(Boolean).length+"/2"]]) {
      const card=document.createElement("article");card.className="stat";card.textContent=label+" · "+value;ui("overview-metrics").append(card);
    }
    const rates=(results?.probes||[]).filter(p=>p.bits_per_second!=null);
    ui("overview-status").textContent=(faults.length ? "最近定位："+faults.join("、") : "最近记录无已定位异常")+"。"+
      (rates.length ? " 最近带宽采样："+rates.map(p=>(p.bits_per_second/1e6).toFixed(2)+" Mbps").join("、") : " 当前没有已保存的带宽采样。");
  } catch(error) { ui("overview-status").textContent=error.message; }
}
addEventListener("hashchange",overview);
overview();
(async()=>{
  const output=ui("replay-output"), control=ui("replay-run"), select=ui("replay-case");
  try {
    const [cases,config]=await Promise.all([getInsight("/api/replay"),getInsight("/api/config")]);
    cases.forEach(item=>select.add(new Option(item.name+" · "+item.source,item.id)));
    const showCase=async()=>{
      const current=cases.find(item=>item.id===select.value);
      ui("replay-source").textContent=current ? "历史采集 · "+current.observations+" 条观测 · "+current.source : "";
      ui("replay-topology").hidden=!current?.topology?.length;
      if(current?.topology?.length) graph("replay-cy",{edges:current.topology,hosts:{}},[]);
      const list=ui("replay-observations");
      list.replaceChildren();
      if(!current) return;
      const id=current.id;
      try {
        const capture=await getInsight("/api/replay/"+encodeURIComponent(id));
        if(select.value!==id) return;
        const origin=document.createElement("a");
        origin.href=capture.source;
        origin.textContent="查看原始数据发布页";
        origin.target="_blank";
        origin.rel="noopener noreferrer";
        ui("replay-source").replaceChildren(document.createTextNode("历史采集 · "+capture.observations.length+" 条 · "),origin);
        const entry=document.createElement("p");
        entry.textContent="原始轨迹："+(capture.original_entry || id);
        list.append(entry);
        for(const observation of capture.observations) {
          const row=document.createElement("details");
          const title=document.createElement("summary");
          title.textContent=[observation.id,observation.tool,observation.timestamp].filter(Boolean).join(" · ");
          const output=document.createElement("pre");
          const target=observation.target;
          output.textContent=(target ? "检测参数 "+(typeof target==="string" ? target : JSON.stringify(target))+"\n\n" : "")+
            (typeof observation.output==="string" ? observation.output : JSON.stringify(observation.output,null,2));
          row.append(title,output);
          list.append(row);
        }
      } catch(error) { if(select.value===id) list.textContent=error.message; }
    };
    select.onchange=showCase;
    const setMode = offline => {
      ui("online-mode").hidden = offline;
      ui("offline-mode").hidden = !offline;
      ui("mode-online").setAttribute("aria-pressed",String(!offline));
      ui("mode-replay").setAttribute("aria-pressed",String(offline));
      if(offline) showCase();
    };
    ui("mode-online").onclick=()=>setMode(false);
    ui("mode-replay").onclick=()=>setMode(true);
    if(new URLSearchParams(location.search).get("mode")==="replay") setMode(true);
    const picker=ui("replay-strategy");
    const required={adaptive:["small","large"],"7b_only":["small"],"30b_only":["large"]};
    for(const option of picker.options) option.disabled=required[option.value].some(tier=>!config.models[tier]);
    const available=[...picker.options].find(option=>!option.disabled);
    if(available) picker.value=available.value;
    if(!available) ui("replay-model-status").textContent="vLLM 模型待配置。仍可浏览案例及原始观测。";
    control.disabled=!cases.length || !available;
    output.textContent=cases.length ? "请选择已采集的案例。" : "暂无导入的 NIKA 观测。";
    control.onclick=async()=>{
      control.disabled=true;
      output.textContent="正在分析历史观测…";
      try {
        const response=await fetch("/api/replay/"+encodeURIComponent(select.value),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({strategy:ui("replay-strategy").value,symptom:ui("replay-symptom").value.trim()})});
        const data=await response.json();
        output.textContent=data.error || JSON.stringify(data,(key,value)=>value==="not_captured_or_already_read"||value==="not_captured" ? "该观测未采集或已读取" : value,2);
      } catch(error) {output.textContent=error.message;} finally {control.disabled=false;}
    };
  } catch(error) {output.textContent=error.message;}
})();


