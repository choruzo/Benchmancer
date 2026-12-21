"""Loopback to Unix socket bridge inside the networkless OpenCode container."""

import select
import socket
import socketserver


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as upstream:
            upstream.connect("/relay.sock")
            peers = {self.request: upstream, upstream: self.request}
            while True:
                ready, _, _ = select.select(list(peers), [], [], 210)
                if not ready:
                    return
                for peer in ready:
                    chunk = peer.recv(65536)
                    if not chunk:
                        return
                    peers[peer].sendall(chunk)


if __name__ == "__main__":
    with socketserver.ThreadingTCPServer(("127.0.0.1", 7777), Bridge) as server:
        server.serve_forever()
