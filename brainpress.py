#!/usr/bin/env python3
"""BrainPress — o código-fonte do blog.

Rodar este script monta `blog.bf`. Tudo o que está aqui vira brainfuck: os
`with`/`for` abaixo não executam nada em tempo de requisição, eles só
escrevem + - < > [ ] , . (veja bfmacro.py).

O programa gerado é um transdutor de fluxo: ele nunca guarda dados da
requisição na fita (só flags e o path). Tudo o que chega vira hexadecimal
dentro de comandos SQL, e tudo o que sai passa por escape de HTML:

    requisição --(BF: parser HTTP + urldecode + hex)--> SQL --> SQLite
    SQLite --> linhas --(BF: templates + escape HTML)--> resposta
"""
import os

from bfmacro import BF, tpl

b = BF()
V = b.var
ch = V('ch')            # byte atual
live = V('live')        # 1 enquanto a requisição não acabou
go = V('go')            # controle de laço
hgo = V('hgo')          # idem, para o laço de cabeçalhos
inval = V('inval')      # parser: 0 = lendo chave, 1 = lendo valor
is_post = V('is_post')
hasq = V('hasq')        # o path terminou em '?'
pgo = V('pgo')          # ainda lendo o path
route = V('route')
view = V('view')
lay = V('lay')          # layout da página
installed = V('installed')
logged = V('logged')
flag = V('flag')
flag2 = V('flag2')
col = V('col')          # coluna atual ao renderizar um resultado
raw = V('raw')          # coluna atual não deve ser escapada
anyrow = V('anyrow')
err = V('err')          # mostrar mensagem de erro no formulário
notfound = V('notfound')

# ---------------------------------------------------------------------------
# Rotas (as mesmas URLs do WordPress)
# ---------------------------------------------------------------------------
(R_HOME, R_LOGIN, R_ADMIN, R_NEW, R_POST, R_COMMENTS, R_COMMENT, R_INSTALL,
 R_CSS, R_ACSS, R_FEED, R_GOLOGIN, R_GOINSTALL) = range(1, 14)

ROUTES = [
    ('/', R_HOME),
    ('/index.php', R_HOME),
    ('/wp-login.php', R_LOGIN),
    ('/wp-admin', R_ADMIN),
    ('/wp-admin/', R_ADMIN),
    ('/wp-admin/index.php', R_ADMIN),
    ('/wp-admin/post-new.php', R_NEW),
    ('/wp-admin/post.php', R_POST),
    ('/wp-admin/edit-comments.php', R_COMMENTS),
    ('/wp-comments-post.php', R_COMMENT),
    ('/wp-admin/install.php', R_INSTALL),
    ('/wp-content/themes/twentybf/style.css', R_CSS),
    ('/wp-admin/css/wp-admin.css', R_ACSS),
    ('/feed', R_FEED),
    ('/feed/', R_FEED),
]

(V_LIST, V_SINGLE, V_404, V_DASH, V_EDIT, V_COMMENTS, V_LOGIN,
 V_INSTALL) = range(1, 9)
L_PUB, L_ADM, L_LGN = 1, 2, 3

# ---------------------------------------------------------------------------
# Protocolo com a ponte de E/S
# ---------------------------------------------------------------------------


def sql_exec(sql):
    b.out(b'\x01' + sql.encode() + b'\x02')


def query_flag(sql, f):
    """f = 1 se a consulta devolveu ao menos uma linha."""
    b.out(b'\x03' + sql.encode() + b'\x02')
    b.clear(f)
    b.read(ch)
    with b.while_(ch):
        with b.switch(ch) as sw:
            with sw.case(0x1E):
                b.set(f, 1)
        b.read(ch)


def render(sql, template, anyflag=None):
    """Roda a consulta e imprime `template` uma vez por linha.

    {}  = próxima coluna, com escape de HTML
    {!} = próxima coluna, crua
    """
    pieces, raws = tpl(template)
    b.out(b'\x03' + sql.encode() + b'\x02')
    b.read(ch)
    with b.while_(ch):
        with b.switch(ch) as sw:
            with sw.case(0x1E):                       # início de linha
                b.out(pieces[0])
                b.clear(col)
                if raws:
                    b.set(raw, 1 if 0 in raws else 0)
                if anyflag is not None:
                    b.set(anyflag, 1)
            with sw.case(0x1F):                       # fim de coluna
                b.inc(col, 1)
                with b.switch(col) as s2:
                    for i in range(1, len(pieces)):
                        with s2.case(i):
                            b.out(pieces[i])
                            if raws:
                                b.set(raw, 1 if i in raws else 0)
            with sw.default():                        # byte de dado
                if raws:
                    for yes in b.ifelse(raw):
                        if yes:
                            b.write(ch)
                        else:
                            escaped()
                else:
                    escaped()
        b.read(ch)
    if raws:
        b.clear(raw)


def escaped():
    with b.switch(ch) as s:
        with s.case(ord('"')):
            b.out('&quot;')
        with s.case(ord('&')):
            b.out('&amp;')
        with s.case(ord('<')):
            b.out('&lt;')
        with s.case(ord('>')):
            b.out('&gt;')
        with s.default():
            b.write(ch)


def redirect(location, extra=''):
    b.out('HTTP/1.1 302 Found\r\n' + extra + 'Location: ' + location +
          '\r\nConnection: close\r\n\r\n')

# ---------------------------------------------------------------------------
# Parser HTTP
# ---------------------------------------------------------------------------


