// What pluplu's own bignum.cpp gives for the operations of
// src/test/bignum_test.lyr. The two programs print the same lines.
#include "bignum.h"
#include <cstdio>
#include <cstring>

static u64 seed = 0;
static u64 rnd() {
  seed += 0x9e3779b97f4a7c15ull;
  return mix64(seed);
}

static void line2(const char* name, u64 i, u64 v) {
  printf("%s %llu %llu\n", name, (unsigned long long)i, (unsigned long long)v);
}

// n, nz, the limbs and the index behind them
static u64 digest(const BN* a) {
  u64 h = hash2(a->n, a->nz);
  const u64 words = (u64)a->n + a->nz;
  for (u64 i = 0; i < words; i++) h = hash2(h, a->d[i]);
  return h;
}

// ---- the samples

enum { DENSE, SMALL, ONES, POW2, SPARSE, BITS, INDEX };
struct Spec { u32 kind; u64 n; u64 step; };
static const Spec specs[] = {
  {DENSE, 0, 0},     {SMALL, 1, 0},     {SMALL, 2, 0},     {ONES, 1, 0},       {POW2, 64, 0},
  {ONES, 2, 0},      {DENSE, 1, 0},     {DENSE, 2, 0},     {DENSE, 3, 0},      {DENSE, 5, 0},
  {DENSE, 8, 0},     {DENSE, 13, 0},    {DENSE, 27, 0},    {DENSE, 28, 0},     {DENSE, 29, 0},
  {DENSE, 40, 0},    {DENSE, 57, 0},    {DENSE, 70, 0},    {DENSE, 100, 0},    {ONES, 30, 0},
  {POW2, 1343, 0},   {POW2, 711, 0},    {SPARSE, 41, 20},  {BITS, 61, 5},      {BITS, 129, 16},
  {SPARSE, 201, 20}, {SPARSE, 137, 8},  {SMALL, 10, 0},    {SMALL, 3, 0},      {DENSE, 160, 0},
  {INDEX, 24, 0},    {INDEX, 25, 0},    {INDEX, 26, 0},    {SPARSE, 9, 4},     {BITS, 9, 8},
};
static const u32 NS = sizeof(specs) / sizeof(specs[0]);
static const BN* S[64];

static u64 limb(u32 kind, u64 n, u64 step, u64 i) {
  switch (kind) {
    case DENSE: return rnd();
    case ONES: return ~0ull;
    case POW2: return i == n / 64 ? 1ull << (n % 64) : 0;
    case SPARSE: return i % step == 0 ? (rnd() | 1) : 0;
    default: return i % step == 0 ? 1ull << (rnd() & 63) : 0;
  }
}

static const BN* make(Arena& A, u32 kind, u64 n, u64 step) {
  if (kind == SMALL) return bn_from_u64(A, n);
  if (kind == INDEX) return bn_index(A, S[n]);
  const u64 len = kind == POW2 ? n / 64 + 1 : n;
  u64* d = (u64*)xmalloc((len + 1) * 8);
  for (u64 i = 0; i < len; i++) d[i] = limb(kind, n, step, i);
  const BN* r = bn_from_limbs(A, d, len);
  xfree(d);
  return r;
}

static void samples(Arena& A) {
  for (u32 k = 0; k < NS; k++) {
    S[k] = make(A, specs[k].kind, specs[k].n, specs[k].step);
    line2("sample", k, digest(S[k]));
  }
}

// ---- two numbers

static u64 apply(u32 op, Arena& T, const BN* a, const BN* b) {
  switch (op) {
    case 0: return digest(bn_add(T, a, b));
    case 1: return digest(bn_sub(T, a, b));
    case 2: return digest(bn_mul(T, a, b));
    case 3: return digest(bn_div(T, a, b));
    case 4: return digest(bn_mod(T, a, b));
    case 5: {
      const BN* q;
      const BN* r;
      bn_divmod(T, a, b, &q, &r);
      const u64 dq = digest(q);
      const u64 dr = digest(r);
      return hash2(dq, dr);
    }
    case 6: return digest(bn_and(T, a, b));
    case 7: return digest(bn_or(T, a, b));
    case 8: return digest(bn_xor(T, a, b));
    case 9: return (u32)bn_cmp(a, b);
    case 10: return bn_eq(a, b) ? 1 : 0;
    default: return digest(bn_gcd(T, a, b));
  }
}

static void pairs(const char* name, u32 op, u32 count) {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < count; i++) {
    u64 acc = 0;
    for (u32 j = 0; j < count; j++) {
      const u64 d = apply(op, T, S[i], S[j]);
      T.reset();
      acc = hash2(acc, d);
    }
    line2(name, i, acc);
  }
  T.free_all();
}

// ---- one number

static void unary() {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < NS; i++) {
    const BN* a = S[i];
    u64 acc = digest(bn_succ(T, a));
    acc = hash2(acc, a->n ? digest(bn_pred(T, a)) : 0);
    acc = hash2(acc, bn_bits(a));
    acc = hash2(acc, bn_hash(a));
    acc = hash2(acc, bn_fits_u64(a) ? 1 : 0);
    acc = hash2(acc, bn_is_zero(a) ? 1 : 0);
    acc = hash2(acc, bn_low(a));
    acc = hash2(acc, bn_bytes(a));
    acc = hash2(acc, digest(bn_copy(T, a)));
    T.reset();
    line2("unary", i, acc);
  }
  T.free_all();
}

