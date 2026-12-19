"""DESCANSO DE TITULARES: qué equipos ya no se juegan nada en la última semana de temporada regular.

En la última jornada los equipos que ya tienen fijo su lugar en playoffs sientan a sus titulares o los sacan temprano.
Las casas bajan (o quitan) esas líneas, pero un modelo que sólo mira partidos pasados no se entera.

Cómo se sabe: todos los partidos de la última semana son entre equipos de la misma conferencia, así que se prueban TODAS
las combinaciones de resultados que faltan (8 partidos por conferencia = 256) con los desempates de la NFL. Si el
resultado del propio equipo no cambia su lugar en casi ninguna, no se juega nada:
  - "fijo":      ya está en playoffs y gane o pierda queda en el mismo lugar → puede descansar titulares
  - "eliminado": ya no entra gane o pierda (estos normalmente sí juegan completo)
  - "en_juego":  su resultado todavía le cambia algo
Sólo se activa cuando lo único que falta es la última semana (antes no se puede saber con exactitud).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from itertools import product

import pandas as pd

from .config import MODELS
from .teams import canon, team_meta
from .util import get_logger

log = get_logger("descanso")
MAX_PENDIENTES = 10          # por conferencia; con más partidos por jugarse no se enumera (y todavía no es la última semana)
UMBRAL_FIJO = 0.02           # «fijo» si el resultado propio cambia su lugar en menos del 2% de las combinaciones


def ultima_semana(season: int) -> int:
    return 18 if season >= 2021 else 17


def cupos(season: int) -> int:
    return 7 if season >= 2020 else 6


@lru_cache(maxsize=1)
def _divisiones() -> dict[str, tuple[str, str]]:
    return {t: (m["conf"], m["division"]) for t, m in team_meta().items()}


class _Tabla:
    """Posiciones de una conferencia. `jugados` = [(local, visitante, resultado)], resultado 1 gana local, 0 pierde, .5 empate."""

    def __init__(self, jugados: list[tuple[str, str, float]], dif: dict[str, float]):
        self.div = _divisiones()
        self.dif = dif
        self.rec: dict[str, dict[str, list[float]]] = {}
        for h, a, r in jugados:
            self._suma(h, a, r)

    def _suma(self, h: str, a: str, r: float) -> None:
        self.rec.setdefault(h, {}).setdefault(a, []).append(r)
        self.rec.setdefault(a, {}).setdefault(h, []).append(1 - r)

    def _quita(self, h: str, a: str) -> None:
        self.rec[h][a].pop()
        self.rec[a][h].pop()

    def pct(self, t: str, rivales=None) -> float | None:
        s = n = 0.0
        for o, rs in self.rec.get(t, {}).items():
            if rivales is None or o in rivales:
                s += sum(rs)
                n += len(rs)
        return s / n if n else None

    def _sov(self, t: str, solo_ganados: bool) -> float:
        """Fuerza de las victorias / del calendario: récord de los rivales (ganados o todos)."""
        s = n = 0.0
        for o, rs in self.rec.get(t, {}).items():
            k = sum(rs) if solo_ganados else len(rs)
            if k:
                s += k * (self._pct[o] or 0)
                n += k
        return s / n if n else 0.0

    def _mejor(self, grupo: list[str], division: bool) -> str:
        """El primero de un grupo empatado en récord, con los pasos de desempate de la NFL en orden."""
        conf = {t for t, (c, _) in self.div.items() if c == self.div[grupo[0]][0]}
        g = list(grupo)
        while len(g) > 1:
            comunes = set.intersection(*({o for o in self.rec[t]} for t in g)) - set(g)
            entre = [self.pct(t, set(g)) for t in g]
            todos = all(len([o for o in g if o != t and self.rec[t].get(o)]) == len(g) - 1 for t in g)

            def h2h(t):
                return self.pct(t, set(g)) if all(x is not None for x in entre) else 0

            def barrida(t):                       # comodín con 3+: sólo cuenta si uno le ganó (o perdió) a todos
                v = self.pct(t, set(g))
                jugo = len([o for o in g if o != t and self.rec[t].get(o)]) == len(g) - 1
                return (1 if v == 1 else -1 if v == 0 else 0) if jugo and v is not None else 0

            def com(t):
                n = sum(len(self.rec[t][o]) for o in comunes)
                return self.pct(t, comunes) if comunes and (division or n >= 4) else 0

            if division:
                pasos = [h2h, lambda t: self.pct(t, {o for o in conf if self.div[o][1] == self.div[t][1]}) or 0, com,
                         lambda t: self.pct(t, conf) or 0]
            else:
                pasos = [h2h if len(g) == 2 and todos else barrida, lambda t: self.pct(t, conf) or 0, com]
            pasos += [lambda t: self._sov(t, True), lambda t: self._sov(t, False), lambda t: self.dif.get(t, 0)]
            for paso in pasos:
                v = {t: round(paso(t), 9) for t in g}
                top = max(v.values())
                q = [t for t in g if v[t] == top]
                if len(q) < len(g):
                    g = q
                    break                          # la NFL vuelve a empezar desde el primer paso con los que quedan
            else:
                return sorted(g)[0]
        return g[0]

    def _ordena(self, ts: list[str], division: bool) -> list[str]:
        out, quedan = [], list(ts)
        while quedan:
            top = max(self._pct[t] for t in quedan)
            emp = [t for t in quedan if self._pct[t] == top]
            if not division and len(emp) > 1:      # comodín: primero queda uno solo por división
                por_div: dict[str, list[str]] = {}
                for t in emp:
                    por_div.setdefault(self.div[t][1], []).append(t)
                emp = [next(t for t in self._orden_div[d] if t in v) for d, v in por_div.items()]
            m = emp[0] if len(emp) == 1 else self._mejor(emp, division)
            out.append(m)
            quedan.remove(m)
        return out

    def lugares(self, conf: str) -> dict[str, int]:
        self._pct = {t: round(self.pct(t) or 0, 9) for t in self.div}
        divs: dict[str, list[str]] = {}
        for t, (c, d) in self.div.items():
            if c == conf:
                divs.setdefault(d, []).append(t)
        self._orden_div = {d: self._ordena(ts, True) for d, ts in divs.items()}
        lideres = [o[0] for o in self._orden_div.values()]
        resto = [t for ts in divs.values() for t in ts if t not in lideres]
        return {t: i + 1 for i, t in enumerate(self._ordena(lideres, False) + self._ordena(resto, False))}


def situacion(partidos: list[dict], season: int) -> dict[str, dict]:
    """{equipo: {estado, lugar, lugares, cambia}} a partir de TODOS los partidos de temporada regular de la temporada.

    partidos: [{home, away, home_score, away_score}] (marcador None = falta por jugarse).
    Equipos que ya jugaron su último partido no aparecen. Vacío si todavía no es la última semana."""
    jug, pend, dif = [], [], {}
    for p in partidos:
        h, a = canon(p["home"]), canon(p["away"])
        hs, as_ = p.get("home_score"), p.get("away_score")
        if hs is None or as_ is None or hs != hs or as_ != as_:
            pend.append((h, a))
            continue
        jug.append((h, a, 1.0 if hs > as_ else 0.0 if hs < as_ else 0.5))
        dif[h] = dif.get(h, 0) + hs - as_
        dif[a] = dif.get(a, 0) + as_ - hs
    faltan: dict[str, int] = {}
    for h, a in pend:
        faltan[h] = faltan.get(h, 0) + 1
        faltan[a] = faltan.get(a, 0) + 1
    if not pend or max(faltan.values()) > 1 or len(jug) < 200:
        return {}
    div, n_cupos = _divisiones(), cupos(season)
    T, out = _Tabla(jug, dif), {}
    for conf in ("AFC", "NFC"):
        ps = [(h, a) for h, a in pend if conf in (div[h][0], div[a][0])]
        if not ps or len(ps) > MAX_PENDIENTES:
            continue
        esc: dict[tuple, dict[str, int]] = {}
        for c in product((1.0, 0.0), repeat=len(ps)):
            for (h, a), r in zip(ps, c):
                T._suma(h, a, r)
            esc[c] = T.lugares(conf)
            for h, a in ps:
                T._quita(h, a)
        for i, (h, a) in enumerate(ps):
            for t in (h, a):
                if div[t][0] != conf:
                    continue
                def val(x):                         # fuera de playoffs da igual en qué lugar quede
                    return x if x <= n_cupos else 99
                pares = [(val(v[t]), val(esc[c[:i] + (0.0,) + c[i + 1:]][t])) for c, v in esc.items() if c[i] == 1.0]
                cambia = sum(x != y for x, y in pares) / len(pares)
                lug = sorted({x for p in pares for x in p})
                dentro = sum(x <= n_cupos for p in pares for x in p) / (2 * len(pares))
                estado = "en_juego" if cambia > UMBRAL_FIJO else "eliminado" if dentro < 0.5 else "fijo"
                out[t] = {"estado": estado, "cambia": round(cambia, 3), "lugares": [x for x in lug if x < 99],
                          "playoffs": round(dentro, 3)}
    return out


# ============================================================================ efecto en los jugadores
PARAM = MODELS / "descanso.json"                 # lo escribe scripts/calibrar_descanso.py (historial 2016-2025)
_DEF = {"titular": {"p_juega": 0.6, "volumen": 0.72}, "rotacion": {"p_juega": 0.75, "volumen": 0.9}}
ROL_TITULAR, ROL_MIN, VOL_MIN = 0.65, 0.30, 3.0
HORAS_LINEA = 36                                 # una línea publicada tan cerca del partido sí dice que va a jugar
_JUEGAN = re.compile(r"(won'?t|will not|not going to|no plans? to|not planning to|don'?t plan to) (rest|sit)\b|"
                     r"\bstarters (will|are expected to|are going to|expected to|to) play\b|\bplay(ing)? (his|their|our|the) starters\b", re.I)
_DESCANSAN = re.compile(r"\b(rest|sit|resting|sitting|bench)\b[^.]{0,30}\b(starters|regulars)\b|"
                        r"\bstarters (will|are expected to|are going to|expected to|to|won'?t) (rest|sit|not play|play sparingly)\b", re.I)


def parametros() -> dict:
    try:
        return json.loads(PARAM.read_text(encoding="utf-8"))["roles"]
    except (OSError, ValueError, KeyError):
        return _DEF


def roles(real: pd.DataFrame, season: int) -> dict[str, dict]:
    """{player_id: {rol, team}} con sus últimos 5 partidos de la temporada (misma definición que la calibración)."""
    r = real[(real["season"] == season) & (real["game_type"] == "REG") & real["position"].isin(["QB", "RB", "WR", "TE"])
             & (real["snap_pct"].fillna(0) > 0)]
    vol = r[["targets", "carries", "att"]].fillna(0).sum(axis=1)
    u = r.assign(vol=vol).sort_values("week").groupby("player_id").tail(5).groupby("player_id").agg(
        s=("snap_pct", "mean"), v=("vol", "mean"), n=("vol", "size"), team=("team", "last"))
    u = u[(u["n"] >= 4) & (u["s"] >= ROL_MIN) & (u["v"] >= VOL_MIN)]
    return {p: {"rol": "titular" if x.s >= ROL_TITULAR else "rotacion", "team": x.team} for p, x in u.iterrows()}


def segun_noticias(noticias: list[dict], equipo: str) -> tuple[str, str] | None:
    """Lo último que se dijo del equipo: ('juegan'|'descansan', titular). Sólo frases sobre los titulares en general."""
    for d in sorted(noticias or [], key=lambda x: str(x.get("published_at") or ""), reverse=True):
        eq = d.get("teams")
        eq = json.loads(eq or "[]") if isinstance(eq, str) else eq or []
        if list(eq) != [equipo]:                  # notas de varios equipos: no se sabe de cuál hablan
            continue
        txt = f"{d.get('title') or ''}. {d.get('summary') or ''}".replace("’", "'")
        if _JUEGAN.search(txt):
            return "juegan", str(d.get("title") or "")
        if _DESCANSAN.search(txt):
            return "descansan", str(d.get("title") or "")
    return None


def calcular(sched: pd.DataFrame, marcadores: dict[str, tuple], season: int) -> dict[str, dict]:
    """Situación de cada equipo con el calendario de nflverse + los marcadores finales más frescos de ESPN."""
    ps = []
    for r in sched[(sched["season"] == season) & (sched["game_type"] == "REG")].itertuples():
        hs, as_ = marcadores.get(r.game_id, (r.home_score, r.away_score))
        ps.append({"home": r.home_team, "away": r.away_team, "home_score": hs, "away_score": as_})
    return situacion(ps, season)


def texto(equipo: str, s: dict) -> str:
    lug = s.get("lugares") or []
    return f"{equipo} ya tiene fijo su lugar en playoffs{f' (#{lug[0]})' if len(lug) == 1 else ''}: gane o pierda no cambia"


def aplicar(avail: dict, starters: dict, sit: dict, rol: dict, con_linea: dict[str, float], noticias: list[dict]) -> dict:
    """Baja la probabilidad de jugar y el volumen de los titulares de equipos «fijo». Modifica avail y starters.

    con_linea: {player_id: horas que faltan} de jugadores con Más/Menos publicado. Devuelve {equipo: info} para la interfaz."""
    par, out = parametros(), {}
    for T, s in sit.items():
        if s["estado"] != "fijo":
            continue
        nota = segun_noticias(noticias, T)
        info = {**s, "texto": texto(T, s), "noticia": nota[1] if nota else None, "veredicto": nota[0] if nota else None,
                "jugadores": []}
        out[T] = info
        if nota and nota[0] == "juegan":          # el equipo dijo que juega con sus titulares: no se toca nada
            continue
        for pid, a in avail.items():
            r = rol.get(pid)
            if not r or a.get("team") != T or (a.get("p_play") or 0) <= 0.05:
                continue
            a["p_normal"] = a["p_play"]           # para repartir el volumen: si descansan varios, no se lo heredan entre ellos
            hrs = con_linea.get(pid)
            if hrs is not None and hrs <= HORAS_LINEA:
                a["p_play"] = min(a["p_play"], 0.89)         # va a jugar, pero puede salir temprano: fuera de las seguras
                p_, txt = a["p_play"], f"{info['texto']}. Las casas sí le pusieron línea, pero puede salir temprano"
            else:
                q = par[r["rol"]]
                a["p_play"] = round(a["p_play"] * q["p_juega"], 3)
                a["snap_mult"] = round((a.get("snap_mult") or 1.0) * q["volumen"], 3)
                p_, txt = a["p_play"], (f"{info['texto']}. En casos así sólo {q.get('completo', 0.22):.0%} de los jugadores con su rol "
                                         "jugó un partido normal (2016-2025)")
            a["status"], a["comment"], a["source"] = "Puede descansar", txt, "Posiciones de la NFL"
            a["history"] = (a.get("history") or []) + [{"src": "Posiciones de la NFL", "tier": 1, "text": txt, "p": p_, "applied": True}]
            info["jugadores"].append({"player_id": pid, "name": a.get("name"), "position": a.get("position"), "p_play": p_,
                                      "rol": r["rol"]})
            st = starters.get(T)
            if st and st.get("player_id") == pid:
                st["p_play"] = min(st.get("p_play") or 1.0, p_)
    return out
