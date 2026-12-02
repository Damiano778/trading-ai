 from datetime import datetime, timezone
from typing import Optional, Literal
import math, os, re, time

import numpy as np
import pandas as pd
import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

VERSION = "0.2.0"
app = FastAPI(title="Trading AI Market Engine", version=VERSION,
              description="Motore tecnico LONG-only. Non invia ordini e non fornisce garanzie di rendimento.")
origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "*").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["*"])

BINANCE_INTERVALS = {"1m":"1m", "5m":"5m", "15m":"15m", "30m":"30m", "1h":"1h", "4h":"4h", "1d":"1d", "1w":"1w"}
YAHOO_INTERVALS = {"1m":"1m", "5m":"5m", "15m":"15m", "30m":"30m", "1h":"60m", "1d":"1d", "1w":"1wk"}
RANGES = {"1m":"7d", "5m":"60d", "15m":"60d", "30m":"60d", "1h":"730d", "1d":"5y", "1w":"10y"}
SYMBOL_RE = re.compile(r"^[A-Z0-9.^=_-]{1,30}$")


def clean_symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    if not SYMBOL_RE.fullmatch(symbol):
        raise HTTPException(422, "Simbolo non valido. Usa il formato previsto dalla fonte, ad esempio BTCUSDT, AAPL, ENI.MI o SAP.DE.")
    return symbol


def validate_candles(df: pd.DataFrame) -> pd.DataFrame:
    required = ["time", "open", "high", "low", "close", "volume"]
    if any(c not in df.columns for c in required):
        raise HTTPException(502, "La fonte dati non ha restituito tutte le colonne OHLCV.")
    d = df[required].copy().dropna(subset=["time", "open", "high", "low", "close"])
    for c in ["open", "high", "low", "close", "volume"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["open", "high", "low", "close"])
    d = d[(d[["open", "high", "low", "close"]] > 0).all(axis=1)]
    valid = (d.high >= d[["open", "close", "low"]].max(axis=1)) & (d.low <= d[["open", "close", "high"]].min(axis=1))
    d = d[valid].sort_values("time").drop_duplicates("time", keep="last").reset_index(drop=True)
    d["volume"] = d.volume.fillna(0).clip(lower=0)
    return d


def fetch_crypto(symbol: str, interval: str, limit: int = 500) -> pd.DataFrame:
    if interval not in BINANCE_INTERVALS:
        raise HTTPException(422, "Timeframe cripto non disponibile. Intervalli supportati: 1m, 5m, 15m, 30m, 1h, 4h, 1d, 1w. 15s e 30s non sono disponibili in questo motore.")
    try:
        r = requests.get("https://api.binance.com/api/v3/klines",
                         params={"symbol":symbol, "interval":BINANCE_INTERVALS[interval], "limit":min(max(limit, 100), 1000)}, timeout=15)
              if r.status_code == 451:
            yahoo_symbol = symbol[:-4] + "-USD" if symbol.endswith("USDT") else symbol
            if interval == "4h":
                raise HTTPException(422, "Timeframe 4h non disponibile nella fonte alternativa.")
            return fetch_stock(yahoo_symbol, interval)
        if r.status_code == 400:
            raise HTTPException(404, f"Simbolo {symbol} non trovato su Binance. Esempio: BTCUSDT.")
        r.raise_for_status(); rows = r.json()
    except HTTPException: raise
    except (requests.RequestException, ValueError) as e:
        raise HTTPException(502, f"Errore nel recupero dati Binance: {str(e)[:180]}")
    if not isinstance(rows, list) or not rows:
        raise HTTPException(404, "Binance non ha restituito candele per questo simbolo.")
    df = pd.DataFrame(rows, columns=["time","open","high","low","close","volume","close_time","qv","trades","tb","tq","ignore"])
    df["time"] = pd.to_datetime(df.time, unit="ms", utc=True)
    # Esclude la candela ancora in formazione.
    now_ms = int(time.time() * 1000)
    df = df[pd.to_numeric(df.close_time, errors="coerce") < now_ms]
    return validate_candles(df[["time","open","high","low","close","volume"]])


