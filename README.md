# Trading-ML

Maskininlärningsdriven strategisökning för aktier. Testar tiotusentals
kombinationer av indikatorer, stop loss / trailing stop / take profit mot
valfria symboler och returnerar topp-10 algoritmer per winrate, utveckling,
drawdown och kombinerad score.

## Funktioner

- Provider-abstraktion: **yfinance** (gratis, ingen nyckel) + **Alpaca** (gratis signup, full historisk minutdata).
- 15+ inbyggda indikatorer — SMA/EMA/WMA, MACD, ADX, PSAR, RSI, Stochastic, CCI, Williams %R, ROC, MFI, Bollinger, ATR, Keltner, Donchian, OBV, VWAP, CMF.
- Regelbaserade strategier **och** ML-modeller (Random Forest / Gradient Boosting / Logistic Regression).
- Backtest med stop loss, take profit och trailing stop — alla kombinationer.
- Grid-sökning med cap + sampling när gridet blir för stort.
- Lokal parquet-cache så samma data aldrig hämtas två gånger.
- Rate-limit-hantering med exponentiell backoff.
- **Resume** — avbrott (Ctrl+C, container-restart, rate-limit-timeout) återupptas från state-filen.
- **Web-UI** på http://localhost:8765 med live progress, ETA, live topp-10, Stop-knapp och JSON-nedladdning.
- CLI som alternativ.
- **Test-dagar** i toplistorna så du ser hur många dagar strategin faktiskt utvärderades på.
- Tydliga ML-etiketter i UI:t, t.ex. **ML-WF Random Forest** för walk-forward-ML.

## Snabbstart

### Docker (rekommenderat)

```bash
docker compose up --build
# öppna http://localhost:8765
```

### Lokalt

```bash
pip install -r requirements.txt
uvicorn server:app --reload   # UI på http://localhost:8000
# eller CLI:
python main.py
```

## Systemkrav

- Python 3.12+ (lokalt) eller Docker 24+.
- ~2 GB disk för full cache av alla symboler × intervall.
- RAM: 1–4 GB beroende på dataomfång och antal kombinationer.

## Allt konfigureras från UI:t

Öppna http://localhost:8765 och konfigurera:

- **Symboler** (chip-multiselect, fri input, aliaser som `S&P500 → ^GSPC`).
- **Datakälla** (yfinance eller Alpaca; Alpaca-nycklar matas in här).
- **Period & intervall** (med snabbknappar för 2025 / YTD / senaste 12 mån).
- **Kapital & kostnader**.
- **Exits-grid** — stop loss, take profit, trailing stop som fritt redigerbara listor (`null` = ingen).
- **Indikator-grid** — varje registrerad indikator med sina parametrar som kommaseparerade listor.
- **ML-inställningar** — on/off, modeller, train/test-split, label-horisont, threshold.
- **Ranking-vikter** — sliders för total_return, win_rate, profit_factor, max_drawdown, sharpe.
- **Sökgränser** — max kombinationer, topp N.
- **Rate limit** — requests/min, backoff, max retries.

Default-värden sparas i `config/default_config.json`. Klicka "Spara som
default" i UI:t för att skriva över, "Exportera" för att ladda ner, eller
"Importera" för att ladda upp en tidigare sparad konfig.

## Datakällor — vilken ska jag välja?

| Intervall | yfinance-historik | Alpaca-historik | Räcker för hela 2025? |
|-----------|-------------------|-----------------|------------------------|
| 1m        | 30 dagar          | 2016 →          | Bara Alpaca            |
| 5m        | 60 dagar          | 2016 →          | Bara Alpaca            |
| 15m       | 60 dagar          | 2016 →          | Bara Alpaca            |
| 30m       | 60 dagar          | 2016 →          | Bara Alpaca            |
| 1h        | 730 dagar         | 2016 →          | Båda                   |
| 1d        | obegränsad        | 2016 →          | Båda                   |

**yfinance:** inga nycklar, fungerar direkt. Har inga officiella rate limits
men kan returnera 429 efter många requests — vår backoff hanterar det.

**Alpaca Markets:** signup (gratis Paper-konto räcker) på
https://alpaca.markets. Klistra in API Key + Secret i UI:t — sparas i
`config/secrets.json` (git-ignored). Rate limit: 200 req/min.

### Symbol-konventioner

- **S&P 500:** `^GSPC` på yfinance. Alpaca listar inte index direkt — mappas
  automatiskt till **SPY** (ETF, 1:1-proxy).
- **Dow:** `^DJI` / `DIA`.
- **Nasdaq-100:** `^IXIC` / `QQQ`.
- **Svenska aktier** finns bara på yfinance och kräver `.ST`-suffix: t.ex.
  `VOLV-B.ST`.