def rd():
    """Lê um byte da requisição em ch; depois do byte 0 final, sempre 0.

    Nunca lê além do fim da requisição: o que vem depois no stdin são
    respostas do banco.
    """
    b.clear(ch)
    with b.if_(live):
        b.read(ch)
        with b.ifnot(ch):
            b.clear(live)


def skip_until(term):
    b.set(go, 1)
    with b.while_(go):
        rd()
        with b.switch(ch) as sw:
            with sw.case(0, term):
                b.clear(go)


PFX = "\x01INSERT INTO param VALUES(CAST(X'"
HFX = "\x01INSERT INTO hdr VALUES(CAST(X'"
MID = "' AS TEXT),CAST(X'"
SFX = "' AS TEXT))\x02"


def parse_params(space_ends):
    """a=1&b=2 (query string ou corpo urlencoded) -> um INSERT por par.

    Cada byte vira dois dígitos hexadecimais dentro de X'..', então nada do
    que o cliente manda consegue sair do literal.
    """
    b.out(PFX)
    b.set(go, 1)
    with b.while_(go):
        rd()
        with b.switch(ch) as sw:
            with sw.case(0):
                b.clear(go)
            with sw.case(10, 13):
                pass
            if space_ends:
                with sw.case(32):
                    b.clear(go)
            with sw.case(ord('%')):                  # %XX
                rd()
                b.emit_nib_of_hexchar(ch)
                rd()
                b.emit_nib_of_hexchar(ch)
            with sw.case(ord('&')):
                with b.ifnot(inval):
                    b.out(MID)
                b.clear(inval)
                b.out(SFX + PFX)
            with sw.case(ord('+')):
                b.out('20')
            with sw.case(ord('=')):
                for yes in b.ifelse(inval):
                    if yes:
                        b.emit_hex(ch)
                    else:
                        b.out(MID)
                        b.set(inval, 1)
            with sw.default():
                b.emit_hex(ch)
    with b.ifnot(inval):
        b.out(MID)
    b.clear(inval)
    b.out(SFX)


def parse_request():
    # --- método: só interessa se começa com 'P' (POST)
    rd()
    with b.switch(ch) as sw:
        with sw.case(ord('P')):
            b.set(is_post, 1)
    skip_until(32)

    # --- path: um caractere em cada célula P[i]
    b.set(pgo, 1)

    def path_end(sw):
        with sw.case(0, 32):
            b.clear(pgo)
        with sw.case(ord('?')):
            b.clear(pgo)
            b.set(hasq, 1)

    for cell in b.P:
        with b.if_(pgo):
            rd()
            with b.switch(ch) as sw:
                path_end(sw)
                with sw.default():
                    b.move(ch, cell)
    with b.while_(pgo):                # path maior que o buffer: 404
        b.clear(route)
        b.set(notfound, 1)
        rd()
        with b.switch(ch) as sw:
            path_end(sw)

    # --- query string
    with b.if_(hasq):
        parse_params(space_ends=True)
    skip_until(10)                     # resto da linha ("HTTP/1.1")

    # --- cabeçalhos: cada linha "Nome: valor" vira uma linha da tabela hdr
    b.set(hgo, 1)
    with b.while_(hgo):
        rd()
        with b.switch(ch) as sw:
            with sw.case(0, 10):       # linha em branco: fim dos cabeçalhos
                b.clear(hgo)
            with sw.case(13):
                pass
            with sw.default():
                b.out(HFX)
                b.emit_hex(ch)
                b.set(go, 1)
                with b.while_(go):
                    rd()
                    with b.switch(ch) as s2:
                        with s2.case(0, 10):
                            b.clear(go)
                        with s2.case(13):
                            pass
                        with s2.case(ord(':')):
                            for yes in b.ifelse(inval):
                                if yes:
                                    b.emit_hex(ch)
                                else:
                                    b.out(MID)
                                    b.set(inval, 1)
                        with s2.default():
                            b.emit_hex(ch)
                with b.ifnot(inval):
                    b.out(MID)
                b.clear(inval)
                b.out(SFX)

    # --- corpo
    with b.if_(is_post):
        parse_params(space_ends=False)
    with b.while_(live):               # descarta o que sobrar até o 0 final
        rd()


def match_route():
    """Compara o path com cada rota, caractere a caractere.

    Subtrai o literal direto nas células do path (acompanhando em tempo de
    montagem quanto já foi subtraído de cada uma) e aninha testes "== 0"
    usando as duas células de rascunho ao lado de cada caractere.
    """
    off = [0] * len(b.P)
    for path, code in ROUTES:
        lit = path.encode() + b'\x00'
        assert len(lit) <= len(b.P)
        for i, c in enumerate(lit):
            b.inc(b.P[i], off[i] - c)
            off[i] = c
        for i in range(len(lit)):
            x = b.P[i]
            b.inc(x + 1, 1)
            b.to(x)
            b.emit('[>-]>[<')
        b.set(route, code)
        for i in reversed(range(len(lit))):
            b.to(b.P[i])
            b.emit('>->]<<')

# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


def P(k):
    return f"(SELECT v FROM param WHERE k='{k}')"


def OPT(k):
    return f"(SELECT value FROM options WHERE name='{k}')"


def DATE(c):
    return f"strftime('%d/%m/%Y %H:%M',{c},'localtime')"


def NCOMM(post):
    return ("(SELECT CASE count(*) WHEN 0 THEN 'Nenhum comentário' "
            "WHEN 1 THEN '1 comentário' ELSE count(*)||' comentários' END "
            f"FROM comments WHERE post_id={post})")