def fetch_stock(symbol: str, interval: str) -> pd.DataFrame:
    if interval not in YAHOO_INTERVALS:
        raise HTTPException(422, "Timeframe azionario non disponibile. Usa 1m, 5m, 15m, 30m, 1h, 1d o 1w. 4h, 15s e 30s non sono offerti da questa fonte.")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(symbol, safe='.-^=')}"
    try:
        r = requests.get(url, params={"range":RANGES[interval], "interval":YAHOO_INTERVALS[interval], "includePrePost":"false"},
                         headers={"User-Agent":"Mozilla/5.0 TradingAI/0.2"}, timeout=20)
        r.raise_for_status(); payload = r.json()
    except (requests.RequestException, ValueError) as e:
        raise HTTPException(502, f"Fonte azionaria non raggiungibile o risposta non valida: {str(e)[:180]}")
    result = (payload.get("chart") or {}).get("result")
    if not result:
        err = (payload.get("chart") or {}).get("error") or {}
        raise HTTPException(404, f"Nessun dato per {symbol}. Verifica il simbolo Yahoo Finance. {err.get('description','')}")
    item = result[0]; timestamps = item.get("timestamp") or []
    quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
    if not timestamps: raise HTTPException(404, "La fonte non ha restituito candele.")
    df = pd.DataFrame({"time":pd.to_datetime(timestamps, unit="s", utc=True), "open":quote.get("open"),
                       "high":quote.get("high"), "low":quote.get("low"), "close":quote.get("close"), "volume":quote.get("volume")})
    return validate_candles(df)


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff(); gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out = out.mask((loss == 0) & (gain > 0), 100).mask((gain == 0) & (loss > 0), 0)
    return out


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy(); c, h, l = d.close, d.high, d.low
    d["ema20"] = c.ewm(span=20, adjust=False).mean(); d["ema50"] = c.ewm(span=50, adjust=False).mean()
    d["ema200"] = c.ewm(span=200, adjust=False, min_periods=200).mean()
    d["rsi14"] = rsi(c)
    d["macd"] = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["macd_signal"] = d.macd.ewm(span=9, adjust=False).mean(); d["macd_hist"] = d.macd - d.macd_signal
    prev = c.shift(1); tr = pd.concat([h-l, (h-prev).abs(), (l-prev).abs()], axis=1).max(axis=1)
    d["atr14"] = tr.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    d["vol_avg20"] = d.volume.rolling(20, min_periods=20).mean()
    return d


