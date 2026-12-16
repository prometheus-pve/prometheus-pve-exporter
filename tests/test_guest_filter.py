"""Tests for the guest include/exclude filters of the resources collector."""

import os
import re
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from prometheus_client import CollectorRegistry, generate_latest

from pve_exporter.collector import CollectorsOptions, collect_pve
from pve_exporter.collector.cluster import ClusterResourcesCollector

SRC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')

ALL_GUESTS = {'qemu/100', 'qemu/101', 'lxc/102', 'lxc/103', 'qemu/104'}


def guest(vmtype, vmid, name, node='pve1'):
    """Build a cluster resource entry for a guest."""
    resource = {
        'id': f'{vmtype}/{vmid}',
        'type': vmtype,
        'name': name,
        'node': node,
        'status': 'running',
        'template': 0,
        'tags': 'prod;web',
        'cpu': 0.1,
        'maxcpu': 2,
        'mem': 100,
        'maxmem': 200,
        'disk': 10,
        'maxdisk': 20,
        'uptime': 100,
        'netin': 5,
        'netout': 6,
        'diskread': 7,
        'diskwrite': 8,
        'hastate': 'started',
        'lock': 'backup',
    }
    return resource


RESOURCES = [
    {
        'id': 'node/pve1',
        'type': 'node',
        'name': 'dev-node',
        'status': 'online',
        'cpu': 0.05,
        'maxcpu': 8,
        'mem': 1000,
        'maxmem': 4000,
        'uptime': 500,
        'hastate': 'online',
    },
    {
        'id': 'storage/pve1/dev-storage',
        'type': 'storage',
        'node': 'pve1',
        'storage': 'dev-storage',
        'plugintype': 'dir',
        'content': 'iso,vztmpl',
        'status': 'available',
        'disk': 100,
        'maxdisk': 1000,
        'shared': 0,
    },
    guest('qemu', 100, 'prod-web-01'),
    guest('qemu', 101, 'prod-db-01'),
    guest('lxc', 102, 'dev-sandbox'),
    guest('lxc', 103, 'prod-cache-01'),
    guest('qemu', 104, 'prod-web-tmp'),
]


class FakeEndpoint:
    """Mimics a proxmoxer API endpoint with a fixed GET response."""

    def __init__(self, payload):
        self._payload = payload

    def get(self):
        return self._payload


class FakePve:
    """Minimal stand-in for ProxmoxAPI exposing cluster.resources.get()."""

    def __init__(self, resources):
        self.cluster = SimpleNamespace(resources=FakeEndpoint(resources))


def scrape_text(collector):
    """Render a collector through a real Prometheus registry."""
    registry = CollectorRegistry()
    registry.register(collector)
    return generate_latest(registry).decode('utf-8')


def sample_lines(text):
    """Return all non-comment sample lines of a Prometheus text exposition."""
    return [line for line in text.splitlines() if line and not line.startswith('#')]