ME = "EXISTS(SELECT 1 FROM me)"
VISIBLE = f"(status='publish' OR {ME})"
PID = f"CAST(coalesce({P('p')},{P('page_id')}) AS INTEGER)"
THIS_POST = f"id={PID} AND {VISIBLE}"
SEARCHING = f"coalesce({P('s')},'')<>''"
PAGED = f"max(CAST(coalesce({P('paged')},1) AS INTEGER),1)"
PUBLISHED = "type='post' AND status='publish'"
MORE = "instr(content,'<!--more-->')"
HOST = "(SELECT trim(v) FROM hdr WHERE lower(k)='host')"
RFC822 = ("substr('SunMonTueWedThuFriSat',1+3*strftime('%w',created),3)||', '"
          "||strftime('%d ',created)"
          "||substr('JanFebMarAprMayJunJulAugSepOctNovDec',"
          "3*strftime('%m',created)-2,3)"
          "||strftime(' %Y %H:%M:%S +0000',created)")

F_TITLE = f"substr(coalesce({P('post_title')},''),1,200)"
F_CONTENT = f"replace(coalesce({P('content')},''),char(13),'')"
F_TYPE = f"CASE {P('post_type')} WHEN 'page' THEN 'page' ELSE 'post' END"
F_STATUS = f"CASE {P('post_status')} WHEN 'draft' THEN 'draft' ELSE 'publish' END"
F_POSTID = f"CAST({P('post_ID')} AS INTEGER)"

SCHEMA = [
    "BEGIN IMMEDIATE",
    "CREATE TABLE options(name TEXT PRIMARY KEY,value TEXT)",
    "CREATE TABLE users(id INTEGER PRIMARY KEY,login TEXT UNIQUE,pass TEXT,salt TEXT)",
    "CREATE TABLE posts(id INTEGER PRIMARY KEY AUTOINCREMENT,type TEXT,status TEXT,"
    "title TEXT,content TEXT,created TEXT,modified TEXT)",
    "CREATE TABLE comments(id INTEGER PRIMARY KEY AUTOINCREMENT,post_id INTEGER,"
    "author TEXT,content TEXT,created TEXT)",
    "CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id INTEGER,created TEXT)",
    f"INSERT INTO options VALUES('blogname',coalesce(nullif(trim({P('weblog_title')}),''),"
    "'Meu blog em brainfuck'))",
    "INSERT INTO options VALUES('blogdescription','Só mais um site BrainPress')",
    f"INSERT INTO users(login,salt) VALUES(trim({P('user_name')}),lower(hex(randomblob(16))))",
    f"UPDATE users SET pass=pwhash(CAST({P('admin_password')} AS BLOB),salt)",
    "INSERT INTO posts(type,status,title,content,created,modified) VALUES('post','publish',"
    "'Olá, mundo!','Boas-vindas ao BrainPress. Esse é o seu primeiro post. "
    "Edite-o ou exclua-o, e então comece a escrever!'||char(10)||char(10)||"
    "'Cada byte desta página foi impresso por um programa em <b>brainfuck</b>: "
    "o parser HTTP, o roteador, os templates e o SQL.',datetime('now'),datetime('now'))",
    "INSERT INTO posts(type,status,title,content,created,modified) VALUES('page','publish',"
    "'Página de exemplo','Esta é uma página de exemplo. Diferente dos posts, ela fica "
    "fixa no menu do site.',datetime('now'),datetime('now'))",
    "INSERT INTO comments(post_id,author,content,created) VALUES(1,"
    "'Um comentarista do BrainPress','Olá, isso é um comentário.'||char(10)||"
    "'Para excluí-lo, acesse o painel e vá em Comentários.',datetime('now'))",
    "COMMIT",
]

# ---------------------------------------------------------------------------
# HTML / CSS
# ---------------------------------------------------------------------------

HTML_HEADERS = ('Content-Type: text/html; charset=utf-8\r\n'
                'Cache-Control: no-store\r\n'
                'X-Powered-By: brainfuck\r\n'
                'Connection: close\r\n\r\n')
HEAD_OPEN = ('<!DOCTYPE html>\n<html lang="pt-BR"><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">')
ADMIN_CSS_LINK = '<link rel="stylesheet" href="/wp-admin/css/wp-admin.css">'

