"""Real loopback Spring Boot + native PostgreSQL benchmark. Never uses Docker/cloud/production."""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import http.client
import json
import math
import os
import platform
import shutil
import signal
import socket
import statistics
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CUSTOMERS = 100
RESTAURANTS = 50
PRODUCTS = 1000
ITEMS_PER_CART = 20
CHECKOUT_LINES = 5
SEED_SQL = '''
INSERT INTO customers(id,email,enabled,password,first_name,last_name)
SELECT 10000+n,'synthetic-'||n||'@example.invalid',true,'{noop}benchmark-only','Synthetic','Fixture'
FROM generate_series(1,100) n;
INSERT INTO authorities(email,authority)
SELECT email,'ROLE_USER' FROM customers WHERE id BETWEEN 10001 AND 10100;
INSERT INTO carts(id,customer_id,total_price) SELECT 20000+n,10000+n,0 FROM generate_series(1,100) n;
INSERT INTO restaurants(id,name) SELECT 1000+n,'synthetic-restaurant-'||n FROM generate_series(1,50) n;
INSERT INTO menu_items(id,restaurant_id,name,price,description)
SELECT 10000+n,1001+(n-1)/20,'synthetic-item-'||n,1.00,'Synthetic benchmark only'
FROM generate_series(1,1000) n;
SELECT setval(pg_get_serial_sequence('customers','id'),(SELECT max(id) FROM customers));
SELECT setval(pg_get_serial_sequence('carts','id'),(SELECT max(id) FROM carts));
SELECT setval(pg_get_serial_sequence('restaurants','id'),(SELECT max(id) FROM restaurants));
SELECT setval(pg_get_serial_sequence('menu_items','id'),(SELECT max(id) FROM menu_items));
'''


def run(command, **kwargs):
    return subprocess.run([str(v) for v in command], check=True, text=True, capture_output=True, **kwargs).stdout


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def percentile(values, fraction):
    """Nearest-rank quantile, no interpolation; includes unsuccessful request latencies."""
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


class Client:
    def __init__(self, port, index):
        self.port, self.index, self.cookie = port, index, ''
        self.connection = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
        body = urllib.parse.urlencode({'username': f'synthetic-{index+1}@example.invalid',
                                      'password': 'benchmark-only'})
        self.connection.request('POST', '/login', body, {'Content-Type': 'application/x-www-form-urlencoded'})
        response = self.connection.getresponse()
        response.read()
        if response.status != 200:
            raise RuntimeError('Synthetic benchmark login did not succeed (HTTP '+str(response.status)+')')
        for name, value in response.getheaders():
            if name.lower() == 'set-cookie' and value.startswith('JSESSIONID='):
                self.cookie = value.split(';', 1)[0]
        if not self.cookie:
            raise RuntimeError('Synthetic benchmark login did not establish a session')

    def request(self, method, path, body=None, expected_items=None):
        headers = {'Cookie': self.cookie, 'Accept': 'application/json'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body)
        started = time.perf_counter()
        status, byte_count, error = None, 0, None
        valid = False
        try:
            self.connection.request(method, path, body, headers)
            response = self.connection.getresponse()
            data = response.read()  # Timed through the complete response body.
            status, byte_count = response.status, len(data)
            valid = status == 200
            if method == 'GET' and path == '/cart' and valid:
                document = json.loads(data)
                valid = (document.get('id') == 20001 + self.index and
                         isinstance(document.get('order_items'), list) and
                         len(document['order_items']) == expected_items and
                         document.get('total_price') == expected_items and
                         all(item.get('quantity') == 1 for item in document['order_items']))
                if not valid:
                    error = 'cart_business_response_mismatch'
            elif method == 'POST' and valid:
                valid = data == b''
                if not valid:
                    error = 'unexpected_write_response_body'
            if status != 200:
                error = 'unexpected_http_status'
        except Exception as exception:
            error = type(exception).__name__
            self.connection.close()
            self.connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        return {'status': status, 'success': valid, 'error': error, 'response_bytes': byte_count,
                'latency_ms': (time.perf_counter() - started) * 1000, 'started_monotonic_s': started}

    def close(self):
        self.connection.close()


