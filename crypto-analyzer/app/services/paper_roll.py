"""Paper-only futures strategy shared by the project scheduler and the CLI."""
import threading
from contextlib import closing
import json
import logging
import math
import os
from functools import lru_cache
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pymysql
import requests
import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / 'data' / 'paper_roll.sqlite3'
STATUS = ROOT / 'logs' / 'paper_roll.json'
BAR, HOUR, DAY = 300, 3600, 86400
FEE, SLIP, MMR = .0004, .0005, .01
LEVERAGE, MAX_BARS = 10, 288
CST = timezone(timedelta(hours=8))


def stamp(t):
    return datetime.fromtimestamp(t, CST).isoformat()


def day(t):
    return stamp(t)[:10]


def bias(closes):
    if len(closes) != 7:
        raise ValueError('Seven closed UTC daily candles required')
    delta = closes[-1] - sum(closes)/7
    return (delta > 0) - (delta < 0)


def signal(hours, side):
    """28 completed OHLCV bars, mirrored for short entries."""
    if not side or len(hours) != 28:
        return None
    hi = [max(side*h, side*l) for _, h, l, _, _ in hours]
    lo = [min(side*h, side*l) for _, h, l, _, _ in hours]
    o, h, l, c, v = hours[-1]
    floor = min(lo[-10:-4])
    if floor <= min(lo[-16:-10]) or max(hi[-10:-4]) <= max(hi[-16:-10]):
        return None
    if side*hours[-2][3] >= side*hours[-5][3] or min(lo[-4:]) < floor-.002*c:
        return None
    span = h-l
    liquidity = sum(x[3]*x[4] for x in hours[-24:])
    if span <= 0 or liquidity < 1e7 or lo[-1] > min(lo[-3:-1]):
        return None
    if min(side*o, side*c)-lo[-1] < .30*span or side*c < lo[-1]+.60*span:
        return None
    if v < sum(x[4] for x in hours[-21:-1])/20:
        return None
    return dict(side=side, stop=side*(lo[-1]-.001*c),
                level=side*max(hi[:-4]), liquidity=liquidity)


def trigger(setup, candles):
    """First breakout only, during the hour following a closed signal."""
    side, stop = setup['side'], setup['stop']
    for t in range(6, min(18, len(candles))):
        _, h, l, close, _ = candles[t]
        if (l <= stop if side == 1 else h >= stop):
            return None
        edge = max(max(side*x[1], side*x[2]) for x in candles[t-6:t])
        if side*close > edge:
            room = (setup['level']-close)/(close-stop)
            return (t-5, room) if room >= 1.8 else None
    return None


