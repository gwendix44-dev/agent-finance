"""Agent de trading FICTIF : aucun courtier, aucun ordre réel."""
import json, os, sys, time, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
CAPITAL, GOAL, FLOOR = 200.0, 400.0, 100.0
RISK_TRADE, RISK_DAY = 10.0, 30.0
MAX_POS = 2          # positions simultanées
SLIP = 0.0005        # glissement par ordre (hypothèse)
ASSETS = {
 "SPY":    dict(name="S&P 500 (SPY)", tz="America/New_York", open=(9,30), close=(16,0), fee=0.001, usd=True),
 "CW8.PA": dict(alert_only=True, name="MSCI World (CW8)", tz="Europe/Paris", open=(9,0), close=(17,30), fee=0.001),
 "IMAE.AS":dict(alert_only=True, name="MSCI Europe (IMAE)", tz="Europe/Amsterdam", open=(9,0), close=(17,30), fee=0.001),
 "URTH":   dict(name="MSCI World (URTH, US)", tz="America/New_York", open=(9,30), close=(16,0), fee=0.001, usd=True),
 "VGK":    dict(name="Europe (VGK, US)", tz="America/New_York", open=(9,30), close=(16,0), fee=0.001, usd=True),
 "BTC-EUR":dict(name="Bitcoin", crypto=True, fee=0.0025),
}
UA = {"User-Agent": "Mozilla/5.0"}