- **Krypto** (yfinance): `BTC-USD`, `ETH-USD`, osv.

## Cache

- `data_cache/<symbol>__<interval>__<provider>.parquet` — rådata.
- `data_cache/index.json` — vilka ranges som är cachade.
- Säker att radera för att tvinga ny nedladdning. Cachen har ingen TTL —
  återaktivera genom att radera eller kör med `force_refresh=True` i kod.

## Resume — hur det funkar

Varje körning identifieras av `run_id` = SHA1-hash av
`(symbols, interval, period, provider, indicator_grid, exits, ml, sökgränser, kostnader)`.

- Identisk konfiguration → samma `run_id` → befintlig state-fil läses och
  redan körda kombinationer hoppas över.
- Ändrad konfiguration → nytt `run_id` → färsk körning.
- State-fil: `state/<run_id>.json` med `completed_keys`, `partial_results`
  och `stop_requested`.
- I UI:t: klicka "Resume" i historik-fliken på en stoppad körning. I CLI:
  `python main.py --resume <run_id>`.
- För att börja om helt: radera `state/<run_id>.json`.

## Resultatfiler

`results/<run_id>_<YYYYMMDD_HHMMSS>.json`:

```json
{
  "run_id": "...",
  "status": "completed | stopped | error",
  "started_at": "...", "finished_at": "...",
  "config_used": { /* hela aktiva konfigen */ },
  "symbols": ["TSLA", "AAPL", "^GSPC"],
  "interval": "1d",
  "period": {"start": "...", "end": "..."},
  "data_summary": { "TSLA": {"rows": 252, "first": "...", "last": "..."} },
  "total_combinations_tested": 24680,
  "total_combinations_planned": 25000,
  "top_by_score":       [ {"rank": 1, "symbol": "TSLA", "strategy": "ema_cross", "params": {...}, "exits": {...}, "metrics": {...}, "score": 0.87} ],
  "top_by_win_rate":    [ ... ],
  "top_by_return":      [ ... ],
  "top_by_min_drawdown":[ ... ],
  "top_by_sharpe":      [ ... ],
  "all_results":        [ /* full lista */ ]
}
```

Ladda ner från UI:ts historik-flik, eller via `GET /api/runs/<id>/download`.

## Lägga till en ny indikator

1. Skriv en funktion i t.ex. `src/indicators/trend.py`:

   ```python
   @register("my_ind", default_params={"period": 10}, description="My indicator")
   def my_ind(df, period=10):
       return df["close"].rolling(period).mean() - df["close"]
   ```

2. Lägg till den i `config/default_config.json` under `indicator_param_grid`
   (eller editera i UI:t):

   ```json
   "my_ind": {"period": [5, 10, 20]}
   ```

3. Om du vill generera köp/sälj-signaler från den, lägg till en entry i
   `STRATEGY_FACTORIES` i `src/strategies/rule_based.py`.

4. ML-strategin plockar automatiskt upp indikatorn som feature via
   `src/ml/features.py` om du inkluderar den i `_DEFAULT_FEATURES`.

Inga andra filer behöver ändras — `GET /api/indicators` reflekterar registryt
dynamiskt.

## ML-strategier — hur träningen går till

- **Features:** alla registrerade indikatorer (+ enkla returer och
  volymkvoter) på daglig basis.
- **Label:** `1` om framtida `N`-bars return överstiger tröskel, annars `0`.
  N och tröskel är konfigurerbara (`label_horizon_bars`, `label_threshold_pct`).
- **Walk-forward:** modellen tränas bara på historik som redan fanns vid varje
  punkt och retränas rullande framåt. Ingen look-ahead.
- **Backtest:** signaler genereras löpande genom perioden efter att minsta
  träningsfönster uppnåtts.
- **Modeller:** `RandomForestClassifier`, `GradientBoostingClassifier`,
  `LogisticRegression` från scikit-learn (lätt att byta ut i
  `src/ml/models.py`).

### ML-fälten i UI:t — exakt vad de gör

ML-rutan i UI:t styr hur `src/ml/strategy.py` bygger labels, delar upp datan
och tränar modellen. Fälten påverkar alltså **själva ML-strategin**, inte de
regelbaserade strategierna.

#### Aktivera ML-sökning

- Om detta är **av** skapas **inga** ML-kombinationer alls.
- Om detta är **på** läggs ML-strategier till i sökningen utöver de vanliga
  indikatorstrategierna.
- I praktiken betyder det att optimeraren bygger en separat strategi per vald
  modell × train fraction × horizon × threshold × walk-forward-inställningar ×
  exit-kombination.

#### Modeller

Detta fält bestämmer **vilka sklearn-modeller** som ska testas.