def analyze_frame(df: pd.DataFrame, market: str, symbol: str, timeframe: str, capital: Optional[float], risk_pct: float) -> dict:
    d = add_indicators(validate_candles(df))
    if len(d) < 60: raise HTTPException(422, f"Servono almeno 60 candele valide; disponibili {len(d)}.")
    last = d.iloc[-1]; price = float(last.close); ts = pd.Timestamp(last.time)
    age = max(0, int((pd.Timestamp.now(tz="UTC") - ts).total_seconds()))
    # Soglie conservative; l'orario dell'ultima candela è riportato sempre al client.
    max_age = {"1m":180,"5m":600,"15m":1800,"30m":3600,"1h":10800,"4h":21600,"1d":172800,"1w":1209600}.get(timeframe, 3600)
    fresh = age <= max_age
    vals = {k:(float(last[k]) if pd.notna(last[k]) and math.isfinite(float(last[k])) else None)
            for k in ["ema20","ema50","ema200","rsi14","macd_hist","atr14","vol_avg20"]}
    if any(vals[k] is None for k in ["ema20","ema50","rsi14","macd_hist","atr14"]):
        raise HTTPException(422, "Storico insufficiente per calcolare tutti gli indicatori richiesti.")
    vol_ratio = float(last.volume / vals["vol_avg20"]) if vals["vol_avg20"] and vals["vol_avg20"] > 0 else None
    recent = d.tail(40); prior, current = recent.iloc[:20], recent.iloc[20:]
    structure_up = float(current.high.max()) > float(prior.high.max()) and float(current.low.min()) > float(prior.low.min())
    structure_down = float(current.high.max()) < float(prior.high.max()) and float(current.low.min()) < float(prior.low.min())
    score_parts = {
        "price_above_ema20": 15 if price > vals["ema20"] else 0,
        "ema20_above_ema50": 15 if vals["ema20"] > vals["ema50"] else 0,
        "price_above_ema200": 10 if vals["ema200"] is not None and price > vals["ema200"] else 0,
        "rsi_momentum": 15 if 50 <= vals["rsi14"] <= 68 else 0,
        "macd_momentum": 15 if vals["macd_hist"] > 0 else 0,
        "volume_confirmation": 10 if vol_ratio is not None and vol_ratio >= 1 else 0,
        "higher_highs_lows": 20 if structure_up else 0,
    }
    score = sum(score_parts.values())
    trend = "RIALZISTA" if price > vals["ema20"] > vals["ema50"] else ("RIBASSISTA" if price < vals["ema20"] < vals["ema50"] else "LATERALE / MISTO")
    atr = vals["atr14"]
    # Stop sotto il minimo recente o riferimento ATR, scegliendo il più prudente (più vicino al prezzo).
    swing_low = float(d.low.tail(20).min()); atr_stop = price - 1.5 * atr
    stop = max(swing_low - 0.1 * atr, atr_stop)
    risk_unit = price - stop
    tp1, tp2 = price + 2*risk_unit, price + 3*risk_unit
    enough = len(d) >= 200 and vals["ema200"] is not None
    blockers = []
    if not fresh: blockers.append("Dati troppo vecchi per il timeframe selezionato.")
    if not enough: blockers.append("Storico inferiore a 200 candele: EMA200 non disponibile.")
    if risk_unit <= 0 or risk_unit / price > 0.08: blockers.append("Stop tecnico non valido o troppo distante dal prezzo.")
    if not structure_up: blockers.append("La struttura dei massimi e minimi non conferma un trend crescente.")
    if vals["rsi14"] > 70: blockers.append("RSI in zona molto estesa: evitare un ingresso inseguitore.")
    if score < 75: blockers.append("Punteggio tecnico inferiore alla soglia iniziale di 75/100.")
    decision = "COMPRARE" if not blockers else "ATTENDERE"
    reasons = ["Prezzo sopra EMA20." if price > vals["ema20"] else "Prezzo non sopra EMA20.",
               "EMA20 sopra EMA50." if vals["ema20"] > vals["ema50"] else "EMA20 non sopra EMA50.",
               f"RSI(14): {vals['rsi14']:.1f}.", "MACD positivo." if vals["macd_hist"] > 0 else "MACD non positivo.",
               "Struttura con massimi e minimi crescenti." if structure_up else "Struttura crescente non confermata."]
    risk_eur = capital * risk_pct / 100 if capital is not None else None
    return {
      "engine":"Trading AI Market Engine", "version":VERSION, "symbol":symbol, "market":market, "timeframe":timeframe,
      "decision":decision, "trend":trend, "score":score, "score_is_probability":False, "score_components":score_parts,
      "price":price, "indicators":{"ema20":vals["ema20"],"ema50":vals["ema50"],"ema200":vals["ema200"],"rsi14":vals["rsi14"],"macd_histogram":vals["macd_hist"],"atr14":atr,"volume_ratio_20":vol_ratio},
      "levels":{"support_20_candles":swing_low,"resistance_20_candles":float(d.high.tail(20).max()),
                 "entry_reference":price if decision == "COMPRARE" else None,"stop_reference":stop if decision == "COMPRARE" else None,
                 "take_profit_1_reference":tp1 if decision == "COMPRARE" else None,"take_profit_2_reference":tp2 if decision == "COMPRARE" else None},
      "risk":{"capital_input":capital,"risk_percent":risk_pct,"risk_budget_eur_assuming_capital_is_eur":risk_eur,
              "position_size":None,"note":"La quantità non viene calcolata: servono conversione FX, lotto minimo, commissioni e slippage verificati. Il rischio effettivo può superare il budget per gap e slippage."},
      "data":{"source":"Binance public market data" if market=="crypto" else "Yahoo Finance chart endpoint (unofficial)","last_candle_utc":ts.isoformat(),"age_seconds":age,"freshness_passed":fresh,"candles":len(d),"realtime_guaranteed":False,"closed_candle_only":True},
      "reasons":reasons,"blockers":blockers,
      "limitations":["Punteggio euristico, non probabilità di successo e non validato per uso con denaro reale.","Dati azionari Yahoo non ufficiali: copertura, ritardi e limiti possono variare.","Il motore non invia ordini e non costituisce consulenza finanziaria.","15s e 30s non supportati; azioni 4h non supportate in questa versione."]}


class AnalyzeRequest(BaseModel):
    market: Literal["crypto", "stocks"]
    symbol: str = Field(min_length=1, max_length=30)
    timeframe: str = "1d"
    capital: Optional[float] = Field(default=None, gt=0)
    risk_pct: float = Field(default=1.0, gt=0, le=5)

class CombinedRequest(BaseModel):
    technical: dict
    visual: dict = Field(default_factory=dict)
    # Il client vision Puter passa solo dati strutturati estratti dall'immagine; non è una chiamata AI lato server.


def get_data(market: str, symbol: str, timeframe: str, limit: int = 500):
    symbol = clean_symbol(symbol)
    return fetch_crypto(symbol, timeframe, limit) if market == "crypto" else fetch_stock(symbol, timeframe), symbol

