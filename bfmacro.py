"""bfmacro — um macro-montador minúsculo que emite brainfuck.

Não existe "runtime": cada método abaixo apenas escreve os 8 comandos de
brainfuck em uma lista. O ponteiro de dados é rastreado em tempo de montagem
(todo laço emitido é balanceado), então `to(celula)` sabe quantos < ou >
precisa escrever.

Mapa da fita:

    [ variáveis ][ divmod x6 ][ saída x5 ][ temporários ][ triplas ][ caminho ]

  - variáveis:   células nomeadas (flags, o byte atual, etc.)
  - divmod:      6 células usadas pelo algoritmo clássico de divisão
  - saída:       células usadas para imprimir texto literal
  - temporários: rascunho para if/cópias
  - triplas:     grupos (t, f, z) usados pelo `switch`
  - caminho:     o path da URL, 1 caractere a cada 3 células (x, f, z)
"""
import heapq
import re
from contextlib import contextmanager

# n d 0 0 0 0  ->  0 d-n%d n%d n/d 0 0     (d >= 2)
DIVMOD = '[->-[>+>>]>[+[-<+>]>+>>]<<<<<]'


class Switch:
    """switch(var) com casos constantes.

    Usa três células vizinhas (t, f, z). `t` recebe uma cópia de var e vai
    sendo decrementada até cada constante; o teste "t == 0" é o idioma
    não-destrutivo   f+ t[>-]>[< corpo >->]<<   que não precisa copiar nada.
    """

    def __init__(self, b, var):
        self.b = b
        self.t = b._tri()
        self.nomatch = b.tmp()
        b.copy(var, self.t)
        b.inc(self.nomatch, 1)
        self.prev = 0

    def _open(self, k):
        b = self.b
        b.inc(self.t, self.prev - k)
        self.prev = k
        b.inc(self.t + 1, 1)
        b.to(self.t)
        b.emit('[>-]>[<')

    def _close(self):
        b = self.b
        b.to(self.t)
        b.emit('>->]<<')

    @contextmanager
    def case(self, *consts):
        b = self.b
        if len(consts) == 1:
            self._open(consts[0])
            b.clear(self.nomatch)
            yield
            self._close()
        else:
            m = b.tmp()
            for k in consts:
                self._open(k)
                b.inc(m, 1)
                self._close()
            b.to(m)
            b.emit('[')
            b.clear(self.nomatch)
            yield
            b.to(m)
            b.emit('[-]]')
            b.free(m)

    @contextmanager
    def default(self):
        b = self.b
        b.to(self.nomatch)
        b.emit('[-')
        yield
        b.to(self.nomatch)
        b.emit(']')

    def close(self):
        b = self.b
        b.clear(self.t)
        b.clear(self.nomatch)
        b.free(self.nomatch)
        b._untri(self.t)