THEME_CSS = '''*{box-sizing:border-box}
body{margin:0;font:18px/1.7 Georgia,"Times New Roman",serif;color:#1d2327;background:#f6f4ef}
a{color:#1a5fb4}
#wpadminbar{display:flex;gap:18px;padding:0 14px;background:#1d2327;font:13px/32px -apple-system,"Segoe UI",sans-serif}
#wpadminbar a,#wpadminbar button{color:#f0f0f1;text-decoration:none;background:none;border:0;font:inherit;cursor:pointer;padding:0}
#wpadminbar form{margin:0 0 0 auto}
.site-header,main,.site-footer{max-width:720px;margin:0 auto;padding:0 20px}
.site-header{padding-top:44px;padding-bottom:16px;border-bottom:1px solid #d8d4c8}
.site-title{margin:0;font-size:38px;line-height:1.2}
.site-title a,.entry-title a{color:inherit;text-decoration:none}
.entry-title a:hover{color:#1a5fb4}
.site-description{margin:4px 0 18px;color:#646970;font-style:italic}
.menu{display:flex;flex-wrap:wrap;gap:16px;align-items:center;font:15px -apple-system,"Segoe UI",sans-serif}
.menu form{margin-left:auto;display:flex;gap:6px}
input,textarea,button{font:inherit}
input,textarea{padding:6px 10px;border:1px solid #b9b5a8;border-radius:4px;background:#fff;max-width:100%}
button{padding:6px 14px;border:0;border-radius:4px;background:#1d2327;color:#fff;cursor:pointer}
.post{margin:44px 0;padding-bottom:28px;border-bottom:1px solid #e3dfd3}
.entry-title{font-size:30px;line-height:1.25;margin:0 0 6px}
.entry-meta,time,.edit-link,.pagination,.site-footer{font:14px -apple-system,"Segoe UI",sans-serif;color:#646970}
.entry-content,.comment-body{white-space:pre-wrap;overflow-wrap:break-word}
.entry-content{margin-top:18px}
.entry-content img{max-width:100%}
.more-link{margin:14px 0 0;font-size:16px}
.page-title{font-size:22px;font-weight:400;margin:36px 0 0}
.pagination{display:flex;justify-content:space-between;margin:28px 0}
.comment-list{list-style:none;padding:0}
.comment-list li{background:#fff;border:1px solid #e3dfd3;border-radius:6px;padding:14px 18px;margin:12px 0}
.comment-body{font-size:16px}
.comment-form{margin:28px 0}
.comment-form label{font:14px -apple-system,"Segoe UI",sans-serif}
.comment-form textarea{width:100%}
.site-footer{padding:26px 20px 48px;text-align:center}
'''

ADMIN_CSS = '''*{box-sizing:border-box}
body{margin:0;font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#3c434a;background:#f0f0f1}
a{color:#2271b1}
input,textarea,select,button{font:inherit}
input,textarea,select{padding:6px 10px;border:1px solid #8c8f94;border-radius:4px;background:#fff;max-width:100%}
.button-primary{background:#2271b1;color:#fff;border:0;border-radius:3px;padding:8px 16px;cursor:pointer}
.button-primary:hover{background:#135e96}
#adminmenu{position:fixed;top:0;bottom:0;left:0;width:170px;background:#1d2327;padding-top:8px}
#adminmenu .brand{color:#fff;font-weight:600;font-size:16px;padding:10px 14px 14px}
#adminmenu a,#adminmenu button{display:block;width:100%;text-align:left;color:#f0f0f1;text-decoration:none;padding:9px 14px;background:none;border:0;cursor:pointer}
#adminmenu a:hover,#adminmenu button:hover{background:#2c3338;color:#72aee6}
#adminmenu form{margin:0}
#wpbody{margin-left:170px;padding:16px 24px 40px;max-width:1100px}
h1{font-size:23px;font-weight:400;color:#1d2327;margin:8px 0 16px}
.page-title-action{font-size:13px;border:1px solid #2271b1;border-radius:3px;padding:4px 8px;margin-left:8px;text-decoration:none;background:#f6f7f7;vertical-align:middle}
.notice{background:#fff;border-left:4px solid #00a32a;padding:10px 12px;margin:0 0 16px;box-shadow:0 1px 1px rgba(0,0,0,.04)}
.glance{color:#646970}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #c3c4c7}
th,td{text-align:left;padding:9px 10px;vertical-align:top}
thead th{border-bottom:1px solid #c3c4c7;font-weight:400;color:#2c3338}
tbody tr:nth-child(odd){background:#f6f7f7}
.row-title{font-weight:600;text-decoration:none}
td form{display:inline;margin:0}
.link-delete{background:none;border:0;color:#b32d2e;cursor:pointer;padding:0}
.comment-body{white-space:pre-wrap;overflow-wrap:anywhere}
.editor{display:grid;gap:14px;max-width:860px}
.editor .title{font-size:22px;padding:8px 12px}
.editor textarea{font:15px/1.6 ui-monospace,Menlo,Consolas,monospace;resize:vertical}
.editor .meta{display:flex;gap:18px;align-items:center;flex-wrap:wrap}
.editor .button-primary{margin-left:auto}
.hint{color:#646970;font-size:13px;margin:0}
#login{width:340px;max-width:92vw;margin:7vh auto 0}
#login .logo{text-align:center;font:700 40px/1 ui-monospace,Menlo,Consolas,monospace;color:#1d2327;margin:0 0 22px}
#login form{background:#fff;border:1px solid #c3c4c7;padding:24px;box-shadow:0 1px 3px rgba(0,0,0,.04)}
#login label{display:block;margin-bottom:14px}
#login input{width:100%;font-size:18px;margin-top:4px}
#login .message,#login .error{background:#fff;border-left:4px solid #72aee6;padding:10px 12px;margin:0 0 16px}
#login .error{border-left-color:#d63638}
#login .back{text-align:center;margin-top:18px}
#login h2{font-size:18px;font-weight:600;margin:0 0 8px}
@media(max-width:700px){#adminmenu{position:static;width:auto;display:flex;flex-wrap:wrap;padding:0}#adminmenu .brand{display:none}#adminmenu a,#adminmenu button{width:auto}#wpbody{margin-left:0;padding:12px}}
'''

POST_IN_LIST = (
    '<article class="post"><h2 class="entry-title"><a href="/?p={}">{}</a></h2>'
    '<div class="entry-meta">Publicado em {} · <a href="/?p={}#comments">{}</a></div>'
    '<div class="entry-content">{!}</div>'
    '<p class="more-link"{}><a href="/?p={}">Continuar lendo →</a></p></article>')

