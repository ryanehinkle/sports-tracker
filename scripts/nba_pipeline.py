"""NBA-only pregame features, archived event grading, adaptive learning and daily slate picks.

The NFL learner is reused as a fitting implementation, not as a dataset.
Only independently verified real NBA games and pre-tip frozen rows are eligible.
"""
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import learn_model as lm
import numpy as np
from nba_timing import average_hit

ROOT=Path("data/nba-odds-history")
EVENTS=ROOT/"learning"
LEARNING=ROOT/"learning.json"
PICKS=ROOT/"ladder-picks.json"
CENTRAL=ZoneInfo("America/Chicago")
PICK_LEAD_TIME=timedelta(hours=2)

def daily_pick_window(schedule,now):
    """Use the first official scheduled game of the Central-time slate, not the first game with odds."""
    local=now.astimezone(CENTRAL).date()
    tips=[x["tip"] for x in schedule if x["tip"].astimezone(CENTRAL).date()==local]
    first=min(tips) if tips else None
    return first, first-PICK_LEAD_TIME if first else None

METRICS=("points","rebounds","assists","threes","pra","pr","pa","ra","steals","blocks","turnovers","fgm","moneyline","spread","teamTotal","gameTotal")
BASE_FEATURES=list(lm.FEATURES)
NBA_FEATURES=BASE_FEATURES+["margin","minutes","fga","tpa","matchup"]+["market:"+k for k in METRICS]
BASE_VECTOR=lm.feature_vector
DEFAULT_WEIGHTS=(30,22,12,14,14,8)

def load(path,default):
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return default

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value,separators=(",",":"),allow_nan=False)+"\n")
    tmp.replace(path)

def dt(value):
    try:return datetime.fromisoformat(str(value).replace("Z","+00:00")).astimezone(timezone.utc)
    except (ValueError,TypeError):return None

def number(value):
    return lm.safe_num(value)

def num(value,default=0):
    v=number(value)
    return default if v is None else v

def metric(row):
    return row.get("teamMarketType") if row.get("scope")!="player" else row.get("metric")

def norm(name):
    return lm.normalize(name)

def opponent(event,row):
    team=row.get("team") or event.get("homeAbbr")
    return event.get("awayAbbr") if team==event.get("homeAbbr") else event.get("homeAbbr")

def logs(obj,season,cutoff):
    return sorted([g for g in (obj.get("gameLogsBySeason") or {}).get(str(season),[]) if dt(g.get("date")) and dt(g["date"])<cutoff],key=lambda g:g["date"],reverse=True)

def value(row,game):
    s=game.get("stats") or {}
    if row.get("scope")=="player":return number(s.get(row.get("metric")))
    pf,pa=number(s.get("derived.pointsFor")),number(s.get("derived.pointsAgainst"))
    if pf is None or pa is None:return None
    return pf-pa if metric(row) in ("moneyline","spread") else pf+pa if row.get("scope")=="game" else pf

def threshold(row):
    return 0 if metric(row)=="moneyline" else -num(row.get("line")) if metric(row)=="spread" else num(row.get("line"))

def outcome(row,v):
    if v is None:return None
    line=threshold(row);side=row.get("selection")
    if side=="Yes":return "hit" if v>=line else "miss"
    if side=="No":return "hit" if v<line else "miss"
    if v==line:return "push"
    return "hit" if (v<line if side=="Under" else v>line) else "miss"

def rate(row,games):
    results=[outcome(row,value(row,g)) for g in games]
    graded=[r for r in results if r in ("hit","miss")]
    if not graded:return None
    hits=graded.count("hit")
    return {"hits":hits,"total":len(graded),"pct":100*hits/len(graded)}

def percentile(value,values):
    if not values or value is None:return .5
    return (sum(x<value for x in values)+.5*sum(x==value for x in values))/len(values)

def avg(values,default=None):
    vals=[v for v in values if v is not None and math.isfinite(v)]
    return sum(vals)/len(vals) if vals else default

def smooth(rate):
    return (rate["hits"]+1.5)/(rate["total"]+3) if rate and rate["total"] else None

def implied(row):
    return lm.implied_probability(row)

