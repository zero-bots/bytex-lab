"""Build data.js from a Bytex backtest run. Usage: python scripts/build_data.py <bytex-repo-root>
Reads catalog/ (sample bars) and reports/atr-flush-snapback-sample/ (engine CSV output). Values are copied, never invented."""
import csv, glob, json, sys, hashlib, os
from decimal import Decimal
import pyarrow.parquet as pq

root = sys.argv[1]
rep = os.path.join(root, 'reports', 'atr-flush-snapback-sample')
rows = lambda f: list(csv.DictReader(open(os.path.join(rep, f), newline='')))
iso = lambda s: s[:16] + 'Z'  # 2025-01-01T08:24:00.0000000Z -> minute precision

bars = pq.read_table(glob.glob(os.path.join(root, 'catalog/bars/*/segments/*.parquet'))[0]).to_pylist()
t0 = bars[0]['EventTime']
close = [float(b['Close']) for b in bars]

orders = {o['ClientOrderId']: o for o in rows('orders.csv')}
fills = rows('fills.csv')
kind = {'Market': 'time stop', 'Limit': 'target', 'StopMarket': 'stop'}
trades = []
for p in rows('positions.csv'):
    op, cl = iso(p['TsOpened']), iso(p['TsClosed'])
    buy = next(f for f in fills if f['Side'] == 'Buy' and iso(f['EventTime']) == op)
    sell = next(f for f in fills if f['Side'] == 'Sell' and iso(f['EventTime']) == cl)
    qty = Decimal(p['PeakQuantity'])
    gross = (Decimal(sell['LastPx']) - Decimal(buy['LastPx'])) * qty
    fee = Decimal(buy['Commission'].split()[0]) + Decimal(sell['Commission'].split()[0])
    net = Decimal(p['RealizedPnl'].split()[0])
    assert gross - fee == net, (gross, fee, net)  # engine PnL must equal gross minus both commissions
    trades.append(dict(open=op, close=cl, entry=float(buy['LastPx']), exit=float(sell['LastPx']), qty=str(qty),
                       exitType=kind[orders[sell['ClientOrderId']]['Type']], gross=float(gross), fees=float(fee),
                       net=float(net), duration=p['Duration'], entryOrder=buy['ClientOrderId']))

eq = rows('equity_USDT.csv')
equity, last = [], None
for i, r in enumerate(eq):  # keep change points only (equity is flat between fills)
    v = float(r['Equity'])
    if v != last or i == len(eq) - 1:
        equity.append([i, v]); last = v

res = json.load(open(os.path.join(rep, 'result.json')))
usdt = next(c for c in res['currencies'] if c['currency'] == 'USDT')
sha = {f: hashlib.sha256(open(os.path.join(rep, f), 'rb').read()).hexdigest() for f in ('orders.csv', 'fills.csv', 'positions.csv', 'equity_USDT.csv')}
data = dict(start=iso(eq[0]['Timestamp']), end=iso(eq[-1]['Timestamp']), close=close, equity=equity, trades=trades,
            summary=dict(orders=res['totalOrders'], positions=res['totalPositions'], fills=len(fills),
                         winners=res['trades']['winners'], losers=res['trades']['losers'], winRate=res['trades']['winRate'],
                         netPnl=usdt['totalPnl'], fees=usdt['totalCommissions'], gross=float(sum(Decimal(str(t['gross'])) for t in trades)),
                         maxDd=usdt['maxDrawdown'], maxDdPct=usdt['maxDrawdownPercent'], profitFactor=usdt['profitFactor'],
                         startBalance=usdt['startingBalance'], endBalance=usdt['endingBalance']), sha256=sha)
assert len(trades) == res['totalPositions'] and abs(sum(t['net'] for t in trades) - usdt['totalPnl']) < 1e-6
open(os.path.join(os.path.dirname(__file__), '..', 'data.js'), 'w').write('window.BYTEX=' + json.dumps(data, separators=(',', ':')) + ';\n')
print(len(close), 'bars', len(equity), 'equity pts', len(trades), 'trades', 'gross', data['summary']['gross'])