- **Random Forest**
  - Tränar många beslutsträd och röstar mellan dem.
  - Brukar fånga icke-linjära mönster bättre än logistic regression.
  - Är ofta tyngre än logistic regression men brukar vara robust.
- **Gradient Boosting**
  - Bygger träd sekventiellt där varje nytt träd försöker rätta tidigare fel.
  - Kan bli stark på små/medelstora dataset men är ofta känsligare för brus.
- **Logistic Regression**
  - En enklare linjär klassificerare.
  - Brukar vara snabbast och lättast att tolka.
  - Fångar normalt inte lika komplexa samband som trädmodellerna.

Om du markerar flera modeller testas alla valda modeller som egna ML-strategier.

#### Train fraction

I walk-forward-läget styr detta hur stor del av den **tillgängliga historiken
bakåt** som används när modellen retränas.

Exempel:

- `0.7` betyder:
  - när modellen retränas används ungefär de senaste 70 % av den historik som
    finns tillgänglig just då
  - äldre data kan lämnas utanför den specifika träningsomgången

Viktigt:

- Högre värde:
  - längre historiskt minne
  - modellen blir mindre känslig för senaste marknadsskiftet
- Lägre värde:
  - kortare historiskt minne
  - modellen reagerar snabbare på nyare prisbeteende

Om train fraction blir för låg i förhållande till tillgänglig historik kan
modellen bli mer instabil eftersom varje reträning bygger på färre exempel.

#### Label horizon (bars)

Detta styr **hur långt fram i tiden labeln tittar**.

Systemet bygger labeln:

- `1` om framtida avkastning över `N` bars är större än threshold
- annars `0`

Exempel:

- `5` på daily-data betyder:
  - modellen försöker lära sig om priset kommer vara tillräckligt mycket högre
    om 5 dagar
- `5` på 1h-data betyder:
  - modellen försöker lära sig om priset kommer vara högre om 5 timmar

Högre horizon:

- mer “swing”-likt beteende
- färre, långsammare signaler

Lägre horizon:

- mer kortsiktigt beteende
- snabbare och ofta mer brusiga signaler

#### Label threshold %

Detta är **minsta framtida avkastning** som krävs för att labeln ska bli `1`.

Exempel:

- `0.01` betyder:
  - label = `1` bara om framtida return över horizon är större än **+1 %**

Det påverkar alltså inte exits direkt, utan **hur modellen definierar ett
"bra framtida utfall"**.

Högre threshold:

- modellen blir mer selektiv
- färre positiva labels
- ofta färre men “hårdare” signaler

Lägre threshold:

- fler positiva labels
- lättare för modellen att ge `1`
- ofta fler signaler, men ibland sämre kvalitet

#### Walk-forward retrain varje N bars

Detta styr hur ofta modellen tränas om under perioden.

Exempel:

- `5` betyder:
  - modellen tränas om var 5:e bar
  - mellan reträningarna används samma senast tränade modell

Lägre värde:

- modellen uppdateras oftare
- bättre anpassning till nya regimer
- betydligt långsammare körningar

Högre värde:

- modellen uppdateras mer sällan
- snabbare körningar
- större risk att modellen hinner bli "gammal" mellan reträningarna

#### Min train bars före första signal

Detta är minsta mängd historiska bars som måste finnas innan modellen får
träna första gången och börja ge signaler.

Exempel:

- `60` betyder:
  - inga ML-signaler genereras förrän minst 60 träningsbara bars finns

Högre värde:

- stabilare första modell
- färre tidiga signaler i perioden

Lägre värde:

- modellen kommer igång tidigare
- men första modellerna blir ofta mer brusiga och mindre pålitliga

### Hur fälten samverkar i praktiken

Om du till exempel sätter:

- Modell = `Random Forest`
- Train fraction = `0.7`
- Label horizon = `5`
- Label threshold % = `0.01`
- Walk-forward retrain = `5`
- Min train bars = `60`

så betyder det:

1. Features byggs från indikatorerna i `src/ml/features.py`.
2. För varje rad skapas en label som säger:
   "kommer priset vara mer än 1 % högre om 5 bars?"
3. När minst 60 träningsbara bars finns tränas modellen på tillgänglig historik
   bakåt.
4. Modellen predicerar nästa bars utan att ha sett framtiden.
5. Var 5:e bar tränas modellen om igen med nyare data.
6. Prediction omvandlas till 0/1-signaler.
7. De signalerna backtestas sedan med samma exit-logik som andra strategier.

### Viktiga bieffekter

- ML blir mycket långsammare än regelbaserade strategier eftersom modellen
  tränas om många gånger under samma körning.
