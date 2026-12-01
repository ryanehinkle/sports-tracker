import json
import re
from functools import lru_cache
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from curl_cffi import requests as curl_requests

STATS = Path("data/nfl-stats.json")
OUT = Path("data/nfl-hit-timing.json")
SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
SUMMARY_FALLBACK = "https://site.web.api.espn.com/apis/site/v2/sports/football/nfl/summary"
CORE_PLAYS = "https://sports.core.api.espn.com/v2/sports/football/nfl/leagues/nfl/events/{event}/competitions/{event}/plays"
TIMEOUT = 30
MAX_WORKERS = 12
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/153.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Origin": "https://www.espn.com",
    "Referer": "https://www.espn.com/",
}

BASE_METRICS = (
    "receptions", "receivingYards", "rushingYards", "rushingAttempts",
    "passingYards", "passingAttempts", "passingCompletions", "passingTouchdowns",
    "receivingTouchdowns", "rushingTouchdowns", "passingInterceptions",
    "passingLongest", "receivingLongest", "rushingLongest",
    "soloTackles", "totalTackles", "sacks", "defensiveInterceptions",
    "fieldGoalsMade", "kickingPoints",
)
DERIVED_METRICS = ("touchdowns", "allPurposeYards", "passRushYards", "passRushRecYards")
ALL_METRICS = BASE_METRICS + DERIVED_METRICS
TIMING_REVISION = 6
COMBINATIONS = {"touchdowns":("rushingTouchdowns","receivingTouchdowns"),"allPurposeYards":("rushingYards","receivingYards"),"passRushYards":("passingYards","rushingYards"),"passRushRecYards":("passingYards","rushingYards","receivingYards")}



def number(value):
    try:
        if value in (None, "", "--", "-"):
            return 0
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return 0