COMMENT_FORM = (
    '</ol><form class="comment-form" method="post" action="/wp-comments-post.php">'
    '<h3>Deixe um comentário</h3>'
    '<input type="hidden" name="comment_post_ID" value="{}">'
    '<p><label>Nome<br><input name="author" maxlength="60"></label></p>'
    '<p><label>Comentário<br><textarea name="comment" rows="5" required></textarea></label></p>'
    '<button>Publicar comentário</button></form></section>')

EDIT_FORM = (
    '<h1>{}</h1><form class="editor" method="post" action="/wp-admin/post.php">'
    '<input type="hidden" name="action" value="editpost">'
    '<input type="hidden" name="post_ID" value="{}">'
    '<input class="title" name="post_title" placeholder="Adicione um título" value="{}" required>'
    '<textarea name="content" rows="18" placeholder="Comece a escrever…">\n{}</textarea>'
    '<p class="hint">HTML é permitido. Use &lt;!--more--&gt; para cortar o post na página inicial.</p>'
    '<div class="meta"><label>Tipo <select name="post_type">'
    '<option value="post"{}>Post</option><option value="page"{}>Página</option></select></label>'
    '<label>Status <select name="post_status">'
    '<option value="publish"{}>Publicado</option><option value="draft"{}>Rascunho</option></select></label>'
    '<button class="button-primary">{}</button></div></form>')

# ===========================================================================
# O PROGRAMA
# ===========================================================================

b.inc(live, 1)
sql_exec("CREATE TEMP TABLE param(k,v)")
sql_exec("CREATE TEMP TABLE hdr(k,v)")
parse_request()
with b.ifnot(notfound):
    match_route()

# --- instalado? logado? -----------------------------------------------------
query_flag("SELECT 1 FROM sqlite_master WHERE type='table' AND name='options'",
           installed)
for yes in b.ifelse(installed):
    if yes:
        sql_exec("CREATE TEMP TABLE me AS SELECT s.user_id AS id,s.token AS token "
                 "FROM sessions s,hdr h WHERE lower(h.k)='cookie' "
                 "AND instr(h.v,'bfsess='||s.token)>0 "
                 "AND s.created>datetime('now','-14 days') LIMIT 1")
        query_flag("SELECT 1 FROM me", logged)
        with b.switch(route) as sw:
            with sw.case(R_INSTALL):
                b.set(route, R_GOLOGIN)
            with sw.case(R_ADMIN, R_NEW, R_POST, R_COMMENTS):
                with b.ifnot(logged):
                    b.set(route, R_GOLOGIN)
    else:
        with b.switch(route) as sw:
            with sw.case(R_INSTALL, R_CSS, R_ACSS):
                pass
            with sw.default():
                b.set(route, R_GOINSTALL)

