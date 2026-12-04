#!/usr/bin/env python3
"""End-to-end test: starts the server on a temporary database and uses the blog."""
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
        h['Cookie'] = 'other=1; bfsess=' + cookie + '; x=y'
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read().decode('utf-8', 'replace')
    conn.close()
    return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data


def check(name, cond, detail=''):
    global passed
    if not cond:
        print(f'FAILED: {name}\n{detail}')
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

        print('installation')
        s, h, _ = req('GET', '/')
        check('no database: / redirects to the installer',
              s == 302 and h['location'] == '/wp-admin/install.php')
        s, h, _ = req('GET', '/wp-admin/')
        check('no database: /wp-admin/ redirects to the installer',
              s == 302 and h['location'] == '/wp-admin/install.php')
        s, _, d = req('GET', '/wp-admin/install.php')
        check('installation form', s == 200 and 'five-minute' in d)
        s, _, d = req('POST', '/wp-admin/install.php',
                      {'weblog_title': 'x', 'user_name': 'admin', 'admin_password': '123'})
        check('short password is rejected', s == 200 and 'at least 6' in d)
        s, h, _ = req('POST', '/wp-admin/install.php',
                      {'weblog_title': 'Diary of a <Pointer> & Co',
                       'user_name': 'admin', 'admin_password': 'secret123'})
        check('installs', s == 302 and h['location'] == '/wp-login.php?installed=1')
        s, h, _ = req('GET', '/wp-admin/install.php')
        check('installer is locked afterwards', s == 302 and h['location'] == '/wp-login.php')

        print('public site')
        s, _, d = req('GET', '/')
        check('home lists the initial post', s == 200 and 'Hello world!' in d and '>1 comment<' in d)
        check('site title is escaped',
              'Diary of a &lt;Pointer&gt; &amp; Co' in d and '<Pointer>' not in d)
        check('post content is raw HTML (admin)', '<b>brainfuck</b>' in d)
        check('page shows up in the menu', '<a href="/?page_id=2">Sample Page</a>' in d)
        check('no admin bar for visitors', 'wpadminbar' not in d)
        s, _, d = req('GET', '/?p=1')
        check('single post', s == 200 and 'A BrainPress Commenter' in d
              and 'Leave a comment' in d and '<title>Hello world! – Diary' in d)
        s, _, d = req('GET', '/?page_id=2')
        check('page has no comments', s == 200 and 'stays in the site menu' in d
              and 'Leave a comment' not in d)
        s, _, d = req('GET', '/?p=999')
        check('missing post: 404', s == 404 and 'not found' in d)
        s, _, d = req('GET', '/does-not-exist')
        check('missing route: 404', s == 404)
        s, _, d = req('GET', '/' + 'a' * 300)
        check('huge path: 404', s == 404)
        s, _, d = req('GET', '/wp-login.phpx')
        check('almost-a-route: 404', s == 404)
        s, h, d = req('GET', '/wp-content/themes/twentybf/style.css')
        check('theme css', s == 200 and h['content-type'].startswith('text/css')
              and '.site-title' in d)
        s, h, d = req('GET', '/feed/')
        check('RSS feed', s == 200 and '<rss version="2.0">' in d
              and '<title>Hello world!</title>' in d and '&lt;b&gt;brainfuck&lt;/b&gt;' in d)

        print('comments')
        s, h, _ = req('POST', '/wp-comments-post.php',
                      {'comment_post_ID': '1', 'author': 'Zé <script>alert(1)</script>',
                       'comment': 'First line\r\nação & reação: 100% "cool" + \'quotes\'; -- ok?'})
        check('comment redirects to the post', s == 302 and h['location'] == '/?p=1#comments')
        s, _, d = req('GET', '/?p=1')
        check('comment shows up escaped',
              'Zé &lt;script&gt;alert(1)&lt;/script&gt;' in d and '<script>' not in d
              and 'ação &amp; reação: 100% &quot;cool&quot; + \'quotes\'; -- ok?' in d
              and '2 comments' in d, d)
        s, h, _ = req('POST', '/wp-comments-post.php', {'comment_post_ID': '1', 'comment': '   '})
        s, _, d = req('GET', '/?p=1')
        check('empty comment is ignored', '2 comments' in d)
        s, h, _ = req('POST', '/wp-comments-post.php',
                      {'comment_post_ID': "1'); DROP TABLE posts; --", 'comment': "x'); DROP TABLE comments; --"})
        s, _, d = req('GET', '/?p=1')
        check('SQL injection attempt becomes plain text',
              s == 200 and 'DROP TABLE comments' in d and '3 comments' in d)

        print('authentication')
        for path in ('/wp-admin/', '/wp-admin/post-new.php', '/wp-admin/post.php?post=1&action=edit',
                     '/wp-admin/edit-comments.php'):
            s, h, _ = req('GET', path)
            check(f'{path} requires login', s == 302 and h['location'] == '/wp-login.php')
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'delete', 'post_ID': '1'})
        check('admin POST without login does nothing',
              s == 302 and h['location'] == '/wp-login.php' and 'Hello world!' in req('GET', '/')[2])
        s, _, d = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'wrong'})
        check('wrong password', s == 200 and 'incorrect' in d)
        s, _, d = req('POST', '/wp-login.php', {'log': "admin' OR '1'='1", 'pwd': "' OR '1'='1"})
        check('injection in the login form', s == 200 and 'incorrect' in d)
        cookie = 'deadbeef' * 5
        s, h, _ = req('GET', '/wp-admin/')
        check('fake cookie does not get in', s == 302)
        cookie = None
        # a body with protocol control bytes and NUL must not forge database replies
        s, h, d = req('GET', '/wp-admin/', raw_body=b'\x1e1\x1f\x00\x1e1\x1f\x00',
                      headers={'Content-Length': '8'})
        check('NUL in the request is rejected by the bridge', s == 400)
        s, h, d = req('GET', '/wp-admin/', raw_body=b'\x1e1\x1f\x1e1\x1f',
                      headers={'Content-Length': '6'})
        check('a GET body cannot forge a login', s == 302 and h['location'] == '/wp-login.php')
        s, h, _ = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'secret123'})
        check('login', s == 302 and h['location'] == '/wp-admin/' and 'bfsess=' in h.get('set-cookie', ''))
        cookie = h['set-cookie'].split('bfsess=')[1].split(';')[0]
        check('session token is 40 hex digits', len(cookie) == 40)

        print('dashboard')
        s, _, d = req('GET', '/wp-admin/')
        check('dashboard', s == 200 and 'Hello world!' in d and '1 posts · 1 pages · 3 comments' in d)
        s, _, d = req('GET', '/')
        check('admin bar on the site', 'wpadminbar' in d)
        s, _, d = req('GET', '/wp-admin/post-new.php')
        check('new post form', s == 200 and 'Add new post' in d and 'value=""' in d)
        body = ('Text with <i>HTML</i>, accents (çãé → ✓) and 100%.\r\n\r\n'
                'Second line & "quotes".<!--more-->The rest of the post only shows on its own page.')
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_ID': '', 'post_title': 'Pointers & <cells>',
                       'content': body, 'post_type': 'post', 'post_status': 'publish'})
        check('creates a post', s == 302 and h['location'] == '/wp-admin/?message=1')
        s, _, d = req('GET', '/wp-admin/?message=1')
        check('saved notice + post in the list', 'Changes saved.' in d and 'Pointers &amp; &lt;cells&gt;' in d)
        s, _, d = req('GET', '/')
        check('new post on home, cut at <!--more-->',
              'Pointers &amp; &lt;cells&gt;' in d and 'accents (çãé → ✓) and 100%.' in d
              and '<i>HTML</i>' in d and 'The rest of the post' not in d
              and d.index('Pointers') < d.index('Hello world!'))
        s, _, d = req('GET', '/?p=3')
        check('new post in full', 'The rest of the post only shows on its own page.' in d
              and '✎ Edit' in d and '\r' not in d.split('entry-content')[1].split('</article>')[0])
        s, _, d = req('GET', '/wp-admin/post.php?post=3&action=edit')
        check('editor loads the post escaped',
              'Edit post' in d and 'value="Pointers &amp; &lt;cells&gt;"' in d
              and 'Text with &lt;i&gt;HTML&lt;/i&gt;' in d and 'Update' in d)
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_ID': '3', 'post_title': 'Secret draft',
                       'content': 'not yet', 'post_type': 'post', 'post_status': 'draft'})
        check('updates to draft', s == 302)
        s, _, d = req('GET', '/?p=3')
        check('admin can see the draft', s == 200 and 'Secret draft' in d)
        saved, cookie = cookie, None
        s, _, d = req('GET', '/?p=3')
        check('visitor cannot see the draft', s == 404 and 'Secret draft' not in d)
        check('draft is not on home', 'Secret draft' not in req('GET', '/')[2])
        cookie = saved

        print('search and pagination')
        for i in range(1, 8):
            req('POST', '/wp-admin/post.php',
                {'action': 'editpost', 'post_title': f'Post number {i}', 'content': f'content {i} zebra'
                 if i == 4 else f'content {i}', 'post_type': 'post', 'post_status': 'publish'})
        s, _, d = req('GET', '/')
        check('home shows 5 posts', d.count('<article') == 5 and 'Post number 7' in d
              and 'Post number 2' not in d and '/?paged=2' in d and 'Newer posts' not in d)
        s, _, d = req('GET', '/?paged=2')
        check('page 2', 'Post number 2' in d and 'Hello world!' in d
              and '/?paged=1' in d and 'Older posts' not in d)
        s, _, d = req('GET', '/?s=ZEBRA')
        check('search', d.count('<article') == 1 and 'Post number 4' in d
              and 'Search results for “ZEBRA”' in d)
        s, _, d = req('GET', '/?s=%3Cscript%3Ealert(1)%3C%2Fscript%3E+e%26+%zz')
        check('search term is escaped', '&lt;script&gt;alert(1)&lt;/script&gt; e&amp;' in d
              and '<script>' not in d and 'Nothing found' in d)

        print('deletions and logout')
        s, _, d = req('GET', '/wp-admin/edit-comments.php')
        check('comment list', s == 200 and 'DROP TABLE comments' in d)
        s, h, _ = req('POST', '/wp-admin/edit-comments.php', {'c': '3'})
        check('deletes a comment', s == 302 and 'DROP TABLE' not in req('GET', '/?p=1')[2])
        s, h, _ = req('POST', '/wp-admin/post.php', {'action': 'delete', 'post_ID': '1'})
        check('deletes a post', s == 302 and h['location'] == '/wp-admin/?message=2'
              and req('GET', '/?p=1')[0] == 404)
        n = sqlite3.connect(db).execute('SELECT count(*) FROM comments').fetchone()[0]
        check('comments of the deleted post are gone', n == 0)
        s, h, _ = req('POST', '/wp-login.php?action=logout', {})
        check('logout', s == 302 and h['location'] == '/wp-login.php?loggedout=true')
        s, h, _ = req('GET', '/wp-admin/')
        check('old session is no longer valid', s == 302 and h['location'] == '/wp-login.php')
        s, _, d = req('GET', '/wp-login.php?loggedout=true')
        check('logout message', 'logged out' in d)

        print('robustness')
        for junk in (b'', b'\r\n\r\n', b'GET', b'GET /\r\n\r\n', b'POST / HTTP/1.1\r\n\r\n',
                     b'GET /?a=%&b=%4&=&&c HTTP/1.1\r\nNo-colon-here\r\n: empty\r\n\r\n',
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
            check(f'malformed request {junk[:24]!r}', junk in (b'', b'GET') or out.startswith(b'HTTP/1.1 '), out[:200])
        big = 'A long line with accents çãõ. ' * 3000
        s, h, _ = req('POST', '/wp-login.php', {'log': 'admin', 'pwd': 'secret123'})
        cookie = h['set-cookie'].split('bfsess=')[1].split(';')[0]
        t = time.time()
        s, h, _ = req('POST', '/wp-admin/post.php',
                      {'action': 'editpost', 'post_title': 'Big', 'content': big,
                       'post_type': 'post', 'post_status': 'publish'})
        s, _, d = req('GET', '/')
        check(f'{len(big) // 1024} KB post round-trips intact ({time.time() - t:.2f}s)',
              big.strip() in d)
        print(f'\n{passed} checks passed.')
    finally:
        srv.terminate()


if __name__ == '__main__':
    main()
