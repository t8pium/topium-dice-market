"""Deterministic tests without a GUI, market feed or live clock."""
import random
import unittest
from datetime import datetime, timedelta
from math import sqrt
from types import SimpleNamespace

from topium_dice_market import Candle, TopiumDiceMarket, TIMEFRAMES


def value(x):
    return SimpleNamespace(get=lambda: x)


def market(seed=42):
    app = TopiumDiceMarket.__new__(TopiumDiceMarket)
    app.dice_scale, app.coin_bias = value(1.0), value(0)
    app.start_time = datetime(2026, 1, 1)
    app.price, app.next_index = 10, 0
    previous = random.getstate()
    try:
        random.seed(seed)
        app.candles = [app.make_candle() for _ in range(103)]
    finally:
        random.setstate(previous)
    app.timeframe = value("1m")
    return app


class MarketTests(unittest.TestCase):
    def test_repeatable_seed(self):
        self.assertEqual(market().candles, market().candles)
        self.assertNotEqual(market().candles, market(43).candles)

    def test_path_and_volume(self):
        prev = 10
        app = market()
        for i, c in enumerate(app.candles):
            self.assertEqual(c.timestamp, app.start_time + timedelta(minutes=i))
            self.assertEqual(c.open, prev)
            path = [prev]
            for line in c.rolls.splitlines():
                path.append(max(1, path[-1] + float(line.split()[-1])))
            self.assertEqual(len(path), 6)
            self.assertEqual((c.low, c.high, c.close), (min(path), max(path), path[-1]))
            self.assertTrue(1150 <= c.volume <= 8200)
            prev = c.close

    def test_all_timeframes_and_partial_buckets(self):
        app = market()
        app.candles = app.candles[2:]
        for tf, width in TIMEFRAMES.items():
            app.timeframe = value(tf)
            by_bucket = {}
            for c in app.candles:
                by_bucket.setdefault(c.index // width, []).append(c)
            bars = app.aggregate_candles()
            self.assertEqual(len(bars), len(by_bucket))
            for b, raw in zip(bars, by_bucket.values()):
                self.assertEqual((b.open, b.close), (raw[0].open, raw[-1].close))
                self.assertEqual(b.high, max(c.high for c in raw))
                self.assertEqual(b.low, min(c.low for c in raw))
                self.assertEqual(b.volume, sum(c.volume for c in raw))

    def test_bands_against_two_pass_population(self):
        app = market()
        for offset in (0, 1e9):
            raw = [Candle(i, app.start_time, x, x+3, x-2, x, w)
                   for i, (x, w) in enumerate([(offset+1, 1), (offset+3, 3), (offset+6, 2)])]
            lines = app.calculate_vwap_bands(raw)
            for n in range(1, 4):
                points = [((c.high+c.low+c.close)/3, c.volume) for c in raw[:n]]
                total = sum(w for _, w in points)
                mean = sum(x*w for x, w in points) / total
                sd = sqrt(sum(w*(x-mean)**2 for x, w in points) / total)
                for line, k in zip(lines, (0, 1, -1, 2, -2, 3, -3)):
                    self.assertAlmostEqual(line[n-1], mean+k*sd, delta=1e-6)

    def test_empty_zero_and_flat(self):
        app = market()
        self.assertTrue(all(not line for line in app.calculate_vwap_bands([])))
        bars = [Candle(i, app.start_time, 5, 5, 5, 5, v) for i, v in enumerate([0, 1, 0])]
        for series in app.calculate_vwap_bands(bars):
            self.assertEqual(series, [5, 5, 5])

    def test_chart_follow_pan_and_empty(self):
        app = market()
        app.auto_follow, app.visible_bars = True, value(15)
        self.assertEqual(app.get_visible_slice(), app.candles[-15:])
        app.auto_follow, app.view_start = False, -20
        self.assertEqual(app.get_visible_slice(), app.candles[:15])
        app.view_start = 9999
        self.assertEqual(app.get_visible_slice(), app.candles[-15:])
        app.candles = []
        self.assertEqual(app.get_visible_slice(), [])

    def test_rolling_limit_preserves_time_and_bucket_boundaries(self):
        app = market()
        app.timeframe = value("5m")
        app.view_start = 4
        app.candles = [Candle(i, app.start_time + timedelta(minutes=i), 1, 1, 1, 1, 1)
                       for i in range(5006)]
        app.next_index = len(app.candles)
        app.trim_candles()
        self.assertEqual(len(app.candles), 5000)
        self.assertEqual(app.candles[0].timestamp, app.start_time + timedelta(minutes=6))
        self.assertEqual(app.next_index, 5006)
        self.assertEqual(app.view_start, 3)
        agg = app.aggregate_candles()
        self.assertEqual((agg[0].volume, agg[-1].volume), (4, 1))
        self.assertEqual(agg[app.view_start].index, 20)
