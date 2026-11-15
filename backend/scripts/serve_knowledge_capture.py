"""Local screenshot harness: real Core SDK/detector; no external model calls."""

import argparse
import ipaddress
import os
from pathlib import Path
import socket

from serve_agent_acceptance import create_app
from serve_upgrade_acceptance import install_scripted_adapters


def local_connections_only():
    original = socket.socket.connect
    def connect(sock, address):
        host = address[0] if isinstance(address, tuple) else ''
        try:
            loopback = host == 'localhost' or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise RuntimeError('External connections disabled for local screenshot acceptance.')
        return original(sock, address)
    socket.socket.connect = connect


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    os.environ.update(DASHSCOPE_API_KEY='offline-screenshot-only',
        FLASK_AGENT_BASE_URL='http://127.0.0.1:5060', AGENT_INTERNAL_TOKEN='knowledge-capture-only')
    app = create_app(args.output_dir, 'http://127.0.0.1:5175')
    install_scripted_adapters()
    from services.paper_format_service import ChinesePaperFormatService
    original = ChinesePaperFormatService.check_all
    def check(service, *args, **kwargs):
        kwargs.update(enable_figure_api=False, enable_classification_api=False)
        return original(service, *args, **kwargs)
    ChinesePaperFormatService.check_all = check
    local_connections_only()
    print('Real local detector and Core SDK; scripted model; external connections blocked. Isolated SQLite.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()
