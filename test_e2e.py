#!/usr/bin/env python3
"""Teste de ponta a ponta: sobe o servidor num banco temporário e usa o blog."""
import http.client
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8765
cookie = None
passed = 0


def req(method, path, form=None, raw_body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=30)
    h = dict(headers or {})
    body = raw_body
    if form is not None:
        body = urllib.parse.urlencode(form)
        h['Content-Type'] = 'application/x-www-form-urlencoded'
    if cookie:
        h['Cookie'] = 'outro=1; bfsess=' + cookie + '; x=y'
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read().decode('utf-8', 'replace')
    conn.close()
    return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data


def check(name, cond, detail=''):
    global passed
    if not cond:
        print(f'FALHOU: {name}\n{detail}')
        sys.exit(1)
    passed += 1
    print(f'  ok  {name}')


def main():
    global cookie
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, 'test.db')
    env = dict(os.environ, BRAINPRESS_DB=db)
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, 'server.py'), str(PORT)],
                           env=env, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(('127.0.0.1', PORT), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)

        print('instalação')
        s, h, _ = req('GET', '/')
        check('sem banco: / redireciona para o instalador',
              s == 302 and h['location'] == '/wp-admin/install.php')
        s, h, _ = req('GET', '/wp-admin/')
        check('sem banco: /wp-admin/ redireciona para o instalador',
              s == 302 and h['location'] == '/wp-admin/install.php')
        s, _, d = req('GET', '/wp-admin/install.php')
        check('formulário de instalação', s == 200 and 'cinco minutos' in d)
        s, _, d = req('POST', '/wp-admin/install.php',
                      {'weblog_title': 'x', 'user_name': 'admin', 'admin_password': '123'})
        check('senha curta é recusada', s == 200 and 'pelo menos 6' in d)
        s, h, _ = req('POST', '/wp-admin/install.php',
                      {'weblog_title': 'Diário de um <Ponteiro> & Cia',
                       'user_name': 'admin', 'admin_password': 'segredo123'})
        check('instala', s == 302 and h['location'] == '/wp-login.php?installed=1')
        s, h, _ = req('GET', '/wp-admin/install.php')
        check('instalador fica bloqueado depois', s == 302 and h['location'] == '/wp-login.php')

        print('site público')
        s, _, d = req('GET', '/')
        check('home lista o post inicial', s == 200 and 'Olá, mundo!' in d and '1 comentário' in d)
        check('título do site é escapado',
              'Diário de um &lt;Ponteiro&gt; &amp; Cia' in d and '<Ponteiro>' not in d)
        check('conteúdo do post é HTML cru (admin)', '<b>brainfuck</b>' in d)
        check('página aparece no menu', '<a href="/?page_id=2">Página de exemplo</a>' in d)
        check('sem barra de admin para visitantes', 'wpadminbar' not in d)
        s, _, d = req('GET', '/?p=1')
        check('post individual', s == 200 and 'Um comentarista do BrainPress' in d
              and 'Deixe um comentário' in d and '<title>Olá, mundo! – Diário' in d)
        s, _, d = req('GET', '/?page_id=2')
        check('página não tem comentários', s == 200 and 'fica fixa no menu' in d
              and 'Deixe um comentário' not in d)
        s, _, d = req('GET', '/?p=999')
        check('post inexistente: 404', s == 404 and 'não encontrada' in d)
        s, _, d = req('GET', '/nao-existe')
        check('rota inexistente: 404', s == 404)
        s, _, d = req('GET', '/' + 'a' * 300)
        check('path gigante: 404', s == 404)
        s, _, d = req('GET', '/wp-login.phpx')
        check('quase-rota: 404', s == 404)
        s, h, d = req('GET', '/wp-content/themes/twentybf/style.css')
        check('css do tema', s == 200 and h['content-type'].startswith('text/css')
              and '.site-title' in d)
        s, h, d = req('GET', '/feed/')
        check('feed RSS', s == 200 and '<rss version="2.0">' in d
              and '<title>Olá, mundo!</title>' in d and '&lt;b&gt;brainfuck&lt;/b&gt;' in d)

        print('comentários')
        s, h, _ = req('POST', '/wp-comments-post.php',
                      {'comment_post_ID': '1', 'author': 'Zé <script>alert(1)</script>',
                       'comment': 'Primeira linha\r\nação & reação: 100% "legal" + \'aspas\'; -- ok?'})
        check('comentário redireciona para o post', s == 302 and h['location'] == '/?p=1#comments')
        s, _, d = req('GET', '/?p=1')
        check('comentário aparece escapado',
              'Zé &lt;script&gt;alert(1)&lt;/script&gt;' in d and '<script>' not in d
              and 'ação &amp; reação: 100% &quot;legal&quot; + \'aspas\'; -- ok?' in d
              and '2 comentários' in d, d)
        s, h, _ = req('POST', '/wp-comments-post.php', {'comment_post_ID': '1', 'comment': '   '})
        s, _, d = req('GET', '/?p=1')
        check('comentário vazio é ignorado', '2 comentários' in d)
        s, h, _ = req('POST', '/wp-comments-post.php',
                      {'comment_post_ID': "1'); DROP TABLE posts; --", 'comment': "x'); DROP TABLE comments; --"})
        s, _, d = req('GET', '/?p=1')
        check('tentativa de SQL injection vira texto',
              s == 200 and 'DROP TABLE comments' in d and '3 comentários' in d)

        print('autenticação')
        for path in ('/wp-admin/', '/wp-admin/post-new.php', '/wp-admin/post.php?post=1&action=edit',
                     '/wp-admin/edit-comments.php'):
            s, h, _ = req('GET', path)
            check(f'{path} exige login', s == 302 and h['location'] == '/wp-login.php')
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'delete', 'post_ID': '1'})
        check('POST no admin sem login não faz nada',
              s == 302 and h['location'] == '/wp-login.php' and 'Olá, mundo!' in req('GET', '/')[2])
        s, _, d = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'errada'})
        check('senha errada', s == 200 and 'incorretos' in d)
        s, _, d = req('POST', '/wp-login.php', {'log': "admin' OR '1'='1", 'pwd': "' OR '1'='1"})
        check('injection no login', s == 200 and 'incorretos' in d)
        cookie = 'deadbeef' * 5
        s, h, _ = req('GET', '/wp-admin/')
        check('cookie falso não entra', s == 302)
        cookie = None
        # corpo com bytes de controle do protocolo e NUL: não podem forjar respostas do banco
        s, h, d = req('GET', '/wp-admin/', raw_body=b'\x1e1\x1f\x00\x1e1\x1f\x00',
                      headers={'Content-Length': '8'})
        check('NUL na requisição é rejeitado pela ponte', s == 400)
        s, h, d = req('GET', '/wp-admin/', raw_body=b'\x1e1\x1f\x1e1\x1f',
                      headers={'Content-Length': '6'})
        check('corpo em GET não forja login', s == 302 and h['location'] == '/wp-login.php')
        s, h, _ = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'segredo123'})
        check('login', s == 302 and h['location'] == '/wp-admin/' and 'bfsess=' in h.get('set-cookie', ''))
        cookie = h['set-cookie'].split('bfsess=')[1].split(';')[0]
        check('token de sessão tem 40 hex', len(cookie) == 40)

        print('painel')
        s, _, d = req('GET', '/wp-admin/')
        check('dashboard', s == 200 and 'Olá, mundo!' in d and '1 posts · 1 páginas · 3 comentários' in d)
        s, _, d = req('GET', '/')
        check('barra de admin no site', 'wpadminbar' in d)
        s, _, d = req('GET', '/wp-admin/post-new.php')
        check('formulário de novo post', s == 200 and 'Adicionar novo post' in d and 'value=""' in d)
        body = ('Texto com <i>HTML</i>, acentuação (çãé → ✓) e 100%.\r\n\r\n'
                'Segunda linha & "aspas".<!--more-->Resto do post só na página individual.')
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_ID': '', 'post_title': 'Ponteiros & <células>',
                       'content': body, 'post_type': 'post', 'post_status': 'publish'})
        check('cria post', s == 302 and h['location'] == '/wp-admin/?message=1')
        s, _, d = req('GET', '/wp-admin/?message=1')
        check('aviso de salvo + post na lista', 'Alterações salvas.' in d and 'Ponteiros &amp; &lt;células&gt;' in d)
        s, _, d = req('GET', '/')
        check('post novo na home, cortado no <!--more-->',
              'Ponteiros &amp; &lt;células&gt;' in d and 'acentuação (çãé → ✓) e 100%.' in d
              and '<i>HTML</i>' in d and 'Resto do post' not in d
              and d.index('Ponteiros') < d.index('Olá, mundo!'))
        s, _, d = req('GET', '/?p=3')
        check('post novo completo', 'Resto do post só na página individual.' in d
              and '✎ Editar' in d and '\r' not in d.split('entry-content')[1].split('</article>')[0])
        s, _, d = req('GET', '/wp-admin/post.php?post=3&action=edit')
        check('editor carrega o post escapado',
              'Editar post' in d and 'value="Ponteiros &amp; &lt;células&gt;"' in d
              and 'Texto com &lt;i&gt;HTML&lt;/i&gt;' in d and 'Atualizar' in d)
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_ID': '3', 'post_title': 'Rascunho secreto',
                       'content': 'ainda não', 'post_type': 'post', 'post_status': 'draft'})
        check('atualiza para rascunho', s == 302)
        s, _, d = req('GET', '/?p=3')
        check('admin enxerga o rascunho', s == 200 and 'Rascunho secreto' in d)
        saved, cookie = cookie, None
        s, _, d = req('GET', '/?p=3')
        check('visitante não enxerga rascunho', s == 404 and 'Rascunho secreto' not in d)
        check('rascunho fora da home', 'Rascunho secreto' not in req('GET', '/')[2])
        cookie = saved

        print('busca e paginação')
        for i in range(1, 8):
            req('POST', '/wp-admin/post.php',
                {'action': 'editpost', 'post_title': f'Post número {i}', 'content': f'conteúdo {i} zebra'
                 if i == 4 else f'conteúdo {i}', 'post_type': 'post', 'post_status': 'publish'})
        s, _, d = req('GET', '/')
        check('home mostra 5 posts', d.count('<article') == 5 and 'Post número 7' in d
              and 'Post número 2' not in d and '/?paged=2' in d and 'mais recentes' not in d)
        s, _, d = req('GET', '/?paged=2')
        check('página 2', 'Post número 2' in d and 'Olá, mundo!' in d
              and '/?paged=1' in d and 'mais antigos' not in d)
        s, _, d = req('GET', '/?s=ZEBRA')
        check('busca', d.count('<article') == 1 and 'Post número 4' in d
              and 'Resultados da busca por “ZEBRA”' in d)
        s, _, d = req('GET', '/?s=%3Cscript%3Ealert(1)%3C%2Fscript%3E+e%26+%zz')
        check('termo de busca é escapado', '&lt;script&gt;alert(1)&lt;/script&gt; e&amp;' in d
              and '<script>' not in d and 'Nada encontrado' in d)

        print('exclusões e logout')
        s, _, d = req('GET', '/wp-admin/edit-comments.php')
        check('lista de comentários', s == 200 and 'DROP TABLE comments' in d)
        s, h, _ = req('POST', '/wp-admin/edit-comments.php', {'c': '3'})
        check('exclui comentário', s == 302 and 'DROP TABLE' not in req('GET', '/?p=1')[2])
        s, h, _ = req('POST', '/wp-admin/post.php', {'action': 'delete', 'post_ID': '1'})
        check('exclui post', s == 302 and h['location'] == '/wp-admin/?message=2'
              and req('GET', '/?p=1')[0] == 404)
        n = sqlite3.connect(db).execute('SELECT count(*) FROM comments').fetchone()[0]
        check('comentários do post excluído somem', n == 0)
        s, h, _ = req('POST', '/wp-login.php?action=logout', {})
        check('logout', s == 302 and h['location'] == '/wp-login.php?loggedout=true')
        s, h, _ = req('GET', '/wp-admin/')
        check('sessão antiga não vale mais', s == 302 and h['location'] == '/wp-login.php')
        s, _, d = req('GET', '/wp-login.php?loggedout=true')
        check('mensagem de logout', 'Você saiu' in d)

        print('robustez')
        for junk in (b'', b'\r\n\r\n', b'GET', b'GET /\r\n\r\n', b'POST / HTTP/1.1\r\n\r\n',
                     b'GET /?a=%&b=%4&=&&c HTTP/1.1\r\nSem-dois-pontos\r\n: vazio\r\n\r\n',
                     b'GET /?' + b'x=%27&' * 2000 + b' HTTP/1.1\r\n\r\n'):
            sk = socket.create_connection(('127.0.0.1', PORT), timeout=30)
            sk.sendall(junk)
            sk.shutdown(socket.SHUT_WR)
            out = b''
            while True:
                chunk = sk.recv(65536)
                if not chunk:
                    break
                out += chunk
            sk.close()
            check(f'requisição torta {junk[:24]!r}', junk in (b'', b'GET') or out.startswith(b'HTTP/1.1 '), out[:200])
        big = 'Linha grande com acentuação çãõ. ' * 3000
        s, h, _ = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'segredo123'})
        cookie = h['set-cookie'].split('bfsess=')[1].split(';')[0]
        t = time.time()
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_title': 'Grande', 'content': big,
                       'post_type': 'post', 'post_status': 'publish'})
        s, _, d = req('GET', '/')
        check(f'post de {len(big) // 1024} KB vai e volta intacto ({time.time() - t:.2f}s)',
              big.strip() in d)
        print(f'\n{passed} verificações passaram.')
    finally:
        srv.terminate()


if __name__ == '__main__':
    main()