- Om du väljer flera modeller ökar körtiden nästan linjärt.
- Om horizon/threshold ger väldigt få positiva labels kan modellen i praktiken
  bli passiv eller ge dåliga signaler.
- Features byggs från standardlistan i `src/ml/features.py`, inte från exakt
  samma parameterglid som du matar in i indikator-griden för regelstrategierna.

## Portar och volymer i Docker

- **Port 8765** (host) → **8000** (container) — webbgränssnittet. Ändras
  med `BIND_PORT` i `.env`.
- **Volymer** som måste mountas för persistens:
  - `./data_cache → /app/data_cache` (parquet-cache)
  - `./results → /app/results` (JSON-resultat)
  - `./state → /app/state` (resume-state)
  - `./config → /app/config` (default_config.json + secrets.json)
- `docker-compose.yml` är förkonfigurerad med allt ovan.

## Deployment-lägen

Två lägen styrs med env-variabler (kopiera `.env.example` till `.env` och
avkommentera de rader du behöver — Docker Compose läser `.env` automatiskt).

### Lokalt (default, ingen konfig behövs)

Porten binds till `127.0.0.1` → UI:t är bara åtkomligt från samma maskin.
Ingen autentisering behövs eftersom ingen utifrån kan nå tjänsten.

```bash
docker compose up --build
# http://localhost:8765
```

### VPS / extern åtkomst

Sätt i `.env`:

```
BIND_HOST=0.0.0.0
UI_AUTH_USER=admin
UI_AUTH_PASS=<ett långt, slumpat lösenord>
```

Detta gör att:

1. Porten binds till alla interface → nås från Internet.
2. HTTP Basic Auth aktiveras automatiskt (middleware i `server.py`) — utan
   giltiga credentials får man `401 Unauthorized` på alla endpoints.

Generera ett starkt lösenord med t.ex. `openssl rand -base64 32`.

**Rekommenderas:** lägg nginx/Caddy med TLS framför. Basic Auth över HTTP
skickar lösenordet i klartext (base64-encodat ≠ krypterat).

### Säkerhet

- `config/secrets.json` innehåller API-nycklar i klartext. Den är git-ignored
  men skyddas inte på annat sätt — se till att filsystemet är privat.
- `.env` är git-ignored. Commita aldrig riktiga credentials.

## Prestanda

- Typisk backtest-tid på 1 års daily OHLCV (~252 bars):
  - Regelbaserad strategi: ~5–20 ms/kombination.
  - ML-strategi: 0.5–3 s/kombination (domineras av modell-träning).
- Exempel: default-grid ger ca 1000–2000 regel-kombinationer × 5 symboler =
  ~5–20 sek totalt för daily-körning.
- Minutdata med 100 000+ bars per symbol: räkna med några minuter per symbol.

## Kända begränsningar (v1)

- Long-only — inga shorts.
- En position åt gången per symbol.
- SL/TP/trailing emuleras på bar-nivå med high/low; om samma bar träffar
  både SL och TP tas **SL först** (konservativt).
- Inga bracket-orders / partial exits.
- Inga dividend-adjusteringar utöver vad `auto_adjust=True` ger i yfinance
  respektive Alpacas standardadjustering.
- Walk-forward / cross-validation saknas; ML-strategin använder ett enkelt
  fast 70/30-split.
- Backtest-kostnader är förenklade (commission + slippage i %).

## Felsökning

- **Rate limit från yfinance** — kolla loggen för `sleeping Xs before retry`.
  Sänk `requests_per_minute` i UI:t eller byt till Alpaca.
- **Alpaca "credentials missing"** — klistra in API Key + Secret i UI:ts
  Datakälla-fält och klicka "Spara Alpaca-nycklar".
- **Tom resultatlista** — kolla `data_cache/index.json`: har datan
  verkligen hämtats? Kolla `data_summary` i körningen.
- **Resume körs om kombinationer** — olika konfig ger olika `run_id`.
  Samma konfig → samma id; radera inte state-filen om du vill fortsätta.
- **UI visar inte live topp-10** — SSE behöver modernt browser-stöd
  (Chrome/Firefox/Safari senaste 5 åren) och **ingen** proxy som buffrar
  `text/event-stream`. I Docker är detta inget problem.

## Struktur

```
Trading-ML/
├── main.py, server.py
├── config/default_config.json
├── src/
│   ├── data/            # cache + fetcher + providers (yfinance, alpaca)
│   ├── indicators/      # registry + alla indikatorer
│   ├── strategies/      # rule_based + combinator
│   ├── ml/              # features, labeler, models, strategy
│   ├── backtest/        # engine + metrics
│   ├── optimizer/       # search + ranking
│   └── utils/           # events, state, logger
├── webui/               # HTML/CSS/JS
└── Dockerfile, docker-compose.yml
```