def fresh(now):
    # First eligible entry is the next 5m boundary, never a historical trade.
    return dict(started=now, cursor=(now//BAR+1)*BAR, cash=100., bank=0.,
                position=None, last_entry=0, today='', used=[], trades=0,
                hour=0, setups={}, stats={}, last_close=None)


def eligible(state, t, symbol):
    return (state['cash'] > 0 and state['position'] is None
            and t-state['last_entry'] >= 4*HOUR
            and (state['today'] != day(t) or
                 (len(state['used']) < 3 and symbol not in state['used'])))


def enter(state, t, symbol, setup, raw, filters):
    if not eligible(state, t, symbol):
        return False
    side, stop = setup['side'], setup['stop']
    price = raw*(1+side*SLIP)
    risk = side*(price-stop)
    lot = filters['MARKET_LOT_SIZE']
    step = float(lot['stepSize'])
    qty = math.floor(state['cash']/price/(1/LEVERAGE+FEE)/step)*step
    if (risk <= 0 or not float(lot['minQty']) <= qty <= float(lot['maxQty'])
            or price*qty < float(filters['MIN_NOTIONAL']['notional'])):
        return False
    if state['today'] != day(t):
        state.update(today=day(t), used=[])
    state['used'].append(symbol)
    state['last_entry'] = t
    state['position'] = dict(symbol=symbol, side=side, entry=price, opened=t,
                             qty=qty, stop=stop, initial=stop, risk=risk,
                             target=price+side*2*risk, funding=0.)
    return True


def settle_bar(state, t, bar, mark_high, mark_low, funding_per_unit=0.):
    p = state['position']
    side, entry, q, stop, target = (p[k] for k in ('side','entry','qty','stop','target'))
    o, h, l, c, _ = bar
    age = (t-p['opened'])//BAR+1
    if age > 1:
        p['funding'] -= side*q*funding_per_unit
    adverse = mark_low if side == 1 else mark_high
    margin = entry/LEVERAGE + p['funding']/q + side*(adverse-entry)
    if margin <= MMR*adverse:
        price, reason = adverse, 'liquidation'
    elif side*(o-stop) <= 0:
        price, reason = o, 'gap'
    elif side*(o-target) >= 0:
        price, reason = target, 'target'
    elif l <= stop <= h:
        price, reason = stop, 'stop' if stop == p['initial'] else 'protect'
    elif l <= target <= h:
        price, reason = target, 'target'
    elif age == 24 and side*(c-entry) <= 0:
        price, reason = c, 'stale'
    elif age >= MAX_BARS:
        price, reason = c, 'timeout'
    else:
        if side*((h if side == 1 else l)-entry) >= p['risk']:
            p['stop'] = entry
        p['last'] = c
        p['estimated_net'] = q*(side*(c*(1-side*SLIP)-entry)-FEE*(entry+c*(1-side*SLIP)))+p['funding']
        return None
    fill = price*(1-side*SLIP)
    net = q*(side*(fill-entry)-FEE*(entry+fill))+p['funding']
    if reason == 'liquidation':
        net = -q*entry*(1/LEVERAGE+FEE)
    state['cash'] = max(0., state['cash']+net)
    tier = state['bank']+100
    pull = tier if state['cash']+state['bank'] >= 2*tier else 0.
    state['cash'] -= pull
    state['bank'] += pull
    state['trades'] += 1
    state['position'] = None
    state['last_close'] = dict(**p, exit_bar=stamp(t), exit=fill, reason=reason,
                               net=net, withdrawn=pull, cash=state['cash'], bank=state['bank'])
    return state['last_close']


def read_db():
    e = dotenv_values(ROOT/'.env')
    conn = pymysql.connect(host=e['DB_HOST'], port=int(e['DB_PORT']), user=e['DB_USER'],
                           password=e['DB_PASSWORD'], database=e['DB_NAME'],
                           connect_timeout=8, read_timeout=35, autocommit=True)
    conn.cursor().execute('SET SESSION TRANSACTION READ ONLY')
    return conn


def candles(db, symbols, tf, start, end, step):
    """Return only complete contiguous series. End is exclusive."""
    result = {}
    since, until = [datetime.fromtimestamp(n, timezone.utc).replace(tzinfo=None) for n in (start,end)]
    for j in range(0,len(symbols),30):
        group = symbols[j:j+30]
        sql = """SELECT symbol,open_time,open_price,high_price,low_price,close_price,volume
                 FROM kline_data FORCE INDEX(idx_unique_kline)
                 WHERE exchange='binance_futures' AND symbol IN %s AND timeframe=%s
                 AND timestamp >= %s AND timestamp < %s"""
        with db.cursor() as cur:
            cur.execute(sql,(tuple(group),tf,since,until))
            series = {}
            for symbol, ms, *values in cur:
                if None in values or ms % (1000*step):
                    continue
                o,h,l,c,v = map(float,values)
                if 0 < l <= min(o,c) and h >= max(o,c) and v>0:
                    series.setdefault(symbol,{})[ms//1000] = (o,h,l,c,v)
        for symbol, points in series.items():
            if all(t in points for t in range(start,end,step)):
                result[symbol] = [points[t] for t in range(start,end,step)]
    return result


def scan(db, state, hour):
    symbols = yaml.safe_load((ROOT/'config.yaml').read_text(encoding='utf8'))['symbols'][:300]
    midnight = hour//DAY*DAY
    days = candles(db, symbols, '1d', midnight-7*DAY, midnight, DAY)
    if not all(s in days for s in ('BTC/USDT','ETH/USDT')):
        raise RuntimeError('Missing BTC or ETH daily close')
    sides = {s:bias([b[3] for b in bs]) for s,bs in days.items()}
    side = sides['BTC/USDT'] if sides['BTC/USDT']==sides['ETH/USDT'] else 0
    aligned = [s for s in symbols if side and sides.get(s)==side]
    data = candles(db, aligned, '15m', hour-28*HOUR, hour, 900)
    if aligned and not data:
        raise RuntimeError('Waiting for 15m history')
    setups = {}
    for s, bs in data.items():
        hours = []
        for i in range(0,len(bs),4):
            group = bs[i:i+4]
            hours.append((group[0][0],max(x[1] for x in group),min(x[2] for x in group),
                          group[-1][3],sum(x[4] for x in group)))
        candidate = signal(hours,side)
        if candidate:
            setups[s] = candidate
    state.update(hour=hour, setups=setups, stats=dict(signal_close=stamp(hour), pool=len(symbols),
                 daily=len(days), btc=sides['BTC/USDT'], eth=sides['ETH/USDT'], direction=side,
                 aligned=len(aligned), complete_hours=len(data), candidates=list(setups)))


def public(endpoint, **params):
    if endpoint not in {'exchangeInfo','markPriceKlines','fundingRate'}:
        raise ValueError('Public market data only')
    r = requests.get('https://fapi.binance.com/fapi/v1/'+endpoint, params=params, timeout=12)
    r.raise_for_status()
    return r.json()


def rules(symbol):
    name = symbol.replace('/','')
    for row in public('exchangeInfo')['symbols']:
        if row['symbol']==name:
            return {f['filterType']: f for f in row['filters']}
    raise RuntimeError('Contract not listed')


def process(db, state):
    # Replay one completed 5m bar. Only the prior bars may trigger an entry at its open.
    t = state['cursor']
    hour = (t-1)//HOUR*HOUR
    if state['hour'] != hour and not state['position'] and not state.get('paused'):
        scan(db,state,hour)
    bar = None
    if (not state['position'] and state['cash']>0 and not state.get('paused')
            and t >= state.get('resume_after', 0)):
        setups = state['setups']
        data = candles(db,list(setups),'5m',hour-6*BAR,t+BAR,BAR)
        if len(data)!=len(setups):
            raise RuntimeError('Incomplete 5m candidate data')
        choices=[]
        for s, bs in data.items():
            hit = trigger(setups[s],bs[:-1])
            if hit and hour+hit[0]*BAR==t and eligible(state,t,s):
                choices.append((-hit[1],-setups[s]['liquidity'],s))
        for _,_,s in sorted(choices):
            bar = data[s][-1]
            if enter(state,t,s,setups[s],bar[0],rules(s)):
                break
    pos = state['position']
    if pos:
        s = pos['symbol']
        if bar is None:
            bar = candles(db,[s],'5m',t,t+BAR,BAR)[s][0]
        name = s.replace('/','')
        m = public('markPriceKlines',symbol=name,interval='1m',startTime=t*1000,
                   endTime=(t+BAR)*1000-1,limit=5)
        if [x[0] for x in m]!=[i*1000 for i in range(t,t+BAR,60)]:
            raise RuntimeError('Incomplete mark price data')
        funding = 0.
        if t>pos['opened'] and t%HOUR==0:
            records = public('fundingRate',symbol=name,startTime=t*1000,endTime=(t+BAR)*1000-1)
            funding = sum(float(x['markPrice'])*float(x['fundingRate']) for x in records)
        settle_bar(state,t,bar,max(float(x[2]) for x in m),min(float(x[3]) for x in m),funding)
    state['cursor'] += BAR


_worker = threading.Lock()
log = logging.getLogger(__name__)


class StorageUnavailable(RuntimeError):
    """Wallet storage failure must not prevent the web app from starting."""


@lru_cache(maxsize=1)
def sqlite_driver():
    # Some self-built Linux Python installations omit the _sqlite3 extension.
    try:
        import sqlite3
    except ImportError:
        try:
            import pysqlite3 as sqlite3
        except ImportError as exc:
            raise StorageUnavailable(
                "SQLite unavailable. Install pysqlite3-binary in the service virtualenv."
            ) from exc
    return sqlite3


def connect():
    sqlite3 = sqlite_driver()
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=5)
    con.execute('CREATE TABLE IF NOT EXISTS paper (id INTEGER PRIMARY KEY, payload TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY, payload TEXT)')
    return con


def _load(con):
    row = con.execute('SELECT payload FROM paper WHERE id=1').fetchone()
    return json.loads(row[0]) if row else fresh(int(time.time()))


def _save(con, state):
    con.execute('INSERT OR REPLACE INTO paper VALUES(1,?)', (json.dumps(state),))


def snapshot(state):
    now = int(time.time())
    pos = state['position']
    total = state['cash'] + state['bank']
    return dict(mode='PAPER ONLY', pid=state.get('pid'), updated=state.get('updated'),
                phase=state.get('phase','waiting'), paused=state.get('paused',False),
                online=0 <= now-state.get('heartbeat',0) < 120,
                started=stamp(state['started']), next_bar=stamp(state['cursor']),
                trading=state['cash'], withdrawn=state['bank'], closed_total=total,
                equity=total+(pos or {}).get('estimated_net',0),
                next_tier=2*(100+state['bank']), trades=state['trades'],
                today=len(state['used']) if state['today']==day(now) else 0,
                position=pos, last_close=state['last_close'], scan=state['stats'])


def dashboard():
    with closing(connect()) as con:
        con.execute('BEGIN')
        result = snapshot(_load(con))
        result['history'] = [json.loads(row[0]) for row in con.execute(
            'SELECT payload FROM trades ORDER BY id DESC LIMIT 100')]
        return result


def set_paused(paused):
    with closing(connect()) as con, con:
        con.execute('BEGIN IMMEDIATE')
        state = _load(con)
        if state.get('paused',False) and not paused:
            # Never open on a signal that elapsed during a pause.
            state['resume_after'] = (int(time.time())//BAR+1)*BAR
        state['paused'] = paused
        _save(con,state)


def tick():
    """Serialize the cursor, open position and tier changes even across processes."""
    if not _worker.acquire(blocking=False):
        return
    try:
        with closing(connect()) as con:
            try:
                con.execute('BEGIN IMMEDIATE')
            except sqlite_driver().OperationalError as exc:
                if 'locked' in str(exc):
                    return
                raise
            state = _load(con)
            now = int(time.time())
            try:
                if state['cursor']+BAR+15 <= now or not state['hour']:
                    with read_db() as db:
                        if not state['hour'] and not state.get('paused'):
                            scan(db,state,(state['cursor']-1)//HOUR*HOUR)
                        for _ in range(12):
                            if state['cursor']+BAR+15 > now:
                                break
                            old = state['trades']
                            process(db,state)
                            if old != state['trades']:
                                con.execute('INSERT INTO trades VALUES(?,?)',
                                            (state['trades'],json.dumps(state['last_close'])))
                state['phase'] = 'running'
            except Exception as exc:
                log.exception('Paper roll waiting for market data')
                con.rollback()
                con.execute('BEGIN IMMEDIATE')
                state = _load(con)
                state['phase'] = 'retry: '+type(exc).__name__
            now = int(time.time())
            state.update(pid=os.getpid(), heartbeat=now, updated=stamp(now))
            _save(con,state)
            con.commit()
            STATUS.parent.mkdir(exist_ok=True)
            tmp = STATUS.with_suffix('.tmp.'+str(os.getpid()))
            tmp.write_text(json.dumps(snapshot(state),ensure_ascii=False,indent=2),encoding='utf8')
            tmp.replace(STATUS)
    except StorageUnavailable as exc:
        log.error("Paper roll disabled: %s", exc)
    finally:
        _worker.release()


def schedule_tick():
    if not _worker.locked():
        threading.Thread(target=tick, daemon=True, name='PaperRoll').start()
