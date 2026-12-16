"""
Proxmox VE exporter for the Prometheus monitoring system.
"""

from argparse import ArgumentParser, ArgumentTypeError, BooleanOptionalAction
import os
import pathlib
import re
import yaml
from pve_exporter import scrape_metrics
from pve_exporter.http import start_http_server
from pve_exporter.config import config_from_yaml
from pve_exporter.config import config_from_env
from pve_exporter.collector import CollectorsOptions


def regexp(value):
    """
    Argparse type for regular expressions.
    """
    try:
        return re.compile(value)
    except re.error as error:
        raise ArgumentTypeError(
            f"invalid regular expression {value!r}: {error}"
        ) from error


def main():
    """
    Main entry point.
    """

    parser = ArgumentParser()
    clusterflags = parser.add_argument_group('cluster collectors', description=(
        'cluster collectors are run if the url parameter cluster=1 is set and '
        'skipped if the url parameter cluster=0 is set on a scrape url.'
    ))
    clusterflags.add_argument('--collector.status', dest='collector_status',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes Node/VM/CT-Status')
    clusterflags.add_argument('--collector.version', dest='collector_version',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE version info')
    clusterflags.add_argument('--collector.node', dest='collector_node',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE node info')
    clusterflags.add_argument('--collector.cluster', dest='collector_cluster',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE cluster info')
    clusterflags.add_argument('--collector.resources', dest='collector_resources',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE resources info')
    clusterflags.add_argument('--collector.resources.guest-include',
                              dest='collector_resources_guest_include',
                              metavar='REGEXP', type=regexp,
                              default=re.compile('.*'),
                              help=('Regexp of guest names to include in the resources '
                                    'collector. Guests must both match include and not '
                                    'match exclude to be included. (default: ".*")'))
    clusterflags.add_argument('--collector.resources.guest-exclude',
                              dest='collector_resources_guest_exclude',
                              metavar='REGEXP', type=regexp,
                              default=None,
                              help=('Regexp of guest names to exclude from the resources '
                                    'collector. Guests must both match include and not '
                                    'match exclude to be included. (default: none)'))
    clusterflags.add_argument('--collector.backup-info', dest='collector_backup_info',
                              action=BooleanOptionalAction, default=True,
                              help=('Exposes information about guests which are not '
                                    'covered by any backup job'))
    clusterflags.add_argument('--collector.qdevice', dest='collector_qdevice',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE QDevice connection state')

    nodeflags = parser.add_argument_group('node collectors', description=(
        'node collectors are run if the url parameter node=1 is set and '
        'skipped if the url parameter node=0 is set on a scrape url.'
    ))
    nodeflags.add_argument('--collector.config', dest='collector_config',
                           action=BooleanOptionalAction, default=True,
                           help='Exposes PVE onboot status')

    nodeflags.add_argument('--collector.replication', dest='collector_replication',
                           action=BooleanOptionalAction, default=True,
                           help='Exposes PVE replication info')
    nodeflags.add_argument('--collector.subscription', dest='collector_subscription',
                              action=BooleanOptionalAction, default=True,
                              help='Exposes PVE subscription info')

    scrapeflags = parser.add_argument_group('scrape collectors', description=(
        'metrics concerning the operation of the Prometheus PVE exporter itself.'
    ))
    scrapeflags.add_argument('--collector.pve-api-metrics', dest='api_metrics_enabled',
                              action=BooleanOptionalAction, default=False,
                              help='Exposes duration of PVE API calls')
    scrapeflags.add_argument('--collector.target-metrics', dest='target_metrics_enabled',
                              action=BooleanOptionalAction, default=False,
                              help='Exposes duration of scrapes by target')

    parser.add_argument('--config.file', type=pathlib.Path,
                        dest="config_file", default='/etc/prometheus/pve.yml',
                        help='Path to config file (/etc/prometheus/pve.yml)')

    parser.add_argument('--web.listen-address',
                        dest="web_listen_address", default='[::]:9221',
                        help=(
                            'Address on which to expose metrics and web server. '
                            '([::]:9221)'
                        ))
    parser.add_argument('--server.keyfile', dest='server_keyfile',
                        help='SSL key for server')
    parser.add_argument('--server.certfile', dest='server_certfile',
                        help='SSL certificate for server')
    parser.add_argument('--log.level', dest='loglevel', default='info',
                        choices=['debug', 'info', 'warning', 'error', 'critical'],
                        help=(
                            'Only log messages with the given severity or above. '
                            'The traceback of scraping exceptions is only included '
                            'at debug level.'
                        ))

    params = parser.parse_args()

    collectors = CollectorsOptions(
        status=params.collector_status,
        version=params.collector_version,
        subscription=params.collector_subscription,
        node=params.collector_node,
        cluster=params.collector_cluster,
        resources=params.collector_resources,
        backup_info=params.collector_backup_info,
        config=params.collector_config,
        replication=params.collector_replication,
        qdevice=params.collector_qdevice,
        guest_include=params.collector_resources_guest_include,
        guest_exclude=params.collector_resources_guest_exclude
    )
    scrape_metrics.API_METRICS_ENABLED = params.api_metrics_enabled
    scrape_metrics.TARGET_METRICS_ENABLED = params.target_metrics_enabled

    # Load configuration.
    if 'PVE_USER' in os.environ or 'PVE_USER_FILE' in os.environ:
        config = config_from_env(os.environ)
    else:
        with open(params.config_file, encoding='utf-8') as handle:
            config = config_from_yaml(yaml.safe_load(handle))

    gunicorn_options = {
        'bind': f'{params.web_listen_address}',
        'threads': 2,
        'keyfile': params.server_keyfile,
        'certfile': params.server_certfile,
        'control_socket_disable': True,
        'loglevel': params.loglevel,
    }

    if config.valid:
        start_http_server(config, gunicorn_options, collectors)
    else:
        parser.error(str(config))
