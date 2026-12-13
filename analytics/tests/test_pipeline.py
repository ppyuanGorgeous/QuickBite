import csv
import itertools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from analytics.generate_fixture import generate, write_rows
from analytics.pipeline import FIELDS, QualityError, ingest, metrics


class AnalyticsPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixtures = generate(self.root / 'fixtures')
        self.db = self.root / 'warehouse.sqlite'
        self.initial = ingest(self.db, self.fixtures / 'initial', 'synthetic-fixture')

    def tearDown(self):
        self.temp.cleanup()

    def rows(self, sql):
        with sqlite3.connect(self.db) as connection:
            return connection.execute(sql).fetchall()

    def test_hand_calculated_baseline_metrics_and_duplicate_cleaning(self):
        report = metrics(self.db)
        self.assertEqual([row['completed_orders'] for row in report['daily_orders']], [2, 1])
        self.assertEqual([row['order_value_cents'] for row in report['daily_orders']], [3500, 1000])
        self.assertEqual([row['average_order_value_cents'] for row in report['daily_orders']], [1750, 1000])
        self.assertEqual(report['repeat_purchase'][0]['repeat_customer_rate'], 0.5)
        funnel = report['funnel'][0]
        self.assertEqual([funnel[k] for k in ('viewed_sessions', 'added_sessions',
                         'checkout_started_sessions', 'completed_sessions')], [3, 3, 1, 1])
        self.assertEqual(self.initial['datasets']['orders']['duplicate_rows'], 1)
        self.assertEqual(self.initial['datasets']['events']['duplicate_rows'], 1)
        self.assertTrue(all(check['violations'] == 0 for check in self.initial['quality_checks']))

    def test_replaying_identical_input_is_idempotent(self):
        before = metrics(self.db)
        result = ingest(self.db, self.fixtures / 'initial', 'synthetic-replay')
        self.assertEqual(metrics(self.db), before)
        self.assertEqual(self.rows('SELECT count(*) FROM fact_event'), [(9,)])
        self.assertTrue(all(v['inserted_rows'] == v['updated_rows'] == 0 for v in result['datasets'].values()))

    def test_incremental_corrections_late_arrivals_and_replay(self):
        result = ingest(self.db, self.fixtures / 'incremental', 'synthetic-delta')
        report = metrics(self.db)
        self.assertEqual(sum(row['completed_orders'] for row in report['daily_orders']), 4)
        self.assertEqual(sum(row['order_value_cents'] for row in report['daily_orders']), 5300)
        self.assertEqual(report['repeat_purchase'][0]['repeat_customer_rate'], 1)
        self.assertEqual(report['funnel'][0]['completed_sessions'], 2)
        self.assertEqual(result['datasets']['orders']['updated_rows'], 1)
        self.assertEqual(result['datasets']['orders']['inserted_rows'], 1)
        ingest(self.db, self.fixtures / 'incremental', 'synthetic-replay')
        self.assertEqual(metrics(self.db), report)
        stale = ingest(self.db, self.fixtures / 'initial', 'synthetic-old-snapshot')
        self.assertEqual(stale['datasets']['orders']['stale_rows'], 1)
        self.assertEqual(metrics(self.db), report)

    def test_unknown_late_key_is_not_lost_below_watermark(self):
        ingest(self.db, self.fixtures / 'incremental', 'synthetic-delta')
        batch = self.root / 'older'
        write_rows(batch, 'orders', [('o6', 'c3', '2026-12-01T01:00:00Z', 'COMPLETED', 'USD', 0,
                                      '2026-12-01T01:00:00Z')])
        write_rows(batch, 'order_items', [('o6', '1', 'p1', 1, 0, 0, '2026-12-01T01:00:00Z')])
        ingest(self.db, batch, 'synthetic-late')
        self.assertEqual(self.rows("SELECT count(*) FROM fact_order WHERE order_id='o6'"), [(1,)])
        self.assertEqual(self.rows("SELECT high_watermark FROM source_state WHERE dataset='orders'"),
                         [('2026-12-05T00:00:00.000000Z',)])

    def test_latest_version_wins_independent_of_file_order(self):
        batch = self.root / 'versions'
        rows = [('c1', 'latest', '2026-12-05T00:00:00Z'),
                ('c1', 'older', '2026-12-03T00:00:00Z')]
        write_rows(batch, 'customers', rows)
        result = ingest(self.db, batch, 'synthetic-versions')
        self.assertEqual(self.rows("SELECT acquisition_channel FROM dim_customer WHERE customer_id='c1'"), [('latest',)])
        self.assertEqual(result['datasets']['customers']['superseded_rows'], 1)

    def test_conflicting_equal_version_rejects_and_rolls_back_prior_dataset(self):
        batch = self.root / 'conflict'
        write_rows(batch, 'customers', [('c1', 'changed', '2026-12-03T00:00:00Z')])
        row = ['o1', 'c1', '2026-12-01T10:13:00Z', 'COMPLETED', 'USD', 9999, '2026-12-01T10:13:00Z']
        write_rows(batch, 'orders', [row])
        with self.assertRaisesRegex(QualityError, 'conflicting existing'):
            ingest(self.db, batch, 'synthetic-invalid')
        self.assertEqual(self.rows("SELECT acquisition_channel FROM dim_customer WHERE customer_id='c1'"), [('organic',)])
        self.assertEqual(self.rows('SELECT status FROM ingest_run ORDER BY rowid DESC LIMIT 1'), [('FAILED',)])

    def test_total_reconciliation_rejects_batch_without_advancing_watermark(self):
        before = self.rows('SELECT * FROM source_state ORDER BY dataset')
        batch = self.root / 'bad-total'
        write_rows(batch, 'orders', [('o1', 'c1', '2026-12-01T10:13:00Z', 'COMPLETED', 'USD', 9999,
                                     '2026-12-05T00:00:00Z')])
        with self.assertRaisesRegex(QualityError, 'order_total_reconciliation'):
            ingest(self.db, batch, 'synthetic-invalid')
        self.assertEqual(self.rows('SELECT * FROM source_state ORDER BY dataset'), before)
        self.assertEqual(self.rows("SELECT total_cents FROM fact_order WHERE order_id='o1'"), [(2000,)])

    def test_missing_dimension_and_invalid_numeric_values_fail_closed(self):
        batch = self.root / 'invalid'
        for customer, amount, expected in [('missing', '0', 'missing customer'), ('c1', '-5', 'integer field')]:
            write_rows(batch, 'orders', [('o9', customer, '2026-12-01T00:00:00Z', 'COMPLETED', 'USD',
                                         amount, '2026-12-01T00:00:00Z')])
            with self.assertRaisesRegex(QualityError, expected):
                ingest(self.db, batch, 'synthetic-invalid')
        self.assertEqual(self.rows('SELECT count(*) FROM fact_order'), [(4,)])

    def test_same_key_version_conflict_within_file_is_rejected(self):
        batch = self.root / 'conflict-file'
        write_rows(batch, 'customers', [('c4', 'organic', '2026-12-03T00:00:00Z'),
                                        ('c4', 'paid', '2026-12-03T00:00:00Z')])
        with self.assertRaisesRegex(QualityError, 'conflicting payloads'):
            ingest(self.db, batch, 'synthetic-invalid')
        self.assertEqual(self.rows('SELECT count(*) FROM dim_customer'), [(3,)])

    def test_superseded_key_version_conflicts_reject_in_any_file_order(self):
        batch = self.root / 'superseded-conflict'
        versions = [
            ('p3', 'Original title', 'category', '2026-12-03T00:00:00Z'),
            ('p3', 'Latest title', 'category', '2026-12-05T00:00:00Z'),
            ('p3', 'Conflicting title', 'category', '2026-12-03T00:00:00Z'),
        ]
        for index, order in enumerate(itertools.permutations(versions)):
            with self.subTest(order=order):
                self.db = self.root / ('conflict-%d.sqlite' % index)
                ingest(self.db, self.fixtures / 'initial', 'synthetic-fixture')
                before = self.rows('SELECT * FROM source_state ORDER BY dataset')
                write_rows(batch, 'customers', [('c1', 'changed', '2026-12-10T00:00:00Z')])
                write_rows(batch, 'products', order)
                with self.assertRaisesRegex(QualityError, 'conflicting payloads'):
                    ingest(self.db, batch, 'synthetic-superseded-conflict')
                self.assertEqual(self.rows("SELECT acquisition_channel FROM dim_customer WHERE customer_id='c1'"),
                                 [('organic',)])
                self.assertEqual(self.rows("SELECT count(*) FROM dim_product WHERE product_id='p3'"), [(0,)])
                self.assertEqual(self.rows('SELECT * FROM source_state ORDER BY dataset'), before)
                self.assertEqual(self.rows('SELECT status FROM ingest_run ORDER BY rowid DESC LIMIT 1'), [('FAILED',)])

    def test_duplicate_superseded_versions_are_counted_without_replacing_latest(self):
        batch = self.root / 'superseded-duplicate'
        write_rows(batch, 'customers', [
            ('c4', 'organic', '2026-12-03T00:00:00+00:00'),
            ('c4', 'latest', '2026-12-05T00:00:00Z'),
            ('c4', 'ORGANIC', '2026-12-03T00:00:00Z'),
        ])
        result = ingest(self.db, batch, 'synthetic-superseded-duplicate')
        self.assertEqual(self.rows("SELECT acquisition_channel FROM dim_customer WHERE customer_id='c4'"), [('latest',)])
        self.assertEqual(result['datasets']['customers']['duplicate_rows'], 1)
        self.assertEqual(result['datasets']['customers']['superseded_rows'], 1)

    def test_timezone_normalization_and_naive_timestamp_rejection(self):
        batch = self.root / 'timezones'
        write_rows(batch, 'customers', [('c4', 'organic', '2026-12-02T23:00:00-06:00')])
        ingest(self.db, batch, 'synthetic-timezone')
        self.assertEqual(self.rows("SELECT updated_at FROM dim_customer WHERE customer_id='c4'"),
                         [('2026-12-03T05:00:00.000000Z',)])
        write_rows(batch, 'customers', [('c5', 'organic', '2026-12-02T23:00:00')])
        with self.assertRaisesRegex(QualityError, 'timezone'):
            ingest(self.db, batch, 'synthetic-invalid')

    def test_customer_mismatch_completion_rejects_entire_batch(self):
        batch = self.root / 'event-mismatch'
        write_rows(batch, 'events', [('wrong', 'c2', 's2', 'checkout_completed',
                                     '2026-12-01T16:00:00Z', 'o1', '2026-12-01T16:00:00Z')])
        with self.assertRaisesRegex(QualityError, 'event_order_customer_mismatch'):
            ingest(self.db, batch, 'synthetic-invalid')
        self.assertEqual(self.rows('SELECT count(*) FROM fact_event'), [(9,)])

    def test_line_tombstone_and_order_cancellation(self):
        batch = self.root / 'cancel'
        write_rows(batch, 'orders', [('o1', 'c1', '2026-12-01T10:13:00Z', 'CANCELLED', 'USD', 0,
                                     '2026-12-05T00:00:00Z')])
        write_rows(batch, 'order_items', [('o1', '1', 'p1', 2, 1000, 1, '2026-12-05T00:00:00Z')])
        ingest(self.db, batch, 'synthetic-cancel')
        self.assertEqual(sum(r['completed_orders'] for r in metrics(self.db)['daily_orders']), 2)
        self.assertEqual(self.rows("SELECT is_deleted FROM fact_order_item WHERE order_id='o1'"), [(1,)])

    def test_empty_reporting_window_returns_null_ratios(self):
        report = metrics(self.db, '2027-01-01', '2027-01-31')
        self.assertEqual(report['daily_orders'], [])
        self.assertIsNone(report['repeat_purchase'][0]['repeat_customer_rate'])
        self.assertIsNone(report['funnel'][0]['view_to_checkout_rate'])
        with self.assertRaises(QualityError):
            metrics(self.db, '2027-01-31', '2027-01-01')

    def test_funnel_cannot_join_different_sessions_or_days(self):
        batch = self.root / 'split-sessions'
        write_rows(batch, 'events', [
            ('split1', 'c3', 'a', 'view_menu', '2026-12-01T23:59:00Z', '', '2026-12-03T00:00:00Z'),
            ('split2', 'c3', 'b', 'add_to_cart', '2026-12-01T23:59:30Z', '', '2026-12-03T00:00:00Z'),
            ('split3', 'c3', 'a', 'add_to_cart', '2026-12-02T00:01:00Z', '', '2026-12-03T00:00:00Z')])
        ingest(self.db, batch, 'synthetic-split')
        self.assertEqual(metrics(self.db)['funnel'][0]['added_sessions'], 3)


if __name__ == '__main__':
    unittest.main()
