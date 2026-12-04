#!/usr/bin/env python3
"""Ponte de E/S do BrainPress.

Brainfuck só tem `,` e `.` — não abre socket nem arquivo. Este script é o
"sistema operacional" do blog e NÃO contém lógica de blog: não conhece
rotas, HTML, tabelas nem SQL. Ele faz três coisas:

  1. aceita uma conexão TCP e entrega a requisição HTTP crua, seguida de um
     byte 0, no stdin de um processo `bfi blog.bf` (um por requisição, CGI);
  2. devolve ao navegador tudo o que o programa escrever no stdout;
  3. atende as "syscalls" de banco que o programa escreve no meio da saída:

         \\x01 <sql> \\x02   executa, sem resposta
         \\x03 <sql> \\x02   executa e responde no stdin do programa:
                             \\x1e col \\x1f col \\x1f ... (por linha), depois \\x00

Uso:  python3 server.py [porta] [host]
"""
import hashlib
import os
import socket
import sqlite3
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
BFI = os.path.join(HERE, 'bfi')
PROG = os.path.join(HERE, 'blog.bf')
DB = os.environ.get('BRAINPRESS_DB', os.path.join(HERE, 'blog.db'))
MAX_REQUEST = 512 * 1024
TIMEOUT = 20
CONTROL = bytes([0, 1, 2, 3, 0x1E, 0x1F])  # bytes reservados do protocolo


def pwhash(password, salt):
    """Única função extra exposta ao SQL: hash de senha (PBKDF2-SHA256)."""
    if password is None or salt is None:
        return None
    if isinstance(password, str):
        password = password.encode()
    if isinstance(salt, str):
        salt = salt.encode()
    return hashlib.pbkdf2_hmac('sha256', password, salt, 100_000).hex()


def read_request(sock):
    data = b''
    while b'\r\n\r\n' not in data:
        chunk = sock.recv(65536)
        if not chunk:
            return None
        data += chunk
        if len(data) > MAX_REQUEST:
            return None
    head, _, body = data.partition(b'\r\n\r\n')
    length = 0
    for line in head.split(b'\r\n')[1:]:
        name, _, value = line.partition(b':')
        if name.strip().lower() == b'content-length':
            try:
                length = int(value.strip())
            except ValueError:
                return None
    if length < 0 or length > MAX_REQUEST:
        return None
    while len(body) < length:
        chunk = sock.recv(65536)
        if not chunk:
            break
        body += chunk
    return head + b'\r\n\r\n' + body[:length]


def cell(value):
    if value is None:
        return b''
    if isinstance(value, str):
        value = value.encode()
    elif not isinstance(value, bytes):
        value = str(value).encode()
    return value.translate(None, CONTROL)


def run_sql(db, sql, want_rows):
    rows = []
    try:
        cur = db.execute(sql.decode('utf-8', 'replace'))
        if want_rows:
            rows = cur.fetchall()
    except sqlite3.Error as e:
        print(f'  [sql] {e}: {sql[:200]!r}', file=sys.stderr)
    return b''.join(
        b'\x1e' + b''.join(cell(v) + b'\x1f' for v in row) for row in rows
    ) + b'\x00'


def run_bf(request):
    """Roda blog.bf para uma requisição e devolve a resposta HTTP crua."""
    db = sqlite3.connect(DB, isolation_level=None, timeout=10)
    db.text_factory = bytes
    db.create_function('pwhash', 2, pwhash)
    proc = subprocess.Popen([BFI, PROG], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, bufsize=0)
    killer = threading.Timer(TIMEOUT, proc.kill)
    killer.start()
    stdin = proc.stdin.fileno()

    def feed():
        try:
            proc.stdin.write(request + b'\x00')
        except OSError:
            pass

    # A requisição vai numa thread: o programa já emite SQL enquanto lê.
    threading.Thread(target=feed, daemon=True).start()

    out = bytearray()
    sql = bytearray()
    mode = 0
    try:
        while True:
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            for byte in chunk:
                if mode == 0:
                    if byte in (1, 3):
                        mode = byte
                        sql.clear()
                    else:
                        out.append(byte)
                elif byte == 2:
                    reply = run_sql(db, bytes(sql), mode == 3)
                    if mode == 3:
                        os.write(stdin, reply)
                    mode = 0
                else:
                    sql.append(byte)
    except OSError:
        pass
    finally:
        killer.cancel()
        proc.kill()
        proc.wait()
        db.close()
    return bytes(out)


def handle(sock, addr):
    try:
        sock.settimeout(TIMEOUT)
        request = read_request(sock)
        if request is None:
            return
        if b'\x00' in request:
            # 0 é o marcador de fim de requisição: não pode aparecer dentro dela
            sock.sendall(b'HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
            return
        response = run_bf(request)
        if not response:
            response = (b'HTTP/1.1 500 Internal Server Error\r\n'
                        b'Connection: close\r\n\r\nbrainfuck morreu.\n')
        sock.sendall(response)
        line = request.split(b'\r\n', 1)[0].decode('latin-1')
        status = response.split(b'\r\n', 1)[0].decode('latin-1')
        print(f'{addr[0]} "{line}" -> {status} ({len(response)} bytes)',
              file=sys.stderr)
    except OSError:
        pass
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sock.close()


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    host = sys.argv[2] if len(sys.argv) > 2 else '127.0.0.1'
    for path in (BFI, PROG):
        if not os.path.exists(path):
            sys.exit(f'falta {path} — rode `make` primeiro')
    with socket.create_server((host, port)) as srv:
        print(f'BrainPress em http://{host}:{port}/  (banco: {DB})',
              file=sys.stderr)
        while True:
            sock, addr = srv.accept()
            threading.Thread(target=handle, args=(sock, addr),
                             daemon=True).start()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
