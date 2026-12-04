/*
 * bfi — interpretador de brainfuck padrão.
 *
 *   - células de 8 bits com wrap-around, fita de 65536 células
 *   - ',' em EOF grava 0
 *   - a saída é descarregada antes de cada ',' (necessário para E/S interativa)
 *
 * Nada aqui é específico do blog: são só os 8 comandos. As únicas
 * "espertezas" são otimizações clássicas que não mudam a semântica:
 * agrupar sequências de + - < >, trocar [-] por "zera célula" e trocar
 * laços de cópia/multiplicação (ex.: [->+>++<<]) por aritmética direta.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { ADD, MOVE, IN, OUT, JZ, JNZ, SET0, MUL };

typedef struct {
    uint8_t op;
    int32_t a, b;
} Ins;

static uint8_t tape[65536];

static void die(const char *msg) {
    fprintf(stderr, "bfi: %s\n", msg);
    exit(2);
}

int main(int argc, char **argv) {
    if (argc != 2) die("uso: bfi programa.bf");
    FILE *f = fopen(argv[1], "rb");
    if (!f) die("não consegui abrir o programa");
    fseek(f, 0, SEEK_END);
    long len = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *src = malloc(len + 1);
    if (!src || fread(src, 1, len, f) != (size_t)len) die("erro de leitura");
    fclose(f);

    Ins *ins = malloc(sizeof(Ins) * (len + 1));
    int32_t *stack = malloc(sizeof(int32_t) * (len + 1));
    if (!ins || !stack) die("sem memória");
    int32_t n = 0, sp = 0;

    for (long i = 0; i < len; i++) {
        char c = src[i];
        switch (c) {
        case '+':
        case '-':
            if (n && ins[n - 1].op == ADD) ins[n - 1].a += (c == '+') ? 1 : -1;
            else ins[n++] = (Ins){ADD, (c == '+') ? 1 : -1, 0};
            break;
        case '>':
        case '<':
            if (n && ins[n - 1].op == MOVE) ins[n - 1].a += (c == '>') ? 1 : -1;
            else ins[n++] = (Ins){MOVE, (c == '>') ? 1 : -1, 0};
            break;
        case '.': ins[n++] = (Ins){OUT, 0, 0}; break;
        case ',': ins[n++] = (Ins){IN, 0, 0}; break;
        case '[':
            stack[sp++] = n;
            ins[n++] = (Ins){JZ, 0, 0};
            break;
        case ']': {
            if (!sp) die("']' sem '[' correspondente");
            int32_t j = stack[--sp];
            /* laço só com + - < >, que volta ao ponto de partida e
             * decrementa a célula de controle em 1 => multiplicação */
            enum { MAXOFF = 32 };
            int32_t offs[MAXOFF], deltas[MAXOFF], noff = 0, off = 0, ok = 1;
            for (int32_t k = j + 1; k < n && ok; k++) {
                if (ins[k].op == MOVE) off += ins[k].a;
                else if (ins[k].op == ADD) {
                    int32_t m = 0;
                    while (m < noff && offs[m] != off) m++;
                    if (m == noff) {
                        if (noff == MAXOFF) { ok = 0; break; }
                        offs[noff] = off; deltas[noff] = 0; noff++;
                    }
                    deltas[m] += ins[k].a;
                } else ok = 0;
            }
            int32_t d0 = 0;
            for (int32_t m = 0; m < noff; m++) if (offs[m] == 0) d0 = deltas[m];
            if (ok && off == 0 && (uint8_t)d0 == 255) {
                n = j;
                for (int32_t m = 0; m < noff; m++)
                    if (offs[m] != 0 && (uint8_t)deltas[m] != 0)
                        ins[n++] = (Ins){MUL, offs[m], deltas[m]};
                ins[n++] = (Ins){SET0, 0, 0};
            } else {
                ins[j].a = n;
                ins[n++] = (Ins){JNZ, j, 0};
            }
            break;
        }
        default: break; /* qualquer outro caractere é comentário */
        }
    }
    if (sp) die("'[' sem ']' correspondente");
    free(src);
    free(stack);

    uint16_t p = 0;
    for (int32_t pc = 0; pc < n; pc++) {
        const Ins *x = &ins[pc];
        switch (x->op) {
        case ADD: tape[p] += (uint8_t)x->a; break;
        case MOVE: p += (uint16_t)x->a; break;
        case OUT: putchar(tape[p]); break;
        case IN: {
            fflush(stdout);
            int c = getchar();
            tape[p] = (c == EOF) ? 0 : (uint8_t)c;
            break;
        }
        case JZ: if (!tape[p]) pc = x->a; break;
        case JNZ: if (tape[p]) pc = x->a; break;
        case SET0: tape[p] = 0; break;
        case MUL: tape[(uint16_t)(p + x->a)] += (uint8_t)(tape[p] * x->b); break;
        }
    }
    fflush(stdout);
    return 0;
}
