"""bfmacro — a tiny macro assembler that emits brainfuck.

There is no "runtime": each method below only appends the 8 brainfuck commands
to a list. The data pointer is tracked at assembly time (every emitted loop is
balanced), so `to(cell)` knows how many < or > it has to write.

Tape map:

    [ variables ][ divmod x6 ][ output x5 ][ temporaries ][ triples ][ path ]

  - variables:   named cells (flags, the current byte, etc.)
  - divmod:      6 cells used by the classic division algorithm
  - output:      cells used to print literal text
  - temporaries: scratch space for ifs and copies
  - triples:     (t, f, z) groups used by `switch`
  - path:        the URL path, 1 character every 3 cells (x, f, z)
"""
import heapq
import re
from contextlib import contextmanager

# n d 0 0 0 0  ->  0 d-n%d n%d n/d 0 0     (d >= 2)
DIVMOD = '[->-[>+>>]>[+[-<+>]>+>>]<<<<<]'


class Switch:
    """switch(var) with constant cases.

    Uses three neighbouring cells (t, f, z). `t` receives a copy of var and
    is decremented down to each constant in turn; the "t == 0" test is the
    non-destructive idiom   f+ t[>-]>[< body >->]<<   which copies nothing.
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

    # ---- allocation -----------------------------------------------------
    def var(self, name):
        assert self._nv < self._vmax, 'out of variable cells'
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

    # ---- primitives -----------------------------------------------------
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
        """dst += src (src is preserved)"""
        t = self.tmp()
        self.move(src, dst, t)
        self.move(t, src)
        self.free(t)

    # ---- control flow ---------------------------------------------------
    @contextmanager
    def if_(self, c):
        """if (c != 0) — does not destroy c; the body may change c."""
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
        """Usage:  for yes in b.ifelse(c):  if yes: ...  else: ..."""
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

    # ---- literal text ---------------------------------------------------
    def out(self, data):
        """Print literal bytes.

        Uses 5 cells and, for each byte, greedily picks the cheapest one
        (pointer distance + value difference). All output cells are 0 on
        entry and on exit, so this can be used inside any loop or branch.
        """
        if isinstance(data, str):
            data = data.encode('utf-8')
        if not data:
            return
        o = self.O
        vals = [0] * len(o)
        if len(data) >= 24:
            # seed 32/64/96/112 with a multiplication loop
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

    # ---- arithmetic: hexadecimal ----------------------------------------
    def _divmod(self, d):
        """D0 = n (set by the caller). Result: D2 = n % d, D3 = n / d."""
        D = self.D
        self.inc(D + 1, d)
        self.to(D)
        self.emit(DIVMOD)
        self.clear(D + 1)

    def _nib(self, x):
        """Consume x (0..15) and print its hexadecimal digit."""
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
        """Print the byte in c as two hexadecimal digits."""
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
        """c holds a '0'-'9', 'a'-'f' or 'A'-'F' character (from a %XX).

        Prints the normalised hexadecimal digit. Any other byte becomes
        *some* valid digit — it never escapes the SQL X'..' literal.
        """
        D = self.D
        q, r = self.tmp(), self.tmp()
        self.copy(c, D)
        self._divmod(16)
        self.move(D + 3, q)   # high nibble: 3 = digit, 4/6 = letter
        self.move(D + 2, r)   # low nibble
        with self.switch(q) as sw:
            with sw.case(4, 6):
                self.inc(r, 9)
        self.clear(q)
        self.move(r, D)
        self._divmod(16)      # mod 16, for invalid input
        self.clear(D + 3)
        self.move(D + 2, r)
        self._nib(r)
        self.free(r)
        self.free(q)

    # ---- output ---------------------------------------------------------
    def source(self, width=100, header=''):
        s = ''.join(self.code)
        # peephole: cancel opposite pairs
        pat = re.compile(r'<>|><|\+-|-\+')
        while True:
            s2 = pat.sub('', s)
            if s2 == s:
                break
            s = s2
        assert not set(header) & set('+-<>[].,'), 'header contains BF commands'
        lines = [s[i:i + width] for i in range(0, len(s), width)]
        return header + '\n'.join(lines) + '\n'


def tpl(template):
    """'a{}b{!}c' -> ([b'a', b'b', b'c'], {1})   ({!} = unescaped column)"""
    parts = re.split(r'(\{\}|\{!\})', template)
    pieces = [parts[0].encode('utf-8')]
    raw = set()
    for j in range(1, len(parts), 2):
        if parts[j] == '{!}':
            raw.add(len(pieces) - 1)
        pieces.append(parts[j + 1].encode('utf-8'))
    return pieces, raw
