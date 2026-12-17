"""Run: python server.py, then open http://localhost:8000."""
import argparse
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from chatbot import BASE_DIR, answer_question

class ChatHandler(BaseHTTPRequestHandler):
    def respond(self, status, body, content_type='application/json; charset=utf-8'):
        payload = json.dumps(body).encode() if isinstance(body, dict) else body
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/':
            self.respond(200, (BASE_DIR / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path == '/health':
            self.respond(200, {'status': 'ok'})
        else:
            self.respond(404, {'error': 'Not found'})

    def do_POST(self):
        if urlsplit(self.path).path != '/chat':
            self.respond(404, {'error': 'Not found'})
            return
        if self.headers.get_content_type() != 'application/json':
            self.respond(415, {'error': 'Send application/json'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                self.respond(413, {'error': 'Request is empty or too large'})
                return
            data = json.loads(self.rfile.read(length))
            message = data.get('message') if isinstance(data, dict) else None
            if not isinstance(message, str) or not 1 <= len(message.strip()) <= 1000:
                self.respond(400, {'error': 'Message must contain 1 to 1000 characters'})
                return
        except (ValueError, UnicodeDecodeError):
            self.respond(400, {'error': 'Invalid JSON'})
            return
        try:
            answer = answer_question(message.strip())
        except Exception:
            logging.exception('Chat request failed')
            self.respond(503, {'error': 'Chatbot unavailable. Please try again shortly.'})
            return
        self.respond(200, {'answer': answer})

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), ChatHandler)
    server.daemon_threads = True
    print(f'FactoryPulse website: http://{args.host}:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