# --- controlador: executa ações e decide a view -----------------------------
with b.switch(route) as sw:
    with sw.case(R_HOME):
        query_flag("SELECT 1 FROM param WHERE k IN('p','page_id')", flag)
        for yes in b.ifelse(flag):
            if yes:
                query_flag(f"SELECT 1 FROM posts WHERE {THIS_POST}", flag2)
                for found in b.ifelse(flag2):
                    if found:
                        b.set(view, V_SINGLE)
                    else:
                        b.set(view, V_404)
            else:
                b.set(view, V_LIST)

    with sw.case(R_LOGIN):
        for post in b.ifelse(is_post):
            if post:
                query_flag(f"SELECT 1 WHERE {P('action')}='logout'", flag)
                for logout in b.ifelse(flag):
                    if logout:
                        sql_exec("DELETE FROM sessions WHERE token IN(SELECT token FROM me)")
                        redirect('/wp-login.php?loggedout=true',
                                 'Set-Cookie: bfsess=; Path=/; Max-Age=0\r\n')
                    else:
                        sql_exec("DELETE FROM sessions WHERE created<datetime('now','-14 days')")
                        sql_exec("CREATE TEMP TABLE fresh AS SELECT lower(hex(randomblob(20))) AS token")
                        sql_exec("INSERT INTO sessions(token,user_id,created) "
                                 "SELECT f.token,u.id,datetime('now') FROM fresh f,users u "
                                 f"WHERE u.login={P('log')} "
                                 f"AND u.pass=pwhash(CAST({P('pwd')} AS BLOB),u.salt)")
                        render("SELECT s.token FROM sessions s,fresh f WHERE s.token=f.token",
                               'HTTP/1.1 302 Found\r\n'
                               'Set-Cookie: bfsess={}; Path=/; HttpOnly; SameSite=Lax\r\n'
                               'Location: /wp-admin/\r\nConnection: close\r\n\r\n',
                               anyflag=flag2)
                        with b.ifnot(flag2):
                            b.set(err, 1)
                            b.set(view, V_LOGIN)
            else:
                b.set(view, V_LOGIN)

    with sw.case(R_ADMIN):
        b.set(view, V_DASH)

    with sw.case(R_NEW):
        b.set(view, V_EDIT)

    with sw.case(R_POST):
        for post in b.ifelse(is_post):
            if post:
                query_flag(f"SELECT 1 WHERE {P('action')}='delete'", flag)
                for delete in b.ifelse(flag):
                    if delete:
                        sql_exec(f"DELETE FROM comments WHERE post_id={F_POSTID}")
                        sql_exec(f"DELETE FROM posts WHERE id={F_POSTID}")
                        redirect('/wp-admin/?message=2')
                    else:
                        query_flag(f"SELECT 1 FROM posts WHERE id={F_POSTID}", flag2)
                        for exists in b.ifelse(flag2):
                            if exists:
                                sql_exec(f"UPDATE posts SET title={F_TITLE},content={F_CONTENT},"
                                         f"type={F_TYPE},status={F_STATUS},modified=datetime('now') "
                                         f"WHERE id={F_POSTID}")
                            else:
                                sql_exec("INSERT INTO posts(type,status,title,content,created,modified) "
                                         f"VALUES({F_TYPE},{F_STATUS},{F_TITLE},{F_CONTENT},"
                                         "datetime('now'),datetime('now'))")
                        redirect('/wp-admin/?message=1')
            else:
                b.set(view, V_EDIT)

    with sw.case(R_COMMENTS):
        for post in b.ifelse(is_post):
            if post:
                sql_exec(f"DELETE FROM comments WHERE id=CAST({P('c')} AS INTEGER)")
                redirect('/wp-admin/edit-comments.php?message=2')
            else:
                b.set(view, V_COMMENTS)

    with sw.case(R_COMMENT):
        for post in b.ifelse(is_post):
            if post:
                sql_exec("INSERT INTO comments(post_id,author,content,created) SELECT p.id,"
                         f"substr(coalesce(nullif(trim({P('author')}),''),'Anônimo'),1,60),"
                         f"substr(trim(replace({P('comment')},char(13),'')),1,4000),datetime('now') "
                         f"FROM posts p WHERE p.id=CAST({P('comment_post_ID')} AS INTEGER) "
                         "AND p.type='post' AND p.status='publish' "
                         f"AND length(trim(coalesce({P('comment')},'')))>0")
                render(f"SELECT CAST(coalesce({P('comment_post_ID')},0) AS INTEGER)",
                       'HTTP/1.1 302 Found\r\nLocation: /?p={}#comments\r\n'
                       'Connection: close\r\n\r\n')
            else:
                redirect('/')

    with sw.case(R_INSTALL):
        for post in b.ifelse(is_post):
            if post:
                query_flag(f"SELECT 1 WHERE length(trim(coalesce({P('user_name')},'')))>0 "
                           f"AND length(coalesce({P('admin_password')},''))>=6", flag)
                for valid in b.ifelse(flag):
                    if valid:
                        for stmt in SCHEMA:
                            sql_exec(stmt)
                        redirect('/wp-login.php?installed=1')
                    else:
                        b.set(err, 1)
                        b.set(view, V_INSTALL)
            else:
                b.set(view, V_INSTALL)

    with sw.case(R_CSS):
        b.out('HTTP/1.1 200 OK\r\nContent-Type: text/css; charset=utf-8\r\n'
              'Cache-Control: max-age=300\r\nConnection: close\r\n\r\n' + THEME_CSS)

    with sw.case(R_ACSS):
        b.out('HTTP/1.1 200 OK\r\nContent-Type: text/css; charset=utf-8\r\n'
              'Cache-Control: max-age=300\r\nConnection: close\r\n\r\n' + ADMIN_CSS)

    with sw.case(R_FEED):
        b.out('HTTP/1.1 200 OK\r\nContent-Type: application/rss+xml; charset=utf-8\r\n'
              'Connection: close\r\n\r\n<?xml version="1.0" encoding="UTF-8"?>\n'
              '<rss version="2.0"><channel>')
        render(f"SELECT {OPT('blogname')},{HOST},{OPT('blogdescription')}",
               '<title>{}</title><link>http://{}/</link><description>{}</description>'
               '<language>pt-BR</language><generator>BrainPress (brainfuck)</generator>')
        render(f"SELECT title,{HOST},id,{HOST},id,{RFC822},content FROM posts "
               f"WHERE {PUBLISHED} ORDER BY id DESC LIMIT 10",
               '<item><title>{}</title><link>http://{}/?p={}</link>'
               '<guid>http://{}/?p={}</guid><pubDate>{}</pubDate>'
               '<description>{}</description></item>')
        b.out('</channel></rss>\n')

    with sw.case(R_GOLOGIN):
        redirect('/wp-login.php')

    with sw.case(R_GOINSTALL):
        redirect('/wp-admin/install.php')

    with sw.default():
        b.set(view, V_404)

# --- view: cabeçalho da página ----------------------------------------------
with b.switch(view) as sw:
    with sw.case(V_LIST, V_SINGLE):
        b.set(lay, L_PUB)
    with sw.case(V_404):
        b.set(lay, L_PUB)
        b.set(notfound, 1)
    with sw.case(V_DASH, V_EDIT, V_COMMENTS):
        b.set(lay, L_ADM)
    with sw.case(V_LOGIN, V_INSTALL):
        b.set(lay, L_LGN)

with b.if_(lay):
    for yes in b.ifelse(notfound):
        if yes:
            b.out('HTTP/1.1 404 Not Found\r\n')
        else:
            b.out('HTTP/1.1 200 OK\r\n')
    b.out(HTML_HEADERS + HEAD_OPEN)