def http(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read()

def bars(sym, now, rng="5d"):
    """Bougies 5 min terminées : [(début, o, h, l, c)]"""
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{sym}?interval=5m&range={rng}"
    r = json.loads(http(url))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    rows = zip(r.get("timestamp", []), q["open"], q["high"], q["low"], q["close"])
    return [x for x in rows if None not in x and x[0] + 300 <= now]

def new_state():
    return dict(cash=CAPITAL, positions={}, trades=[], log=[], last={}, prices={}, done={},
                day="", day_pnl=0.0, halted=False, history=[], news=[], news_slot="", errors={})

def local(sym, ts):
    return datetime.fromtimestamp(ts, ZoneInfo(ASSETS[sym].get("tz", "Europe/Paris")))

def minutes(d): return d.hour * 60 + d.minute

def equity(s):
    return s["cash"] + sum(p["qty"] * s["prices"].get(k, {}).get("eur", p["entry"]) * (1 - ASSETS[k]["fee"] - SLIP)
                           for k, p in s["positions"].items())

def note(s, now, text):
    s["log"] = ([{"t": now, "msg": text}] + s["log"])[:100]

def sell(s, sym, price, ts, why):
    p = s["positions"].pop(sym)
    px = price * (1 - SLIP)
    got = p["qty"] * px * (1 - ASSETS[sym]["fee"])
    pnl = got - p["cost"]
    s["cash"] += got
    s["day_pnl"] += pnl
    s["trades"] = ([dict(sym=sym, name=ASSETS[sym]["name"], opened=p["t"], closed=ts, entry=p["entry"],
                         exit=px, pnl=round(pnl, 2), why=why)] + s["trades"])[:200]
    note(s, ts, f"VENTE {ASSETS[sym]['name']} à {px:.2f} € ({why}) : {pnl:+.2f} €")

def manage(s, sym, bar, fx):
    p = s["positions"].get(sym)
    t, o, h, l, c = bar
    if not p or t < p["bar"] + 300: return
    o, h, l, c = (x * fx for x in (o, h, l, c))
    a = ASSETS[sym]
    if l <= p["stop"]:   return sell(s, sym, min(o, p["stop"]), t + 300, "stop")
    if h >= p["target"]: return sell(s, sym, max(o, p["target"]), t + 300, "objectif")
    if a.get("crypto"):
        if t + 300 - p["t"] >= 86400: sell(s, sym, c, t + 300, "24 h écoulées")
    else:
        end = a["close"][0] * 60 + a["close"][1]
        if minutes(local(sym, t)) + 5 >= end - 5 or local(sym, t).date() != local(sym, p["bar"]).date():
            sell(s, sym, c, t + 300, "avant la clôture")

def signal(sym, bs):
    """Renvoie (stop, objectif, clé) en devise de cotation, ou None."""
    t, o, h, l, c = bs[-1]
    if ASSETS[sym].get("crypto"):
        prev = [b for b in bs[:-1] if b[0] >= t - 86400]
        if len(prev) < 200: return None
        top = max(b[2] for b in prev)
        if c > top >= bs[-2][4]: return c * 0.985, c * 1.03, str(t)
        return None
    a, d = ASSETS[sym], local(sym, t).date()
    start = a["open"][0] * 60 + a["open"][1]
    end = a["close"][0] * 60 + a["close"][1]
    day = [b for b in bs if local(sym, b[0]).date() == d and start <= minutes(local(sym, b[0])) < end]
    rng = [b for b in day if minutes(local(sym, b[0])) < start + 15]
    after = [b for b in day if minutes(local(sym, b[0])) >= start + 15]
    if len(rng) < 3 or not after or after[-1][0] != t or minutes(local(sym, t)) > end - 90: return None
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    first = next((b for b in after if b[4] > hi), None)
    if not first or first[0] != t: return None
    stop = (hi + lo) / 2
    return stop, c + 2 * (c - stop), str(d)

def buy(s, sym, bs, fx, now):
    if s["halted"] or sym in s["positions"] or len(s["positions"]) >= MAX_POS: return
    sig = signal(sym, bs)
    if not sig: return
    stop, target, key = sig
    t, c = bs[-1][0], bs[-1][4]
    a = ASSETS[sym]
    # les cours Euronext de Yahoo arrivent avec environ 15 min de retard
    if now - (t + 300) > (900 if (a.get("usd") or a.get("crypto")) else 1800): return
    if a.get("crypto"):
        today = datetime.fromtimestamp(now, PARIS).date()
        n = sum(1 for x in s["trades"] if x["sym"] == sym and datetime.fromtimestamp(x["opened"], PARIS).date() == today)
        if n >= 2: return
    elif s["done"].get(sym) == key: return
    s["done"][sym] = key
    if a.get("alert_only"):
        return note(s, now, f"ALERTE {a['name']} : cassure vers le haut à {c:.2f} € (cours retardé, aucun achat)")
    entry, stop, target = c * fx * (1 + SLIP), stop * fx, target * fx
    unit_cost = entry * (1 + a["fee"])
    unit_risk = unit_cost - stop * (1 - SLIP) * (1 - a["fee"])
    unit_gain = target * (1 - SLIP) * (1 - a["fee"]) - unit_cost
    if unit_gain <= 0:
        return note(s, now, f"Signal {a['name']} ignoré : les frais dépassent le gain visé")
    open_risk = sum(p["risk"] for p in s["positions"].values())
    room = min(RISK_TRADE, RISK_DAY + min(s["day_pnl"], 0) - open_risk, equity(s) - FLOOR - open_risk)
    budget = min(s["cash"], equity(s) / MAX_POS)   # jamais d'effet de levier
    qty = min(room / unit_risk, budget / unit_cost)
    if qty * unit_cost < 10: return note(s, now, f"Signal {a['name']} ignoré : limite de risque ou liquidités")
    cost = qty * unit_cost
    s["cash"] -= cost
    s["positions"][sym] = dict(name=a["name"], qty=qty, entry=entry, stop=stop, target=target, cost=cost,
                               risk=qty * unit_risk, gain=qty * unit_gain, t=now, bar=t)
    note(s, now, f"ACHAT {a['name']} pour {cost:.2f} € à {entry:.2f} € (stop {stop:.2f}, objectif {target:.2f}, "
                 f"perte prévue {qty*unit_risk:.2f} €, gain visé {qty*unit_gain:.2f} €)")

def step(s, data, fx_usd, now):
    today = str(datetime.fromtimestamp(now, PARIS).date())
    if s["day"] != today: s["day"], s["day_pnl"] = today, 0.0
    for sym, bs in data.items():
        if not bs: continue
        fx = fx_usd if ASSETS[sym].get("usd") else 1.0
        if fx is None: continue
        for b in bs:
            if b[0] > s["last"].get(sym, 0): manage(s, sym, b, fx)
        s["prices"][sym] = dict(name=ASSETS[sym]["name"], eur=bs[-1][4] * fx, t=bs[-1][0] + 300)
    for sym, bs in data.items():
        fx = fx_usd if ASSETS[sym].get("usd") else 1.0
        if bs and fx and bs[-1][0] > s["last"].get(sym, 0):
            buy(s, sym, bs, fx, now)
            s["last"][sym] = bs[-1][0]
    eq = equity(s)
    if not s["halted"] and eq <= FLOOR + 0.5:
        for sym in list(s["positions"]): sell(s, sym, s["prices"][sym]["eur"], now, "arrêt total")
        s["halted"] = True
        note(s, now, "ARRÊT TOTAL : le portefeuille a atteint le plancher")
    s["equity"], s["updated"] = round(equity(s), 2), now
    if not s["history"] or now - s["history"][-1][0] >= 3600:
        s["history"] = (s["history"] + [[now, s["equity"]]])[-2000:]

def headlines(s, now):
    d = datetime.fromtimestamp(now, PARIS)
    slot = f"{d.date()} {'soir' if d.hour >= 20 else 'matin'}"
    if d.hour < 8 or s["news_slot"] == slot: return
    try:
        root = ET.fromstring(http("https://feeds.finance.yahoo.com/rss/2.0/headline?s=SPY,URTH,VGK,BTC-USD&region=US&lang=en-US"))
        s["news"] = [dict(title=i.findtext("title"), link=i.findtext("link")) for i in root.iter("item")][:10]
        s["news_slot"] = slot
    except Exception as e:
        s["errors"]["actualités"] = str(e)[:150]

def main():
    s = new_state()
    if os.path.exists("data.json"):
        with open("data.json") as f: s.update(json.load(f))
    now, data, fx = int(time.time()), {}, None
    s["errors"] = {}
    try: fx = 1 / bars("EURUSD=X", now)[-1][4]
    except Exception as e: s["errors"]["EUR/USD"] = str(e)[:150]
    for sym in ASSETS:
        try: data[sym] = bars(sym, now)
        except Exception as e: s["errors"][sym] = str(e)[:150]
    step(s, data, fx, now)
    headlines(s, now)
    with open("data.json", "w") as f: json.dump(s, f, ensure_ascii=False, indent=1)
    print(s["equity"], s["errors"])
    if not data: sys.exit(1)

if __name__ == "__main__": main()
