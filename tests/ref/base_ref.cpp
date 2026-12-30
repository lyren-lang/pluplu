// What pluplu's own base.h and base.cpp give for the operations of
// src/test/base_test.lyr. The two programs print the same lines.
#include "base.h"
#include <cstdio>

static void line(const char* name, u64 v) { printf("%s %llu\n", name, (unsigned long long)v); }

static void hashes() {
  u64 x = 0;
  for (u64 i = 0; i < 1000; i++) x ^= mix64(i * 0x100000001b3ull + x);
  line("mix64", x);
  line("hash2", hash2(1, 2));
  line("hash3", hash3(0xdeadbeef, 0x1234567812345678ull, 7));
  u8* buf = (u8*)xmalloc(300);
  for (u32 i = 0; i < 300; i++) buf[i] = (u8)(i * 37 + 11);
  line("load64", load64(buf + 3));
  line("load32", load32(buf + 5));
  u64 acc = 0;
  for (size_t n = 0; n <= 300; n++) acc = hash2(acc, hash_bytes(buf, n, n * 3));
  line("hash_bytes", acc);
  xfree(buf);
}

static void genmap() {
  GenMap g;
  for (u32 i = 1; i <= 20000; i++) g.put(mix64(i), i * 3);
  line("genmap count", g.count);
  line("genmap mask", g.mask);
  u64 sum = 0;
  for (u32 i = 1; i <= 20000; i++) {
    u32* p = g.find(mix64(i));
    sum += p ? *p : 1000000;
  }
  line("genmap sum", sum);
  u64 miss = 0;
  for (u32 i = 20001; i <= 21000; i++) miss += g.has(mix64(i)) ? 1 : 0;
  line("genmap miss", miss);
  bool f;
  u32* s = g.slot(mix64(5), &f);
  line("genmap slot found", f);
  line("genmap slot v", *s);
  s = g.slot(12345, &f);
  *s = 9;
  line("genmap slot new", f);
  line("genmap count 2", g.count);
  g.clear();
  line("genmap cleared", g.count);
  line("genmap has after clear", g.has(mix64(5)));
  line("genmap gen", g.gen);
  g.put(77, 1);
  line("genmap find", *g.find(77));
  line("genmap count 3", g.count);
}

static void idtable() {
  IdTable t;
  t.clear();
  auto h = [](u32 id) { return mix64((u64)id * 7 + 1); };
  u64 dup = 0;
  for (u32 round = 0; round < 2; round++) {
    for (u32 id = 0; id < 50000; id++) {
      u32 where;
      u32 got = t.find(h(id), [&](u32 v) { return v == id; }, &where);
      if (got != NONE) { dup++; continue; }
      t.add(where, id, h);
    }
  }
  line("idtable count", t.count);
  line("idtable mask", t.mask);
  line("idtable dup", dup);
  t.clear();
  line("idtable cleared", t.count);
  line("idtable gen", t.gen);
  line("idtable mask 2", t.mask);
}

static void arena() {
  Arena a(4096);
  u8* p1 = (u8*)a.alloc(10);
  u8* p2 = (u8*)a.alloc(1);
  line("arena step", (u64)(p2 - p1));
  line("arena total", a.total);
  Arena::Mark mk = a.mark();
  u64 sum = 0;
  for (u32 i = 0; i < 100; i++) {
    u8* p = (u8*)a.alloc(1000);
    memset(p, (int)i, 1000);
    sum += p[999];
  }
  line("arena sum", sum);
  line("arena total 2", a.total);
  u8* big = (u8*)a.alloc(100000);
  big[99999] = 1;
  line("arena total 3", a.total);
  a.release_to(mk);
  line("arena released", a.total);
  u8* p3 = (u8*)a.alloc(8);
  line("arena after release", (u64)(p3 - p2));
  a.reset();
  line("arena reset", a.total);
  u8* q = (u8*)a.alloc(100000);
  q[0] = 1;
  line("arena reuse", a.total);
  a.free_all();
  line("arena freed", a.total);
  line("arena cur", (u64)a.cur);
}

struct P { u32 a; u32 b; u64 c; };