with b.switch(lay) as sw:
    with sw.case(L_PUB):
        render(f"SELECT coalesce((SELECT title||' – ' FROM posts WHERE {THIS_POST}),'')"
               f"||{OPT('blogname')}",
               '<title>{}</title>'
               '<link rel="stylesheet" href="/wp-content/themes/twentybf/style.css">'
               '<link rel="alternate" type="application/rss+xml" title="Feed" href="/feed/">'
               '</head><body>')
        with b.if_(logged):
            b.out('<div id="wpadminbar"><a href="/wp-admin/">⚙ Painel</a>'
                  '<a href="/wp-admin/post-new.php">+ Novo</a>')
            render(f"SELECT id FROM posts WHERE id={PID}",
                   '<a href="/wp-admin/post.php?post={}&amp;action=edit">✎ Editar</a>')
            b.out('<form method="post" action="/wp-login.php?action=logout">'
                  '<button>Sair</button></form></div>')
        render(f"SELECT {OPT('blogname')},{OPT('blogdescription')}",
               '<header class="site-header"><h1 class="site-title"><a href="/">{}</a></h1>'
               '<p class="site-description">{}</p><nav class="menu"><a href="/">Início</a>')
        render("SELECT id,title FROM posts WHERE type='page' AND status='publish' ORDER BY id",
               '<a href="/?page_id={}">{}</a>')
        b.out('<form action="/"><input type="search" name="s" placeholder="Pesquisar…">'
              '<button>Buscar</button></form></nav></header><main>')

    with sw.case(L_ADM):
        b.out('<title>Painel ‹ BrainPress</title>' + ADMIN_CSS_LINK +
              '</head><body><div id="adminmenu"><div class="brand">BrainPress</div>'
              '<a href="/wp-admin/">Posts</a>'
              '<a href="/wp-admin/post-new.php">Adicionar novo</a>'
              '<a href="/wp-admin/edit-comments.php">Comentários</a>'
              '<a href="/">Ver site</a>'
              '<form method="post" action="/wp-login.php?action=logout">'
              '<button>Sair</button></form></div><div id="wpbody">')
        render("SELECT '' FROM param WHERE k='message' AND v='1' LIMIT 1",
               '<div class="notice">Alterações salvas.</div>')
        render("SELECT '' FROM param WHERE k='message' AND v='2' LIMIT 1",
               '<div class="notice">Item excluído.</div>')

    with sw.case(L_LGN):
        b.out('<title>BrainPress</title>' + ADMIN_CSS_LINK +
              '</head><body><div id="login"><h1 class="logo">+[&gt;.&lt;-]</h1>')