def pair_probabilities(event):
    rows=event.get("props") or []
    groups={}
    for row in rows:
        groups.setdefault(lm.pair_key(str(event.get("id")),row),[]).append(row)
    result={}
    for index,row in enumerate(rows):
        own=implied(row);kind=metric(row)
        other=None
        for candidate in groups[lm.pair_key(str(event.get("id")),row)]:
            if candidate is row:continue
            if kind in ("moneyline","spread"):
                if candidate.get("team")!=row.get("team"):other=candidate;break
            elif candidate.get("selection")=={"Over":"Under","Under":"Over","Yes":"No","No":"Yes"}.get(row.get("selection")):
                other=candidate;break
        result[index]=own/(own+implied(other)) if other else own
    return result

def enrich_event(event,players,teams,season,timing=None):
    cutoff=dt(event.get("commenceTime"))
    if not cutoff:return
    pairs=pair_probabilities(event)
    team_points=[num(t.get("stats",{}).get("pointsAllowedPerGame")) for t in teams.values() if num(t.get("stats",{}).get("games"))>0]
    team_diffs=[num(t.get("stats",{}).get("pointDiffPerGame")) for t in teams.values() if num(t.get("stats",{}).get("games"))>0]
    cached_logs={}
    for index,row in enumerate(event.get("props") or []):
        is_player=row.get("scope")=="player"
        obj=players.get(norm(row.get("player"))) if is_player else teams.get(row.get("team") or event.get("homeAbbr"))
        obj=obj or {}
        opp=opponent(event,row);op=teams.get(opp,{})
        cache_key=(row.get("scope"),row.get("player") or row.get("team") or event.get("homeAbbr"))
        if cache_key not in cached_logs:cached_logs[cache_key]=(logs(obj,season,cutoff),logs(obj,season-1,cutoff))
        cur,prev=cached_logs[cache_key]
        h2h=[g for g in cur+prev if (g.get("opponent") or {}).get("abbreviation")==opp]
        rates={"l5":rate(row,cur[:5]),"l10":rate(row,cur[:10]),"h2h":rate(row,h2h),"current":rate(row,cur),"previous":rate(row,prev)}
        row["hitRates"]=rates
        if is_player:
            row["avgHitTime"]=average_hit(row,obj,cur,timing or {},season,value,outcome,threshold)
        values=[v for g in cur[:10] if (v:=value(row,g)) is not None]
        average=avg(values);sign=-1 if row.get("selection") in ("Under","No") else 1
        margin=(average-threshold(row))*sign if average is not None else None
        sd=math.sqrt(sum((v-average)**2 for v in values)/(len(values)-1)) if len(values)>1 else None
        margin_signal=lm.clamp(lm.sigmoid(margin/max(1.5,sd or abs(average)*.3 or 1)),.05,.95) if margin is not None else .5
        minutes=num(obj.get("minutesPerGame")) if is_player else 0
        fga=num(obj.get("fga"))/max(1,num(obj.get("games"))) if is_player else 0
        tpa=num(obj.get("tpa"))/max(1,num(obj.get("games"))) if is_player else 0
        matchup=.5;samples=0
        if is_player:
            allowed=(op.get("allowedByPosition") or {}).get(row.get("position"),{})
            actual=number(allowed.get(row.get("metric")))
            peers=[x for t in teams.values() if num((p:=(t.get("allowedByPosition") or {}).get(row.get("position"),{})).get("sampleGames"))>=2 and (x:=number(p.get(row.get("metric")))) is not None]
            if actual is not None and len(peers)>=4 and num(allowed.get("sampleGames"))>=2:
                matchup=percentile(actual,peers);samples=num(allowed["sampleGames"])
                if sign<0:matchup=1-matchup
        elif metric(row) in ("moneyline","spread") and len(team_diffs)>=4 and obj and op:
            matchup=lm.clamp(.5+(percentile(number(obj.get("stats",{}).get("pointDiffPerGame")),team_diffs)-percentile(number(op.get("stats",{}).get("pointDiffPerGame")),team_diffs))/2,.05,.95)
            samples=num(op.get("stats",{}).get("games"))
        elif len(team_points)>=4 and op:
            matchup=percentile(number(op.get("stats",{}).get("pointsAllowedPerGame")),team_points)
            if sign<0:matchup=1-matchup
            samples=num(op.get("stats",{}).get("games"))
        row["modelFeatures"]={"average":average,"margin":margin,"marginSignal":margin_signal,"minutes":minutes,"fga":fga,"tpa":tpa,"matchup":matchup,"samples":samples,"usageSignal":lm.clamp(minutes/36,0,1) if is_player else .5,"book":pairs[index]}