static void vec() {
  Vec<u32> v;
  for (u32 i = 0; i < 100000; i++) v.push(i * 2654435761u);
  line("vec n", v.n);
  line("vec cap", v.cap);
  u64 s = 0;
  for (u32 i = 0; i < v.n; i++) s += v[i];
  line("vec sum", s);
  line("vec back", v.back());
  line("vec pop", v.pop());
  line("vec n 2", v.n);
  v.resize_zero(100010);
  line("vec zero", v[100005]);
  line("vec cap 2", v.cap);
  Vec<u64> w;
  w.push(1);
  w.push(0x1122334455667788ull);
  u64 more[3] = {5, 6, 7};
  w.append(more, 3);
  line("vec64 n", w.n);
  line("vec64 1", w[1]);
  line("vec64 4", w[4]);
  line("vec64 pop", w.pop());
  line("vec64 back", w.back());
  Vec<P> ps;
  for (u32 i = 0; i < 100; i++) ps.push(P{i, i * i, (u64)i << 40});
  line("vecP n", ps.n);
  line("vecP cap", ps.cap);
  line("vecP 99 b", ps[99].b);
  line("vecP 50 c", ps[50].c);
  v.release();
  line("vec released", v.cap);
  v.reserve(3);
  line("vec reserve", v.cap);
  line("vec empty", v.empty());
  Vec<u8> b;
  for (u32 i = 0; i < 1000; i++) b.push((u8)i);
  line("vec8 999", b[999]);
  line("vec8 cap", b.cap);
  b.clear();
  line("vec8 clear", b.n);
}

static void pages() {
  const size_t gib = (size_t)1 << 30;
  u8* r = (u8*)reserve_pages(gib, false);
  line("pages aligned", (u64)r & 4095);
  r[0] = 1;
  r[gib - 1] = 2;
  r[5000] = 3;
  line("pages read", (u64)r[12345] + r[0] + r[gib - 1] + r[5000]);
  renew_pages(r + 100, gib - 100);
  line("pages renewed", (u64)r[0] + r[gib - 1] + r[5000]);
  release_pages(r, gib);
  release_pages(nullptr, 0);
  u8* z = (u8*)reserve_pages(0, false);
  line("pages none", z[0]);
  release_pages(z, 0);
}

static void map64_test() {
  Map64 t;
  line("map default", t.get(9, 77));
  t.put(1, 2);
  line("map auto mask", t.mask);
  t.init(1);
  line("map min mask", t.mask);
  u64 h = 0;
  for (u32 i = 1; i <= 4096; i++) {
    u64 k = (u64)i << 32 | i;
    bool found;
    u32* p = t.slot(k, &found);
    h = hash2(h, found);
    *p = i * 17;
    t.put(k, i * 19);
    h = hash2(h, t.mask);
  }
  for (u32 i = 1; i <= 4096; i++) {
    u64 k = (u64)i << 32 | i;
    h = hash2(h, t.get(k));
    h = hash2(h, t.get(k + 1));
    bool found;
    t.slot(k, &found);
    h = hash2(h, found);
  }
  line("map count", t.count);
  line("map lookups", h);
  line("map slots", hash_bytes(reinterpret_cast<const u8*>(t.t), (t.mask + 1) * sizeof(Map64::Slot), 0));
  t.clear();
  line("map cleared", t.get(0x100000001ull, 123));
  line("map empty", t.count);
}

static void pool_test() {
  expect_large_file();
  const size_t least = 1 << 18;
  u8* p = (u8*)xmalloc(least);
  p[0] = 37;
  p[15] = 99;
  u8* q = (u8*)xrealloc(p, 16, least + 1);
  line("pool grow", q[0] + q[15]);
  u8* r = (u8*)xmalloc(least);
  line("pool reused", r == p);
  expect_large_file();
  u8* s = (u8*)xrealloc(q, 16, 8);
  line("pool shrink", s[0]);
  xfree(r);
  xfree(s);
  u64 h = 0;
  for (u32 i = 0; i < 25; i++) {
    size_t n = ((size_t)65536 * (4 + i % 4)) << (i / 4);
    u8* a = (u8*)xmalloc(n);
    a[n-1] = (u8)i;
    h = hash2(hash2(h, n), a[n-1]);
    xfree(a);
    u8* b = (u8*)xmalloc(i ? n-1 : n);
    h = hash2(h, a == b);
    xfree(b);
  }
  void* pages = reserve_pages(4194303, false);
  line("large page alignment", (uintptr_t)pages & 2097151);
  release_pages(pages, 4194303);
  line("pool classes", h);
}

int main() {
  hashes();
  genmap();
  idtable();
  arena();
  vec();
  pages();
  map64_test();
  pool_test();
  return 0;
}
