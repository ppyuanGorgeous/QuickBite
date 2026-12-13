"""Write tiny, deliberately synthetic fixtures; no real users, payments or traffic."""
import argparse
import csv
import json
from pathlib import Path
from .pipeline import FIELDS


def write_rows(directory, dataset, rows):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / (dataset + '.csv')).open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS[dataset])
        writer.writerows(rows)


def generate(root):
    root = Path(root)
    initial, incremental = root / 'initial', root / 'incremental'
    t = '2026-12-01T00:00:00Z'
    write_rows(initial, 'customers', [('c1', 'organic', t), ('c2', 'referral', t), ('c3', 'unknown', t)])
    write_rows(initial, 'products', [('p1', 'Synthetic noodles', 'fixture-food', t),
                                      ('p2', 'Synthetic soup', 'fixture-food', t)])
    orders = [('o1', 'c1', '2026-12-01T10:13:00Z', 'COMPLETED', 'USD', 2000, '2026-12-01T10:13:00Z'),
              ('o2', 'c2', '2026-12-01T15:06:00Z', 'COMPLETED', 'USD', 1500, '2026-12-01T15:06:00Z'),
              ('o3', 'c1', '2026-12-02T10:00:00Z', 'COMPLETED', 'USD', 1000, '2026-12-02T10:00:00Z'),
              ('o4', 'c3', '2026-12-02T12:00:00Z', 'CANCELLED', 'USD', 500, '2026-12-02T12:00:00Z')]
    # Same logical o1 after cleaning whitespace, status and currency.
    write_rows(initial, 'orders', orders + [(' o1 ', 'c1', orders[0][2], ' completed ', ' usd ', 2000, orders[0][6])])
    write_rows(initial, 'order_items', [('o1', '1', 'p1', 2, 1000, 0, orders[0][6]),
                                       ('o2', '1', 'p2', 1, 1500, 0, orders[1][6]),
                                       ('o3', '1', 'p1', 1, 1000, 0, orders[2][6]),
                                       ('o4', '1', 'p1', 1, 500, 0, orders[3][6])])
    events = []
    for number, customer, session, kind, moment, order in [
        (1, 'c1', 's1', 'view_menu', '10:10', ''), (2, 'c1', 's1', 'add_to_cart', '10:11', ''),
        (3, 'c1', 's1', 'checkout_started', '10:12', ''), (4, 'c1', 's1', 'checkout_completed', '10:13', 'o1'),
        (5, 'c2', 's2', 'view_menu', '15:00', ''), (6, 'c2', 's2', 'add_to_cart', '15:01', ''),
        (7, 'c2', 's3', 'checkout_completed', '15:06', 'o2'),
        (8, 'c2', 's3', 'view_menu', '15:07', ''), (9, 'c2', 's3', 'add_to_cart', '15:08', '')]:
        moment = '2026-12-01T' + moment + ':00Z'
        events.append(('e' + str(number), customer, session, kind, moment, order, moment))
    write_rows(initial, 'events', events + [events[1]])
    # Corrections and an unseen late record older than a previously observed global watermark.
    write_rows(incremental, 'orders', [
        ('o2', 'c2', orders[1][2], 'COMPLETED', 'USD', 1800, '2026-12-05T00:00:00Z'),
        ('o5', 'c2', '2026-12-02T13:00:00Z', 'COMPLETED', 'USD', 500, '2026-12-02T13:00:00Z')])
    write_rows(incremental, 'order_items', [
        ('o2', '1', 'p2', 1, 1800, 0, '2026-12-05T00:00:00Z'),
        ('o5', '1', 'p1', 1, 500, 0, '2026-12-02T13:00:00Z')])
    write_rows(incremental, 'events', [
        ('e10', 'c2', 's2', 'checkout_started', '2026-12-01T15:05:00Z', '', '2026-12-06T00:00:00Z'),
        ('e11', 'c2', 's2', 'checkout_completed', orders[1][2], 'o2', '2026-12-06T00:00:00Z')])
    (root / 'SYNTHETIC.json').write_text(json.dumps({
        'synthetic': True, 'purpose': 'local correctness tests only; not real customers, revenue or scale',
        'initial': {'completed_orders': 3, 'completed_order_value_cents': 4500,
                    'repeat_customer_rate': 0.5, 'funnel': [3, 3, 1, 1]},
        'after_incremental': {'completed_orders': 4, 'completed_order_value_cents': 5300,
                              'repeat_customer_rate': 1.0, 'funnel': [3, 3, 2, 2]}
    }, indent=2) + '\n')
    return root


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    print(generate(parser.parse_args().output))