def feature_vector(row,book):
    f=row.get("modelFeatures") or {}
    return BASE_VECTOR(row,book)+[num(f.get("marginSignal"),.5),lm.clamp(num(f.get("minutes"))/48,0,1),lm.clamp(num(f.get("fga"))/40,0,1),lm.clamp(num(f.get("tpa"))/25,0,1),num(f.get("matchup"),.5)]+[float(metric(row)==k) for k in METRICS]

def configure_learner():
    lm.HISTORY_DIR=EVENTS;lm.OUT=LEARNING;lm.VERSION=2
    lm.FEATURES=NBA_FEATURES
    lm.FEATURE_LABELS.update({"margin":"Average vs line","minutes":"Minutes per game","fga":"Field-goal attempts","tpa":"Three-point attempts","matchup":"Opponent matchup"})
    lm.FEATURE_LABELS.update({"market:"+k:"NBA "+k for k in METRICS})
    lm.feature_vector=feature_vector
    lm.collect_samples=collect_samples
    lm.fit=fit_vectorized
    lm.market_family=lambda row:str(row.get("market") or metric(row) or "Other")

def collect_samples():
    rows=[];order={}
    for path in sorted(EVENTS.glob("*.json")):
        snap=load(path,{})
        event=snap.get("event") or {}
        eid=str(event.get("espnEventId") or "")
        capture,tip=dt(snap.get("capturedAt")),dt(event.get("commenceTime"))
        if not snap.get("pregameVerified") or not eid or not capture or not tip or capture>=tip:continue
        for row in event.get("props") or []:
            result=(row.get("result") or {}).get("status")
            if result not in ("hit","miss") or not row.get("modelFeatures") or row.get("period")!="fullGame":continue
            order[eid]=event["commenceTime"]
            rows.append({"event":eid,"date":tip.astimezone(CENTRAL).date().isoformat(),"time":event["commenceTime"],"y":float(result=="hit"),"x":feature_vector(row,num(row["modelFeatures"].get("book"),implied(row))),"market":str(row.get("market") or metric(row)),"position":str(row.get("position") or row.get("scope")),"scope":row.get("scope"),"family":(eid,row.get("player") or row.get("team") or "game",metric(row))})
    events=sorted(order,key=lambda e:order[e]);ranks={e:i for i,e in enumerate(events)}
    for row in rows:row["eventRank"]=ranks[row["event"]]
    rows.sort(key=lambda row:row["eventRank"])
    return rows,events

def fit_vectorized(rows,config):
    width=len(NBA_FEATURES)
    if not rows:return {"intercept":0.,"coefficients":[0.]*width,"means":[0.]*width,"stds":[1.]*width,"config":dict(config)}
    x=np.asarray([r["x"] for r in rows],dtype=float);y=np.asarray([r["y"] for r in rows],dtype=float)
    means=x.mean(axis=0);stds=x.std(axis=0);stds[stds<1e-9]=1
    z=(x-means)/stds
    counts=Counter(r["family"] for r in rows)
    family_counts=Counter(e for e,_,_ in counts)
    newest=max(r["eventRank"] for r in rows)
    weights=np.asarray([config["decay"]**(newest-r["eventRank"])/(counts[r["family"]]*family_counts[r["event"]]) for r in rows])
    weights/=weights.sum()
    coef=np.zeros(width);intercept=0.
    for _ in range(180):
        pred=1/(1+np.exp(-np.clip(z@coef+intercept,-20,20)))
        error=(pred-y)*weights
        intercept-=config["lr"]*error.sum()
        coef-=config["lr"]*(z.T@error+config["l2"]*coef)
    return {"intercept":float(intercept),"coefficients":coef.tolist(),"means":means.tolist(),"stds":stds.tolist(),"config":dict(config)}