def snapshot_source(output):
    paths = run(['git', 'ls-files', '-c', '-o', '--exclude-standard'], cwd=ROOT).splitlines()
    manifest = {}
    with tarfile.open(output / 'source_snapshot.tar.gz', 'w:gz') as archive:
        for relative in paths:
            path = ROOT / relative
            if path.is_file():
                manifest[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
                archive.add(path, arcname=relative, recursive=False)
    (output / 'source_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (output / 'tracked_changes.patch').write_text(run(['git', 'diff', '--binary', 'HEAD'], cwd=ROOT))
    return {'base_commit': run(['git', 'rev-parse', 'HEAD'], cwd=ROOT).strip(),
            'branch': run(['git', 'branch', '--show-current'], cwd=ROOT).strip(),
            'git_status': run(['git', 'status', '--porcelain'], cwd=ROOT).splitlines(),
            'source_files': len(manifest)}


def phase(port, endpoint, round_number, clients_count, measured, warmup, samples_file):
    barrier_clock = {}
    barrier = threading.Barrier(clients_count, action=lambda: barrier_clock.update(start=time.perf_counter()))

    def worker(index):
        client, records = None, []
        try:
            client = Client(port, index)
            for role, count in [('warmup', warmup), ('measured', measured)]:
                if role == 'measured':
                    barrier.wait(timeout=60)
                assigned = count // clients_count + (index < count % clients_count)
                for _ in range(assigned):
                    if endpoint == 'checkout':
                        for item in range(1, CHECKOUT_LINES+1):
                            record = client.request('POST', '/cart', {'menu_id': 10000+item})
                            record.update(role=role+'_prepare', endpoint='POST /cart', round=round_number, client=index)
                            records.append(record)
                            if not record['success']:
                                raise RuntimeError('Checkout preparation failed')
                    method, path = {'cart': ('GET', '/cart'), 'add': ('POST', '/cart'),
                                    'checkout': ('POST', '/cart/checkout')}[endpoint]
                    record = client.request(method, path, {'menu_id': 10001} if endpoint == 'add' else None,
                                            ITEMS_PER_CART if endpoint == 'cart' else None)
                    record.update(role=role, endpoint=method+' '+path, round=round_number, client=index)
                    records.append(record)
            return records, time.perf_counter()
        except Exception:
            barrier.abort()
            raise
        finally:
            if client:
                client.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=clients_count) as executor:
        results = list(executor.map(worker, range(clients_count)))
    records = [row for rows, _ in results for row in rows]
    elapsed = max(end for _, end in results)-barrier_clock['start']
    with samples_file.open('a') as stream:
        for record in sorted(records, key=lambda row: row['started_monotonic_s']):
            stream.write(json.dumps(record)+'\n')
    measured_rows = [row for row in records if row['role'] == 'measured']
    values = [row['latency_ms'] for row in measured_rows]
    errors = {}
    for row in measured_rows:
        if not row['success']:
            key = str(row['status']) + ':' + str(row['error'])
            errors[key] = errors.get(key, 0)+1
    return {'endpoint': measured_rows[0]['endpoint'], 'round': round_number, 'concurrency': clients_count,
            'unique_active_customers': clients_count, 'warmup_requests': warmup, 'measured_requests': measured,
            'successes': sum(row['success'] for row in measured_rows), 'errors': errors,
            'success_rate': sum(row['success'] for row in measured_rows)/len(measured_rows),
            'p50_ms': percentile(values,.50), 'p95_ms': percentile(values,.95), 'p99_ms': percentile(values,.99),
            'mean_ms': statistics.mean(values), 'wall_time_s': elapsed,
            'measured_operations_per_wall_second': measured/elapsed,
            'prepare_http_requests': sum(row['role']=='measured_prepare' for row in records),
            'warmup_prepare_http_requests': sum(row['role']=='warmup_prepare' for row in records),
            'all_recorded_http_successes': sum(row['success'] for row in records),
            'all_recorded_http_requests': len(records)}


def benchmark(args):
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    pgbin = Path(args.pg_dir).resolve()/'bin'
    jar = Path(args.jar).resolve()
    clean_env = {key: value for key,value in os.environ.items() if key in ('PATH','HOME','TMPDIR','JAVA_HOME')}
    clean_env.update(LANG='C', LC_ALL='C')
    report = {'started_utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'source': snapshot_source(output),
              'environment': {'os': platform.platform(), 'machine': platform.machine(),
                              'memory_bytes': int(run(['sysctl','-n','hw.memsize']).strip()),
                              'logical_cpus': int(run(['sysctl','-n','hw.logicalcpu']).strip()),
                              'hardware_model': run(['sysctl','-n','hw.model']).strip(),
                              'java': subprocess.run(['java','-version'],capture_output=True,text=True).stderr.strip(),
                              'postgresql': run([pgbin/'postgres','--version']).strip(),
                              'boot_jar_sha256': hashlib.sha256(jar.read_bytes()).hexdigest()},
              'method': {'scope': 'same-host loopback HTTP + native PostgreSQL; synthetic data only',
                         'cache': 'none; actual NoOpCacheManager required', 'jvm_heap': '256m initial / 512m max',
                         'hikari_maximum_pool_size': 10, 'tomcat_max_threads': 50, 'http_keep_alive': True,
                         'logging': 'root WARN, JDBC WARN, HTTP input WARN; log levels overridden explicitly',
                         'quantiles': 'nearest rank, full response body; all measured requests including failures',
                         'load_model': 'closed loop; one independent authenticated customer/cart per client; no retries',
                         'rounds': args.rounds,'concurrency':args.concurrency,'measured_per_endpoint_per_round':args.requests,
                         'warmup_per_endpoint_per_round':args.warmup,
                         'checkout': '5 sequential add-item HTTP preparations per sample, not included in checkout latency; included in stage wall time/operation rate',
                         'postgresql_durability': 'fsync=on, synchronous_commit=on; defaults otherwise; no database logging in timed paths'},
              'synthetic_data': {'inserted_customers': CUSTOMERS, 'inserted_restaurants': RESTAURANTS,
                                 'inserted_menu_items': PRODUCTS, 'cart_lines_per_read': ITEMS_PER_CART,
                                 'checkout_lines_per_order': CHECKOUT_LINES}, 'rounds': [], 'cleaned_up': False}
    (output/'seed.sql').write_text(SEED_SQL)
    tool_artifact = Path(args.pg_dir)/'artifact.jar'
    if tool_artifact.exists():
        report['environment']['native_pg_artifact_sha256'] = hashlib.sha256(tool_artifact.read_bytes()).hexdigest()
    temp = tempfile.TemporaryDirectory(prefix='quickbite-perf-')
    scratch, app, pg_started = Path(temp.name), None, False
    pg_port, api_port = free_port(), free_port()
    cluster = scratch/'cluster'
    try:
        unpacked = scratch/'app'
        with zipfile.ZipFile(jar) as archive:
            for member in archive.namelist():
                if member.startswith('BOOT-INF/classes/') or member.startswith('BOOT-INF/lib/'):
                    archive.extract(member, unpacked)
        jdbc_jar = next((unpacked/'BOOT-INF/lib').glob('postgresql-*.jar'))
        classpath = str(unpacked/'BOOT-INF/classes')+os.pathsep+str(unpacked/'BOOT-INF/lib/*')
        classes = scratch/'probe_classes'; classes.mkdir()
        run(['javac','-cp',classpath,'-d',classes,ROOT/'performance/BenchmarkApplication.java',ROOT/'performance/JdbcTool.java'],env=clean_env)
        classpath = str(classes)+os.pathsep+classpath
        def sql(text, database='onlineorder'):
            return run(['java','-cp',str(classes)+os.pathsep+str(jdbc_jar),'JdbcTool',
                        f'jdbc:postgresql://127.0.0.1:{pg_port}/{database}','bench'], input=text,env=clean_env)
        (output/'initdb.log').write_text(run([pgbin/'initdb','-D',cluster,'-U','bench','--auth-local=trust',
                                            '--auth-host=trust','--locale=C','--encoding=UTF8'],env=clean_env))
        options=f'-h 127.0.0.1 -p {pg_port} -k {scratch} -c fsync=on -c synchronous_commit=on -c max_connections=40 -c shared_buffers=128MB'
        (output/'pg_start.log').write_text(run([pgbin/'pg_ctl','-D',cluster,'-l',output/'postgres.log','-o',options,'-w','start'],env=clean_env))
        pg_started=True
        sql('CREATE DATABASE onlineorder;', 'postgres')
        app_log=(output/'application.log').open('w')
        app_args=['java','-Xms256m','-Xmx512m','-cp',classpath,'BenchmarkApplication',
          '--server.address=127.0.0.1',f'--server.port={api_port}',
          f'--spring.datasource.url=jdbc:postgresql://127.0.0.1:{pg_port}/onlineorder',
          '--spring.datasource.username=bench','--spring.datasource.password=',
          '--spring.sql.init.mode=always','--spring.profiles.active=benchmark','--spring.cache.type=none',
          '--spring.datasource.hikari.maximum-pool-size=10','--spring.datasource.hikari.minimum-idle=5',
          '--server.tomcat.threads.max=50','--logging.level.root=WARN',
          '--logging.level.org.springframework.jdbc.core=WARN',
          '--logging.level.org.springframework.jdbc.datasource.init=WARN',
          '--logging.level.org.apache.coyote.http11.Http11InputBuffer=WARN']
        app=subprocess.Popen(app_args,env=clean_env,stdout=app_log,stderr=subprocess.STDOUT)
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            if app.poll() is not None:
                raise RuntimeError('Spring Boot exited during startup; see application.log')
            if 'BENCHMARK_RUNTIME ' in (output/'application.log').read_text(): break
            time.sleep(.2)
        else: raise RuntimeError('Spring Boot startup deadline exceeded')
        runtime_line=next(line.split('BENCHMARK_RUNTIME ',1)[1] for line in (output/'application.log').read_text().splitlines() if 'BENCHMARK_RUNTIME ' in line)
        report['runtime']=json.loads(runtime_line)
        if report['runtime']['cache_manager']!='org.springframework.cache.support.NoOpCacheManager':
            raise RuntimeError('Cache-disabled probe did not report NoOpCacheManager')
        report['runtime'].update(api_host='127.0.0.1',api_port=api_port,pg_port=pg_port)
        sql(SEED_SQL)
        totals=sql('SELECT (SELECT count(*) FROM customers),(SELECT count(*) FROM restaurants),(SELECT count(*) FROM menu_items),(SELECT count(*) FROM carts);').strip().split('\t')
        report['synthetic_data']['actual_source_table_counts']=dict(zip(('customers','restaurants','menu_items','carts'),map(int,totals)))
        def reset_carts(items):
            high=20000+args.concurrency
            sql(f'''DELETE FROM order_items WHERE cart_id BETWEEN 20001 AND {high};
              INSERT INTO order_items(menu_item_id,cart_id,price,quantity)
              SELECT 10000+i,20000+c,1.00,1 FROM generate_series(1,{args.concurrency}) c CROSS JOIN generate_series(1,{items}) i;
              UPDATE carts SET total_price={items} WHERE id BETWEEN 20001 AND {high};''')
        def counts():
            text=sql(f'''SELECT (SELECT count(*) FROM checkout_orders),(SELECT count(*) FROM checkout_order_lines),
              (SELECT count(*) FROM analytics_events WHERE event_type='checkout_completed'),
              (SELECT coalesce(sum(quantity),0) FROM order_items WHERE cart_id BETWEEN 20001 AND {20000+args.concurrency}),
              (SELECT coalesce(sum(total_price),0) FROM carts WHERE id BETWEEN 20001 AND {20000+args.concurrency});''').strip().split('\t')
            return dict(zip(('archived_orders','archived_lines','completion_events','active_cart_units','active_cart_total_usd'),map(float,text)))
        for round_number in range(1,args.rounds+1):
            for endpoint in ('cart','add','checkout'):
                reset_carts(0 if endpoint=='checkout' else ITEMS_PER_CART)
                before=counts()
                result=phase(api_port,endpoint,round_number,args.concurrency,args.requests,args.warmup,output/'requests.jsonl')
                after=counts(); result['database_before']=before;result['database_after']=after
                total=args.requests+args.warmup
                if endpoint=='cart': checks={'cart_units_unchanged':after['active_cart_units']==args.concurrency*ITEMS_PER_CART}
                elif endpoint=='add': checks={'cart_units_increased_exactly':after['active_cart_units']==args.concurrency*ITEMS_PER_CART+total,
                                            'cart_totals_match':after['active_cart_total_usd']==after['active_cart_units']}
                else: checks={'one_archive_per_successful_checkout':after['archived_orders']-before['archived_orders']==total,
                              'five_archived_lines_per_checkout':after['archived_lines']-before['archived_lines']==total*CHECKOUT_LINES,
                              'one_completion_event_per_order':after['completion_events']-before['completion_events']==total,
                              'carts_empty':after['active_cart_units']==after['active_cart_total_usd']==0}
                result['business_checks']=checks
                report['rounds'].append(result)
                (output/'results.json').write_text(json.dumps(report,indent=2)+'\n')
                print(json.dumps({key:result[key] for key in ('round','endpoint','successes','measured_requests','p50_ms','p95_ms','p99_ms','business_checks')}),flush=True)
                if not all(checks.values()) or result['all_recorded_http_successes']!=result['all_recorded_http_requests']:
                    raise RuntimeError('Benchmark correctness check failed; no performance claim is valid')
        report['summary']={}
        for endpoint in ('GET /cart','POST /cart','POST /cart/checkout'):
            rounds=[row for row in report['rounds'] if row['endpoint']==endpoint]
            report['summary'][endpoint]={'measured_requests':sum(row['measured_requests'] for row in rounds),
              'successes':sum(row['successes'] for row in rounds),
              'p95_ms_range':[min(row['p95_ms'] for row in rounds),max(row['p95_ms'] for row in rounds)],
              'worst_round_p95_ms':max(row['p95_ms'] for row in rounds)}
        report['status']='SUCCEEDED'
    except Exception as exception:
        report.update(status='FAILED',error_type=type(exception).__name__,error=str(exception))
        raise
    finally:
        if app is not None and app.poll() is None:
            app.terminate()
            try: app.wait(timeout=20)
            except subprocess.TimeoutExpired:
                app.kill();app.wait(timeout=10)
        if pg_started:
            try:
                (output/'pg_stop.log').write_text(run([pgbin/'pg_ctl','-D',cluster,'-m','fast','-w','stop'],env=clean_env))
            except Exception:
                report['cleanup_error']='Could not confirm native PostgreSQL stop'
        report['cleaned_up']=app is not None and app.poll() is not None and 'cleanup_error' not in report
        temp.cleanup()
        report['finished_utc']=dt.datetime.now(dt.timezone.utc).isoformat()
        (output/'results.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-dir',required=True)
    parser.add_argument('--jar',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--concurrency',type=int,default=10)
    parser.add_argument('--rounds',type=int,default=3)
    parser.add_argument('--requests',type=int,default=200)
    parser.add_argument('--warmup',type=int,default=20)
    args=parser.parse_args()
    if not 1<=args.concurrency<=20 or args.requests<args.concurrency or args.warmup<args.concurrency or args.rounds<1:
        parser.error('use 1-20 clients, positive rounds, and at least one warmup/measured request per client')
    benchmark(args)
