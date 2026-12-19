"""Action Network (gratis): momios de 8 casas para partidos y props de jugadores, con precios.

Con los precios reales se calcula la probabilidad "limpia" (sin comisión) del mercado y el valor
esperado de cada pick en la mejor casa disponible.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from ..config import RAW
from ..util import fetch, get_logger, norm_name

log = get_logger("action")

BASE = "https://api.actionnetwork.com/web"
BOOKS = {15: "Consenso", 30: "Apertura", 68: "DraftKings", 69: "FanDuel", 71: "BetRivers", 75: "BetMGM",
         79: "bet365", 123: "Caesars"}
REAL_BOOKS = {k: v for k, v in BOOKS.items() if k not in (15, 30)}
BOOK_IDS = ",".join(str(b) for b in BOOKS)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
           "Accept": "application/json"}
TEAM_FIX = {"JAC": "JAX", "WSH": "WAS", "LAR": "LA"}

OU_TYPES = {
    "core_bet_type_9_passing_yards": "pass_yds", "core_bet_type_10_pass_completions": "pass_cmp",
    "core_bet_type_11_passing_tds": "pass_tds", "core_bet_type_30_passing_attempts": "pass_att",
    "core_bet_type_65_interceptions": "pass_ints", "core_bet_type_12_rushing_yards": "rush_yds",
    "core_bet_type_18_rushing_attempts": "rush_att", "core_bet_type_15_receptions": "receptions",
    "core_bet_type_16_receiving_yards": "rec_yds", "core_bet_type_66_rushing_receiving_yards": "rush_rec_yds",
    "core_bet_type_71_passing_rushing_yards": "pass_rush_yds",
}
MILESTONE_PREFIX = {"525": "pass_yds", "528": "rush_yds", "530": "rec_yds", "532": "receptions",
                    "533": "rush_att", "534": "pass_att", "524": "pass_tds"}
_MS = re.compile(r"core_bet_type_(\d+)_\d+_player_\w+?_milestones_(\d+)_or_more")


def american_to_dec(o: float | None) -> float | None:
    if o is None:
        return None
    return 1 + (o / 100.0 if o > 0 else 100.0 / -o)


def _tipo(stype: int) -> str:
    return {1: "pre", 3: "post"}.get(stype, "reg")


def _semana(week: int, stype: int) -> int:
    return 4 if stype == 3 and week == 5 else week          # ESPN numera el Super Bowl como semana 5; aquí es la 4


def scoreboard(season: int, week: int, stype: int = 2) -> list[dict]:
    """Partidos de la semana con las líneas de cada casa. (v2: la v1 dejó de existir el 10/11/2026 y daba 404.)"""
    d = fetch(f"{BASE}/v2/scoreboard/nfl", params={"bookIds": BOOK_IDS, "week": _semana(week, stype), "season": season,
                                                   "seasonType": _tipo(stype)}, headers=HEADERS)
    out = []
    for g in (d or {}).get("games", []):
        teams = {t["id"]: TEAM_FIX.get(t["abbr"], t["abbr"]) for t in g.get("teams", [])}
        hid, aid = g.get("home_team_id"), g.get("away_team_id")
        books = {}
        for b, periodos in (g.get("markets") or {}).items():
            if not str(b).isdigit() or int(b) not in BOOKS:
                continue
            m: dict = {}
            for typ, outs in (periodos.get("event") or {}).items():
                for o in outs:
                    if not _pregame_full(o) or o.get("is_alt_market") or o.get("odds") is None:
                        continue
                    v, sd, od = o.get("value"), o.get("side"), o.get("odds")
                    if typ == "moneyline":
                        m[f"ml_{sd}"] = od
                    elif typ == "spread":
                        m[f"spread_{sd}_odds"] = od
                        if sd == "home" and v is not None:
                            m["spread_home"] = -float(v)                  # >0 local favorito
                    elif typ == "total":
                        m["total"], m[f"{sd}_odds"] = v, od
                    elif typ == "core_bet_type_6_team_score":
                        lado = "home" if o.get("team_id") == hid else "away" if o.get("team_id") == aid else None
                        if lado:
                            m[f"{lado}_total"], m[f"{lado}_{sd}"] = v, od
            if m:
                books[BOOKS[int(b)]] = {k: m.get(k) for k in (
                    "spread_home", "spread_home_odds", "spread_away_odds", "total", "over_odds", "under_odds", "ml_home",
                    "ml_away", "home_total", "home_over", "home_under", "away_total", "away_over", "away_under")}
        out.append({"an_id": g["id"], "home": teams.get(hid), "away": teams.get(aid), "start": g.get("start_time"),
                    "status": g.get("status"), "books": books, "team_ids": teams, "season": season, "week": week,
                    "stype": stype})
    return out


FULL_GAME = (None, "event", "game")


def _pregame_full(o: dict) -> bool:
    """Sólo líneas del PARTIDO COMPLETO y antes del partido. Action Network mezcla bajo el mismo tipo los
    mercados de 1er cuarto, 1a mitad, etc. (p. ej. 'anota TD en el 1er cuarto' a +800): sin este filtro el
    consenso de TDs y escaleras sale falso."""
    return o.get("period") in FULL_GAME and not o.get("is_live")


def game_props(an_id: int, team_ids: dict, use_cache: bool = True) -> list[dict]:
    """Devuelve filas normalizadas: jugador, stat, tipo, línea, casa, precios."""
    cache = RAW / f"an_props_{an_id}.json"
    d = fetch(f"{BASE}/v2/games/{an_id}/props", params={"bookIds": BOOK_IDS}, headers=HEADERS, retries=2)
    if not d:  # el paquete completo a veces da 504: se pide con menos casas
        d = fetch(f"{BASE}/v2/games/{an_id}/props", params={"bookIds": "15,30,68,69,75"}, headers=HEADERS, retries=2)
    if not d:
        d = fetch(f"{BASE}/v2/games/{an_id}/props", params={"bookIds": "15,30"}, headers=HEADERS, retries=2)
    if d and use_cache:
        try:
            cache.write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            pass
    elif not d and use_cache and cache.exists() and time.time() - cache.stat().st_mtime < 8 * 3600:
        d = json.loads(cache.read_text(encoding="utf-8"))
        log.info("props %s desde caché", an_id)
    if not d:
        return []
    players = d.get("players") or {}
    rows = []
    for typ, markets in (d.get("player_props") or {}).items():
        stat, kind, fixed = None, None, None
        if typ in OU_TYPES:
            stat, kind = OU_TYPES[typ], "ou"
        elif typ == "core_bet_type_62_anytime_touchdown_scorer":
            stat, kind, fixed = "tds", "td", 0.5
        elif typ == "core_bet_type_67_to_score_2_or_more_touchdowns":
            stat, kind, fixed = "tds", "td2", 1.5
        else:
            m = _MS.match(typ)
            if m and m.group(1) in MILESTONE_PREFIX:
                stat, kind, fixed = MILESTONE_PREFIX[m.group(1)], "alt", float(m.group(2)) - 0.5
        if not stat:
            continue
        for mk in markets:
            pid = mk.get("player_id")
            p = players.get(str(pid)) or {}
            name = p.get("full_name") or mk.get("player_abbr")
            team = team_ids.get(mk.get("team_id") or p.get("team_id"))
            for b, outs in (mk.get("lines") or {}).items():
                try:
                    book = BOOKS.get(int(b))
                except ValueError:
                    continue
                if not book:
                    continue
                if kind == "ou":
                    by_line: dict[float, dict] = {}
                    for o in outs:
                        if o.get("value") is None or not _pregame_full(o):
                            continue
                        by_line.setdefault(float(o["value"]), {})[o.get("side")] = o.get("odds")
                    for line, sides in by_line.items():
                        rows.append({"an_player": pid, "name": name, "team": team, "stat": stat, "kind": kind,
                                     "line": line, "book": book, "over": sides.get("over"), "under": sides.get("under")})
                else:
                    for o in outs:
                        if o.get("odds") is None or not _pregame_full(o):
                            continue
                        rows.append({"an_player": pid, "name": name, "team": team, "stat": stat, "kind": kind,
                                     "line": fixed, "book": book, "over": o.get("odds"), "under": None})
    return rows


TIPOS_JUGADOR = {**{t: (st, "ou", None) for t, st in OU_TYPES.items()},
                 "core_bet_type_62_anytime_touchdown_scorer": ("tds", "td", 0.5),
                 "core_bet_type_67_to_score_2_or_more_touchdowns": ("tds", "td2", 1.5)}
CACHE_LINEAS = RAW / "an_lineas.json"
CACHE_HORAS = 3


def _filas(d: dict, typ: str, quiero: dict[int, dict]) -> dict[int, list[dict]]:
    """Respuesta de un mercado (todos los partidos de la semana) → {partido: filas} sólo de los partidos pedidos."""
    stat, kind, fijo = TIPOS_JUGADOR[typ]
    jug = {p.get("id"): p for p in d.get("players") or []}
    grupos: dict[tuple, dict] = {}
    for b, periodos in (d.get("markets") or {}).items():
        if not str(b).isdigit() or int(b) not in BOOKS:
            continue
        for o in (periodos.get("event") or {}).get(typ) or []:
            gid, pid = o.get("event_id"), o.get("player_id")
            if gid not in quiero or pid is None or o.get("odds") is None or not _pregame_full(o) or o.get("is_alt_market"):
                continue
            if kind == "ou":
                if o.get("value") is None or o.get("side") not in ("over", "under"):
                    continue
                linea, lado = float(o["value"]), o["side"]
            else:
                if o.get("side") in ("under", "no"):
                    continue
                linea, lado = fijo, "over"
            grupos.setdefault((gid, pid, BOOKS[int(b)], linea), {})[lado] = o["odds"]
    out: dict[int, list[dict]] = {}
    for (gid, pid, casa, linea), lados in grupos.items():
        p = jug.get(pid) or {}
        out.setdefault(gid, []).append({
            "an_player": pid, "name": p.get("full_name") or p.get("abbr"), "team": quiero[gid]["team_ids"].get(p.get("team_id")),
            "pos": p.get("primary_position") or p.get("position"),
            "stat": stat, "kind": kind, "line": linea, "book": casa, "over": lados.get("over"), "under": lados.get("under")})
    return out


def all_props(games: list[dict], workers: int = 3) -> dict[int, list[dict]]:
    """Líneas de jugador de las 8 casas: un pedido por estadística y semana (no por partido).

    Action Network vació los paquetes por partido (~05/10/2026); desde el 19/12/2026 se leen del mercado por semana.
    Si un mercado falla se usa lo último leído (máximo 3 h) sólo para ese mercado."""
    quiero = {g["an_id"]: g for g in games}
    semanas = sorted({(g["season"], g["week"], g["stype"]) for g in games})
    try:
        viejo = json.loads(CACHE_LINEAS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        viejo = {}
    cache: dict[str, dict] = {}

    def uno(tarea):
        (season, week, stype), typ = tarea
        clave = f"{season}|{week}|{stype}|{typ}"
        try:
            d = fetch(f"{BASE}/v2/scoreboard/nfl/markets", params={
                "customPickTypes": typ, "bookIds": BOOK_IDS, "week": _semana(week, stype), "season": season, "seasonType": _tipo(stype)},
                headers=HEADERS, retries=2)
            f = _filas(d, typ, quiero) if d else None
        except Exception as e:  # noqa: BLE001
            log.warning("líneas %s: %s", typ, e)
            f = None
        if f is not None:
            cache[clave] = {"t": time.time(), "filas": {str(k): v for k, v in f.items()}}
            return f
        v = viejo.get(clave) or {}
        if time.time() - v.get("t", 0) < CACHE_HORAS * 3600:
            cache[clave] = v
            log.info("líneas %s desde caché", typ)
            return {int(k): x for k, x in v["filas"].items() if int(k) in quiero}
        return {}

    out: dict[int, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f in ex.map(uno, [(s, t) for s in semanas for t in TIPOS_JUGADOR]):
            for gid, filas in f.items():
                out.setdefault(gid, []).extend(filas)
    if cache:
        try:
            CACHE_LINEAS.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
    return out


def match_players(rows: list[dict], roster: list[dict]) -> None:
    """Asigna player_id (gsis) a cada fila por nombre + equipo."""
    idx: dict[tuple, str] = {}
    by_last: dict[tuple, list] = {}
    for p in roster:
        n = norm_name(p["name"])
        idx[(n, p["team"])] = p["player_id"]
        parts = n.split(" ")
        if parts:
            by_last.setdefault((parts[-1], p["team"]), []).append((n, p["player_id"], p.get("position")))
    # nombre único en toda la liga → sirve aunque el equipo no coincida (traspasos)
    name_only: dict[str, set] = {}
    for p in roster:
        name_only.setdefault(norm_name(p["name"]), set()).add(p["player_id"])
    memo: dict[tuple, str | None] = {}
    for r in rows:
        key = (r.get("name"), r.get("team"), r.get("pos"))
        if key in memo:
            r["player_id"] = memo[key]
            continue
        n = norm_name(r.get("name"))
        pid = idx.get((n, r.get("team")))
        if not pid and n:
            cands = by_last.get((n.split(" ")[-1], r.get("team")), [])
            # mismo apellido NO basta: «Jawhar Jordan» (RB) caía en Brevin Jordan (TE) y «Nolan Smith» en DeVonta Smith.
            # Se exige la misma inicial y, si la casa dice la posición, que sea la misma
            pos = {"FB": "RB", "HB": "RB"}.get(r.get("pos"), r.get("pos"))
            c2 = [c for c in cands if c[0][:1] == n[:1] and (not pos or not c[2] or {"FB": "RB"}.get(c[2], c[2]) == pos)]
            pid = c2[0][1] if len(c2) == 1 else None
        if not pid and n and len(name_only.get(n, ())) == 1:
            pid = next(iter(name_only[n]))
        memo[key] = pid
        r["player_id"] = pid
