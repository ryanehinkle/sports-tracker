import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ODDS = Path("data/nfl-odds.json")
TEAM_STATS = Path("data/nfl-team-stats.json")
LEARNING = Path("data/model-learning.json")
HISTORY = Path("data/odds-history")
OUT = Path("data/ladder-picks.json")
CENTRAL = ZoneInfo("America/Chicago")
SIMULATIONS = 30000


def load_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def iso_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def american_to_decimal(odds):
    try:
        odds = float(odds)
    except (TypeError, ValueError):
        return None
    if odds == 0:
        return None
    return 1 + odds / 100 if odds > 0 else 1 + 100 / abs(odds)


def decimal_to_american(decimal):
    if not decimal or decimal <= 1:
        return None
    return round((decimal - 1) * 100) if decimal >= 2 else round(-100 / (decimal - 1))


def norm(value):
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def flatten(odds_payload):
    rows = []
    for event in odds_payload.get("events") or []:
        for prop in event.get("props") or []:
            row = dict(prop)
            row.update({
                "eventId": str(event.get("id") or ""),
                "commenceTime": event.get("commenceTime"),
                "homeAbbr": event.get("homeAbbr") or "",
                "awayAbbr": event.get("awayAbbr") or "",
                "homeTeam": event.get("homeTeam") or "",
                "awayTeam": event.get("awayTeam") or "",
                "matchup": f"{event.get('awayAbbr') or event.get('awayTeam') or ''} @ {event.get('homeAbbr') or event.get('homeTeam') or ''}",
            })
            rows.append(row)
    return rows


def team_catalog(team_payload):
    meta = {}
    for view in team_payload.get("views") or []:
        group = view.get("key") or "other"
        for stat in view.get("stats") or []:
            key = stat.get("key")
            if key and key not in meta:
                meta[key] = {
                    "group": stat.get("group") or group,
                    "higherBetter": stat.get("higherBetter", True),
                }
    return meta


def percentile(value, peers):
    peers = sorted(x for x in peers if isinstance(x, (int, float)) and math.isfinite(x))
    if not peers or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    below = sum(1 for x in peers if x < value)
    equal = sum(1 for x in peers if x == value)
    return (below + 0.5 * equal) / len(peers)


def build_team_profiles(team_payload):
    teams = team_payload.get("teams") or []
    meta = team_catalog(team_payload)
    keys = sorted({
        key
        for team in teams
        for key, value in (team.get("stats") or {}).items()
        if isinstance(value, (int, float)) and math.isfinite(value)
    })
    peer_values = {
        key: [
            team.get("stats", {}).get(key)
            for team in teams
            if isinstance(team.get("stats", {}).get(key), (int, float))
        ]
        for key in keys
    }

    profiles = {}
    for team in teams:
        groups = {}
        all_signals = []
        for key in keys:
            value = team.get("stats", {}).get(key)
            p = percentile(value, peer_values[key])
            if p is None:
                continue
            info = meta.get(key, {})
            signal = p if info.get("higherBetter", True) else 1 - p
            group = info.get("group") or ("defense" if "allowed" in key.lower() else "offense")
            groups.setdefault(group, []).append(signal)
            all_signals.append(signal)
        profiles[str(team.get("abbreviation") or "").upper()] = {
            "team": team,
            "groups": {group: sum(values) / len(values) for group, values in groups.items() if values},
            "all": sum(all_signals) / len(all_signals) if all_signals else 0.5,
            "featureCount": len(all_signals),
        }
    return profiles