def probability(row,learning):
    f=row.get("modelFeatures") or {};rates=row.get("hitRates") or {};book=num(f.get("book"),implied(row))
    recent=avg([smooth(rates.get("l5")),smooth(rates.get("l10"))],book)
    season=avg([smooth(rates.get("current")),smooth(rates.get("previous"))],book)
    h2h=smooth(rates.get("h2h"))
    signals=[recent,season,book if h2h is None else h2h,book+(num(f.get("usageSignal"),.5)-.5)*.2,lm.clamp(book+(num(f.get("matchup"),.5)-.5)*.35,.01,.99),num(f.get("marginSignal"),.5)]
    weighted=sum(a*b for a,b in zip(signals,DEFAULT_WEIGHTS))/sum(DEFAULT_WEIGHTS)
    reliability=min(1,num((rates.get("l10") or {}).get("total"))/8)
    base=lm.clamp(book+(weighted-book)*.65*reliability,.02,.98)
    champion=learning.get("champion") or {};blend=num(learning.get("liveBlend"))
    if champion.get("features")==NBA_FEATURES and blend>0:
        base=lm.clamp(base*(1-blend)+lm.predict(champion,{"x":feature_vector(row,book)})*blend,.03,.97)
    edge=base-implied(row)
    score=lm.clamp(100*(.75*base+.25*lm.clamp(.5+edge,0,1))*(.76+.24*reliability),0,100)
    return base,score,edge

def grade_event(event,players,teams,dnp=None):
    eid=str(event.get("espnEventId") or "")
    if not eid:return 0
    graded=0
    for row in event.get("props") or []:
        if (row.get("result") or {}).get("status") in ("hit","miss","push"):continue
        obj=players.get(norm(row.get("player"))) if row.get("scope")=="player" else teams.get(row.get("team") or event.get("homeAbbr"))
        matches=[g for games in ((obj or {}).get("gameLogsBySeason") or {}).values() for g in games if str(g.get("eventId"))==eid]
        if len(matches)!=1:
            if row.get("scope")=="player" and norm(row.get("player")) in (dnp or {}).get(eid,set()):
                row["result"]={"status":"push","reason":"Official DNP"};graded+=1
            continue
        actual=value(row,matches[0]);status=outcome(row,actual)
        if status:
            row["result"]={"status":status,"actual":actual};graded+=1
    return graded

def make_leg(event,row,prob,score):
    leg=dict(row)
    leg.update(eventId=str(event["id"]),espnEventId=str(event["espnEventId"]),commenceTime=event["commenceTime"],homeAbbr=event["homeAbbr"],awayAbbr=event["awayAbbr"],homeTeam=event.get("homeTeam"),awayTeam=event.get("awayTeam"),matchup=event["awayAbbr"]+" @ "+event["homeAbbr"],confidence=score,estimatedProbability=prob,result={"status":"pending"})
    leg["teamName"]=event.get("homeTeam") if row.get("team")==event["homeAbbr"] else event.get("awayTeam") if row.get("team")==event["awayAbbr"] else ""
    leg["key"]="¦".join(str(x) for x in (leg["eventId"],row.get("player") or row.get("team") or row.get("scope"),row.get("market"),row.get("selection"),f"{num(row.get('line')):g}",row.get("proposition") or ""))
    return leg

PICK_RULE_VERSION=2
# Mirrors the NBA UI presets. Hard pricing, size and diversification limits
# remain unchanged at every fallback tier.
PICK_PRESETS={
    "ladder":{"label":"Even Ladder","minLegs":3,"maxLegs":6,"legMin":-1200,"legMax":-280,"totalMin":-110,"totalMax":110,"spread":700,"edge":-20,"history":{"l5":100,"l10":75,"previous":70}},
    "longshot":{"label":"+1000 Sharp","minLegs":3,"maxLegs":5,"legMin":-500,"legMax":250,"totalMin":850,"totalMax":1200,"spread":1000,"edge":0,"history":{"l5":70,"l10":65,"current":55,"previous":55}},
}

def american(decimal):
    return round((decimal-1)*100 if decimal>=2 else -100/(decimal-1))

