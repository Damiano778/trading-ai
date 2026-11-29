# Trading AI — Market Engine 0.2.0

Backend FastAPI LONG-only per analisi tecnica di criptovalute e azioni. **Non è un sistema validato per investire denaro reale.** Non invia ordini.

## Funzioni
- Binance public klines per crypto; Yahoo Finance chart endpoint non ufficiale per azioni.
- Indicatori calcolati dal backend: EMA20/50/200, RSI14, MACD, ATR14 e rapporto volumi.
- Controlli OHLC, rimozione candela crypto ancora aperta, timestamp e freschezza.
- Decisione conservativa LONG-only; dati insufficienti o conflitti bloccano l'ingresso.
- Endpoint JSON GET/POST, endpoint di combinazione con visione AI client-side e backtest didattico.
- Nessun invio ordini.

## Limiti da conoscere
- Yahoo Finance è una fonte non ufficiale, soggetta a blocchi, ritardi e disponibilità variabile. Non garantisce copertura o realtime per tutte le borse.
- Crypto supporta 1m, 5m, 15m, 30m, 1h, 4h, 1d, 1w. Azioni: 1m, 5m, 15m, 30m, 1h, 1d, 1w. 15s/30s e 4h azioni non sono implementati.
- Il punteggio è euristico e non è una probabilità. La logica non è stata validata prospetticamente.
- I livelli sono riferimenti tecnici, non garanzie. La dimensione posizione non viene calcolata perché servono conversione FX, lotto, commissioni e slippage.
- L'analisi screenshot richiede un client vision (es. Puter.js) nel frontend. Il backend non finge di analizzare immagini: riceve la lettura strutturata del client in `/api/decision/combined` e blocca segnali in conflitto.
- Il backtest è illustrativo, senza costi e non out-of-sample.

## Avvio locale
```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Apri `/health` e `/docs`.

## API
```text
GET  /api/analyze?market=crypto&symbol=BTCUSDT&timeframe=1h&capital=1000&risk_pct=1
GET  /api/analyze?market=stocks&symbol=AAPL&timeframe=1d
POST /api/analyze
GET  /api/backtest?market=crypto&symbol=BTCUSDT&timeframe=1d
POST /api/decision/combined
GET  /api/timeframes
```
POST `/api/analyze` body:
```json
{"market":"crypto","symbol":"BTCUSDT","timeframe":"1h","capital":1000,"risk_pct":1}
```
POST `/api/decision/combined` body:
```json
{"technical":{"decision":"COMPRARE","trend":"RIALZISTA"},"visual":{"status":"ok","trend":"RIALZISTA","description":"Descrizione sintetica dello screenshot"}}
```
Il campo `visual` deve provenire da una vera analisi AI vision eseguita nel frontend, non da testo inventato. Se la lettura visiva manca o non è valida, la decisione viene bloccata.

## Deploy Render
1. Caricare la cartella in un repository GitHub.
2. Render → New → Blueprint e selezionare il repository (usa `render.yaml`).
3. Attendere il deploy e verificare `/health`.
4. Configurare `CORS_ORIGINS` con il dominio esatto del sito.
5. Collegare il frontend all'URL del servizio.

Il piano gratuito può sospendere il servizio quando inattivo e non è adatto a trading a bassa latenza. Non inserire chiavi segrete nel frontend. Il servizio non è ancora pubblicato: serve autorizzazione/accesso all'account di hosting.