def team_market_signal(row, profiles):
    scope = row.get("scope")
    if scope not in {"team", "game"}:
        return None
    home = profiles.get(str(row.get("homeAbbr") or "").upper(), {})
    away = profiles.get(str(row.get("awayAbbr") or "").upper(), {})
    if not home or not away:
        return 0.5

    kind = row.get("teamMarketType")
    selection = str(row.get("selection") or "")
    selected_abbr = str(row.get("team") or "").upper()
    selected = profiles.get(selected_abbr, {})
    opponent = away if selected_abbr == str(row.get("homeAbbr") or "").upper() else home

    def group(profile, name, fallback=None):
        value = profile.get("groups", {}).get(name)
        if value is None and fallback:
            value = profile.get("groups", {}).get(fallback)
        return value if value is not None else profile.get("all", 0.5)

    if kind in {"moneyline", "spread"} and selected:
        selected_strength = (
            0.22 * group(selected, "offense")
            + 0.22 * group(selected, "defense")
            + 0.17 * group(selected, "scoring")
            + 0.13 * group(selected, "situational")
            + 0.11 * group(selected, "turnovers")
            + 0.08 * group(selected, "specialTeams")
            + 0.07 * selected.get("all", 0.5)
        )
        opponent_strength = (
            0.22 * group(opponent, "offense")
            + 0.22 * group(opponent, "defense")
            + 0.17 * group(opponent, "scoring")
            + 0.13 * group(opponent, "situational")
            + 0.11 * group(opponent, "turnovers")
            + 0.08 * group(opponent, "specialTeams")
            + 0.07 * opponent.get("all", 0.5)
        )
        expected_margin = (selected_strength - opponent_strength) * 17.0
        if kind == "spread":
            try:
                line = float(row.get("line") or 0)
            except (TypeError, ValueError):
                line = 0.0
            # +N receives points; -N gives points. Cover signal evaluates the
            # selected team's expected scoring margin after applying its line.
            z = (expected_margin + line) / 6.5
        else:
            z = expected_margin / 7.0
        z = max(-20.0, min(20.0, z))
        return max(0.05, min(0.95, 1.0 / (1.0 + math.exp(-z))))

    # Totals still include every team-stat category through the "all" term,
    # with offense/scoring/defense/situational given more influence.
    scoring_env = (
        0.20 * group(home, "offense") + 0.20 * group(away, "offense")
        + 0.17 * group(home, "scoring") + 0.17 * group(away, "scoring")
        + 0.08 * (1 - group(home, "defense")) + 0.08 * (1 - group(away, "defense"))
        + 0.04 * group(home, "situational") + 0.04 * group(away, "situational")
        + 0.01 * home.get("all", 0.5) + 0.01 * away.get("all", 0.5)
    )
    signal = max(0.05, min(0.95, scoring_env / 1.0))
    if kind == "teamTotal" and selected:
        signal = max(0.05, min(0.95,
            0.34 * group(selected, "offense")
            + 0.24 * group(selected, "scoring")
            + 0.16 * (1 - group(opponent, "defense"))
            + 0.10 * group(selected, "situational")
            + 0.08 * group(selected, "specialTeams")
            + 0.08 * selected.get("all", 0.5)
        ))
    return 1 - signal if selection == "Under" else signal


def rate_pct(row, key):
    rate = (row.get("hitRates") or {}).get(key)
    try:
        return float(rate.get("pct")) / 100 if rate else None
    except (TypeError, ValueError, AttributeError):
        return None


def _pair_key(row):
    kind = str(row.get("teamMarketType") or "")
    try:
        line = abs(float(row.get("line"))) if row.get("line") is not None else None
    except (TypeError, ValueError):
        line = None
    line_key = "" if line is None else f"{line:.4f}"
    event_id = str(row.get("eventId") or "")
    if kind == "moneyline":
        return (event_id, "team", "moneyline")
    if kind == "spread":
        return (event_id, "team", "spread", line_key)
    if kind == "gameTotal":
        return (event_id, "game", "total", line_key)
    if kind == "teamTotal":
        return (event_id, "team", str(row.get("team") or ""), "total", line_key)
    return (event_id, "player", norm(row.get("player")), norm(row.get("market")), line_key)


def attach_no_vig_probabilities(rows):
    groups = {}
    for row in rows:
        groups.setdefault(_pair_key(row), []).append(row)
    for members in groups.values():
        implied = []
        for row in members:
            decimal = row.get("decimalOdds") or american_to_decimal(row.get("odds"))
            probability = 1 / float(decimal) if decimal and float(decimal) > 1 else 0.5
            implied.append((row, probability))
        total = sum(probability for _, probability in implied)
        for row, probability in implied:
            row["_bookProb"] = probability / total if len(implied) == 2 and total > 0 else probability


def _rate_or_half(row, key):
    value = rate_pct(row, key)
    return value if value is not None else 0.5


def adaptive_probability(row, book, learning):
    champion = (learning or {}).get("champion") or {}
    coefficients = champion.get("coefficients") or []
    features = champion.get("features") or (learning or {}).get("features") or []
    means = champion.get("means") or []
    stds = champion.get("stds") or []
    if len(coefficients) != 12 or len(features) != 12:
        return None

    rates = row.get("hitRates") or {}
    def total(key):
        try:
            return max(0.0, float((rates.get(key) or {}).get("total") or 0))
        except (TypeError, ValueError):
            return 0.0

    try:
        line = float(row.get("line") or 0)
    except (TypeError, ValueError):
        line = 0.0
    spread_line = max(-1.0, min(1.0, line / 14.0)) if row.get("teamMarketType") == "spread" else 0.0
    sample = min(1.0, (total("l10") + total("current") + 0.35 * total("previous")) / 28.0)
    side = str(row.get("selection") or "")
    scope = str(row.get("scope") or "player")
    vector = [
        max(0.02, min(0.98, book)),
        _rate_or_half(row, "l5"),
        _rate_or_half(row, "l10"),
        _rate_or_half(row, "current"),
        _rate_or_half(row, "previous"),
        _rate_or_half(row, "h2h"),
        sample,
        1.0 if row.get("alternate") else 0.0,
        spread_line,
        1.0 if side in {"Under", "No"} else 0.0,
        1.0 if scope == "team" else 0.0,
        1.0 if scope == "game" else 0.0,
    ]
    score = float(champion.get("intercept") or 0)
    for index, coefficient in enumerate(coefficients):
        mean = float(means[index] if index < len(means) else 0)
        std = float(stds[index] if index < len(stds) else 1) or 1.0
        score += float(coefficient or 0) * ((vector[index] - mean) / std)
    score = max(-20.0, min(20.0, score))
    return max(0.02, min(0.98, 1.0 / (1.0 + math.exp(-score))))


