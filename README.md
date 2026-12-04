# BrainPress

A WordPress-style blog whose entire logic runs in **brainfuck**, with **SQLite** as the database.

<p align="center">
  <img src="screenshots/5-home.png" alt="BrainPress home page" width="720">
</p>

```
make          # builds the interpreter (bfi) and assembles blog.bf
make run      # http://127.0.0.1:8080/  -> lands on the "five-minute install"
make test     # 66 end-to-end checks
```

Requires `gcc` and `python3` (standard library only).

## What it does

| WordPress | BrainPress |
|---|---|
| Five-minute install | `/wp-admin/install.php` creates the tables, the user and the "Hello world!" post |
| Login / logout | `/wp-login.php`, cookie-based session |
| Dashboard | `/wp-admin/` lists posts and pages |
| Create, edit, delete | `/wp-admin/post-new.php`, `/wp-admin/post.php` |
| Posts and pages | pages go into the site menu (`/?page_id=N`) |
| Drafts | only visible to the logged-in admin |
| Comments | `/wp-comments-post.php`, moderation at `/wp-admin/edit-comments.php` |
| `<!--more-->` | cuts the post on the home page and shows "Continue reading" |
| Search and pagination | `/?s=term`, `/?paged=2` |
| Feed | `/feed/` (RSS 2.0) |
| Admin bar | shown on the site when logged in |

## Screenshots

| Install | Login |
|---|---|
| <img src="screenshots/1-install.png" alt="Five-minute install" width="420"> | <img src="screenshots/2-login.png" alt="Login screen" width="420"> |

| Dashboard | Editor |
|---|---|
| <img src="screenshots/4-dashboard.png" alt="Dashboard with the post list" width="420"> | <img src="screenshots/3-editor.png" alt="Post editor" width="420"> |

| Post with comments | Comment moderation |
|---|---|
| <img src="screenshots/6-post.png" alt="Single post with comments" width="420"> | <img src="screenshots/7-comments.png" alt="Comment list in the dashboard" width="420"> |

<p align="center">
  <img src="screenshots/8-mobile.png" alt="Home page on a phone" width="260">
</p>

## How it works

Brainfuck can only read one byte (`,`) and write one byte (`.`). It cannot open a socket or a file.
So the system has three parts:

```
browser ──HTTP──▶ server.py ──stdin──▶ bfi blog.bf
                      ▲   ◀──stdout──      │
                      │                    │ SQL written in the middle of the output
                      └──── SQLite ◀───────┘
```

- **`blog.bf`** — the blog. About 412 thousand commands, using 211 tape cells. It parses the raw
  HTTP request (method, path, query string, headers, body), URL-decodes it, routes it, checks
  the login, generates all the SQL, and renders and escapes the HTML templates.
- **`server.py`** — the I/O bridge, the "operating system". It knows nothing about routes, HTML,
  tables or SQL. It feeds the request to the program's stdin, sends stdout back to the browser
  and runs on SQLite whatever the program asks for:
  - `\x01 sql \x02` executes with no reply;
  - `\x03 sql \x02` executes and returns the rows on stdin (`\x1e col \x1f col \x1f …`, ending in `\x00`).

  The only extra function it exposes to SQL is `pwhash` (PBKDF2), because SQLite has no password hashing.
- **`bfi.c`** — a standard brainfuck interpreter (8-bit cells, EOF = 0), with the usual
  optimisations. Nothing specific to the blog.

### The central trick

The program is a stream transducer: **it never stores request data on the tape**, only flags and
the URL path.

- On the way in, every byte of every parameter becomes two hexadecimal digits inside an
  `INSERT INTO param VALUES(CAST(X'…' AS TEXT), …)`. Parameters and headers live in temporary
  tables and the rest of the SQL refers to them by name.
- On the way out, every byte the database returns goes through a `switch` that escapes `< > & "`
  and is printed right away, interleaved with the literal pieces of the template.

Since client data only ever exists as hexadecimal inside a literal, there is no way to inject
SQL; since everything is escaped on output, there is no XSS (the deliberate exception is the post
body, which accepts HTML from the admin, as WordPress does).

## About "written in brainfuck"

Nobody types 412 thousand commands by hand. `blog.bf` is assembled by `brainpress.py` using
`bfmacro.py`, a ~370-line macro assembler that can only emit the 8 commands: it tracks the
pointer position at assembly time and offers `if`, `switch`, `while`, copy, division and literal
printing. There is no runtime and no library: what runs on each request is the `.bf` file.

`blog.bf` does not depend on `bfi`. A naive interpreter with no optimisations at all produces
the same output byte for byte (the install page costs about 2.9 million steps). To use another
interpreter, it needs 8-bit wrapping cells and must flush its output before every read.

## Known limits

- It is a toy: listen only on `127.0.0.1` (the default). There is no HTTPS, no login rate
  limiting and no comment spam protection.
- CSRF is covered only by `SameSite=Lax` on the cookie and by every change being a `POST`; there
  are no nonces.
- One user, no categories, tags, media uploads or themes.
- Requests of up to 512 KB; one `bfi` process per request (a page takes ~30 ms).
- The URL path is at most 40 characters long; anything longer is a 404.

## Files

| File | What it is |
|---|---|
| `brainpress.py` | the blog's source (routes, SQL, templates); generates `blog.bf` |
| `bfmacro.py` | macro assembler that emits brainfuck |
| `blog.bf` | the blog, in brainfuck |
| `bfi.c` | interpreter |
| `server.py` | socket ↔ brainfuck ↔ SQLite bridge |
| `test_e2e.py` | end-to-end tests |
| `screenshots/` | screenshots |
