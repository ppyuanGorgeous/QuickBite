"""CSV -> cleaned, versioned star schema -> SQL metrics. No third-party packages or network."""
import argparse
import csv
import datetime as dt
import json
import re
import sqlite3
import uuid
from pathlib import Path

SQL = Path(__file__).parent / 'sql'
FIELDS = {
    'customers': ('customer_id', 'acquisition_channel', 'updated_at'),
    'products': ('product_id', 'product_name', 'category', 'updated_at'),
    'orders': ('order_id', 'customer_id', 'ordered_at', 'status', 'currency', 'total_cents', 'updated_at'),
    'order_items': ('order_id', 'line_id', 'product_id', 'quantity', 'unit_price_cents', 'is_deleted', 'updated_at'),
    'events': ('event_id', 'customer_id', 'session_id', 'event_type', 'event_at', 'order_id', 'updated_at'),
}
KEYS = {'customers': ('customer_id',), 'products': ('product_id',), 'orders': ('order_id',),
        'order_items': ('order_id', 'line_id'), 'events': ('event_id',)}
TABLES = {'customers': 'dim_customer', 'products': 'dim_product', 'orders': 'fact_order',
          'order_items': 'fact_order_item', 'events': 'fact_event'}


class QualityError(ValueError):
    """A batch failed a source contract or warehouse invariant."""