def estimated_probability(row, profiles, learning=None):
    decimal = row.get("decimalOdds") or american_to_decimal(row.get("odds"))
    book = row.get("_bookProb")
    if book is None:
        book = 1 / float(decimal) if decimal and float(decimal) > 1 else 0.5

    parts = []
    weights = []
    for key, weight in (("l5", 0.30), ("l10", 0.26), ("current", 0.16), ("previous", 0.20), ("h2h", 0.08)):
        value = rate_pct(row, key)
        if value is not None:
            parts.append(value)
            weights.append(weight)
    history = sum(v * w for v, w in zip(parts, weights)) / sum(weights) if weights else book

    team_signal = team_market_signal(row, profiles)
    if team_signal is None:
        probability = 0.38 * book + 0.62 * history
    else:
        probability = 0.28 * book + 0.37 * history + 0.35 * team_signal

    learned = adaptive_probability(row, book, learning)
    try:
        blend = max(0.0, min(0.55, float((learning or {}).get("liveBlend") or 0)))
    except (TypeError, ValueError):
        blend = 0.0
    if learned is not None and blend > 0:
        probability = probability * (1 - blend) + learned * blend

    return max(0.03, min(0.97, probability))


def strict_candidate(row):
    try:
        odds = float(row.get("odds"))
    except (TypeError, ValueError):
        return False
    if not (-1200 <= odds <= -280):
        return False
    l5 = rate_pct(row, "l5")
    l10 = rate_pct(row, "l10")
    prev = rate_pct(row, "previous")
    return l5 is not None and l5 >= 1.0 and l10 is not None and l10 >= 0.75 and prev is not None and prev >= 0.70


def family_key(row):
    """Canonical underlying market family used to prevent correlated duplicate legs."""
    event_id = str(row.get("eventId") or "")
    market = str(row.get("market") or "").strip().lower()
    kind = str(row.get("teamMarketType") or "").strip()

    # A spread and any alternate spread for the same game are one underlying
    # outcome family. Never allow multiple spread thresholds from one game in
    # the same generated slip (for either side).
    if kind == "spread" or "spread" in market:
        return (event_id, "game", "spread")

    # Treat alternate totals as the same underlying market too so the model
    # cannot stack multiple thresholds of the same team/game total.
    if kind == "gameTotal" or market in {"game total", "alt game total"}:
        return (event_id, "game", "total")
    if kind == "teamTotal" or market in {"team total", "alt team total"}:
        return (event_id, "team", norm(row.get("team")), "total")

    # Player props are keyed without the line so two alternate thresholds of
    # the same player/market cannot appear together.
    entity = row.get("player") or row.get("team") or row.get("scope") or "game"
    return (event_id, norm(entity), market)


def compatible(combo, row, max_spread=700):
    if any(family_key(existing) == family_key(row) for existing in combo):
        return False
    player = norm(row.get("player"))
    if player and any(norm(existing.get("player")) == player for existing in combo):
        return False
    values = [float(item.get("odds")) for item in combo + [row] if item.get("odds") is not None]
    return not values or max(values) - min(values) <= max_spread


def parlay_decimal(combo):
    value = 1.0
    for row in combo:
        decimal = row.get("decimalOdds") or american_to_decimal(row.get("odds"))
        if not decimal:
            return None
        value *= float(decimal)
    return value



