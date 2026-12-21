(()=>{
"use strict";
const Core=window.CompsCore,$=id=>document.getElementById(id);
const sport=document.documentElement.dataset.sport==="nba"?"nba":"nfl",nba=sport==="nba",league=sport.toUpperCase();
const modes=[
  ["yourway","YourWay","Adjust any prop line","M4 19V5m16 14V5M4 8h16M4 16h16M9 5v6m6 2v6"],
  ["or","Or Bets","At least one player hits","M5 5v5a5 5 0 0 0 5 5h9M5 19v-2m14-2-4-4m4 4-4 4"],
  ["bullseye","Bullseye","Exact value or range","M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18m0 4a5 5 0 1 0 0 10 5 5 0 0 0 0-10m0 4v2"],
  ["head","Head to Head","Group vs. group","M3 7h15m-4-4 4 4-4 4M21 17H6m4-4-4 4 4 4"],
  ["combo","Player combos","Combine player totals","M3 18h18M5 15V9h4v6m2 0V5h4v10m2 0v-4h4v4"]
];
const metricLabels=new Map(Core.metrics[sport]);
const sides=[["gte","At least (≥)"],["over","Over (>)"],["under","Under (<)"],["lte","At most (≤)"]];
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=new Intl.NumberFormat("en-US",{maximumFractionDigits:2});
const val=v=>v===null||v===undefined?"—":fmt.format(v);
const pct=(n,d)=>d?val(n/d*100)+"%":"—";
const norm=s=>String(s||"").normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase().replace(/[^a-z0-9 ]/g,"");
const dateShort=d=>{const day=Core.gameDate(d);return day?new Date(day+"T12:00:00").toLocaleDateString("en-US",{month:"short",day:"numeric"}):"—"};
const logo=t=>"https://a.espncdn.com/i/teamlogos/"+sport+"/500/"+String(t||sport).toLowerCase()+".png";
const fallback="https://a.espncdn.com/i/headshots/"+sport+"/players/full/0.png";
const playerImage=p=>'<span class="comps-avatar"><img class="comps-face" src="'+esc(p.headshot||fallback)+'" alt="" loading="lazy"><img class="comps-team" src="'+esc(logo(p.team))+'" alt="" loading="lazy"></span>';
const firstMetric=p=>nba?"points":({QB:"passingYards",RB:"rushingYards",FB:"rushingYards",WR:"receivingYards",TE:"receivingYards",K:"kickingPoints",P:"kickingPoints"})[String(p?.position||"").toUpperCase()]||"totalTackles";
const defaultLine=metric=>({passingYards:200,rushingYards:50,receivingYards:50,points:20,rebounds:5,assists:5,threes:2,pra:30,passRushYards:200,passRushRecYards:200,allPurposeYards:50})[metric]||1;
const defaultMetric=nba?"points":"passingYards";
const makeConfig=()=>({a:[],b:[],metric:defaultMetric,side:"gte",line:defaultLine(defaultMetric),max:defaultLine(defaultMetric)+10,range:"range",legs:{}});
const state={mode:modes.some(x=>x[0]===location.hash.slice(1))?location.hash.slice(1):"yourway",configs:{},players:[],byId:new Map(),current:null,season:null,alignment:"calendar",sample:"all",loading:true,error:false,rows:[],ids:[],active:null};
for(const [k] of modes)state.configs[k]=makeConfig();
const cfg=()=>state.configs[state.mode];
const player=id=>state.byId.get(String(id));
const modeName=()=>modes.find(x=>x[0]===state.mode)[1];
const multi=()=>["or","head","combo"].includes(state.mode);
const playerIds=()=>[...cfg().a,...(state.mode==="head"?cfg().b:[])];
const limit=group=>state.mode==="head"?4:state.mode==="or"?3:state.mode==="combo"?Infinity:1;
const minimum=()=>state.mode==="or"||state.mode==="combo"?2:1;
const option=(value,label,current)=>'<option value="'+esc(value)+'"'+(String(value)===String(current)?" selected":"")+'>'+esc(label)+'</option>';
const metricOptions=current=>Core.metrics[sport].map(([k,label])=>option(k,label,current)).join("");
const selectField=(label,key,options,id="")=>'<label class="comps-field">'+esc(label)+'<select data-field="'+esc(key)+'"'+(id?' data-id="'+esc(id)+'"':'')+'>'+options+'</select></label>';
const numberField=(label,key,value,id="")=>'<label class="comps-field">'+esc(label)+'<input type="number" step="any" inputmode="decimal" data-field="'+esc(key)+'"'+(id?' data-id="'+esc(id)+'"':'')+' value="'+esc(value??"")+'"></label>';
const sideOptions=current=>sides.map(([k,label])=>option(k,label,current)).join("");
const statusName=s=>({hit:"Hit",miss:"Miss",push:"Push",group1:"Group 1",group2:"Group 2",tie:"Tie"})[s]||"—";
const statusBadge=s=>'<span class="comps-status '+esc(s||"")+'">'+statusName(s)+'</span>';
const colorClass=s=>({hit:"hit",miss:"miss",push:"push",group1:"group1",group2:"group2",tie:"push"})[s]||"";
function seasonLabel(season){return nba?String(Number(season)-1)+"–"+String(season).slice(-2):String(season)}
function navigation(){
  const page=nba?"nba.html":"index.html";
  $("compsEyebrow").textContent=league+" • TRACKER";$("compsTitle").textContent=league+" Tracker";document.title="Comps • "+league+" Tracker";
  $("compsNavStats").href=page+"#stats";$("compsNavTeams").href=page+"#teams";$("compsNavOdds").href=page+"#odds";$("compsNavModel").href=nba?"nba-model.html":"model.html";$("compsNavSelf").href="comps.html?sport="+sport;
}
function drawModes(){
  $("compsModes").innerHTML=modes.map(([key,title,desc,path])=>'<button type="button" class="comps-mode '+(state.mode===key?"active":"")+'" data-mode="'+key+'" aria-pressed="'+(state.mode===key)+'"><span class="comps-mode-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg></span><span><strong>'+title+'</strong><small>'+desc+'</small></span></button>').join("");
  $("compsModeTitle").textContent=modeName();
}
function card(id,group){
  const p=player(id);if(!p)return "";
  const leg=cfg().legs[id];
  return '<div class="comps-player-card '+(state.mode==="head"?"side-"+group:"")+'"><div class="comps-player-row">'+playerImage(p)+'<div class="comps-player-copy"><strong>'+esc(p.name)+'</strong><small>'+esc([p.team,p.position].filter(Boolean).join(" · "))+'</small></div><button class="comps-remove" data-remove="'+esc(id)+'" data-group="'+group+'" type="button" aria-label="Remove '+esc(p.name)+'">×</button></div>'+
    (state.mode==="or"&&leg?'<div class="comps-leg-fields">'+selectField("Prop","metric",metricOptions(leg.metric),id)+'<div class="comps-pair">'+selectField("Condition","side",sideOptions(leg.side),id)+numberField("Line","line",leg.line,id)+'</div></div>':"")+'</div>';
}
function picker(group){
  const list=cfg()[group],max=limit(group),label=state.mode==="head"?(group==="a"?"Group 1":"Group 2"):multi()?"Players":"Player",required=state.mode==="head"?1:minimum();
  return '<section class="comps-control-section"><div class="comps-picker-heading"><strong>'+label+'</strong><span>'+list.length+(Number.isFinite(max)?" / "+max:" selected")+'</span></div>'+
    list.map(id=>card(id,group)).join("")+
    (list.length<max?'<div class="comps-search"><label class="comps-search-field"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><input type="search" autocomplete="off" placeholder="'+(state.loading?"Loading players…":state.error?"Data unavailable":"Search "+(list.length?"another player":"a player")+'…')+'" data-search="'+group+'" aria-label="Search '+label+'" aria-expanded="false" aria-controls="compsSearch-'+group+'" '+(state.loading||state.error?"disabled":"")+'></label><div class="comps-search-results" id="compsSearch-'+group+'" hidden></div></div>':"")+
    (list.length<required&&!state.loading?'<p class="comps-note">Select '+required+(required===1?" player":" players"+(state.mode==="or"?" (up to 3)":" or more"))+'.</p>':"")+'</section>';
}
function drawBuilder(){
  const c=cfg();$("compsBuilder").innerHTML=picker("a")+(state.mode==="head"?picker("b"):"");
  if(state.mode==="or")$("compsBuilder").insertAdjacentHTML("beforeend",'<section class="comps-control-section"><p class="comps-note">Any one hit wins. If no player hits and a strict line ties, the comparison is a push.</p></section>');
  if(state.mode!=="or"){
    let fields=selectField("Stat / prop","metric",metricOptions(c.metric));
    if(state.mode==="bullseye"){
      fields+=selectField("Target","range",[option("range","Inclusive range",c.range),option("exact","Exact value",c.range)].join(""));
      fields+=c.range==="exact"?numberField("Exact value","line",c.line):'<div class="comps-pair">'+numberField("Minimum","line",c.line)+numberField("Maximum","max",c.max)+'</div>';
    }else if(state.mode!=="head"){
      fields+='<div class="comps-pair">'+selectField("Condition","side",sideOptions(c.side))+numberField("Custom line","line",c.line)+'</div>';
    }
    $("compsBuilder").insertAdjacentHTML("beforeend",'<section class="comps-control-section comps-fields">'+fields+'</section>');
  }
  $("compsAlignWrap").hidden=!multi();$("compsAlignNote").hidden=!multi();
  $("compsAlignNote").textContent=state.alignment==="sequence"?"Pairs each player's most recent game, then second-most recent, etc. Dates may differ.":nba?"Pairs completed games on the same Eastern date.":"Pairs completed games in the same NFL week.";
}
function drawSearch(input){
  const group=input.dataset.search,box=$("compsSearch-"+group),q=norm(input.value).trim(),used=new Set(playerIds());
  const available=state.players.filter(p=>!used.has(String(p.id))&&(!q||norm([p.name,p.team,p.position].join(" ")).includes(q)));
  const results=available.slice(0,12);
  box.innerHTML=results.length?results.map(p=>'<button type="button" class="comps-search-option" data-add="'+esc(p.id)+'" data-group="'+group+'">'+playerImage(p)+'<span><strong>'+esc(p.name)+'</strong><small>'+esc([p.team,p.position].filter(Boolean).join(" · "))+'</small></span><b aria-hidden="true">+</b></button>').join(""):'<div class="comps-no-results">No matching players.</div>';
  box.hidden=false;input.setAttribute("aria-expanded","true");
}
function closeSearch(except){
  document.querySelectorAll(".comps-search").forEach(w=>{if(w===except)return;w.querySelector(".comps-search-results").hidden=true;w.querySelector("input").setAttribute("aria-expanded","false")});
}
function addPlayer(id,group){
  const c=cfg(),p=player(id);
  if(!p||playerIds().includes(id)||c[group].length>=limit(group))return;
  const first=!playerIds().length;c[group].push(id);
  const metric=firstMetric(p);
  if(first){c.metric=metric;c.line=defaultLine(metric);c.max=c.line+(nba?10:25)}
  c.legs[id]={metric,side:"gte",line:defaultLine(metric)};
  drawBuilder();render();
  document.querySelector('[data-search="'+group+'"]')?.focus();
}
function setMode(key){
  if(!state.configs[key])return;
  state.mode=key;state.active=null;
  history.replaceState(null,"","#"+key);
  document.querySelectorAll(".league-switch a").forEach(a=>{a.hash=key});
  drawModes();drawBuilder();render();
}
function clearResult(message){
  state.rows=[];state.active=null;
  $("compsOverview").innerHTML="";$("compsChartTitle").textContent="Game logs";$("compsChartSubtitle").textContent="";$("compsLegend").innerHTML="";
  $("compsChart").innerHTML='<div class="comps-empty"><span class="comps-empty-icon">▥</span>'+esc(message)+(state.error?'<button type="button" id="compsRetry" class="comps-quiet">Retry loading</button>':'')+'</div>';
  $("compsDetail").hidden=true;$("compsLogPanel").hidden=true;
  $("compsRetry")?.addEventListener("click",loadData);
}
function buildConfig(){
  const c=cfg(),ids=playerIds();
  if(c.a.length<minimum()||(state.mode==="head"&&!c.b.length))return {error:"Select "+(state.mode==="head"?"at least one player in each group":minimum()===2?"at least two players":"a player")+" to compare."};
  const legs=ids.map(id=>state.mode==="or"?c.legs[id]:{metric:c.metric,side:c.side,line:c.line});
  if(state.mode==="or"&&legs.some(l=>!Number.isFinite(l.line)))return {error:"Enter a valid line for every player."};
  if(!["head","or"].includes(state.mode)&&(!Number.isFinite(c.line)||(state.mode==="bullseye"&&c.range==="range"&&(!Number.isFinite(c.max)||c.max<c.line))))return {error:"Enter a valid "+(state.mode==="bullseye"?"target or range.":"custom line.")};
  return {mode:state.mode,side:state.mode==="bullseye"?c.range:c.side,line:c.line,max:c.max,legs,group1:c.a.length,ids};
}
function slotLabel(row,config){
  if(multi()&&state.alignment==="sequence")return "#"+row.key;
  return nba?dateShort(row.key):"W"+row.key;
}
function gameLabel(entry){
  const g=entry.game,opp=g.opponent?.abbreviation||"—",away=nba?g.homeAway==="away":g.isAway;
  return (nba?dateShort(g.date):"W"+g.week)+" · "+(away?"@":"vs")+" "+opp;
}
function condition(side,line,max){
  return side==="range"?val(line)+"–"+val(max):({gte:"≥",lte:"≤",over:">",under:"<",exact:"="})[side]+" "+val(line);
}
function statCard(label,value,sub,cls=""){
  return '<div class="comps-stat '+cls+'"><span>'+esc(label)+'</span><strong>'+esc(value)+'</strong><small>'+esc(sub)+'</small></div>';
}
function drawOverview(rows,config){
  const s=Core.summary(rows);
  if(config.mode==="head"){
    const a=rows.reduce((sum,r)=>sum+r.a,0)/rows.length,b=rows.reduce((sum,r)=>sum+r.b,0)/rows.length;
    $("compsOverview").innerHTML=statCard("Group 1 wins",pct(s.group1,s.total),s.group1+" / "+s.total+" matchups","group1")+statCard("Group 2 wins",pct(s.group2,s.total),s.group2+" / "+s.total+" matchups","group2")+statCard("Average totals",val(a)+" / "+val(b),"Group 1 / Group 2")+statCard("Ties",String(s.ties),val(s.total)+" comparable matchups");
  }else{
    const settled=s.hits+s.misses;
    $("compsOverview").innerHTML=statCard("Hit rate",pct(s.hits,settled),s.hits+" hit · "+s.misses+" miss"+(s.pushes?" · "+s.pushes+" push (excluded)":""),"hit")+statCard(config.mode==="or"?"Avg. players hitting":"Average",val(s.average),config.mode==="or"?"of "+config.ids.length+" players":metricLabels.get(cfg().metric))+statCard("Median",val(s.median),config.mode==="or"?"players hitting":metricLabels.get(cfg().metric))+statCard("Sample",String(s.total),multi()?"Comparable matchups":"Completed games");
  }
}
function legendItem(cls,label){return '<span><i class="'+cls+'"></i>'+esc(label)+'</span>'}
function barLabel(row,config){
  return slotLabel(row,config)+" · "+(config.mode==="head"?val(row.a)+" vs "+val(row.b):config.mode==="or"?row.value+" of "+config.ids.length+" hit":val(row.value))+" · "+statusName(row.status);
}
function drawChart(rows,config){
  const head=config.mode==="head",or=config.mode==="or",bull=config.mode==="bullseye",c=cfg();
  const metric=metricLabels.get(c.metric);
  $("compsChartTitle").textContent=head?metric+" · Group comparison":or?"Players hitting their lines":metric+(state.mode==="combo"?" · Combined":"");
  $("compsChartSubtitle").textContent=head?"Higher combined total wins":or?"At least one hit • each player has their own prop and line":condition(config.side,config.line,config.max)+(bull?" · Bullseye":state.mode==="combo"?" · Sum of selected players":" · "+player(config.ids[0])?.name);
  $("compsLegend").innerHTML=head?legendItem("group1","Group 1")+legendItem("group2","Group 2"):legendItem("hit","Hit")+legendItem("miss","Miss")+(rows.some(r=>r.status==="push")?legendItem("push","Push"):"")+(!bull?legendItem("target","Line"):legendItem("target",config.side==="range"?"Range":"Target"));
  // Use a full-width responsive chart. All plotted samples remain available in the table.
  const ordered=rows.slice().reverse();
  const quantities=ordered.flatMap(r=>head?[r.a,r.b]:[r.value]);
  const targets=head?[]:or?[1]:config.side==="range"?[config.line,config.max]:[config.line];
  const lower=Math.min(0,...quantities,...targets),upper=Math.max(or?config.ids.length:1,...quantities,...targets);
  const span=upper-lower||1;
  const position=n=>Math.max(0,Math.min(100,(n-lower)/span*100));
  const base=position(0),step=or?1:span/4;
  const ticks=or?Array.from({length:config.ids.length+1},(_,i)=>i):Array.from({length:5},(_,i)=>lower+step*i);
  const baseline='<div class="comps-grid-line base" style="bottom:'+base+'%"></div>';
  const grid=ticks.map(t=>'<div class="comps-grid-line" style="bottom:'+position(t)+'%"><span>'+esc(val(t))+'</span></div>').join("");
  let overlay="";
  if(!head){
    if(targets.length===2&&targets[0]!==targets[1])overlay='<div class="comps-target-band" style="bottom:'+position(targets[0])+'%;height:'+(position(targets[1])-position(targets[0]))+'%"></div>';
    else overlay='<div class="comps-target-line" style="bottom:'+position(targets[0])+'%"></div>';
  }
  const bar=(v,cls,showValue)=>{
    const pos=position(v),height=Math.abs(pos-base),bottom=Math.min(base,pos);
    return '<span class="comps-bar '+cls+'" style="--bar-bottom:'+bottom+'%;--bar-height:'+height+'%">'+(showValue?'<span class="comps-bar-value '+(v<0?"negative":"")+'">'+esc(val(v))+'</span>':"")+'</span>';
  };
  const availableWidth=Math.max(240,$("compsChart").clientWidth-70);
  const labelEvery=Math.max(1,Math.ceil(ordered.length/Math.max(3,Math.floor(availableWidth/(nba?50:34))))),showValues=ordered.length<=(head?Math.floor(availableWidth/75):Math.floor(availableWidth/38));
  $("compsChart").innerHTML='<div class="comps-plot"><div class="comps-plot-area">'+grid+baseline+overlay+'<div class="comps-columns">'+ordered.map((r,i)=>'<button class="comps-column '+(head?"paired":"")+'" data-slot="'+i+'" type="button" title="'+esc(barLabel(r,config))+'" aria-label="'+esc(barLabel(r,config))+'">'+(head?'<span class="comps-bar-lane">'+bar(r.a,"group1"+(r.status==="group2"?" dim":""),showValues)+'</span><span class="comps-bar-lane">'+bar(r.b,"group2"+(r.status==="group1"?" dim":""),showValues)+'</span>':'<span class="comps-bar-lane">'+bar(r.value,colorClass(r.status),showValues)+'</span>')+'<span class="comps-x-label">'+(i%labelEvery===0||i===ordered.length-1?esc(slotLabel(r,config)):"")+'</span></button>').join("")+'</div></div></div>';
  state.ordered=ordered;
  $("compsChart").querySelectorAll("[data-slot]").forEach(b=>{b.onclick=()=>showDetail(ordered[Number(b.dataset.slot)],config);b.onfocus=()=>showDetail(ordered[Number(b.dataset.slot)],config)});
  showDetail(rows[0],config);
}
function showDetail(row,config){
  if(!row)return;
  $("compsDetail").hidden=false;
  const head=config.mode==="head",or=config.mode==="or";
  $("compsDetail").innerHTML='<div class="comps-detail-head"><strong>'+esc(slotLabel(row,config))+' · '+esc(head?val(row.a)+" vs "+val(row.b):or?row.value+" of "+config.ids.length+" hitting":val(row.value))+'</strong>'+statusBadge(row.status)+'</div><div class="comps-detail-grid">'+row.entries.map((entry,i)=>{
    const p=player(config.ids[i]),leg=config.legs[i],result=or?row.results[i]:null;
    return '<div class="comps-detail-item">'+playerImage(p)+'<span><strong>'+esc(p.name)+'</strong><small>'+esc(gameLabel(entry))+(or?" · "+esc(metricLabels.get(leg.metric))+" "+esc(condition(leg.side,leg.line)):"")+(head?" · Group "+(i<config.group1?1:2):"")+'</small></span><b class="'+(result?colorClass(result):"")+'">'+esc(val(entry.value))+'</b>'+(result?statusBadge(result):"")+'</div>';
  }).join("")+'</div>';
  $("compsChart").querySelectorAll(".comps-column").forEach(b=>{const selected=state.ordered?.[Number(b.dataset.slot)]===row;b.classList.toggle("selected",selected);b.setAttribute("aria-pressed",String(selected))});
}
function drawTable(rows,config){
  const head=config.mode==="head",or=config.mode==="or";
  $("compsLogPanel").hidden=false;$("compsLogCount").textContent=rows.length+" "+(multi()?"matchups":"games");
  const table=$("compsLogTable");
  table.querySelector("thead").innerHTML='<tr><th scope="col">'+(multi()&&state.alignment==="sequence"?"Sequence":nba?"Date":"Week")+'</th>'+config.ids.map((id,i)=>'<th scope="col"><div class="comps-table-person">'+esc(player(id)?.name)+'</div><small>'+esc(or?metricLabels.get(config.legs[i].metric)+" "+condition(config.legs[i].side,config.legs[i].line):head?"Group "+(i<config.group1?1:2):metricLabels.get(cfg().metric))+'</small></th>').join("")+(head?'<th scope="col">Group 1</th><th scope="col">Group 2</th>':multi()?'<th scope="col">'+(or?"Players hit":"Total")+'</th>':"")+'<th scope="col">Result</th></tr>';
  table.querySelector("tbody").innerHTML=rows.map((row,index)=>'<tr tabindex="0" data-row="'+index+'"><td><strong>'+esc(slotLabel(row,config))+'</strong></td>'+row.entries.map((entry,i)=>'<td><strong class="'+(or?colorClass(row.results[i]):"")+'">'+esc(val(entry.value))+'</strong><small>'+esc(gameLabel(entry))+'</small></td>').join("")+(head?'<td class="group1"><strong>'+val(row.a)+'</strong></td><td class="group2"><strong>'+val(row.b)+'</strong></td>':multi()?'<td><strong>'+val(row.value)+(or?" / "+config.ids.length:"")+'</strong></td>':"")+'<td>'+statusBadge(row.status)+'</td></tr>').join("");
  table.querySelector("tbody").querySelectorAll("tr").forEach(tr=>{tr.onclick=()=>showDetail(rows[Number(tr.dataset.row)],config);tr.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();showDetail(rows[Number(tr.dataset.row)],config)}}});
}
function render(){
  if(state.loading)return clearResult("Loading player game logs…");
  if(state.error)return clearResult("Game logs could not be loaded.");
  const config=buildConfig();if(config.error)return clearResult(config.error);
  const lists=config.ids.map((id,i)=>Core.series(player(id),config.legs[i].metric,state.season,state.current,sport));
  const alignment=multi()?state.alignment:"calendar";
  let rows=Core.align(lists,sport,alignment);
  if(state.sample!=="all")rows=rows.slice(0,Number(state.sample));
  rows=Core.calculate(rows,config);state.rows=rows;state.ids=config.ids;
  if(!rows.length)return clearResult("No comparable completed games with verified stats for this selection. Try another season"+(multi()&&alignment==="calendar"?" or game sequence":"")+".");
  drawOverview(rows,config);drawChart(rows,config);drawTable(rows,config);
}
async function loadData(){
  state.loading=true;state.error=false;drawBuilder();render();
  $("compsSeason").disabled=true;
  try{
    const response=await fetch("data/"+sport+"-stats.json",{cache:"default"});
    if(!response.ok)throw Error("HTTP "+response.status);
    const data=await response.json();
    if(!Array.isArray(data.players)||!data.players.length||!data.season)throw Error("Missing player data");
    state.current=Number(data.season);state.season=state.current;
    state.players=data.players.filter(p=>p.id&&p.name);state.byId=new Map(state.players.map(p=>[String(p.id),p]));
    const years=[...new Set([state.current,...state.players.flatMap(p=>Object.keys(p.gameLogsBySeason||{}).map(Number))])].filter(Number.isFinite).sort((a,b)=>b-a);
    $("compsSeason").innerHTML=years.map(y=>option(y,seasonLabel(y)+(y===state.current?" (current)":""),state.season)).join("");
    $("compsSeason").disabled=false;
    $("compsSeasonLabel").textContent=data.seasonLabel||seasonLabel(state.current)+" Regular Season";
    $("compsUpdated").textContent=data.updatedAt?"Updated "+dateShort(data.updatedAt):state.players.length+" players";
  }catch(e){console.error(e);state.error=true;$("compsSeasonLabel").textContent="Data unavailable";$("compsUpdated").textContent="Game log refresh pending";}
  state.loading=false;drawBuilder();render();
}
navigation();drawModes();drawBuilder();
$("compsAlign").querySelector('option[value="calendar"]').textContent=nba?"Same Eastern date":"Same NFL week";
$("compsModes").addEventListener("click",e=>{const b=e.target.closest("[data-mode]");if(b)setMode(b.dataset.mode)});
$("compsReset").onclick=()=>{state.configs[state.mode]=makeConfig();drawBuilder();render()};
$("compsSeason").onchange=e=>{state.season=Number(e.target.value);render()};
$("compsSample").onchange=e=>{state.sample=e.target.value;render()};
$("compsAlign").onchange=e=>{state.alignment=e.target.value;drawBuilder();render()};
$("compsBuilder").addEventListener("focusin",e=>{if(e.target.matches("[data-search]")){closeSearch(e.target.closest(".comps-search"));drawSearch(e.target)}});
$("compsBuilder").addEventListener("input",e=>{
  const t=e.target;
  if(t.matches("[data-search]"))return drawSearch(t);
  if(t.matches('input[data-field]')){const dest=t.dataset.id?cfg().legs[t.dataset.id]:cfg();dest[t.dataset.field]=Core.number(t.value);render()}
});
$("compsBuilder").addEventListener("change",e=>{
  const t=e.target;if(!t.matches("select[data-field]"))return;
  const dest=t.dataset.id?cfg().legs[t.dataset.id]:cfg();
  dest[t.dataset.field]=t.value;
  if(t.dataset.field==="metric"){dest.line=defaultLine(t.value);if(!t.dataset.id)dest.max=dest.line+(nba?10:25);drawBuilder()}
  if(t.dataset.field==="range")drawBuilder();
  render();
});
$("compsBuilder").addEventListener("click",e=>{
  const add=e.target.closest("[data-add]"),remove=e.target.closest("[data-remove]");
  if(add)return addPlayer(add.dataset.add,add.dataset.group);
  if(remove){const c=cfg(),id=remove.dataset.remove,group=remove.dataset.group;c[group]=c[group].filter(x=>x!==id);delete c.legs[id];drawBuilder();render()}
});
$("compsBuilder").addEventListener("keydown",e=>{
  const search=e.target.closest(".comps-search");if(!search)return;
  const options=[...search.querySelectorAll("[data-add]")],i=options.indexOf(e.target),input=search.querySelector("input");
  if(e.key==="Escape"){closeSearch();input.focus();closeSearch();return}
  if(e.key==="ArrowDown"&&options.length){e.preventDefault();options[(i+1)%options.length].focus()}
  if(e.key==="ArrowUp"&&options.length){e.preventDefault();if(i<=0)input.focus();else options[i-1].focus()}
  if(e.key==="Enter"&&e.target===input&&options.length){e.preventDefault();options[0].click()}
});
document.addEventListener("click",e=>{if(!e.target.closest(".comps-search"))closeSearch()});
document.addEventListener("error",e=>{const img=e.target;if(img.matches?.(".comps-face")&&img.src!==fallback)img.src=fallback;else if(img.matches?.(".comps-face,.comps-team"))img.hidden=true},true);
let lastWidth=0;
if(typeof ResizeObserver!=="undefined")new ResizeObserver(entries=>{const width=Math.round(entries[0].contentRect.width);if(lastWidth&&Math.abs(lastWidth-width)>20&&state.rows.length){const config=buildConfig();if(!config.error)drawChart(state.rows,config)}lastWidth=width}).observe($("compsChart"));
loadData();
})();