def fetch_summary(event_id):
    errors = []
    params = {"event": str(event_id)}
    for attempt in range(3):
        try:
            response = requests.get(SUMMARY, params=params, headers=UA, timeout=TIMEOUT)
            response.raise_for_status()
            payload=response.json()
            if summary_plays(payload):return payload
            raise ValueError('ESPN summary returned no play-by-play')
        except Exception as exc:
            errors.append(exc)
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))

    for url in (SUMMARY, SUMMARY_FALLBACK):
        try:
            response = curl_requests.get(
                url,
                params=params,
                headers=UA,
                impersonate="chrome120",
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            payload=response.json()
            if summary_plays(payload):return payload
            raise ValueError('ESPN summary returned no play-by-play')
        except Exception as exc:
            errors.append(exc)

    raise RuntimeError(" / ".join(str(x) for x in errors[-3:]))


def summary_plays(payload):
    plays = payload.get("plays")
    if isinstance(plays, list) and plays:
        return plays

    rows = []
    drives = payload.get("drives") or {}
    for drive in drives.get("previous") or []:
        rows.extend(drive.get("plays") or [])
    current = drives.get("current")
    if isinstance(current, dict):
        rows.extend(current.get("plays") or [])
    return rows


def fetch_core_plays(event_id):
    """Independent ESPN play collection fallback; never infer a missing clock."""
    url=CORE_PLAYS.format(event=event_id)
    rows=[]
    for page in range(1,12):
        response=requests.get(url,params={"limit":300,"page":page,"lang":"en","region":"us"},headers=UA,timeout=TIMEOUT)
        response.raise_for_status()
        payload=response.json()
        items=payload.get("items") or []
        if not items:break
        # Core collections may contain references instead of inline plays.
        # Resolve only ESPN play URLs, never arbitrary embedded references.
        for item in items:
            if "text" not in item and "shortText" not in item and item.get("$ref"):
                ref=str(item["$ref"])
                if ref.startswith("http://sports.core.api.espn.com/"):ref="https://"+ref[len("http://"):]
                if not ref.startswith("https://sports.core.api.espn.com/"):continue
                response=requests.get(ref,headers=UA,timeout=TIMEOUT)
                response.raise_for_status()
                item=response.json()
            if isinstance(item,dict):rows.append(item)
        if page>=int(payload.get("pageCount") or 1):break
    return {"plays":rows}


def role_text(participant):
    role = participant.get("type")
    if isinstance(role, str):
        return role.lower()
    if isinstance(role, dict):
        return str(
            role.get("text")
            or role.get("name")
            or role.get("abbreviation")
            or role.get("id")
            or ""
        ).lower()
    return str(participant.get("role") or "").lower()


def athlete_id(participant):
    athlete = participant.get("athlete") or {}
    if isinstance(athlete, dict):
        if athlete.get("id"):
            return str(athlete["id"])
        ref = str(athlete.get("$ref") or "")
        match = re.search(r"/athletes/(\d+)", ref)
        if match:
            return match.group(1)
    return str(participant.get("athleteId") or participant.get("id") or "")


def participant_roles(play):
    roles = {}
    for participant in play.get("participants") or []:
        pid = athlete_id(participant)
        if not pid:
            continue
        roles.setdefault(pid, []).append(role_text(participant))
    return roles



def clean_player_name(value):
    text = re.sub(r"\b(Jr|Sr|II|III|IV)\.?\b", "", str(value or ""), flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=4096)
def compact_name_pattern(name):
    clean = clean_player_name(name)
    parts = clean.split()
    if len(parts) < 2:
        return None
    first = parts[0]
    last = " ".join(parts[1:])
    last_pattern = re.escape(last)
    last_pattern = last_pattern.replace(r"\ ", r"\s+")
    last_pattern = last_pattern.replace(r"\-", r"[-\s]?")
    last_pattern = last_pattern.replace(r"\'", r"['’]?")
    return re.compile(r"\b" + re.escape(first[0]) + r"\.?\s*" + last_pattern + r"\b", re.IGNORECASE)


@lru_cache(maxsize=4096)
def full_name_pattern(name):
    clean = clean_player_name(name)
    if not clean:
        return None
    pattern = re.escape(clean)
    pattern = pattern.replace(r"\ ", r"\s+")
    pattern = pattern.replace(r"\-", r"[-\s]?")
    pattern = pattern.replace(r"\'", r"['’]?")
    return re.compile(r"\b" + pattern + r"\b", re.IGNORECASE)


def infer_text_roles(play, player_names):
    """Recognize both abbreviated and full names in both ESPN descriptions.
    Strip the leading clock and do not mistake defensive credits for rushers.
    """
    texts = [str(play.get(k) or "") for k in ("text","shortText","alternativeText")]
    kind=play_type_text(play)
    roles={}
    def add(pid,role):
        if role not in roles.setdefault(pid,[]):roles[pid].append(role)
    for pid,name in player_names.items():
        patterns=[p.pattern for p in (full_name_pattern(name),compact_name_pattern(name)) if p]
        if not patterns:continue
        pattern="(?:"+"|".join(patterns)+")"
        for raw in texts:
            if not raw or not re.search(pattern,raw,re.I):continue
            body=re.sub(r"^\s*\([^)]*\)\s*","",raw)
            body=re.sub(r"^\s*(?:\d{1,2}:\d{2}\s*)","",body)
            main=body.split(" PENALTY",1)[0]
            if re.search(r"^\s*"+pattern+r"\s+(?:pass(?:es|ed)?|throws)\b",main,re.I):add(pid,"passer")
            if re.search(r"\b(?:to|intended for)\s+"+pattern,main,re.I) and re.search(r"\bpass\b|pass reception|completion",kind+" "+main,re.I):add(pid,"receiver")
            if re.search(r"^\s*"+pattern+r"\s+(?:rush(?:es|ed)?|run(?:s)?|scrambl(?:es|ed)|kneel(?:s|ed)?|left|right|up the middle|to\s+\w+)",main,re.I) and not re.search(r"^\s*"+pattern+r"\s+pass",main,re.I):add(pid,"rusher")
            if re.search(r"^\s*"+pattern,main,re.I) and re.search(r"\brush\b|rushing|scramble|kneel",kind,re.I):add(pid,"rusher")
            if re.search(r"^\s*"+pattern+r".*?\b(?:field goal|extra point|PAT)\b",main,re.I):add(pid,"kicker")
            if re.search(r"\bintercepted(?:\s+by)?\s+"+pattern,main,re.I):add(pid,"interceptor")
            if re.search(r"\bsacked(?:.*?\bby)?\s+"+pattern,main,re.I):add(pid,"sacker")
            for clause in re.findall(r"\(([^()]*)\)",main):
                if not re.search(pattern,clause,re.I) or re.search(r"\b(?:penalty|injured|reported|eligible|challenge|replay|review)\b",clause,re.I):continue
                if re.search(r"\b(?:tackle|rush|run|pass|sack)\b",kind,re.I):
                    names=[other for other,nm in player_names.items() if any(p and p.search(clause) for p in (full_name_pattern(nm),compact_name_pattern(nm)))]
                    add(pid,"tackler")
                    if len(set(names))>1:add(pid,"assist")
    return roles


def merge_roles(primary, secondary):
    out = {pid: list(values) for pid, values in primary.items()}
    for pid, values in secondary.items():
        out.setdefault(pid, [])
        for value in values:
            if value not in out[pid]:
                out[pid].append(value)
    return out


def has_role(roles, player_id, needles):
    values = roles.get(str(player_id), [])
    return any(
        any(str(needle).lower() in role for needle in needles)
        for role in values
    )


def any_role(roles, needles):
    return any(
        any(any(str(needle).lower() in role for needle in needles) for role in role_list)
        for role_list in roles.values()
    )


def play_type_text(play):
    value = play.get("type")
    if isinstance(value, str):
        return value.lower()
    if isinstance(value, dict):
        return str(value.get("text") or value.get("name") or value.get("abbreviation") or "").lower()
    return ""


def play_yards(play, text_first=False):
    direct = play.get("statYardage")
    try:
        if not text_first and direct is not None and direct != "":
            return float(direct)
    except (TypeError, ValueError):
        pass

    text = str(play.get("text") or play.get("shortText") or "")
    match = re.search(r"\bfor\s+(-?\d+)\s+yards?\b", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    match = re.search(r"\bfor a loss of\s+(\d+)\s+yards?\b", text, flags=re.IGNORECASE)
    if match:
        return -float(match.group(1))
    if re.search(r"\bfor no gain\b", text, flags=re.IGNORECASE):
        return 0.0
    if text_first and direct is not None:return number(direct)
    return 0.0


def clean_value(value):
    if abs(value - round(value)) < 1e-9:
        return int(round(value))
    return round(value, 2)


def append_timeline(timelines, metric, value, quarter, clock):
    value = clean_value(float(value))
    rows = timelines.setdefault(metric, [])
    if rows and abs(float(rows[-1][0]) - float(value)) < 1e-9:
        return
    rows.append([value, int(quarter or 0), str(clock or "")])


def derived_values(state):
    return {
        "touchdowns": state["rushingTouchdowns"] + state["receivingTouchdowns"],
        "allPurposeYards": state["rushingYards"] + state["receivingYards"],
        "passRushYards": state["passingYards"] + state["rushingYards"],
        "passRushRecYards": state["passingYards"] + state["rushingYards"] + state["receivingYards"],
    }


def parse_event(payload, wanted_players, mode='hybrid', text_yards=False):
    player_names = {str(pid): str(name or "") for pid, name in wanted_players.items()}
    wanted = set(player_names)
    states = {pid: {metric: 0.0 for metric in BASE_METRICS} for pid in wanted}
    timelines = {pid: {} for pid in wanted}

    seen = set()
    plays=summary_plays(payload)
    # Some alternate feeds reverse the list. Preserve the provider's ordering
    # at identical timestamps; sort by period/clock otherwise.
    def play_order(pair):
        i,p=pair
        q=p.get("period") or {}
        q=q.get("number") if isinstance(q,dict) else q
        c=p.get("clock") or {}
        c=c.get("displayValue") if isinstance(c,dict) else c
        return (*(timing_order(q,c) or (999,0)),i)
    for _,play in sorted(enumerate(plays),key=play_order):
        identity = str(play.get("id") or play.get("sequenceNumber") or "")
        if identity and identity in seen:continue
        if identity:seen.add(identity)
        text = str(play.get("text") or play.get("shortText") or "")
        context = (play_type_text(play) + " " + text).lower()
        if re.search(r"\bno play\b", context):
            continue

        structured=participant_roles(play)
        inferred=infer_text_roles(play,player_names) if mode!="structured" else {}
        roles=structured if mode=="structured" else inferred if mode=="text" else merge_roles(structured,inferred)
        if not roles:
            continue

        quarter_value = play.get("period") or {}
        if isinstance(quarter_value, dict):
            quarter = int(number(quarter_value.get("number")))
        else:
            quarter = int(number(quarter_value))
        clock_value = play.get("clock") or {}
        clock = (
            str(clock_value.get("displayValue") or "")
            if isinstance(clock_value, dict)
            else str(clock_value or "")
        )
        if timing_order(quarter,clock) is None:continue
        yards = play_yards(play,text_yards)
        pass_play = bool(re.search(r"\bpass(?:es|ed|ing)?\b|interception|completion", context))
        receiver_on_play = any_role(roles, ("receiver", "reception"))
        # ESPN's summary feed often omits the receiver participant even when the
        # pass text itself is clearly a completion. Passer totals can be safely
        # reconstructed from the play result text, then final-stat validation
        # below rejects any game that does not reconcile exactly.
        completion = pass_play and not re.search(
            r"incomplete|intercepted|interception|\bsack\b", context
        ) and (
            receiver_on_play
            or "complete" in context
            or bool(re.search(r"\bto\s+[A-Z][\w.\'-]+", str(play.get("text") or "")+" "+str(play.get("shortText") or ""), re.I))
            or bool(re.search(r"\bpass reception\b|\bpass complete\b", context))
        )
        touchdown = bool(play.get("scoringPlay")) and "touchdown" in context

        touched = set()
        for pid in wanted:
            state = states[pid]
            before_derived = derived_values(state)
            changed = set()

            is_passer = has_role(roles, pid, ("passer",))
            is_receiver = has_role(roles, pid, ("receiver", "reception"))
            is_rusher = has_role(roles, pid, ("rusher", "rush"))
            is_kicker = has_role(roles, pid, ("kicker",))
            is_sacker = has_role(roles, pid, ("sacker", "sack"))
            is_interceptor = has_role(roles, pid, ("interceptor",))
            is_tackler = has_role(roles, pid, ("tackler", "tackle"))
            is_assist_tackler = has_role(roles, pid, ("assist", "assisted"))

            if is_passer and pass_play and not re.search(r"\bsack\b", context):
                state["passingAttempts"] += 1
                changed.add("passingAttempts")
                if completion:
                    state["passingCompletions"] += 1
                    state["passingYards"] += yards
                    state["passingLongest"] = max(state["passingLongest"], max(0.0, yards))
                    changed.update(("passingCompletions", "passingYards", "passingLongest"))
                if touchdown and completion:
                    state["passingTouchdowns"] += 1
                    changed.add("passingTouchdowns")
                if re.search(r"intercepted|interception", context):
                    state["passingInterceptions"] += 1
                    changed.add("passingInterceptions")

            if is_receiver and completion:
                state["receptions"] += 1
                state["receivingYards"] += yards
                state["receivingLongest"] = max(state["receivingLongest"], max(0.0, yards))
                changed.update(("receptions", "receivingYards", "receivingLongest"))
                if touchdown:
                    state["receivingTouchdowns"] += 1
                    changed.add("receivingTouchdowns")

            if is_rusher:
                state["rushingAttempts"] += 1
                state["rushingYards"] += yards
                state["rushingLongest"] = max(state["rushingLongest"], max(0.0, yards))
                changed.update(("rushingAttempts", "rushingYards", "rushingLongest"))
                if touchdown:
                    state["rushingTouchdowns"] += 1
                    changed.add("rushingTouchdowns")

            if is_kicker and "field goal" in context and not re.search(r"no good|missed|blocked", context):
                if bool(play.get("scoringPlay")) or re.search(r"\bgood\b", context):
                    state["fieldGoalsMade"] += 1
                    state["kickingPoints"] += 3
                    changed.update(("fieldGoalsMade", "kickingPoints"))

            if is_kicker and re.search(r"extra point|\bpat\b", context) and not re.search(r"no good|missed|blocked", context):
                if bool(play.get("scoringPlay")) or re.search(r"\bgood\b", context):
                    state["kickingPoints"] += 1
                    changed.add("kickingPoints")

            if is_sacker:
                state["sacks"] += 1
                changed.add("sacks")

            if is_interceptor and "intercept" in context:
                state["defensiveInterceptions"] += 1
                changed.add("defensiveInterceptions")

            if is_tackler:
                state["totalTackles"] += 1
                changed.add("totalTackles")
                if not is_assist_tackler:
                    state["soloTackles"] += 1
                    changed.add("soloTackles")

            if not changed:
                continue

            touched.add(pid)
            for metric in changed:
                append_timeline(timelines[pid], metric, state[metric], quarter, clock)

            after_derived = derived_values(state)
            for metric, value in after_derived.items():
                if abs(float(value) - float(before_derived[metric])) > 1e-9:
                    append_timeline(timelines[pid], metric, value, quarter, clock)

    return {pid: timelines[pid] for pid in wanted}


def expected_value(game, metric):
    if metric == "touchdowns":
        return number(game.get("rushingTouchdowns")) + number(game.get("receivingTouchdowns"))
    if metric == "allPurposeYards":
        return number(game.get("rushingYards")) + number(game.get("receivingYards"))
    if metric == "passRushYards":
        return number(game.get("passingYards")) + number(game.get("rushingYards"))
    if metric == "passRushRecYards":
        return (
            number(game.get("passingYards"))
            + number(game.get("rushingYards"))
            + number(game.get("receivingYards"))
        )
    return number(game.get(metric))



def timing_order(q,clock):
    try:
        q=int(q);s=str(clock)
        if ":" in s:
            a,b=s.split(":",1);left=int(a)*60+float(b)
        else:left=float(s)
        if q<1 or not 0<=left<=900:return None
        return (q,-left)
    except (ValueError,TypeError):return None

def merge_verified_components(game,valid):
    for metric,parts in COMBINATIONS.items():
        if any(abs(expected_value(game,k))>1e-9 and not valid.get(k) for k in parts):continue
        changes={}
        for k in parts:
            for value,q,clock in valid.get(k,[]):
                order=timing_order(q,clock)
                if order is not None:
                    entry=changes.setdefault(order,{"q":q,"clock":clock,"values":{}})
                    entry["values"][k]=value
        totals={k:0 for k in parts};rows=[]
        for _,item in sorted(changes.items()):
            totals.update(item["values"])
            append_timeline({metric:rows},metric,sum(totals.values()),item["q"],item["clock"])
        if rows and abs(number(rows[-1][0])-expected_value(game,metric))<=.01:
            valid[metric]=rows
    return valid

def validate_player_timelines(raw_timelines, game):
    valid = {}
    for metric in ALL_METRICS:
        expected = expected_value(game, metric)
        rows = raw_timelines.get(metric) or []
        if not rows:
            continue
        actual = number(rows[-1][0])
        if abs(actual - expected) <= 0.01:
            valid[metric] = rows
    return merge_verified_components(game,valid)


def load_json(path, fallback):
    if not path.exists():
        return fallback
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return fallback



def recover_event(payload, player_names, player_games):
    """Try independent feed/attribution strategies, retaining only reconciled
    metrics. Parse all rostered game-log players, not just the missing ones."""
    recovered={pid:{} for pid in player_games}
    sources=[payload]
    drives=payload.get("drives") or {}
    drive_plays=[p for d in drives.get("previous") or [] for p in d.get("plays") or []]
    if drive_plays and payload.get("plays"):
        sources.append({**payload,"plays":drive_plays})
    for source in sources:
        for mode,text_yards in (("hybrid",False),("structured",False),("text",False),("hybrid",True),("text",True)):
            parsed=parse_event(source,player_names,mode,text_yards)
            for pid,g in player_games.items():
                validated=validate_player_timelines(parsed.get(pid) or {},g)
                for metric,rows in validated.items():recovered[pid].setdefault(metric,rows)
            if all(all(abs(expected_value(g,k))<1e-9 or k in recovered[pid] for k in ALL_METRICS) for pid,g in player_games.items()):break
    for pid,g in player_games.items():merge_verified_components(g,recovered[pid])
    return recovered

PRIMARY_METRICS=("passingYards","rushingYards","receivingYards","receptions","passingCompletions","rushingAttempts","passingTouchdowns","receivingTouchdowns","rushingTouchdowns")

def recover_game(event_id,names,games,previous):
    recovered={pid:{} for pid in games}
    try:
        recovered=recover_event(fetch_summary(event_id),names,games)
    except Exception as exc:
        print(f"WARNING: ESPN summary {event_id}: {exc}",file=sys.stderr)
    def missing_primary(pid,g):
        return any(abs(expected_value(g,k))>1e-9 and not recovered[pid].get(k) and not (previous.get(pid) or {}).get(k) for k in PRIMARY_METRICS)
    if any(missing_primary(pid,g) for pid,g in games.items()):
        try:
            alternate=recover_event(fetch_core_plays(event_id),names,games)
            for pid,g in games.items():
                for k,rows in alternate[pid].items():recovered[pid].setdefault(k,rows)
                merge_verified_components(g,recovered[pid])
        except Exception as exc:
            print(f"WARNING: ESPN alternate plays {event_id}: {exc}",file=sys.stderr)
    return recovered

def timing_audit(stats,events):
    by_season={};by_metric={};example=[]
    sequence=[49,53,82,122,120,33,81,79,92,120]
    for p in stats.get("players") or []:
        pid=str(p.get("id") or "")
        for season,logs in (p.get("gameLogsBySeason") or {}).items():
            if str(season) not in {str(stats.get("season")),str(int(stats.get("season") or 0)-1)}:continue
            games=sorted((g for g in logs if g.get("played") and g.get("eventId")),key=lambda g:str(g.get("date") or ""))
            for g in games:
                found=events.get(str(g["eventId"]),{}).get(pid,{})
                for k in ALL_METRICS:
                    if abs(expected_value(g,k))<1e-9:continue
                    for group in (by_season.setdefault(str(season),[0,0]),by_metric.setdefault(k,[0,0])):
                        group[1]+=1
                        if found.get(k):group[0]+=1
            for k in ("receivingYards","rushingYards","passingYards","allPurposeYards","passRushYards","passRushRecYards"):
                for start in range(max(0,len(games)-len(sequence)+1)):
                    segment=games[start:start+len(sequence)]
                    if [expected_value(g,k) for g in segment]!=sequence:continue
                    item={"player":p.get("name"),"metric":k,"games":[]}
                    for g in segment:
                        rows=events.get(str(g["eventId"]),{}).get(pid,{}).get(k,[])
                        hit=next((row for row in rows if row[0]>39.5),None)
                        item["games"].append({"date":g.get("date"),"eventId":g["eventId"],"value":expected_value(g,k),"firstHit":hit})
                    example.append(item)
    report={"bySeason":by_season,"byMetric":by_metric,"screenshotMatches":example}
    print("NFL TIMING AUDIT "+json.dumps(report,separators=(",",":")))
    return report


def main():
    stats = load_json(STATS, {})
    players = stats.get("players") or []
    if not players:
        raise RuntimeError("No NFL stats found; cannot build hit timing.")

    seasons = {str(stats.get("season") or ""), str((stats.get("season") or 0) - 1)}
    wanted = {}
    player_names = {}
    for player in players:
        pid = str(player.get("id") or "")
        if pid:
            player_names[pid] = str(player.get("name") or "")
        if not pid:
            continue
        by_season = player.get("gameLogsBySeason") or {}
        for season, games in by_season.items():
            if seasons and str(season) not in seasons:
                continue
            for game in games or []:
                event_id = str(game.get("eventId") or "")
                if not game.get("played") or not event_id:
                    continue
                wanted.setdefault(event_id, {})[pid] = game

    existing = load_json(OUT, {})
    schema_version = 3
    existing_events = (existing.get("events") or {}) if existing.get("schemaVersion") == schema_version else {}
    events = {}
    pending = {}
    retries = existing.get('metricRetryAt') or {} if existing.get('timingRevision')==TIMING_REVISION else {}
    retry_cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    partial = []

    for event_id, player_games in wanted.items():
        prior = existing_events.get(event_id) or {}
        retained = {
            pid: validate_player_timelines(prior.get(pid) or {},game)
            for pid,game in player_games.items()
            if pid in prior
        }
        events[event_id] = retained
        missing = [pid for pid in player_games if pid not in retained]
        if missing:
            pending[event_id] = missing
        incomplete = [pid for pid, game in player_games.items() if pid in retained and any(
            abs(expected_value(game, metric)) > 1e-9 and not (retained[pid] or {}).get(metric)
            for metric in ALL_METRICS)]
        try:
            last = datetime.fromisoformat(retries.get(event_id, ""))
            due = last < retry_cutoff
        except (ValueError, TypeError):
            due = True
        if incomplete and due:
            partial.append((event_id, incomplete, max(str(g.get("date") or "") for g in player_games.values())))
    # Repair missing metrics without overwriting already verified timelines.
    for event_id, incomplete, _ in sorted(partial, key=lambda item: (item[2],item[0]), reverse=True):
        pending[event_id] = list(dict.fromkeys(pending.get(event_id, []) + incomplete))

    print(f"Hit timing coverage: {len(wanted) - len(pending)}/{len(wanted)} events complete; {len(pending)} to fetch.")

    fetched = {}
    if pending:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {
                pool.submit(recover_game, event_id, {pid: player_names.get(pid,"") for pid in wanted[event_id]}, wanted[event_id], events[event_id]): event_id
                for event_id in pending
            }
            for future in as_completed(futures):
                event_id = futures[future]
                try:
                    fetched[event_id] = future.result()
                    print(f"play-by-play: {event_id} ({len(pending[event_id])} players)")
                except Exception as exc:
                    print(f"WARNING: play-by-play failed for {event_id}: {exc}", file=sys.stderr)

    changed = existing.get("timingRevision")!=TIMING_REVISION or events!=existing_events
    for event_id, by_player in fetched.items():
        player_games = wanted[event_id]
        for pid, raw_timelines in by_player.items():
            valid = validate_player_timelines(raw_timelines, player_games[pid])
            previous = events.setdefault(event_id, {}).get(pid) or {}
            merged = dict(previous)
            merged.update(valid)
            events[event_id][pid] = merge_verified_components(player_games[pid],merged)
            changed = True
        retries[event_id] = datetime.now(timezone.utc).isoformat()

    # Keep only current/prior-season games so the file stays bounded.
    if set(existing_events) != set(events):
        changed = True

    audit=timing_audit(stats,events)
    if not changed and OUT.exists():
        print("Hit timing database already up to date.")
        return

    payload = {
        "schemaVersion": schema_version,
        "timingRevision": TIMING_REVISION,
        "coverage": audit,
        "season": stats.get("season"),
        "availableSeasons": stats.get("availableSeasons") or [],
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "source": "ESPN play-by-play",
        "events": events,
        "metricRetryAt": {eid: ts for eid, ts in retries.items() if eid in events},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    covered_players = sum(len(x) for x in events.values())
    covered_metrics = sum(len(metrics) for event in events.values() for metrics in event.values())
    possible=sum(1 for event,players in wanted.items() for pid,g in players.items() for k in ALL_METRICS if abs(expected_value(g,k))>1e-9)
    print(f"Verified NFL timing coverage: {covered_metrics}/{possible} nonzero stat timelines")
    print(f"Wrote hit timing for {len(events)} events / {covered_players} player-games / {covered_metrics} validated metric timelines.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