def bounded_target_search(scored, target_min, target_max, min_legs, max_legs):
    """Bounded deterministic target search that cannot explode combinatorially."""
    longshot = target_min >= 1000
    confidence_ranked = sorted(scored, key=lambda item: item["_confidence"], reverse=True)
    price_target = -150 if longshot else -400
    price_ranked = sorted(
        scored,
        key=lambda item: abs(float(item.get("odds") or 0) - price_target),
    )
    pool = []
    seen = set()
    confidence_cap = 320 if longshot else 200
    price_cap = 240 if longshot else 120
    for row in confidence_ranked[:confidence_cap] + price_ranked[:price_cap]:
        key = (family_key(row), str(row.get("selection") or ""))
        if key in seen:
            continue
        seen.add(key)
        pool.append(row)

    beam = [{
        "combo": [],
        "last": -1,
        "decimal": 1.0,
        "log_joint": 0.0,
        "conf_sum": 0.0,
    }]
    best = None
    best_meta = None
    target_decimal = 11.0 if longshot else 2.0

    for depth in range(1, max_legs + 1):
        expanded = []
        for state in beam:
            for index in range(state["last"] + 1, len(pool)):
                row = pool[index]
                if not compatible(
                    state["combo"],
                    row,
                    max_spread=100000 if longshot else 700,
                ):
                    continue
                row_decimal = row.get("decimalOdds") or american_to_decimal(row.get("odds"))
                if not row_decimal:
                    continue

                combo = state["combo"] + [row]
                decimal = state["decimal"] * float(row_decimal)
                log_joint = state["log_joint"] + math.log(max(row["_prob"], 1e-9))
                conf_sum = state["conf_sum"] + row["_confidence"]
                avg_conf = conf_sum / depth
                american = decimal_to_american(decimal)

                if (
                    depth >= min_legs
                    and american is not None
                    and target_min <= american <= target_max
                ):
                    score = math.log(max(math.exp(log_joint), 1e-9)) + avg_conf * 0.012
                    if longshot:
                        score -= max(0, american - target_min) * 0.00003
                    else:
                        score -= abs(decimal - 2.0) * 3.8
                    if best_meta is None or score > best_meta["score"]:
                        best = combo
                        best_meta = {
                            "score": score,
                            "tier": "Best available +1000" if longshot else "Best available ladder",
                            "decimal": decimal,
                            "odds": american,
                            "joint": math.exp(log_joint),
                            "avgConfidence": avg_conf,
                        }

                shortfall = max(0.0, math.log(target_decimal) - math.log(decimal))
                region = min(16, int(max(0.0, math.log(decimal)) * 5))
                priority = (
                    log_joint
                    + avg_conf * 0.008
                    - shortfall * (0.55 if longshot else 1.8)
                )
                expanded.append({
                    "combo": combo,
                    "last": index,
                    "decimal": decimal,
                    "log_joint": log_joint,
                    "conf_sum": conf_sum,
                    "priority": priority,
                    "region": region,
                })

        expanded.sort(key=lambda state: state["priority"], reverse=True)
        per_region = 1200 if longshot else 850
        counts = {}
        beam = []
        for state in expanded:
            region = state["region"]
            count = counts.get(region, 0)
            if count >= per_region:
                continue
            counts[region] = count + 1
            beam.append(state)
            if len(beam) >= 15000:
                break

        if best is not None and not longshot:
            break

    return (best, best_meta) if best is not None else None


def choose_slip(rows, date_key, profiles, learning=None, target_min=-110, target_max=110, min_legs=3, max_legs=6):
    rows = [dict(row) for row in rows]
    attach_no_vig_probabilities(rows)
    scored = []
    for row in rows:
        try:
            odds = float(row.get("odds"))
        except (TypeError, ValueError):
            continue
        row = dict(row)
        row["_prob"] = estimated_probability(row, profiles, learning)
        row["_confidence"] = 100 * row["_prob"]
        scored.append(row)

    tiers = [
        ("Exact Even Ladder", [row for row in scored if strict_candidate(row)]),
        ("Relaxed history", [
            row for row in scored
            if -1400 <= float(row.get("odds")) <= -250
            and (rate_pct(row, "l5") or 0) >= 0.80
            and (rate_pct(row, "l10") or 0) >= 0.65
            and (rate_pct(row, "previous") or 0) >= 0.55
        ]),
        ("Best available", [
            row for row in scored
            if float(row.get("odds")) < 0 and float(row.get("odds")) >= -1800
        ]),
        ("Emergency best board", scored),
    ]

    rng = random.Random(date_key)
    best = None
    best_meta = None
    simulations_done = 0

    for tier_name, pool in tiers:
        pool = sorted(pool, key=lambda row: row["_confidence"], reverse=True)[:160]
        if len(pool) < 3:
            continue

        for _ in range(SIMULATIONS):
            simulations_done += 1
            size = rng.randint(min_legs, min(max_legs, len(pool)))
            sample = rng.sample(pool, min(len(pool), max(size * 4, 14)))
            combo = []
            for row in sample:
                if compatible(combo, row, 700):
                    combo.append(row)
                if len(combo) == size:
                    break
            if len(combo) < 3:
                continue

            decimal = parlay_decimal(combo)
            if not decimal:
                continue
            american = decimal_to_american(decimal)
            if american is None:
                continue

            joint = math.prod(row["_prob"] for row in combo)
            avg_conf = sum(row["_confidence"] for row in combo) / len(combo)
            target_penalty = abs(decimal - 2.0)
            in_target_band = target_min <= american <= target_max
            if target_min >= 1000:
                # Long shot: among qualifying +1000-or-better slips, maximize the
                # model's joint hit probability first; extra payout is only a tiny
                # tiebreaker so we do not chase unnecessary risk.
                score = math.log(max(joint, 1e-9)) + avg_conf * 0.012
                if american < target_min:
                    score -= 12.0 + (target_min - american) / 100.0
                else:
                    score -= max(0, american - target_min) * 0.00005
            else:
                score = math.log(max(joint, 1e-9)) + avg_conf * 0.012 - target_penalty * (3.8 if in_target_band else 6.2)
                if tier_name == "Exact Even Ladder" and not in_target_band:
                    score -= 3.0
            if best is None or score > best_meta["score"]:
                best = combo
                best_meta = {
                    "score": score,
                    "tier": tier_name,
                    "decimal": decimal,
                    "odds": american,
                    "joint": joint,
                    "avgConfidence": avg_conf,
                }

        if best and target_min <= best_meta["odds"] <= target_max:
            break

    if target_min >= 1000 and (not best or best_meta["odds"] < target_min):
        fallback = bounded_target_search(
            scored, target_min, target_max, min_legs, max_legs
        )
        if fallback:
            best, best_meta = fallback

    if target_min < 1000 and (
        not best or not (target_min <= best_meta["odds"] <= target_max)
    ):
        fallback = bounded_target_search(
            scored, target_min, target_max, min_legs, max_legs
        )
        if fallback:
            best, best_meta = fallback

    if not best or (target_min >= 1000 and best_meta["odds"] < target_min):
        # Deterministic fallback: preserve the requested 3-leg floor whenever
        # a board has at least three outcomes. First keep player uniqueness,
        # then relax only the odds-spread guard if the slate is unusually thin.
        combo = []
        ranked = sorted(scored, key=lambda item: item["_confidence"], reverse=True)
        for row in ranked:
            player = norm(row.get("player"))
            if player and any(norm(existing.get("player")) == player for existing in combo):
                continue
            if any(family_key(existing) == family_key(row) for existing in combo):
                continue
            combo.append(row)
            if len(combo) >= 3:
                break
        if len(combo) < 3:
            for row in ranked:
                if row in combo or any(family_key(existing) == family_key(row) for existing in combo):
                    continue
                combo.append(row)
                if len(combo) >= 3:
                    break
        if len(combo) < 1:
            return None
        decimal = parlay_decimal(combo) or 1
        best = combo
        best_meta = {
            "score": 0,
            "tier": "Fallback board",
            "decimal": decimal,
            "odds": decimal_to_american(decimal),
            "joint": math.prod(row["_prob"] for row in combo),
            "avgConfidence": sum(row["_confidence"] for row in combo) / len(combo),
        }

    return best, best_meta, simulations_done


