"""Probe: does closing the TCP socket at the end of a flask-sock handler stop Werkzeug writing an HTTP response after
the WebSocket frames (Chrome: "Invalid frame header")? Runs a throwaway app on port 8765 and a websockets client."""
import socket
import sys
import threading
import time

from flask import Flask
from flask_sock import Sock

sys.path.insert(0, ".")
from routes.negotiation_stream import finish_socket  # noqa: E402

app = Flask(__name__)
sock = Sock(app)


@sock.route("/ws")
def ws_route(ws):
    ws.send('{"type":"ready"}')
    while True:
        data = ws.receive(timeout=1)
        if data == '{"type":"close"}':
            break
    finish_socket(ws)


def client():
    raw = socket.create_connection(("127.0.0.1", 8765))
    raw.sendall(b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
    time.sleep(0.5)
    payload = b'{"type":"close"}'
    mask = b"\x01\x02\x03\x04"
    raw.sendall(bytes([0x81, 0x80 | len(payload)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    received = b""
    raw.settimeout(5)
    try:
        while True:
            chunk = raw.recv(4096)
            if not chunk:
                break
            received += chunk
    except OSError as error:
        received += f"<{type(error).__name__}>".encode()
    after_handshake = received.split(b"\r\n\r\n", 1)[1]
    print("bytes after handshake:", after_handshake)
    print("HTTP response written after the WebSocket frames:", b"HTTP/1.1" in after_handshake)


threading.Thread(target=lambda: app.run(port=8765, threaded=True), daemon=True).start()
time.sleep(1.5)
client()