def pick_tiers(kind):
    exact=PICK_PRESETS[kind]["history"]
    if kind=="ladder":
        return [("Exact Even Ladder",exact,-20),("Relaxed history",{"l5":80,"l10":65,"previous":55},-20),("Relaxed history II",{"l5":80,"l10":60,"previous":45},-20),("Relaxed history III",{"l5":60,"l10":55,"previous":40},-20)]
    return [("Exact +1000 Sharp",exact,0),("Relaxed history",{"l5":60,"l10":60,"current":50,"previous":50},0),("Relaxed edge",{"l5":60,"l10":60,"current":50,"previous":50},-5),("Relaxed history II",{"l5":60,"l10":50,"current":45,"previous":45},-10)]

def meets_history(row,minimums):
    for key,minimum in minimums.items():
        rate=(row.get("hitRates") or {}).get(key) or {}
        pct=number(rate.get("pct"))
        if pct is None or pct<minimum:return False
    return True

def select_pick(events,learning,kind):
    rule=PICK_PRESETS[kind]
    low=lm.american_to_decimal(rule["totalMin"]);high=lm.american_to_decimal(rule["totalMax"])
    scored=[]
    for event in events:
        options=[]
        for row in event.get("props") or []:
            odds=number(row.get("odds"))
            if odds is None or not rule["legMin"]<=odds<=rule["legMax"] or abs(odds)<100 or row.get("period")!="fullGame":continue
            d=lm.american_to_decimal(odds)
            if not d or d<=1 or d>high:continue
            rates=row.get("hitRates") or {}
            if num((rates.get("l10") or {}).get("total"))<5:continue
            prob,score,edge=probability(row,learning)
            if not all(math.isfinite(x) for x in (prob,score,edge)):continue
            options.append((row,d,prob,score,edge,odds))
        scored.append((event,options))
    for tier,history,min_edge in pick_tiers(kind):
        # Keep a diverse price frontier for each game. One leg per game avoids
        # using independent odds on correlated same-game combinations.
        grouped=[]
        for event,options in scored:
            bands={}
            for item in sorted(options,key=lambda x:(-x[2],-x[3],str(x[0].get("marketId")),str(x[0].get("selectionId")))):
                row,d,prob,score,edge,odds=item
                if edge*100+1e-9<min_edge or not meets_history(row,history):continue
                bucket=bands.setdefault(odds,[])
                if len(bucket)<3:bucket.append(item)
            grouped.append((event,[x for bucket in bands.values() for x in bucket]))
        if sum(bool(options) for _,options in grouped)<rule["minLegs"]:continue
        beam=[(1.,1.,0.,[],None,None,frozenset())];best=None;best_key=None
        for event,options in grouped:
            expanded=list(beam)
            for dec,prob,score,legs,omin,omax,players in beam:
                if len(legs)>=rule["maxLegs"]:continue
                for row,d,p,s,edge,odds in options:
                    next_dec=dec*d
                    if next_dec>high+1e-9:continue
                    lo=odds if omin is None else min(omin,odds)
                    hi=odds if omax is None else max(omax,odds)
                    if hi-lo>rule["spread"]:continue
                    player=norm(row.get("player"))
                    if player and player in players:continue
                    newlegs=legs+[(event,row,p,s)]
                    node=(next_dec,prob*p,score+s,newlegs,lo,hi,players|{player} if player else players)
                    expanded.append(node)
                    if len(newlegs)>=rule["minLegs"] and low-1e-9<=next_dec<=high+1e-9:
                        # Highest joint modeled hit rate, then average score,
                        # with closeness to target as a tie breaker.
                        key=(node[1],node[2]/len(newlegs),-abs(next_dec-(2 if kind=="ladder" else 11)))
                        if best_key is None or key>best_key:best=node;best_key=key
            bins={}
            for node in expanded:
                # Include odds extrema in the beam state so a seemingly strong
                # partial slip cannot crowd out all compatible alternatives.
                key=(len(node[3]),round(math.log(node[0])*65),None if node[4] is None else int(node[4]//100),None if node[5] is None else int(node[5]//100))
                bucket=bins.setdefault(key,[])
                bucket.append(node)
            beam=[n for group in bins.values() for n in sorted(group,key=lambda x:(-x[1],-x[2]))[:2]]
            beam=sorted(beam,key=lambda x:(-x[1],-x[2]))[:7000]
        if best:
            d,p,s,rows,lo,hi,_=best
            legs=[make_leg(event,row,prob,score) for event,row,prob,score in rows]
            # Recheck hard constraints before publishing; no emergency bypass.
            if not (rule["minLegs"]<=len(legs)<=rule["maxLegs"] and rule["totalMin"]<=american(d)<=rule["totalMax"] and hi-lo<=rule["spread"]):continue
            return {"kind":kind,"odds":american(d),"confidence":s/len(legs),"estimatedProbability":p,"legs":legs,"status":"pending","targetOdds":"~+100" if kind=="ladder" else "~+1000","selectionTier":tier,"ruleVersion":PICK_RULE_VERSION,"constraints":{**rule,"historyUsed":history,"edgeUsed":min_edge},"legOddsSpread":hi-lo}
    return None


MANUAL_LOCKS=Path("data/manual-nba-picks")

def import_manual_locks(picks):
    """A repository file is the canonical owner-approved selection.
    Preserve the graded copy across refreshes and never regenerate its legs.
    """
    picks.setdefault("picks",[])
    for path in sorted(MANUAL_LOCKS.glob("*.json")):
        record=load(path,{})
        pick=record.get("pick") or {}
        kind,date=pick.get("kind"),pick.get("date")
        locked=dt(pick.get("lockedAt"))
        legs=pick.get("legs") or []
        if record.get("schemaVersion")!=1 or not pick.get("manualLocked") or kind not in ("ladder","longshot") or not isinstance(date,str) or path.name!=f"{date}-{kind}.json" or not locked or not legs:continue
        if locked.astimezone(CENTRAL).date().isoformat()!=date:continue
        if any(not leg.get("espnEventId") or not dt(leg.get("commenceTime")) or dt(leg["commenceTime"])<=locked or dt(leg["commenceTime"]).astimezone(CENTRAL).date().isoformat()!=date for leg in legs):continue
        old=next((x for x in picks["picks"] if x.get("date")==date and x.get("kind")==kind),None)
        if old and old.get("manualLocked") and old.get("lockedAt")==pick.get("lockedAt"):continue
        if old:
            picks.setdefault("superseded",[]).append({**old,"supersededAt":pick["lockedAt"],"reason":"Owner manual lock"})
            picks["picks"].remove(old)
        picks["picks"].append(pick)
        picks["prepared"]=[x for x in picks.get("prepared",[]) if (x.get("date"),x.get("kind"))!=(date,kind)]
        print(f"Imported shared NBA {kind} lock for {date}")

def sync_manual_archives(picks):
    """Store the owner-approved pick in the frozen day archive; retain the
    original pregame board and update only the selected slip and its grades."""
    for pick in picks.get("picks",[]):
        if not pick.get("manualLocked"):continue
        path=ROOT/(pick["date"]+".json")
        snap=load(path,{})
        if not snap.get("pregameVerified"):continue
        frozen=snap.setdefault("ladderSnapshot",{"picks":[]}).setdefault("picks",[])
        previous=next((p for p in frozen if p.get("date")==pick["date"] and p.get("kind")==pick["kind"]),None)
        if previous==pick:continue
        if previous:frozen.remove(previous)
        frozen.append(pick);save(path,snap)


def promote_prepared(picks,now):
    """Promote the exact staged selections; never reselect after their release."""
    pending=[]
    for pick in picks.get("prepared",[]):
        if pick.get("ruleVersion")!=PICK_RULE_VERSION:continue
        target=dt(pick.get("scheduledPublishAt"))
        if not target or now<target:
            pending.append(pick);continue
        if not any(p.get("date")==pick.get("date") and p.get("kind")==pick.get("kind") for p in picks["picks"]):
            picks["picks"].append(pick)
    picks["prepared"]=pending

def update_daily_release(payload,stats,teams_payload,learning,picks,now,first,publish_at):
    local=now.astimezone(CENTRAL).date().isoformat()
    picks.setdefault("picks",[])
    promote_prepared(picks,now)
    picks["schedule"]={"date":local,"firstGameAt":first.isoformat() if first else None,"publishAt":publish_at.isoformat() if publish_at else None,"leadMinutes":120}
    if not first or not publish_at:return
    # Cached data may be used for the recovery job, but only verified, not-yet-started events.
    events=[e for e in payload.get("events",[]) if e.get("verifiedNBA") and e.get("espnEventId") and dt(e.get("commenceTime")) and dt(e["commenceTime"])>now and dt(e["commenceTime"]).astimezone(CENTRAL).date().isoformat()==local]
    path=ROOT/(local+".json")
    snap=load(path,{})
    obsolete={p.get("kind"):p for p in picks["picks"] if p.get("date")==local and not p.get("manualLocked") and p.get("ruleVersion")!=PICK_RULE_VERSION and p.get("legs") and all(dt(l.get("commenceTime")) and dt(l["commenceTime"])>now for l in p["legs"])}
    published={p.get("kind") for p in picks["picks"] if p.get("date")==local and p.get("kind") not in obsolete}
    staged={p.get("kind"):p for p in picks.get("prepared",[]) if p.get("date")==local}
    # Stage early enough that a delayed scheduled run cannot delay website visibility.
    # Refresh the candidate until 20 minutes before release, then freeze it.
    changed=False
    if events:
        for kind in ("ladder","longshot"):
            if kind in published:continue
            if kind in staged and staged[kind].get("ruleVersion")==PICK_RULE_VERSION and now>=publish_at-timedelta(minutes=20):continue
            pick=select_pick(events,learning,kind)
            if not pick:
                print(f"NBA {kind}: no slip meets bounded preset tiers")
                if kind in obsolete:
                    old=obsolete[kind]
                    picks.setdefault("superseded",[]).append({**old,"supersededAt":now.isoformat(),"reason":"Invalid legacy preset constraints"})
                    picks["picks"]=[x for x in picks["picks"] if x is not old]
                    changed=True
                continue
            pick.update(date=local,createdAt=now.isoformat(),scheduledPublishAt=publish_at.isoformat(),slotLabel="Remaining slate" if now>=first else "Daily NBA slate",slotOrder=0)
            if now>=publish_at:
                if kind in obsolete:
                    old=obsolete[kind]
                    picks.setdefault("superseded",[]).append({**old,"supersededAt":now.isoformat(),"reason":"Corrected preset constraints before tipoff"})
                    picks["picks"]=[x for x in picks["picks"] if x is not old]
                picks["picks"].append(pick);published.add(kind)
            else:
                picks["prepared"]=[p for p in picks.get("prepared",[]) if not (p.get("date")==local and p.get("kind")==kind)]+[pick]
                staged[kind]=pick
            changed=True
    if changed or (now>=publish_at and (published or staged) and not snap.get("pregameVerified")):
        # Match the staged model to the data used for selection. Do not replace a released snapshot.
        if not snap.get("pregameVerified") or now<publish_at:
            if path.exists() and not snap.get("pregameVerified"):save(ROOT/"legacy"/path.name,snap)
            snap={"date":local,"pregameVerified":True,"capturedAt":payload.get("updatedAt") or now.isoformat(),"events":events,"statsSnapshot":stats,"teamSnapshot":teams_payload,"learningSnapshot":learning}
        frozen=[p for p in picks["picks"] if p.get("date","")<=local]+[p for p in picks.get("prepared",[]) if p.get("date")==local]
        snap["ladderSnapshot"]={"picks":frozen}
        snap["scheduledPublishAt"]=publish_at.isoformat()
        save(path,snap)
    print(f"NBA release: {local}, first {first}, target {publish_at}, published {sorted(published)}, staged {sorted(staged)}")

def fast_release(now=None):
    """Release using the last verified board, before the expensive stats refresh."""
    now=now or datetime.now(timezone.utc)
    picks=load(PICKS,{"picks":[]})
    import_manual_locks(picks)
    payload=load(Path("data/nba-odds.json"),{})
    schedule=picks.get("schedule") or {}
    first=dt(schedule.get("firstGameAt")) if schedule.get("date")==now.astimezone(CENTRAL).date().isoformat() else None
    if not first:
        verified=[dt(e.get("commenceTime")) for e in payload.get("events",[]) if e.get("verifiedNBA") and e.get("espnEventId")]
        first=min((tip for tip in verified if tip and tip.astimezone(CENTRAL).date()==now.astimezone(CENTRAL).date()),default=None)
    if not first:
        promote_prepared(picks,now);sync_manual_archives(picks);save(PICKS,picks);return
    # Do not generate using the cached board if the regular refresh has time to
    # replace it; stage or recover only when the data is from the current slate.
    update_daily_release(payload,load(Path("data/nba-stats.json"),{}),load(Path("data/nba-team-stats.json"),{}),load(LEARNING,{}),picks,now,first,first-PICK_LEAD_TIME)
    sync_manual_archives(picks)
    save(PICKS,picks)
    update_archive_index(now)

def update_archive_index(now):
    days=[]
    for path in sorted(ROOT.glob("20??-??-??.json"),reverse=True):
        snap=load(path,{})
        target=dt(snap.get("scheduledPublishAt"))
        if not snap.get("pregameVerified") or (target and target>now):continue
        days.append({"date":path.stem,"file":path.name,"events":len(snap.get("events") or [])})
    save(ROOT/"index.json",{"days":days})

def run(payload,stats,teams_payload,schedule,now):
    ROOT.mkdir(parents=True,exist_ok=True);EVENTS.mkdir(parents=True,exist_ok=True)
    players={norm(p.get("name")):p for p in stats.get("players") or []}
    teams={t.get("abbreviation"):t for t in teams_payload.get("teams") or []}
    season=int(stats.get("season") or 2027)
    events=payload.get("events") or []
    timing=load(ROOT/"hit-timing.json",{}).get("events",{})
    gamecache=load(Path("data/nba-game-cache.json"),{}).get("games",{})
    dnp={eid:{norm(p.get("name")) for p in g.get("dnp",[]) if p.get("name")} for eid,g in gamecache.items()}
    for event in events:enrich_event(event,players,teams,season,timing)
    # Each actual event has one rolling pregame observation. Once the tip
    # passes it is never replaced; only its result fields may be updated.
    for event in events:
        tip=dt(event.get("commenceTime"))
        if event.get("verifiedNBA") and event.get("espnEventId") and tip and now<tip:
            save(EVENTS/(str(event["espnEventId"])+".json"),{"pregameVerified":True,"capturedAt":now.isoformat(),"event":event})
    graded=0
    for path in EVENTS.glob("*.json"):
        snap=load(path,{});event=snap.get("event") or {}
        tip=dt(event.get("commenceTime"))
        if not tip or tip>=now:continue
        count=grade_event(event,players,teams,dnp)
        if count:save(path,snap);graded+=count
    configure_learner()
    learning=load(LEARNING,{})
    if graded or not learning:
        lm.main()
        learning=load(LEARNING,{})
    picks=load(PICKS,{"picks":[]})
    import_manual_locks(picks)
    promote_prepared(picks,now)
    for pick in picks["picks"]:
        for leg in pick.get("legs") or []:
            if (leg.get("result") or {}).get("status") in ("hit","miss","push"):continue
            event={"espnEventId":leg.get("espnEventId"),"homeAbbr":leg.get("homeAbbr"),"props":[leg]}
            grade_event(event,players,teams,dnp)
        statuses=[(r.get("result") or {}).get("status","pending") for r in pick.get("legs") or []]
        pick["status"]="miss" if "miss" in statuses else "pending" if not statuses or "pending" in statuses else "push" if "push" in statuses else "hit"
    first,publish_at=daily_pick_window(schedule,now)
    update_daily_release(payload,stats,teams_payload,learning,picks,now,first,publish_at)
    sync_manual_archives(picks)
    save(PICKS,picks)
    days=[]
    for path in sorted(ROOT.glob("20??-??-??.json"),reverse=True):
        snap=load(path,{})
        target=dt(snap.get("scheduledPublishAt"))
        if not snap.get("pregameVerified") or (target and target>now):continue
        dirty=False
        for event in snap.get("events") or []:dirty=bool(grade_event(event,players,teams,dnp)) or dirty
        if dirty:save(path,snap)
        days.append({"date":path.stem,"file":path.name,"events":len(snap.get("events") or [])})
    save(ROOT/"index.json",{"days":days})
    print(f"NBA pipeline: {graded} newly graded frozen legs, {learning.get('completedGames',0)} learned games, {len(picks['picks'])} published picks")

if __name__=="__main__":fast_release()