# --- view: corpo --------------------------------------------------------------
with b.switch(view) as sw:
    with sw.case(V_LIST):
        render(f"SELECT {P('s')} WHERE {SEARCHING}",
               '<h2 class="page-title">Resultados da busca por “{}”</h2>')
        render("SELECT id,title," + DATE('created') + ",id," + NCOMM('posts.id') + ","
               f"CASE WHEN {MORE}>0 THEN substr(content,1,{MORE}-1) ELSE content END,"
               f"CASE WHEN {MORE}>0 THEN '' ELSE ' hidden' END,id "
               f"FROM posts WHERE {PUBLISHED} AND (NOT {SEARCHING} "
               f"OR instr(lower(title||' '||content),lower({P('s')}))>0) "
               f"ORDER BY id DESC LIMIT CASE WHEN {SEARCHING} THEN 50 ELSE 5 END "
               f"OFFSET CASE WHEN {SEARCHING} THEN 0 ELSE ({PAGED}-1)*5 END",
               POST_IN_LIST, anyflag=anyrow)
        with b.ifnot(anyrow):
            b.out('<p class="post">Nada encontrado por aqui.</p>')
        b.out('<nav class="pagination"><span>')
        render(f"SELECT {PAGED}-1 WHERE {PAGED}>1 AND NOT {SEARCHING}",
               '<a href="/?paged={}">← Posts mais recentes</a>')
        b.out('</span><span>')
        render(f"SELECT {PAGED}+1 WHERE NOT {SEARCHING} "
               f"AND (SELECT count(*) FROM posts WHERE {PUBLISHED})>{PAGED}*5",
               '<a href="/?paged={}">Posts mais antigos →</a>')
        b.out('</span></nav>')

    with sw.case(V_SINGLE):
        render(f"SELECT title,{DATE('created')},content FROM posts WHERE {THIS_POST}",
               '<article class="post"><h2 class="entry-title">{}</h2>'
               '<div class="entry-meta">Publicado em {}</div>'
               '<div class="entry-content">{!}</div></article>')
        render(f"SELECT {NCOMM('posts.id')} FROM posts WHERE {THIS_POST} AND type='post'",
               '<section id="comments"><h3>{}</h3><ol class="comment-list">')
        render(f"SELECT author,{DATE('created')},content FROM comments WHERE post_id={PID} "
               f"AND EXISTS(SELECT 1 FROM posts WHERE {THIS_POST} AND type='post') ORDER BY id",
               '<li><div class="comment-meta"><b>{}</b> · <time>{}</time></div>'
               '<div class="comment-body">{}</div></li>')
        render(f"SELECT id FROM posts WHERE {THIS_POST} AND type='post'", COMMENT_FORM)

    with sw.case(V_404):
        b.out('<article class="post"><h2 class="entry-title">Oops! Página não encontrada.</h2>'
              '<div class="entry-content">Nada foi encontrado neste endereço. '
              'Que tal tentar uma busca?</div></article>')

    with sw.case(V_DASH):
        b.out('<h1>Posts <a class="page-title-action" href="/wp-admin/post-new.php">'
              'Adicionar novo</a></h1>')
        render("SELECT (SELECT count(*) FROM posts WHERE type='post'),"
               "(SELECT count(*) FROM posts WHERE type='page'),(SELECT count(*) FROM comments)",
               '<p class="glance">{} posts · {} páginas · {} comentários</p>')
        b.out('<table><thead><tr><th>Título</th><th>Tipo</th><th>Status</th>'
              '<th>Comentários</th><th>Data</th><th></th></tr></thead><tbody>')
        render("SELECT id,coalesce(nullif(title,''),'(sem título)'),"
               "CASE type WHEN 'page' THEN 'Página' ELSE 'Post' END,"
               "CASE status WHEN 'publish' THEN 'Publicado' ELSE 'Rascunho' END,"
               "(SELECT count(*) FROM comments WHERE post_id=posts.id),"
               + DATE('created') + ",id,id FROM posts ORDER BY id DESC",
               '<tr><td><a class="row-title" href="/wp-admin/post.php?post={}&amp;action=edit">{}</a></td>'
               '<td>{}</td><td>{}</td><td>{}</td><td>{}</td>'
               '<td><a href="/?p={}">Ver</a> · <form method="post" action="/wp-admin/post.php">'
               '<input type="hidden" name="action" value="delete">'
               '<input type="hidden" name="post_ID" value="{}">'
               '<button class="link-delete" onclick="return confirm(\'Excluir este item?\')">'
               'Excluir</button></form></td></tr>')
        b.out('</tbody></table>')

    with sw.case(V_EDIT):
        render("SELECT CASE WHEN p.id IS NULL THEN 'Adicionar novo post' ELSE 'Editar post' END,"
               "coalesce(p.id,''),coalesce(p.title,''),coalesce(p.content,''),"
               "CASE WHEN p.type='page' THEN '' ELSE ' selected' END,"
               "CASE WHEN p.type='page' THEN ' selected' ELSE '' END,"
               "CASE WHEN p.status='draft' THEN '' ELSE ' selected' END,"
               "CASE WHEN p.status='draft' THEN ' selected' ELSE '' END,"
               "CASE WHEN p.id IS NULL THEN 'Publicar' ELSE 'Atualizar' END "
               f"FROM (SELECT CAST({P('post')} AS INTEGER) AS pid) q "
               "LEFT JOIN posts p ON p.id=q.pid", EDIT_FORM)

    with sw.case(V_COMMENTS):
        b.out('<h1>Comentários</h1><table><thead><tr><th>Autor</th><th>Comentário</th>'
              '<th>Em resposta a</th><th></th></tr></thead><tbody>')
        render("SELECT c.author," + DATE('c.created') + ",c.content,c.post_id,"
               "coalesce(p.title,'?'),c.id FROM comments c "
               "LEFT JOIN posts p ON p.id=c.post_id ORDER BY c.id DESC",
               '<tr><td><b>{}</b><br><small>{}</small></td><td class="comment-body">{}</td>'
               '<td><a href="/?p={}#comments">{}</a></td>'
               '<td><form method="post" action="/wp-admin/edit-comments.php">'
               '<input type="hidden" name="c" value="{}">'
               '<button class="link-delete">Excluir</button></form></td></tr>')
        b.out('</tbody></table>')

    with sw.case(V_LOGIN):
        with b.if_(err):
            b.out('<p class="error"><b>Erro:</b> nome de usuário ou senha incorretos.</p>')
        render("SELECT '' FROM param WHERE k='loggedout' LIMIT 1",
               '<p class="message">Você saiu da sua conta.</p>')
        render("SELECT '' FROM param WHERE k='installed' LIMIT 1",
               '<p class="message">Instalação concluída! Acesse com o usuário que você criou.</p>')
        b.out('<form method="post" action="/wp-login.php">'
              '<label>Nome de usuário<input name="log" autofocus required></label>'
              '<label>Senha<input type="password" name="pwd" required></label>'
              '<button class="button-primary">Acessar</button></form>'
              '<p class="back"><a href="/">← Ir para o blog</a></p>')

    with sw.case(V_INSTALL):
        with b.if_(err):
            b.out('<p class="error"><b>Erro:</b> informe um nome de usuário e uma senha '
                  'com pelo menos 6 caracteres.</p>')
        b.out('<form method="post" action="/wp-admin/install.php"><h2>Olá!</h2>'
              '<p>Boas-vindas à famosa instalação de cinco minutos do BrainPress. '
              'Preencha os dados abaixo e você estará a caminho de usar a plataforma de '
              'publicação mais ilegível do mundo.</p>'
              '<label>Título do site<input name="weblog_title"></label>'
              '<label>Nome de usuário<input name="user_name" required></label>'
              '<label>Senha<input type="password" name="admin_password" minlength="6" required></label>'
              '<button class="button-primary">Instalar BrainPress</button></form>')

# --- view: rodapé -------------------------------------------------------------
with b.switch(lay) as sw:
    with sw.case(L_PUB):
        b.out('</main><footer class="site-footer">Orgulhosamente mantido com '
              '<a href="https://pt.wikipedia.org/wiki/Brainfuck">brainfuck</a> · '
              '<a href="/feed/">RSS</a> · <a href="/wp-login.php">Acessar</a>'
              '</footer></body></html>\n')
    with sw.case(L_ADM):
        b.out('</div></body></html>\n')
    with sw.case(L_LGN):
        b.out('</div></body></html>\n')

# ---------------------------------------------------------------------------
if __name__ == '__main__':
    header = ('BrainPress  um blog em brainfuck\n'
              'Arquivo gerado por brainpress py  nao edite a mao\n\n')
    src = b.source(header=header)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'blog.bf')
    with open(path, 'w') as f:
        f.write(src)
    n = sum(src.count(c) for c in '+-<>[].,')
    print(f'blog.bf: {n} comandos de brainfuck, {b.cells} células de fita')