def timestamp(value):
    try:
        value = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if value.tzinfo is None:
            raise ValueError('timezone is required')
        return value.astimezone(dt.timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    except (ValueError, TypeError) as exc:
        raise QualityError('timestamps must be ISO-8601 with a timezone') from exc


def integer(value, minimum):
    if not re.fullmatch(r'[0-9]+', value):
        raise QualityError('integer field must contain whole nonnegative digits')
    number = int(value)
    if not minimum <= number <= 2**31-1:
        raise QualityError('integer field is outside the supported range')
    return number


def clean(dataset, row):
    result = {field: (row.get(field) or '').strip() for field in FIELDS[dataset]}
    for field, value in result.items():
        if field != 'order_id' or dataset != 'events':
            if not value:
                raise QualityError('required field is empty: ' + field)
        if len(value) > 512 or any(ord(c) < 32 for c in value):
            raise QualityError('field contains control characters or exceeds 512 characters')
    result['updated_at'] = timestamp(result['updated_at'])
    if dataset == 'customers':
        result['acquisition_channel'] = result['acquisition_channel'].lower()
    if dataset == 'orders':
        result['ordered_at'] = timestamp(result['ordered_at'])
        result['status'] = result['status'].upper()
        result['currency'] = result['currency'].upper()
        result['total_cents'] = integer(result['total_cents'], 0)
        if result['status'] not in ('COMPLETED', 'CANCELLED') or result['currency'] != 'USD':
            raise QualityError('unsupported order status or currency (USD only)')
        if result['updated_at'] < result['ordered_at']:
            raise QualityError('order updated_at precedes ordered_at')
    if dataset == 'order_items':
        result['quantity'] = integer(result['quantity'], 1)
        result['unit_price_cents'] = integer(result['unit_price_cents'], 0)
        result['is_deleted'] = integer(result['is_deleted'], 0)
        if result['is_deleted'] not in (0, 1):
            raise QualityError('is_deleted must be 0 or 1')
    if dataset == 'events':
        result['event_type'] = result['event_type'].lower()
        result['event_at'] = timestamp(result['event_at'])
        result['order_id'] = result['order_id'] or None
        if result['event_type'] not in ('view_menu', 'add_to_cart', 'checkout_started', 'checkout_completed'):
            raise QualityError('unsupported event_type')
        if result['updated_at'] < result['event_at']:
            raise QualityError('event updated_at precedes event_at')
    return result


def read_batch(path, dataset):
    winners, seen, duplicates, superseded = {}, 0, 0, 0
    versions = {}
    with path.open(newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != list(FIELDS[dataset]):
            raise QualityError(dataset + ': CSV header must exactly match documented contract')
        for line, raw in enumerate(reader, 2):
            if None in raw or any(value is None for value in raw.values()):
                raise QualityError('%s line %d: wrong column count' % (dataset, line))
            try:
                row = clean(dataset, raw)
            except QualityError as exc:
                raise QualityError('%s line %d: %s' % (dataset, line, exc)) from exc
            seen += 1
            key = tuple(row[field] for field in KEYS[dataset])
            version_key = key + (row['updated_at'],)
            prior = versions.get(version_key)
            if prior is not None:
                if row != prior:
                    raise QualityError(dataset + ': conflicting payloads at the same key/version')
                duplicates += 1
                continue
            # Keep superseded versions too: a later row can conflict with an older version.
            versions[version_key] = row
            old = winners.get(key)
            if old:
                superseded += 1
                if row['updated_at'] < old['updated_at']:
                    continue
            winners[key] = row
    return list(winners.values()), {'input_rows': seen, 'duplicate_rows': duplicates,
                                   'superseded_rows': superseded, 'unique_rows': len(winners)}


def connect(path):
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA busy_timeout=5000')
    connection.executescript((SQL / 'schema.sql').read_text())
    return connection


def dimension_key(connection, dimension, natural_id):
    row = connection.execute('SELECT %s_key FROM dim_%s WHERE %s_id=?' %
                             (dimension, dimension, dimension), (natural_id,)).fetchone()
    if not row:
        raise QualityError('missing ' + dimension + ' dimension reference')
    return row[0]


def ensure_date(connection, value):
    date = value[:10]
    year, month, day = map(int, date.split('-'))
    connection.execute('INSERT OR IGNORE INTO dim_date VALUES (?,?,?,?)', (date, year, month, day))
    return date


def stored_row(connection, dataset, row):
    result = dict(row)
    if dataset in ('orders', 'events'):
        result['customer_key'] = dimension_key(connection, 'customer', result.pop('customer_id'))
        result['date_key'] = ensure_date(connection, result['ordered_at' if dataset == 'orders' else 'event_at'])
    if dataset == 'order_items':
        result['product_key'] = dimension_key(connection, 'product', result.pop('product_id'))
    return result


def upsert(connection, dataset, row):
    table, keys = TABLES[dataset], KEYS[dataset]
    where = ' AND '.join(field + '=?' for field in keys)
    existing = connection.execute('SELECT * FROM ' + table + ' WHERE ' + where,
                                  tuple(row[key] for key in keys)).fetchone()
    # Compare versions before resolving references: a stale row cannot invalidate current dimensions.
    if existing and row['updated_at'] < existing['updated_at']:
        return 'stale_rows'
    result = stored_row(connection, dataset, row)
    if existing:
        equal = all(existing[field] == value for field, value in result.items())
        if existing['updated_at'] == row['updated_at']:
            if not equal:
                raise QualityError(dataset + ': conflicting existing key/version')
            return 'unchanged_rows'
        assignments = ','.join(field + '=?' for field in result if field not in keys)
        values = [value for field, value in result.items() if field not in keys]
        connection.execute('UPDATE ' + table + ' SET ' + assignments + ' WHERE ' + where,
                           values + [row[key] for key in keys])
        return 'updated_rows'
    columns = ','.join(result)
    connection.execute('INSERT INTO ' + table + '(' + columns + ') VALUES (' +
                       ','.join('?' for _ in result) + ')', list(result.values()))
    return 'inserted_rows'


def quality_checks(connection):
    checks = [dict(row) for row in connection.execute((SQL / 'quality_checks.sql').read_text())]
    checks.append({'check_name': 'foreign_keys', 'violations': len(connection.execute('PRAGMA foreign_key_check').fetchall())})
    if any(row['violations'] for row in checks):
        raise QualityError('warehouse checks failed: ' + json.dumps(checks))
    return checks


def ingest(db_path, input_path, source_label):
    if not source_label.strip():
        raise QualityError('source_label is required (for example synthetic-fixture or local-app-export)')
    connection = connect(db_path)
    run_id = str(uuid.uuid4())
    started_at = dt.datetime.now(dt.timezone.utc).isoformat()
    connection.execute('INSERT INTO ingest_run VALUES (?,?,?,?,?)',
                       (run_id, source_label, started_at, 'RUNNING', '{}'))
    connection.commit()
    report = {'run_id': run_id, 'source_label': source_label, 'datasets': {}}
    try:
        connection.execute('BEGIN IMMEDIATE')
        for dataset in FIELDS:
            path = Path(input_path) / (dataset + '.csv')
            if not path.exists():
                continue  # Incremental batches may omit unchanged datasets.
            rows, counts = read_batch(path, dataset)
            for name in ('inserted_rows', 'updated_rows', 'unchanged_rows', 'stale_rows'):
                counts[name] = 0
            for row in rows:
                counts[upsert(connection, dataset, row)] += 1
            if rows:
                watermark = max(row['updated_at'] for row in rows)
                connection.execute('''INSERT INTO source_state VALUES (?,?,?) ON CONFLICT(dataset)
                  DO UPDATE SET high_watermark=max(high_watermark,excluded.high_watermark),
                  last_successful_run=excluded.last_successful_run''', (dataset, watermark, run_id))
            report['datasets'][dataset] = counts
        if not report['datasets']:
            raise QualityError('batch contains no recognized CSV files')
        report['quality_checks'] = quality_checks(connection)
        report['status'] = 'SUCCEEDED'
        connection.execute('UPDATE ingest_run SET status=?,details_json=? WHERE run_id=?',
                           ('SUCCEEDED', json.dumps(report), run_id))
        connection.commit()
        return report
    except (QualityError, sqlite3.Error, OSError, UnicodeError, csv.Error) as exc:
        connection.rollback()
        report.update(status='FAILED', error=str(exc))
        connection.execute('UPDATE ingest_run SET status=?,details_json=? WHERE run_id=?',
                           ('FAILED', json.dumps(report), run_id))
        connection.commit()
        raise QualityError(str(exc)) from exc
    finally:
        connection.close()


def metrics(db_path, start_date='0001-01-01', end_date='9999-12-31'):
    dt.date.fromisoformat(start_date)
    dt.date.fromisoformat(end_date)
    if start_date > end_date:
        raise QualityError('start_date must not be after end_date')
    # mode=ro prevents accidentally creating an empty warehouse or mutating a report source.
    connection = sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        parameters = {'start_date': start_date, 'end_date': end_date}
        return {name: [dict(row) for row in connection.execute((SQL / (name + '.sql')).read_text(), parameters)]
                for name in ('daily_orders', 'repeat_purchase', 'funnel')}
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    load = commands.add_parser('ingest')
    load.add_argument('--db', required=True)
    load.add_argument('--input', required=True)
    load.add_argument('--source-label', required=True)
    query = commands.add_parser('metrics')
    query.add_argument('--db', required=True)
    query.add_argument('--start-date', default='0001-01-01')
    query.add_argument('--end-date', default='9999-12-31')
    args = parser.parse_args()
    try:
        result = ingest(args.db, args.input, args.source_label) if args.command == 'ingest' else metrics(
            args.db, args.start_date, args.end_date)
        print(json.dumps(result, indent=2))
    except (QualityError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, 'analytics failed: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
