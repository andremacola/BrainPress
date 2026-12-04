# BrainPress

Um blog estilo WordPress cuja lógica inteira roda em **brainfuck**, com **SQLite** como banco.

<p align="center">
  <img src="screenshots/5-home.png" alt="Página inicial do BrainPress" width="720">
</p>

```
make          # compila o interpretador (bfi) e monta o blog.bf
make run      # http://127.0.0.1:8080/  -> cai na "instalação de cinco minutos"
make test     # 66 verificações de ponta a ponta
```

Precisa de `gcc` e `python3` (só biblioteca padrão).

## O que ele faz

| WordPress | BrainPress |
|---|---|
| Instalação de 5 minutos | `/wp-admin/install.php` cria as tabelas, o usuário e o post "Olá, mundo!" |
| Login / logout | `/wp-login.php`, sessão por cookie |
| Painel | `/wp-admin/` lista posts e páginas |
| Criar, editar, excluir | `/wp-admin/post-new.php`, `/wp-admin/post.php` |
| Posts e páginas | páginas entram no menu do site (`/?page_id=N`) |
| Rascunhos | só o admin logado enxerga |
| Comentários | `/wp-comments-post.php`, moderação em `/wp-admin/edit-comments.php` |
| `<!--more-->` | corta o post na home e mostra "Continuar lendo" |
| Busca e paginação | `/?s=termo`, `/?paged=2` |
| Feed | `/feed/` (RSS 2.0) |
| Barra de admin | aparece no site quando logado |

## Capturas de tela

| Instalação | Login |
|---|---|
| <img src="screenshots/1-instalacao.png" alt="Instalação de cinco minutos" width="420"> | <img src="screenshots/2-login.png" alt="Tela de login" width="420"> |

| Painel | Editor |
|---|---|
| <img src="screenshots/4-painel.png" alt="Painel com a lista de posts" width="420"> | <img src="screenshots/3-editor.png" alt="Editor de posts" width="420"> |

| Post com comentários | Moderação de comentários |
|---|---|
| <img src="screenshots/6-post.png" alt="Post individual com comentários" width="420"> | <img src="screenshots/7-comentarios.png" alt="Lista de comentários no painel" width="420"> |

<p align="center">
  <img src="screenshots/8-mobile.png" alt="Página inicial no celular" width="260">
</p>

## Como funciona

Brainfuck só sabe ler um byte (`,`) e escrever um byte (`.`). Não abre socket nem arquivo.
Então o sistema tem três peças:

```
navegador ──HTTP──▶ server.py ──stdin──▶ bfi blog.bf
                        ▲   ◀──stdout──      │
                        │                    │ SQL escrito no meio da saída
                        └──── SQLite ◀───────┘
```

- **`blog.bf`** — o blog. Cerca de 418 mil comandos, usa 211 células da fita. Faz o parse da
  requisição HTTP crua (método, path, query string, cabeçalhos, corpo), o url-decode, o
  roteamento, a checagem de login, a geração de todo o SQL, os templates HTML e o escape.
- **`server.py`** — a ponte de E/S, o "sistema operacional". Não conhece rotas, HTML, tabelas
  nem SQL. Entrega a requisição no stdin do programa, devolve o stdout ao navegador e executa
  no SQLite o que o programa pedir:
  - `\x01 sql \x02` executa sem resposta;
  - `\x03 sql \x02` executa e devolve as linhas no stdin (`\x1e col \x1f col \x1f …`, terminando em `\x00`).

  A única função extra que ela expõe ao SQL é `pwhash` (PBKDF2), porque o SQLite não tem hash de senha.
- **`bfi.c`** — interpretador de brainfuck padrão (células de 8 bits, EOF = 0), com as
  otimizações de sempre. Nada específico do blog.

### O truque central

O programa é um transdutor de fluxo: **nunca guarda dados da requisição na fita**, só flags e o
path da URL.

- Na entrada, cada byte de cada parâmetro vira dois dígitos hexadecimais dentro de um
  `INSERT INTO param VALUES(CAST(X'…' AS TEXT), …)`. Os parâmetros e cabeçalhos ficam em tabelas
  temporárias e o resto do SQL os referencia por nome.
- Na saída, cada byte que o banco devolve passa por um `switch` que escapa `< > & "` e é
  impresso na hora, intercalado com os pedaços literais do template.

Como o dado do cliente só existe em hexadecimal dentro de um literal, não há como injetar SQL;
como tudo sai escapado, não há XSS (a exceção deliberada é o corpo do post, que aceita HTML do
admin, como no WordPress).

## Sobre "escrito em brainfuck"

Ninguém digita 418 mil comandos à mão. `blog.bf` é montado por `brainpress.py` usando
`bfmacro.py`, um macro-montador de ~370 linhas que só sabe emitir os 8 comandos: ele rastreia
a posição do ponteiro em tempo de montagem e oferece `if`, `switch`, `while`, cópia, divisão e
impressão de literais. Não há runtime nem biblioteca: o que roda a cada requisição é o `.bf`.

O `blog.bf` não depende do `bfi`. Um interpretador ingênuo, sem otimização nenhuma, produz a
mesma saída byte a byte (a home de instalação custa uns 2,9 milhões de passos). Para usar outro
interpretador, ele precisa ter células de 8 bits com wrap-around e descarregar a saída antes de
cada leitura.

## Limites conhecidos

- É um brinquedo: escute só em `127.0.0.1` (o padrão). Não há HTTPS, limite de tentativas de
  login nem proteção contra spam nos comentários.
- CSRF é coberto só por `SameSite=Lax` no cookie e por toda alteração ser `POST`; não há nonces.
- Um usuário, sem categorias, tags, upload de mídia ou temas.
- Requisições de até 512 KB; um processo `bfi` por requisição (uma página leva ~30 ms).
- O path da URL tem no máximo 40 caracteres; acima disso é 404.

## Arquivos

| Arquivo | O que é |
|---|---|
| `brainpress.py` | fonte do blog (rotas, SQL, templates); gera `blog.bf` |
| `bfmacro.py` | macro-montador que emite brainfuck |
| `blog.bf` | o blog, em brainfuck |
| `bfi.c` | interpretador |
| `server.py` | ponte socket ↔ brainfuck ↔ SQLite |
| `test_e2e.py` | testes de ponta a ponta |
| `screenshots/` | capturas de tela |