def prop_key(row):
    return "¦".join([
        str(row.get("eventId") or ""),
        str(row.get("player") or row.get("team") or row.get("scope") or ""),
        str(row.get("market") or ""),
        str(row.get("selection") or ""),
        str(row.get("line") if row.get("line") is not None else ""),
        str(row.get("proposition") or ""),
    ])


def snapshot_leg(row):
    keep = {
        "eventId", "commenceTime", "matchup", "homeAbbr", "awayAbbr", "scope",
        "player", "team", "teamName", "position", "headshot", "market", "teamMarketType",
        "alternate", "selection", "line", "odds", "decimalOdds", "proposition", "hitRates",
    }
    leg = {key: row.get(key) for key in keep if key in row}
    leg["key"] = prop_key(row)
    leg["confidence"] = round(row.get("_confidence", 50), 1)
    leg["estimatedProbability"] = round(row.get("_prob", 0.5), 6)
    leg["result"] = {"status": "pending"}
    return leg


def history_result_index():
    results = {}
    if not HISTORY.exists():
        return results
    for path in HISTORY.glob("*.json"):
        if path.name == "index.json":
            continue
        payload = load_json(path, {})
        for event in payload.get("events") or []:
            for prop in event.get("props") or []:
                row = dict(prop)
                row["eventId"] = str(event.get("id") or "")
                row["commenceTime"] = event.get("commenceTime")
                result = prop.get("result")
                if result:
                    results[prop_key(row)] = result
    return results


def refresh_pick_results(payload):
    results = history_result_index()
    changed = False

    # The odds-history archive is the preferred source because it preserves the
    # exact frozen pregame market. If a later slate was not archived (for
    # example because a scheduled odds run was skipped), grade the already
    # frozen ladder leg directly from the completed ESPN game logs instead of
    # leaving that pick pending forever.
    try:
        from update_odds import (
            _grade_player_prop,
            _grade_team_prop,
            load_stats_players,
            load_team_stats,
            normalize_name,
        )
        by_norm, _, stats_payload = load_stats_players()
        team_by_abbr, _, team_payload = load_team_stats()
        current_season = int(stats_payload.get("season") or datetime.now(timezone.utc).year)
    except Exception as exc:
        print(f"WARNING: direct ladder grading unavailable: {exc}")
        by_norm, stats_payload = {}, {}
        team_by_abbr, team_payload = {}, {}
        current_season = datetime.now(timezone.utc).year

    for pick in payload.get("picks") or []:
        for leg in pick.get("legs") or []:
            current = leg.get("result") or {"status": "pending"}
            current_status = str(current.get("status") or "pending")
            if current_status in {"hit", "miss", "push"}:
                continue

            result = results.get(leg.get("key"))
            if not result or str(result.get("status") or "pending") not in {"hit", "miss", "push"}:
                event = {
                    "id": str(leg.get("eventId") or ""),
                    "commenceTime": leg.get("commenceTime"),
                    "homeAbbr": leg.get("homeAbbr") or "",
                    "awayAbbr": leg.get("awayAbbr") or "",
                }
                if leg.get("scope") in {"team", "game"}:
                    result = _grade_team_prop(event, leg, team_by_abbr, team_payload) if team_by_abbr else None
                else:
                    profile = by_norm.get(normalize_name(leg.get("player"))) if by_norm else None
                    result = _grade_player_prop(event, leg, profile, current_season) if profile else None
                if result:
                    result = dict(result)
                    result["gradedAt"] = datetime.now(timezone.utc).isoformat()

            if result and str(result.get("status") or "") in {"hit", "miss", "push"} and result != leg.get("result"):
                leg["result"] = result
                changed = True

        statuses = [(leg.get("result") or {}).get("status") for leg in pick.get("legs") or []]
        if statuses and all(status in {"hit", "miss", "push"} for status in statuses):
            status = "miss" if "miss" in statuses else "hit" if "hit" in statuses else "push"
        else:
            status = "pending"
        if pick.get("status") != status:
            pick["status"] = status
            changed = True
    return changed