class BF:
    def __init__(self, nvar=32, ntmp=24, ntri=8, plen=40):
        self.code = []
        self.ptr = 0
        self.names = {}
        a = 0
        self._vbase, self._vmax, self._nv = a, nvar, 0
        a += nvar
        self.D = a
        a += 6
        self.O = list(range(a, a + 5))
        a += 5
        self._tfree = list(range(a, a + ntmp))
        a += ntmp
        self._trifree = [a + 3 * i for i in range(ntri)]
        a += 3 * ntri
        self.P = [a + 3 * i for i in range(plen)]
        a += 3 * plen
        self.cells = a

    # ---- alocação -------------------------------------------------------
    def var(self, name):
        assert self._nv < self._vmax, 'sem espaço para variáveis'
        c = self._vbase + self._nv
        self._nv += 1
        self.names[name] = c
        return c

    def tmp(self):
        return heapq.heappop(self._tfree)

    def free(self, c):
        heapq.heappush(self._tfree, c)

    def _tri(self):
        return heapq.heappop(self._trifree)

    def _untri(self, c):
        heapq.heappush(self._trifree, c)

    # ---- primitivas -----------------------------------------------------
    def emit(self, s):
        self.code.append(s)

    def to(self, c):
        d = c - self.ptr
        if d:
            self.emit('>' * d if d > 0 else '<' * -d)
        self.ptr = c

    def inc(self, c, n=1):
        n %= 256
        if n:
            self.to(c)
            self.emit('+' * n if n <= 128 else '-' * (256 - n))

    def clear(self, c):
        self.to(c)
        self.emit('[-]')

    def set(self, c, n):
        self.clear(c)
        self.inc(c, n)

    def read(self, c):
        self.to(c)
        self.emit(',')

    def write(self, c):
        self.to(c)
        self.emit('.')

    @contextmanager
    def while_(self, c):
        self.to(c)
        self.emit('[')
        yield
        self.to(c)
        self.emit(']')

    def move(self, src, *dsts):
        """dsts += src; src = 0"""
        with self.while_(src):
            self.emit('-')
            for d in dsts:
                self.inc(d, 1)

    def copy(self, src, dst):
        """dst += src (preserva src)"""
        t = self.tmp()
        self.move(src, dst, t)
        self.move(t, src)
        self.free(t)

    # ---- controle de fluxo ---------------------------------------------
    @contextmanager
    def if_(self, c):
        """if (c != 0) — não destrói c; o corpo pode alterar c."""
        t = self.tmp()
        self.copy(c, t)
        self.to(t)
        self.emit('[')
        yield
        self.to(t)
        self.emit('[-]]')
        self.free(t)

    @contextmanager
    def ifnot(self, c):
        t = self.tmp()
        u = self.tmp()
        self.inc(t, 1)
        self.copy(c, u)
        self.to(u)
        self.emit('[')
        self.inc(t, -1)
        self.to(u)
        self.emit('[-]]')
        self.free(u)
        self.to(t)
        self.emit('[-')
        yield
        self.to(t)
        self.emit(']')
        self.free(t)

    def ifelse(self, c):
        """Uso:  for sim in b.ifelse(c):  if sim: ...  else: ..."""
        t = self.tmp()
        e = self.tmp()
        self.copy(c, t)
        self.inc(e, 1)
        self.to(t)
        self.emit('[')
        self.inc(e, -1)
        yield True
        self.to(t)
        self.emit('[-]]')
        self.to(e)
        self.emit('[-')
        yield False
        self.to(e)
        self.emit(']')
        self.free(e)
        self.free(t)

    @contextmanager
    def switch(self, var):
        sw = Switch(self, var)
        yield sw
        sw.close()

    # ---- texto literal --------------------------------------------------
    def out(self, data):
        """Imprime bytes literais.

        Usa 5 células e, para cada byte, escolhe gulosamente a célula mais
        barata (distância do ponteiro + diferença de valor). Todas as células
        de saída valem 0 na entrada e na saída, então isso pode ser usado
        dentro de qualquer laço ou ramo.
        """
        if isinstance(data, str):
            data = data.encode('utf-8')
        if not data:
            return
        o = self.O
        vals = [0] * len(o)
        if len(data) >= 24:
            # semeia 32/64/96/112 com um laço de multiplicação
            self.inc(o[0], 16)
            self.to(o[0])
            self.emit('[')
            for i, k in ((1, 2), (2, 4), (3, 6), (4, 7)):
                self.inc(o[i], k)
            self.to(o[0])
            self.emit('-]')
            vals = [0, 32, 64, 96, 112]
        for byte in data:
            best = None
            for i, c in enumerate(o):
                d = (byte - vals[i]) % 256
                cost = abs(self.ptr - c) + min(d, 256 - d)
                if best is None or cost < best[0]:
                    best = (cost, i)
            i = best[1]
            self.inc(o[i], byte - vals[i])
            self.to(o[i])
            self.emit('.')
            vals[i] = byte
        for i, c in enumerate(o):
            if vals[i]:
                self.clear(c)

    # ---- aritmética: hexadecimal ---------------------------------------
    def _divmod(self, d):
        """D0 = n (posto por quem chama). Resultado: D2 = n % d, D3 = n / d."""
        D = self.D
        self.inc(D + 1, d)
        self.to(D)
        self.emit(DIVMOD)
        self.clear(D + 1)

    def _nib(self, x):
        """Consome x (0..15) e imprime o dígito hexadecimal."""
        D = self.D
        self.move(x, D)
        self._divmod(10)
        self.inc(D + 2, 48)
        self.to(D + 3)
        self.emit('[')
        self.inc(D + 2, 17)
        self.to(D + 3)
        self.emit('[-]]')
        self.write(D + 2)
        self.clear(D + 2)

    def emit_hex(self, c):
        """Imprime o byte em c como dois dígitos hexadecimais."""
        D = self.D
        q, r = self.tmp(), self.tmp()
        self.copy(c, D)
        self._divmod(16)
        self.move(D + 3, q)
        self.move(D + 2, r)
        self._nib(q)
        self._nib(r)
        self.free(r)
        self.free(q)

    def emit_nib_of_hexchar(self, c):
        """c contém um caractere '0'-'9', 'a'-'f' ou 'A'-'F' (de um %XX).

        Imprime o dígito hexadecimal normalizado. Qualquer outro byte vira
        *algum* dígito válido — nunca escapa do literal X'..' do SQL.
        """
        D = self.D
        q, r = self.tmp(), self.tmp()
        self.copy(c, D)
        self._divmod(16)
        self.move(D + 3, q)   # nibble alto: 3 = dígito, 4/6 = letra
        self.move(D + 2, r)   # nibble baixo
        with self.switch(q) as sw:
            with sw.case(4, 6):
                self.inc(r, 9)
        self.clear(q)
        self.move(r, D)
        self._divmod(16)      # mod 16, para entradas inválidas
        self.clear(D + 3)
        self.move(D + 2, r)
        self._nib(r)
        self.free(r)
        self.free(q)

    # ---- saída ----------------------------------------------------------
    def source(self, width=100, header=''):
        s = ''.join(self.code)
        # peephole: cancela pares opostos
        pat = re.compile(r'<>|><|\+-|-\+')
        while True:
            s2 = pat.sub('', s)
            if s2 == s:
                break
            s = s2
        assert not set(header) & set('+-<>[].,'), 'cabeçalho contém comandos BF'
        lines = [s[i:i + width] for i in range(0, len(s), width)]
        return header + '\n'.join(lines) + '\n'


def tpl(template):
    """'a{}b{!}c' -> ([b'a', b'b', b'c'], {1})   ({!} = coluna sem escape)"""
    parts = re.split(r'(\{\}|\{!\})', template)
    pieces = [parts[0].encode('utf-8')]
    raw = set()
    for j in range(1, len(parts), 2):
        if parts[j] == '{!}':
            raw.add(len(pieces) - 1)
        pieces.append(parts[j + 1].encode('utf-8'))
    return pieces, raw