@app.get("/")
def root():
    return {"service":"Trading AI Market Engine", "version":VERSION, "docs":"/docs", "health":"/health", "status":"backend API"}

@app.get("/health")
def health():
    return {"status":"ok", "service":"Trading AI Market Engine", "version":VERSION, "utc":datetime.now(timezone.utc).isoformat()}

@app.get("/api/timeframes")
def timeframes():
    return {"crypto_supported":list(BINANCE_INTERVALS), "stocks_supported":list(YAHOO_INTERVALS),
            "unsupported":["15s","30s","4h stocks"], "note":"La disponibilità dipende dalla fonte; i dati azionari non sono garantiti realtime."}

@app.get("/api/analyze")
def analyze(market: str = Query(..., pattern="^(crypto|stocks)$"), symbol: str = Query(..., min_length=1, max_length=30),
            timeframe: str = Query("1d"), capital: Optional[float] = Query(None, gt=0), risk_pct: float = Query(1.0, gt=0, le=5),
            limit: int = Query(500, ge=100, le=1000)):
    df, symbol = get_data(market, symbol, timeframe, limit)
    return analyze_frame(df, market, symbol, timeframe, capital, risk_pct)

@app.post("/api/analyze")
def analyze_post(req: AnalyzeRequest):
    df, symbol = get_data(req.market, req.symbol, req.timeframe)
    return analyze_frame(df, req.market, symbol, req.timeframe, req.capital, req.risk_pct)

@app.post("/api/decision/combined")
def combined_decision(req: CombinedRequest):
    """Combina esito numerico e lettura visiva già ottenuta dal client AI; conflitti => ATTENDERE."""
    t, v = req.technical, req.visual
    if not t or t.get("decision") not in ("COMPRARE", "ATTENDERE"):
        raise HTTPException(422, "Analisi tecnica mancante o non valida.")
    if not v or v.get("status") != "ok":
        t["decision"] = "ATTENDERE"; t["combined_note"] = "Analisi visiva non disponibile o non verificabile: decisione bloccata."; return t
    visual_trend = str(v.get("trend", "")).upper()
    technical_trend = str(t.get("trend", "")).upper()
    if visual_trend not in ("RIALZISTA", "RIBASSISTA", "LATERALE"):
        t["decision"] = "ATTENDERE"; t["combined_note"] = "La lettura visiva non ha restituito una direzione valida."; return t
    if t["decision"] == "COMPRARE" and visual_trend != "RIALZISTA":
        t["decision"] = "ATTENDERE"; t["combined_note"] = "Conflitto tra analisi numerica e screenshot: ingresso bloccato."
    else:
        t["combined_note"] = "Lettura visiva e analisi numerica compatibili. La decisione resta soggetta ai controlli sui dati."
    t["visual_check"] = {"trend":visual_trend,"description":str(v.get("description", ""))[:1200],"source":"AI vision client"}
    return t

@app.get("/api/backtest")
def backtest(market: str = Query(..., pattern="^(crypto|stocks)$"), symbol: str = Query(...), timeframe: str = Query("1d"),
             limit: int = Query(500, ge=200, le=1000)):
    """Backtest didattico long-only EMA20/EMA50, costi esclusi: non è una prova di redditività."""
    df, symbol = get_data(market, symbol, timeframe, limit)
    d = add_indicators(df).dropna(subset=["ema20","ema50"]).copy()
    if len(d) < 100: raise HTTPException(422, "Storico insufficiente per il backtest.")
    d["signal"] = (d.ema20 > d.ema50).astype(int).shift(1).fillna(0)
    d["asset_return"] = d.close.pct_change().fillna(0)
    d["strategy_return"] = d.signal * d.asset_return
    equity = (1 + d.strategy_return).cumprod(); peak = equity.cummax(); drawdown = equity / peak - 1
    trades = int(((d.signal.diff() == 1)).sum())
    total = float(equity.iloc[-1] - 1); max_dd = float(drawdown.min())
    return {"symbol":symbol,"market":market,"timeframe":timeframe,"method":"Long-only EMA20 > EMA50, segnale ritardato di una candela",
            "candles":len(d),"entries":trades,"total_return_pct":round(total*100,2),"max_drawdown_pct":round(max_dd*100,2),
            "costs_included":False,"out_of_sample":False,"warning":"Backtest semplice sul campione scaricato, senza commissioni, slippage, tasse o survivorship bias. Non predice rendimenti futuri."}