class ClusterResourcesGuestFilterTest(unittest.TestCase):
    """Filtering guests by name in ClusterResourcesCollector."""

    def collect(self, *args, resources=None):
        collector = ClusterResourcesCollector(
            FakePve(RESOURCES if resources is None else resources), *args)
        return scrape_text(collector)

    def guest_info_ids(self, text):
        ids = set()
        for line in sample_lines(text):
            if line.startswith('pve_guest_info{'):
                match = re.search(r'id="([^"]+)"', line)
                ids.add(match.group(1))
        return ids

    def test_default_includes_all_resources(self):
        text = self.collect()
        self.assertEqual(self.guest_info_ids(text), ALL_GUESTS)
        for metric in ('pve_cpu_usage_ratio', 'pve_memory_usage_bytes',
                       'pve_ha_state', 'pve_lock_state'):
            self.assertIn(f'{metric}{{id="lxc/102"', text)
        self.assertIn('pve_cpu_usage_ratio{id="node/pve1"}', text)
        self.assertIn('pve_storage_info{', text)

    def test_include_pattern_filters_guests(self):
        text = self.collect(re.compile('^prod-'))
        self.assertEqual(self.guest_info_ids(text),
                         {'qemu/100', 'qemu/101', 'lxc/103', 'qemu/104'})
        self.assertNotIn('lxc/102', text)
        self.assertNotIn('dev-sandbox', text)
        # Other resource types are not filtered even though their names do not match.
        self.assertIn('pve_cpu_usage_ratio{id="node/pve1"}', text)
        self.assertIn('pve_storage_info{', text)
        self.assertIn('id="storage/pve1/dev-storage"', text)
        self.assertIn('storage="dev-storage"', text)

    def test_exclude_pattern_with_default_include(self):
        text = self.collect(None, re.compile('^dev-'))
        self.assertEqual(self.guest_info_ids(text),
                         ALL_GUESTS - {'lxc/102'})
        self.assertNotIn('lxc/102', text)
        self.assertIn('qemu/100', text)

    def test_include_and_exclude_both_apply(self):
        text = self.collect(re.compile('^prod-'), re.compile('-tmp$'))
        self.assertEqual(self.guest_info_ids(text),
                         {'qemu/100', 'qemu/101', 'lxc/103'})
        self.assertNotIn('qemu/104', text)
        self.assertNotIn('lxc/102', text)

    def test_exclude_everything_keeps_nodes_and_storages(self):
        text = self.collect(None, re.compile('.*'))
        self.assertEqual(self.guest_info_ids(text), set())
        self.assertNotIn('qemu/100', text)
        self.assertNotIn('lxc/102', text)
        self.assertIn('pve_cpu_usage_ratio{id="node/pve1"}', text)
        self.assertIn('pve_storage_info{', text)
        self.assertIn('id="storage/pve1/dev-storage"', text)

    def test_pattern_matches_anywhere_unless_anchored(self):
        text = self.collect(re.compile('web'))
        self.assertEqual(self.guest_info_ids(text), {'qemu/100', 'qemu/104'})
        text = self.collect(None, re.compile('tmp'))
        self.assertEqual(self.guest_info_ids(text), ALL_GUESTS - {'qemu/104'})

    def test_unnamed_guest_kept_by_default(self):
        resources = RESOURCES + [{'id': 'qemu/105', 'type': 'qemu'}]
        text = self.collect(resources=resources)
        self.assertEqual(self.guest_info_ids(text), ALL_GUESTS | {'qemu/105'})
        text = self.collect(re.compile('^prod-'), resources=resources)
        self.assertEqual(self.guest_info_ids(text),
                         {'qemu/100', 'qemu/101', 'lxc/103', 'qemu/104'})

    def test_collect_pve_wires_guest_filters(self):
        options = CollectorsOptions(
            status=False, version=False, subscription=False, node=False,
            cluster=False, resources=True, backup_info=False, config=False,
            replication=False, qdevice=False,
            guest_include=re.compile('^prod-'), guest_exclude=re.compile('-tmp$'),
        )
        with mock.patch('pve_exporter.collector.ProxmoxAPI', return_value=FakePve(RESOURCES)):
            text = collect_pve({}, 'host', True, False, options).decode('utf-8')
        self.assertEqual(self.guest_info_ids(text),
                         {'qemu/100', 'qemu/101', 'lxc/103'})
        self.assertNotIn('qemu/104', text)


class GuestFilterCliTest(unittest.TestCase):
    """The guest filter flags are recognized and validated by the CLI."""

    def run_cli(self, *args):
        env = dict(os.environ, PYTHONPATH=SRC_DIR)
        return subprocess.run(
            [sys.executable, '-m', 'pve_exporter', *args],
            capture_output=True, text=True, env=env, check=False)

    def test_help_lists_guest_filter_flags(self):
        result = self.run_cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--collector.resources.guest-include', result.stdout)
        self.assertIn('--collector.resources.guest-exclude', result.stdout)

    def test_invalid_include_regex_is_rejected(self):
        result = self.run_cli('--collector.resources.guest-include', '[')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--collector.resources.guest-include', result.stderr)
        self.assertIn('invalid regular expression', result.stderr)

    def test_invalid_exclude_regex_is_rejected(self):
        result = self.run_cli('--collector.resources.guest-exclude', '(')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--collector.resources.guest-exclude', result.stderr)
        self.assertIn('invalid regular expression', result.stderr)


if __name__ == '__main__':
    unittest.main()