def ladder_sort_key(pick):
    return (str(pick.get("date") or ""), int(pick.get("slotOrder") or 0), str(pick.get("createdAt") or ""))


def sunday_window(commence):
    local = commence.astimezone(CENTRAL)
    if local.weekday() != 6:
        return None
    minutes = local.hour * 60 + local.minute
    if minutes < 14 * 60 + 30:
        return {"key": "noon", "label": "Noon slate", "order": 1}
    if minutes < 18 * 60:
        return {"key": "mid", "label": "Mid-afternoon slate", "order": 2}
    return {"key": "snf", "label": "Sunday Night Football", "order": 3}


def normalize_ladder_runs(payload):
    """Assign ladder days/runs while keeping long-shot records independent."""
    picks = sorted(payload.get("picks") or [], key=ladder_sort_key)
    ladder_picks = [pick for pick in picks if pick.get("kind") != "longshot"]
    run = 1
    day = 1
    changed = False

    for pick in ladder_picks:
        if int(pick.get("run") or 0) != run:
            pick["run"] = run
            changed = True
        if int(pick.get("day") or 0) != day:
            pick["day"] = day
            changed = True

        status = str(pick.get("status") or "pending")
        if status == "hit":
            day += 1
        elif status == "miss":
            run += 1
            day = 1
        elif status == "push":
            pass
        else:
            # Any pending ladder pick tentatively reserves the following rung.
            # That lets a later standalone game publish on time even if the prior
            # game has not graded yet; normalize_ladder_runs will renumber the
            # later pick automatically once the earlier result becomes final.
            day += 1

    if payload.get("picks") != picks:
        payload["picks"] = picks
        changed = True
    return changed


def next_ladder_position(picks):
    ordered = sorted(
        [pick for pick in (picks or []) if pick.get("kind") != "longshot"],
        key=ladder_sort_key,
    )
    if not ordered:
        return 1, 1
    latest = ordered[-1]
    status = str(latest.get("status") or "pending")
    run = max(1, int(latest.get("run") or 1))
    day = max(1, int(latest.get("day") or 1))
    if status == "hit":
        return run, day + 1
    if status == "miss":
        return run + 1, 1
    if status == "push":
        return run, day
    # Do not let delayed grading suppress the next scheduled game. The next
    # pick is provisional until this pending result is known.
    return run, day + 1


def import_manual_locks(payload):
    def key(p):
        return (p.get("date"), "longshot" if p.get("kind")=="longshot" else "ladder", str(p.get("slot") or p.get("eventId") or "daily"))
    for path in Path("data/manual-nfl-picks").glob("*.json"):
        record=load_json(path,{})
        p=record.get("pick") or {}
        date,kind,slot=key(p)
        locked=iso_dt(p.get("lockedAt"))
        legs=p.get("legs") or []
        if record.get("schemaVersion")!=1 or not p.get("manualLocked") or not locked or not legs or not date:continue
        if locked.astimezone(CENTRAL).date().isoformat()!=date:continue
        if any(not iso_dt(l.get("commenceTime")) or iso_dt(l["commenceTime"])<=locked or iso_dt(l["commenceTime"]).astimezone(CENTRAL).date().isoformat()!=date or (p.get("eventId") and str(l.get("eventId"))!=str(p["eventId"])) for l in legs):continue
        if p.get("slot") in ("noon","mid","snf") and any((sunday_window(iso_dt(l["commenceTime"])) or {}).get("key")!=p["slot"] for l in legs):continue
        old=next((x for x in payload["picks"] if key(x)==key(p)),None)
        if old is None or old.get("manualLocked"):continue
        payload.setdefault("superseded",[]).append({**old,"reason":"Owner manual lock","supersededAt":p["lockedAt"]})
        payload["picks"].remove(old)
        payload["picks"].append(p)
        print(f"Imported NFL manual lock {date} {kind} {slot}")