static u64 decimal_of(Arena& T, const BN* a) {
  char* p = bn_to_decimal(a);
  const u64 len = strlen(p);
  u64 acc = hash_bytes((const u8*)p, len, 7);
  acc = hash2(acc, len);
  const BN* back = bn_from_decimal(T, (const u8*)p, len);
  acc = hash2(acc, bn_eq(back, a) ? 1 : 0);
  acc = hash2(acc, digest(back));
  xfree(p);
  return acc;
}

static void decimal() {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < NS; i++) {
    line2("decimal", i, decimal_of(T, S[i]));
    T.reset();
  }
  const BN* x = bn_pow(T, S[17], 5);
  line2("decimal big", 0, decimal_of(T, x));
  T.reset();
  x = bn_pow(T, S[16], 9);
  line2("decimal big", 1, decimal_of(T, x));
  T.free_all();
}

static const u64 dec_lens[] = {0, 1, 5, 19, 20, 37, 38, 39, 57, 100, 1000, 2432, 2433, 2451, 4864, 4865, 10000};

static void from_decimal() {
  Arena T((size_t)1 << 16);
  for (u32 k = 0; k < sizeof(dec_lens) / sizeof(dec_lens[0]); k++) {
    const u64 len = dec_lens[k];
    u8* s = (u8*)xmalloc(len + 1);
    for (u64 i = 0; i < len; i++) s[i] = (u8)('0' + rnd() % 10);
    if (k & 1) for (u64 i = 0; i < len && i < 3; i++) s[i] = '0';
    line2("from decimal", k, digest(bn_from_decimal(T, s, len)));
    xfree(s);
    T.reset();
  }
  T.free_all();
}

static u64 shift_by(u32 kk, u64 bits) {
  switch (kk) {
    case 0: return 0;
    case 1: return 1;
    case 2: return 7;
    case 3: return 63;
    case 4: return 64;
    case 5: return 65;
    case 6: return 127;
    case 7: return 128;
    case 8: return 200;
    case 9: return 1000;
    case 10: return bits ? bits - 1 : 0;
    case 11: return bits;
    default: return bits + 1;
  }
}

static void shifts() {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < NS; i++) {
    const BN* a = S[i];
    const u64 bits = bn_bits(a);
    u64 acc = 0;
    for (u32 kk = 0; kk < 13; kk++) {
      const u64 k = shift_by(kk, bits);
      acc = hash2(acc, digest(bn_shl(T, a, k)));
      acc = hash2(acc, digest(bn_shr(T, a, k)));
      T.reset();
    }
    line2("shift", i, acc);
  }
  T.free_all();
}

static const u64 exps[] = {0, 1, 2, 3, 5, 13, 64};

static void powers() {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < 13; i++) {
    u64 acc = 0;
    for (u32 k = 0; k < sizeof(exps) / sizeof(exps[0]); k++) {
      acc = hash2(acc, digest(bn_pow(T, S[i], exps[k])));
      T.reset();
    }
    line2("pow", i, acc);
  }
  line2("pow", 100, digest(bn_pow(T, S[2], 1000)));
  line2("pow", 101, digest(bn_pow(T, S[1], 1ull << 40)));
  T.free_all();
}

static const u32 masks[] = {24, 30, 25, 31, 26, 15, 19};
static const u64 mask_shifts[] = {0, 5, 64, 70, 1000};

static void shr_and() {
  Arena T((size_t)1 << 16);
  for (u32 i = 0; i < NS; i++) {
    u64 acc = 0;
    for (u32 mi = 0; mi < sizeof(masks) / sizeof(masks[0]); mi++) {
      for (u32 ki = 0; ki < sizeof(mask_shifts) / sizeof(mask_shifts[0]); ki++) {
        const BN* r = bn_shr_and(T, S[i], mask_shifts[ki], S[masks[mi]]);
        acc = hash2(acc, digest(r));
        acc = hash2(acc, digest(bn_mul(T, r, S[10])));
        T.reset();
      }
    }
    line2("shr_and", i, acc);
  }
  T.free_all();
}

static void bytes_le() {
  Arena T((size_t)1 << 16);
  u64 acc = 0;
  for (u64 len = 0; len <= 41; len++) {
    u8* s = (u8*)xmalloc(len + 8);
    for (u64 i = 0; i < len; i++) s[i] = (u8)(rnd() & 0xff);
    if (len % 5 == 0 && len >= 2) { s[len - 1] = 0; s[len - 2] = 0; }
    acc = hash2(acc, digest(bn_from_bytes_le(T, s, len)));
    xfree(s);
    T.reset();
  }
  line2("bytes_le", 0, acc);
  u64 d[4];
  d[0] = rnd();
  d[1] = rnd();
  d[2] = 0;
  d[3] = 0;
  line2("limbs", 0, digest(bn_from_limbs(T, d, 4)));
  d[0] = 0;
  d[1] = 0;
  line2("limbs", 1, digest(bn_from_limbs(T, d, 3)));
  line2("limbs", 2, digest(bn_from_limbs(T, d, 0)));
  T.free_all();
}

int main() {
  Arena A((size_t)1 << 20);
  samples(A);
  pairs("add", 0, NS);
  pairs("sub", 1, NS);
  pairs("mul", 2, NS);
  pairs("div", 3, NS);
  pairs("mod", 4, NS);
  pairs("divmod", 5, NS);
  pairs("and", 6, NS);
  pairs("or", 7, NS);
  pairs("xor", 8, NS);
  pairs("cmp", 9, NS);
  pairs("eq", 10, NS);
  pairs("gcd", 11, 24);
  unary();
  decimal();
  from_decimal();
  shifts();
  powers();
  shr_and();
  bytes_le();
  return 0;
}
