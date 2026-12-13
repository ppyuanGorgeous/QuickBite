import subprocess
import tempfile
import unittest
from pathlib import Path
from analytics.export_postgres import export
from analytics.pipeline import FIELDS


class ReadOnlyExporterTests(unittest.TestCase):
    def test_export_uses_named_service_and_publishes_complete_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / 'export'
            def fake_psql(command, **options):
                self.assertIn('--dbname=service=quickbite_local', command)
                self.assertTrue(options['check'])
                for dataset, fields in FIELDS.items():
                    (Path(options['cwd']) / (dataset + '.csv')).write_text(','.join(fields) + '\n')
            manifest = export(output, 'quickbite_local', fake_psql)
            self.assertEqual(len(manifest['files']), 5)
            self.assertTrue((output / 'manifest.json').exists())

    def test_failed_export_never_publishes_partial_directory(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / 'export'
            def failing_psql(command, **options):
                (Path(options['cwd']) / 'customers.csv').write_text('partial')
                raise subprocess.CalledProcessError(1, command)
            with self.assertRaises(subprocess.CalledProcessError):
                export(output, 'quickbite_local', failing_psql)
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_existing_export_and_injected_service_are_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                export(root, 'quickbite_local')
            with self.assertRaises(ValueError):
                export(Path(root) / 'output', 'host=somewhere password=secret')