def main():
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(CENTRAL)
    odds_payload = load_json(ODDS, {})
    team_payload = load_json(TEAM_STATS, {})
    learning = load_json(LEARNING, {})
    payload = load_json(OUT, {"version": 1, "picks": []})
    payload.setdefault("version", 1)
    payload.setdefault("picks", [])

    import_manual_locks(payload)
    refresh_pick_results(payload)
    normalize_ladder_runs(payload)

    events = []
    for event in odds_payload.get("events") or []:
        commence = iso_dt(event.get("commenceTime"))
        if not commence:
            continue
        if commence.astimezone(CENTRAL).date() != local_now.date():
            continue
        if commence >= now:
            events.append(event)

    if events:
        first_start = min(iso_dt(event.get("commenceTime")) for event in events)
        date_key = local_now.date().isoformat()
        profiles = build_team_profiles(team_payload)

        # Sundays are published as one three-window package about 75 minutes before
        # the noon slate: noon-only, mid-afternoon-only, and SNF-only. Later rungs
        # are provisional because their displayed Day number depends on prior hits.
        sunday_groups = {}
        if local_now.weekday() == 6:
            for event in events:
                commence = iso_dt(event.get("commenceTime"))
                window = sunday_window(commence) if commence else None
                if window:
                    sunday_groups.setdefault(window["key"], {"meta": window, "events": []})["events"].append(event)

        existing_today = [pick for pick in payload["picks"] if pick.get("date") == date_key]
        if sunday_groups and not existing_today and first_start - timedelta(minutes=75) <= now < first_start:
            next_position = next_ladder_position(payload["picks"])
            if next_position:
                run_number, base_day = next_position
                all_rows = flatten(odds_payload)
                for slot_key in ("noon", "mid", "snf"):
                    group = sunday_groups.get(slot_key)
                    if not group or not group["events"]:
                        continue
                    eligible_event_ids = {str(event.get("id") or "") for event in group["events"]}
                    rows = [row for row in all_rows if row.get("eventId") in eligible_event_ids]
                    chosen = choose_slip(rows, f"{date_key}:{slot_key}", profiles, learning)
                    if not chosen:
                        continue
                    combo, meta, simulations = chosen
                    order = group["meta"]["order"]
                    pick = {
                        "run": run_number,
                        "day": base_day + order - 1,
                        "provisionalDay": order > 1,
                        "date": date_key,
                        "slot": slot_key,
                        "slotLabel": group["meta"]["label"],
                        "slotOrder": order,
                        "createdAt": now.isoformat(),
                        "target": "Even Money Ladder",
                        "targetOdds": "+100",
                        "odds": meta["odds"],
                        "decimalOdds": round(meta["decimal"], 6),
                        "estimatedProbability": round(meta["joint"], 6),
                        "confidence": round(meta["avgConfidence"], 1),
                        "selectionTier": meta["tier"],
                        "simulations": simulations,
                        "status": "pending",
                        "legs": [snapshot_leg(row) for row in combo],
                    }
                    payload["picks"].append(pick)
                    print(
                        f"Created Sunday {group['meta']['label']} provisional Day {pick['day']} "
                        f"at {pick['odds']:+d} after {simulations:,} simulations ({meta['tier']})."
                    )
                payload["picks"].sort(key=ladder_sort_key)

                # One separate Sunday-only long shot uses the full remaining
                # Sunday board and is published with the three ladder windows.
                if not any(pick.get("kind") == "longshot" and pick.get("date") == date_key for pick in payload["picks"]):
                    sunday_ids = {str(event.get("id") or "") for group in sunday_groups.values() for event in group["events"]}
                    sunday_rows = [row for row in all_rows if row.get("eventId") in sunday_ids]
                    longshot = choose_slip(
                        sunday_rows, f"{date_key}:longshot", profiles, learning,
                        target_min=1000, target_max=100000, min_legs=3, max_legs=6,
                    )
                    if longshot:
                        combo, meta, simulations = longshot
                        if meta["odds"] is not None and meta["odds"] >= 1000:
                            payload["picks"].append({
                                "kind": "longshot",
                                "date": date_key,
                                "slot": "all-sunday",
                                "slotLabel": "Full Sunday slate",
                                "slotOrder": 99,
                                "createdAt": now.isoformat(),
                                "target": "Sunday Long Shot",
                                "targetOdds": "+1000 minimum",
                                "odds": meta["odds"],
                                "decimalOdds": round(meta["decimal"], 6),
                                "estimatedProbability": round(meta["joint"], 6),
                                "confidence": round(meta["avgConfidence"], 1),
                                "selectionTier": meta["tier"],
                                "simulations": simulations,
                                "status": "pending",
                                "legs": [snapshot_leg(row) for row in combo],
                            })
                            payload["picks"].sort(key=ladder_sort_key)

        # Every non-Sunday game is handled independently. Standalone primetime
        # games publish about 2.5 hours before THEIR kickoff and can only use
        # markets from that exact event. This prevents TNF/MNF from being skipped
        # or accidentally borrowing legs from another game on the same date.
        elif not sunday_groups:
            all_rows = flatten(odds_payload)
            standalone_events = sorted(
                events,
                key=lambda event: iso_dt(event.get("commenceTime")) or now,
            )
            for event_order, event in enumerate(standalone_events, start=1):
                start = iso_dt(event.get("commenceTime"))
                if not start or not (start - timedelta(minutes=150) <= now < start):
                    continue

                event_id = str(event.get("id") or "")
                if not event_id:
                    continue
                rows = [row for row in all_rows if row.get("eventId") == event_id]
                if not rows:
                    continue

                away = event.get("awayAbbr") or event.get("awayTeam") or ""
                home = event.get("homeAbbr") or event.get("homeTeam") or ""
                matchup = f"{away} @ {home}".strip()
                local_start = start.astimezone(CENTRAL)
                if local_start.weekday() == 3:
                    slot_label = "Thursday Night Football"
                elif local_start.weekday() == 0:
                    slot_label = "Monday Night Football"
                else:
                    slot_label = "Standalone game"

                game_picks = [
                    pick for pick in payload["picks"]
                    if pick.get("date") == date_key and str(pick.get("eventId") or "") == event_id
                ]
                legacy_single_game_ladder = (
                    len(standalone_events) == 1
                    and any(
                        pick.get("date") == date_key
                        and pick.get("kind") != "longshot"
                        and not pick.get("eventId")
                        for pick in payload["picks"]
                    )
                )
                has_ladder = legacy_single_game_ladder or any(
                    pick.get("kind") != "longshot" for pick in game_picks
                )
                has_longshot = any(
                    pick.get("kind") == "longshot" for pick in game_picks
                )

                if not has_ladder:
                    next_position = next_ladder_position(payload["picks"])
                    chosen = choose_slip(
                        rows,
                        f"{date_key}:{event_id}:ladder",
                        profiles,
                        learning,
                    ) if next_position else None
                    if chosen and next_position:
                        combo, meta, simulations = chosen
                        run_number, day_number = next_position
                        payload["picks"].append({
                            "run": run_number,
                            "day": day_number,
                            "date": date_key,
                            "eventId": event_id,
                            "matchup": matchup,
                            "slot": f"game-{event_id}",
                            "slotLabel": slot_label,
                            "slotOrder": event_order,
                            "createdAt": now.isoformat(),
                            "target": "Even Money Ladder",
                            "targetOdds": "+100",
                            "odds": meta["odds"],
                            "decimalOdds": round(meta["decimal"], 6),
                            "estimatedProbability": round(meta["joint"], 6),
                            "confidence": round(meta["avgConfidence"], 1),
                            "selectionTier": meta["tier"],
                            "simulations": simulations,
                            "status": "pending",
                            "legs": [snapshot_leg(row) for row in combo],
                        })
                        print(
                            f"Created {slot_label} ladder for {matchup} at "
                            f"{meta['odds']:+d} after {simulations:,} simulations."
                        )

                # A separate same-game long shot is attempted for every standalone
                # event. Keep the 3-6 leg +1000 target, but if the current board
                # cannot reach +1000, still publish the model's best available
                # same-game long shot rather than silently omitting the game.
                if not has_longshot:
                    longshot = choose_slip(
                        rows,
                        f"{date_key}:{event_id}:longshot",
                        profiles,
                        learning,
                        target_min=1000,
                        target_max=100000,
                        min_legs=3,
                        max_legs=6,
                    )
                    if longshot:
                        combo, meta, simulations = longshot
                        achieved_target = meta["odds"] is not None and meta["odds"] >= 1000
                        payload["picks"].append({
                            "kind": "longshot",
                            "date": date_key,
                            "eventId": event_id,
                            "matchup": matchup,
                            "slot": f"game-{event_id}",
                            "slotLabel": slot_label,
                            "slotOrder": 90 + event_order,
                            "createdAt": now.isoformat(),
                            "target": "Game Long Shot",
                            "targetOdds": "+1000 minimum" if achieved_target else "Best available long shot",
                            "odds": meta["odds"],
                            "decimalOdds": round(meta["decimal"], 6),
                            "estimatedProbability": round(meta["joint"], 6),
                            "confidence": round(meta["avgConfidence"], 1),
                            "selectionTier": meta["tier"],
                            "simulations": simulations,
                            "status": "pending",
                            "legs": [snapshot_leg(row) for row in combo],
                        })
                        print(
                            f"Created {slot_label} long shot for {matchup} at "
                            f"{meta['odds']:+d} after {simulations:,} simulations."
                        )

                payload["picks"].sort(key=ladder_sort_key)

    payload["updatedAt"] = now.isoformat()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
