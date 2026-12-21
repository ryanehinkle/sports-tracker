/* Pure comparison engine — shares the generated ESPN schemas with Stats/Model. */
(function(root,factory){
  const core=factory();
  if(typeof module==="object"&&module.exports)module.exports=core;
  else root.CompsCore=core;
})(typeof globalThis!=="undefined"?globalThis:this,function(){
  "use strict";
  const metrics={
    nfl:[
      ["passingYards","Passing yards"],["passingTouchdowns","Passing TDs"],["passingAttempts","Passing attempts"],["passingCompletions","Passing completions"],["passingInterceptions","Interceptions thrown"],["passingLongest","Longest completion"],
      ["rushingYards","Rushing yards"],["rushingAttempts","Rushing attempts"],["rushingTouchdowns","Rushing TDs"],["rushingLongest","Longest rush"],
      ["receivingYards","Receiving yards"],["receptions","Receptions"],["receivingTargets","Receiving targets"],["receivingTouchdowns","Receiving TDs"],["receivingLongest","Longest reception"],
      ["allPurposeYards","Rushing + receiving yards"],["passRushYards","Passing + rushing yards"],["passRushRecYards","Passing + rushing + receiving yards"],["touchdowns","Total TDs (rush + rec)"],
      ["soloTackles","Solo tackles"],["totalTackles","Tackles + assists"],["assistedTackles","Assisted tackles"],["sacks","Sacks"],["defensiveInterceptions","Defensive interceptions"],
      ["fieldGoalsMade","Field goals made"],["fieldGoalsAttempted","Field goals attempted"],["extraPointsMade","Extra points made"],["extraPointsAttempted","Extra points attempted"],["longFieldGoal","Longest field goal"],["kickingPoints","Kicking points"]
    ],
    nba:[
      ["points","Points"],["rebounds","Rebounds"],["assists","Assists"],["threes","3-pointers made"],["pra","Points + rebounds + assists"],["pr","Points + rebounds"],["pa","Points + assists"],["ra","Rebounds + assists"],
      ["steals","Steals"],["blocks","Blocks"],["turnovers","Turnovers"],["minutes","Minutes"],["fgm","Field goals made"],["fga","Field goals attempted"],["tpa","3-pointers attempted"],["ftm","Free throws made"],["fta","Free throws attempted"],["offReb","Offensive rebounds"],["defReb","Defensive rebounds"],["fouls","Personal fouls"],["stocks","Steals + blocks"],["doubleDouble","Double-double"],["tripleDouble","Triple-double"]
    ]
  };
  const parts={allPurposeYards:["rushingYards","receivingYards"],passRushYards:["passingYards","rushingYards"],passRushRecYards:["passingYards","rushingYards","receivingYards"],touchdowns:["rushingTouchdowns","receivingTouchdowns"],pra:["points","rebounds","assists"],pr:["points","rebounds"],pa:["points","assists"],ra:["rebounds","assists"],stocks:["steals","blocks"]};
  const number=v=>v===null||v===undefined||v===""||!Number.isFinite(Number(v))?null:Number(v);
  const round=v=>Math.round(v*1000000)/1000000;
  function stat(game,metric,sport){
    const source=sport==="nba"?game?.stats:game;
    if(!source)return null;
    const direct=number(source[metric]);
    if(direct!==null)return direct;
    if(parts[metric]){
      const values=parts[metric].map(k=>number(source[k]));
      return values.some(v=>v===null)?null:round(values.reduce((a,b)=>a+b,0));
    }
    if(metric==="doubleDouble"||metric==="tripleDouble"){
      const values=["points","rebounds","assists","steals","blocks"].map(k=>number(source[k]));
      return values.includes(null)?null:Number(values.filter(v=>v>=10).length>=(metric==="doubleDouble"?2:3));
    }
    return null;
  }
  const dateFormat=new Intl.DateTimeFormat("en-US",{year:"numeric",month:"2-digit",day:"2-digit",timeZone:"America/New_York"});
  function gameDate(value){
    if(/^\d{4}-\d{2}-\d{2}$/.test(value||""))return value;
    if(!value||!Number.isFinite(Date.parse(value)))return "";
    const p=Object.fromEntries(dateFormat.formatToParts(new Date(value)).map(x=>[x.type,x.value]));
    return p.year+"-"+p.month+"-"+p.day;
  }
  function gameLogs(player,season,current,sport){
    const by=player?.gameLogsBySeason||{};
    const raw=by[String(season)]||(Number(season)===Number(current)?player?.gameLog:[])||[];
    const seen=new Set();
    return raw.filter(g=>{
      if(!g||(sport==="nfl"?!g.played:(!g.stats||g.played===false||!gameDate(g.date))))return false;
      const key=g.eventId|| (sport==="nfl"?g.week:g.date);
      if(key&&seen.has(String(key)))return false;
      if(key)seen.add(String(key));
      return true;
    }).slice().sort((a,b)=>sport==="nfl"?Number(b.week)-Number(a.week):String(b.date).localeCompare(String(a.date)));
  }
  function series(player,metric,season,current,sport){
    return gameLogs(player,season,current,sport).map(game=>({game,value:stat(game,metric,sport)}));
  }
  // Use common calendar slots (NFL week / NBA Eastern game date) or explicit
  // nth-most-recent appearances. Never substitute 0 for an unavailable game/stat.
  function align(lists,sport,alignment){
    if(!lists.length)return [];
    const maps=lists.map(list=>{
      const map=new Map();
      list.forEach((entry,i)=>{
        const key=alignment==="sequence"?i+1:sport==="nfl"?number(entry.game.week):gameDate(entry.game.date);
        if(key!==null&&key!==""&&entry.value!==null&&!map.has(key))map.set(key,entry);
      });
      return map;
    });
    return [...maps[0].keys()].filter(k=>maps.every(m=>m.has(k)))
      .sort((a,b)=>alignment==="sequence"?a-b:sport==="nfl"?b-a:String(b).localeCompare(String(a)))
      .map(key=>({key,entries:maps.map(m=>m.get(key))}));
  }
  function result(value,side,line,max){
    if(!Number.isFinite(value)||!Number.isFinite(line))return null;
    if(side==="range")return Number.isFinite(max)&&max>=line?(value>=line&&value<=max?"hit":"miss"):null;
    if(side==="exact")return value===line?"hit":"miss";
    if(side==="gte")return value>=line?"hit":"miss";
    if(side==="lte")return value<=line?"hit":"miss";
    if(value===line)return "push";
    return (side==="under"?value<line:value>line)?"hit":"miss";
  }
  function calculate(rows,config){
    const {mode,side,line,max,legs=[],group1=0}=config;
    return rows.map(row=>{
      const vals=row.entries.map(e=>e.value);
      if(mode==="head"){
        const a=round(vals.slice(0,group1).reduce((s,v)=>s+v,0));
        const b=round(vals.slice(group1).reduce((s,v)=>s+v,0));
        return {...row,a,b,value:a-b,status:a===b?"tie":a>b?"group1":"group2"};
      }
      if(mode==="or"){
        const results=vals.map((v,i)=>result(v,legs[i].side,legs[i].line));
        const count=results.filter(r=>r==="hit").length;
        return {...row,value:count,results,status:count?"hit":results.includes("push")?"push":"miss"};
      }
      const value=round(vals.reduce((s,v)=>s+v,0));
      return {...row,value,status:result(value,side,line,max)};
    });
  }
  function summary(rows){
    const values=rows.map(r=>r.value);
    const count=status=>rows.filter(r=>r.status===status).length;
    const sorted=values.slice().sort((a,b)=>a-b),mid=Math.floor(sorted.length/2);
    return {total:rows.length,hits:count("hit"),misses:count("miss"),pushes:count("push"),group1:count("group1"),group2:count("group2"),ties:count("tie"),average:values.length?values.reduce((a,b)=>a+b,0)/values.length:null,median:values.length?(values.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2):null};
  }
  return {metrics,number,stat,gameDate,gameLogs,series,align,result,calculate,summary};
});
