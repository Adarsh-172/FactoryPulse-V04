"""Run: python server.py, then open http://localhost:8000.

V0.4 RAG endpoint (unchanged):
    POST /chat   {"message": "..."} -> {"answer": "..."}

V0.5 agent endpoints:
    POST /agent  {"message": "...", "session_id": "...", "task_id": "..."}
    GET  /agent/logs?session_id=...&task_id=...&limit=50
"""
import argparse
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from agent.graph import run_agent
from agent.logger import ActionLogger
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

    def read_json(self):
        """Read a small JSON body or send the V0.4-compatible error response."""
        if self.headers.get_content_type() != 'application/json':
            self.respond(415, {'error': 'Send application/json'})
            return None
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                self.respond(413, {'error': 'Request is empty or too large'})
                return None
            return json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            self.respond(400, {'error': 'Invalid JSON'})
            return None

    @staticmethod
    def log_payload(log):
        tool_input = log.get('tool_input_parsed', log.get('tool_input'))
        tool_output = log.get('tool_output_parsed', log.get('tool_output'))
        return {
            'id': log['id'],
            'session_id': log['session_id'],
            'task_id': log['task_id'],
            'timestamp': log['timestamp'],
            'agent_step': log['agent_step'],
            'tool_name': log['tool_name'],
            'tool_input': tool_input,
            'tool_output': tool_output,
            'status': log['status'],
            'error_message': log['error_message'],
        }

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == '/':
            self.respond(200, (BASE_DIR / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path == '/health':
            self.respond(200, {'status': 'ok'})
        elif path == '/agent/logs':
            self.handle_agent_logs(parsed.query)
        else:
            self.respond(404, {'error': 'Not found'})

    def handle_agent_logs(self, query):
        params = parse_qs(query, keep_blank_values=True)
        session_id = (params.get('session_id') or [None])[0]
        task_id = (params.get('task_id') or [None])[0]
        limit_raw = (params.get('limit') or ['50'])[0]
        try:
            limit = int(limit_raw)
            if not 1 <= limit <= 500:
                raise ValueError
        except (TypeError, ValueError):
            self.respond(400, {'error': 'limit must be an integer from 1 to 500'})
            return
        try:
            logger = ActionLogger()
            if session_id:
                logs = logger.get_logs_by_session(session_id, limit=limit)
            elif task_id:
                logs = logger.get_logs_by_task(task_id, limit=limit)
            else:
                logs = logger.get_recent_actions(limit=limit)
        except Exception:
            logging.exception('Action log request failed')
            self.respond(503, {'error': 'Action log unavailable.'})
            return
        self.respond(200, {'count': len(logs), 'logs': [self.log_payload(log) for log in logs]})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == '/chat':
            self.handle_chat()
        elif path == '/agent':
            self.handle_agent()
        else:
            self.respond(404, {'error': 'Not found'})

    def handle_chat(self):
        data = self.read_json()
        if data is None:
            return
        message = data.get('message') if isinstance(data, dict) else None
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 1000:
            self.respond(400, {'error': 'Message must contain 1 to 1000 characters'})
            return
        try:
            answer = answer_question(message.strip())
        except Exception:
            logging.exception('Chat request failed')
            self.respond(503, {'error': 'Chatbot unavailable. Please try again shortly.'})
            return
        self.respond(200, {'answer': answer})

    def handle_agent(self):
        data = self.read_json()
        if data is None:
            return
        if not isinstance(data, dict):
            self.respond(400, {'error': 'Message must contain 1 to 1000 characters'})
            return
        message = data.get('message')
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 1000:
            self.respond(400, {'error': 'Message must contain 1 to 1000 characters'})
            return
        session_id = data.get('session_id')
        task_id = data.get('task_id')
        for name, value in (('session_id', session_id), ('task_id', task_id)):
            if value is not None and (
                not isinstance(value, str) or not 1 <= len(value.strip()) <= 128
            ):
                self.respond(400, {'error': f'{name} must contain 1 to 128 characters'})
                return
        try:
            result = run_agent(
                message.strip(),
                session_id=session_id.strip() if session_id else None,
                task_id=task_id.strip() if task_id else None,
            )
        except Exception:
            logging.exception('Agent request failed')
            self.respond(503, {'error': 'Agent unavailable. Please try again shortly.'})
            return
        self.respond(200, {
            'answer': result.get('answer'),
            'session_id': result.get('session_id'),
            'task_id': result.get('task_id'),
            'intent': result.get('intent'),
            'tool_name': result.get('tool_name'),
            'tool_input': result.get('tool_input'),
            'status': result.get('status'),
            'llm_used': result.get('llm_used'),
            'tool_call_count': result.get('tool_call_count'),
            'action_log_ids': result.get('action_log_ids'),
        })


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
