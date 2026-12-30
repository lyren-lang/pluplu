// What pluplu's own level.cpp gives for the operations of
// src/test/level_test.lyr. The two programs print the same lines.
//
// level.cpp is included, so that Canon (in an anonymous namespace) and the
// static functions can be called; the private members are opened for the same
// reason.
#include <cstdio>
#include <cstring>
#include <vector>
#include <algorithm>
#define private public
#include "level.cpp"
#undef private

// name_index_insert has internal linkage in reader.cpp.
#include "reader.cpp"

static u64 seed = 0;
static u64 rnd() {
  seed += 0x9e3779b97f4a7c15ull;
  return mix64(seed);
}
static u32 below(u32 n) { return (u32)(rnd() % n); }

typedef unsigned long long ull;
static void line1(const char* name, u64 v) { printf("%s %llu\n", name, (ull)v); }
static void line2(const char* name, u64 i, u64 v) { printf("%s %llu %llu\n", name, (ull)i, (ull)v); }
static void line3(const char* name, u64 i, u64 a, u64 b) { printf("%s %llu %llu %llu\n", name, (ull)i, (ull)a, (ull)b); }

static Arena arena((size_t)1 << 16);
static Names names;
static Levels L;

// ---------------------------------------------------------------------------
// The names of the export.

static const u32 NEXPORT = 14;
static NameEnt export_names[NEXPORT];

static void set_str(u32 i, u32 pre, u32 kind, const char* s) {
  export_names[i].pre = pre;
  export_names[i].len_kind = (u32)strlen(s) | (kind << 30);
  export_names[i].str = (const u8*)s;
}
static void set_num(u32 i, u32 pre, u64 v) {
  export_names[i].pre = pre;
  export_names[i].len_kind = NK_NUM << 30;
  export_names[i].num = v;
}

static void export_init() {
  set_str(0, 0, NK_STR, "");
  set_str(1, 0, NK_STR, "u");
  set_str(2, 0, NK_STR, "v");
  set_str(3, 1, NK_STR, "w");
  set_num(4, 0, 5);
  set_num(5, 1, 7);
  set_str(6, 0, NK_BIGNUM, "123456789012345678901");
  set_str(7, 0, NK_BIGNUM, "99999999999999999999");
  set_str(8, 0, NK_BIGNUM, "223456789012345678901");
  set_str(9, 0, NK_STR, "ab");
  set_str(10, 0, NK_STR, "abc");
  set_str(11, 1, NK_BIGNUM, "123456789012345678901");
  set_str(12, 0, NK_STR, "");
  set_num(13, 5, 0xFFFFFFFFFFFFFFFFull);
}

// ---------------------------------------------------------------------------
// Names.

static u64 name_digest(u32 id) {
  const NameEnt& e = names.ent(id);
  u64 h = hash2(e.pre, e.len_kind);
  if (name_kind(e) == NK_NUM) return hash2(h, e.num);
  return hash_bytes(e.str, name_len(e), h);
}

static void names_state(const char* tag) {
  u64 h = hash2(names.loc.n, names.tab.n);
  h = hash2(h, names.mask);
  for (u32 i = 0; i < names.loc.n; i++) h = hash2(h, name_digest(G.nnames + i));
  for (u32 i = 0; i < names.tab.n; i++) h = hash2(h, names.tab[i]);
  printf("names %s %u %u %llu\n", tag, names.loc.n, names.tab.n, (ull)h);
}

static void show_name(const char* op, u64 i, u32 id) { line3(op, i, id, name_digest(id)); }

static const char* const words[] = {"", "a", "b", "ab", "abc", "abd", "u", "v", "w", "zz", "Nat", "a_long_component_name"};
static const u32 NW = 12;

static void name_pairs(const char* tag, const u32* ids, u32 n) {
  for (u32 i = 0; i < n; i++) {
    u64 c = 0, p = 0;
    for (u32 j = 0; j < n; j++) {
      const int r = names.cmp(ids[i], ids[j]);
      c = c * 3 + (u32)(r + 1);
      const bool q = names.is_prefix_of(ids[i], ids[j]);
      p = hash2(p, q ? 1 : 0);
    }
    printf("%s %u %u %llu %llu\n", tag, i, ids[i], (ull)c, (ull)p);
  }
}

static u32 nids[256];
static u32 nn = 0;

static void names_local() {
  G.nnames = 0;
  G.names = export_names;
  names.reset();
  names_state("empty");
  nn = 0;
  nids[nn++] = 0;
  for (u32 i = 0; i < NW; i++) nids[nn++] = names.str(0, words[i]);
  for (u32 i = 0; i < NW; i++) show_name("str", i, nids[1 + i]);
  for (u32 i = 0; i < NW; i++) show_name("str again", i, names.str(0, words[i]));
  for (u32 i = 0; i < 8; i++) nids[nn++] = names.num(0, i * 3);
  nids[nn++] = names.num(0, 0xFFFFFFFFFFFFFFFFull);
  for (u32 i = 0; i < 9; i++) show_name("num", i, nids[1 + NW + i]);
  for (u32 i = 0; i < 8; i++) show_name("num again", i, names.num(0, i * 3));
  names_state("first");
  for (u32 i = 0; i < 24; i++) {
    const u32 pre = nids[below(nn)];
    const u32 w = below(NW);
    const u32 id = names.str(pre, words[w]);
    show_name("str under", i, id);
    nids[nn++] = id;
  }
  for (u32 i = 0; i < 10; i++) {
    const u32 pre = nids[below(nn)];
    const u64 v = rnd() % 4;
    const u32 id = names.num(pre, v);
    show_name("num under", i, id);
    nids[nn++] = id;
  }
  const u32 p1 = names.priv("hidden");
  const u32 p2 = names.priv("hidden");
  const u32 p3 = names.priv("");
  show_name("priv", 0, p1);
  show_name("priv", 1, p2);
  show_name("priv", 2, p3);
  nids[nn++] = p1;
  nids[nn++] = p2;
  nids[nn++] = p3;
  const u32 under = names.str(p1, "x");
  show_name("under priv", 0, under);
  nids[nn++] = under;
  show_name("with_prefix priv", 0, names.with_prefix(nids[1], p1));
  for (u32 i = 0; i < 30; i++) {
    const u32 pre = nids[below(nn)];
    const u32 like = nids[1 + below(nn - 1)];
    const u32 id = names.with_prefix(pre, like);
    show_name("with_prefix", i, id);
  }
  for (u32 i = 0; i < 16; i++) {
    const u32 a = nids[below(nn)];
    const u32 w = below(NW);
    const u32 id = names.append_after(a, words[w]);
    show_name("append_after", i, id);
  }
  show_name("append_after anon", 0, names.append_after(0, "sfx"));
  show_name("append_after anon", 1, names.append_after(0, ""));
  static const u64 idx[] = {0, 1, 9, 10, 12345, 4294967296ull, 0xFFFFFFFFFFFFFFFFull};
  for (u32 i = 0; i < 7; i++) {
    show_name("append_index_after", i, names.append_index_after(nids[1 + i], idx[i]));
    show_name("append_index_after num", i, names.append_index_after(nids[1 + NW], idx[i]));
    show_name("append_index_after anon", i, names.append_index_after(0, idx[i]));
  }
  for (u32 i = 0; i < 30; i++) {
    const u32 a = nids[below(nn)];
    const u32 b = nids[below(nn)];
    const u32 c = names.concat(a, b);
    show_name("concat", i, c);
    const u32 d = nids[below(nn)];
    const u32 r = names.replace_prefix(c, a, d);
    show_name("replace_prefix", i, r);
    const u32 s = names.replace_prefix(c, d, a);
    show_name("replace_prefix other", i, s);
  }
  show_name("concat", 100, names.concat(0, nids[3]));
  show_name("concat", 101, names.concat(nids[3], 0));
  show_name("replace_prefix", 100, names.replace_prefix(0, 0, nids[2]));
  show_name("replace_prefix", 101, names.replace_prefix(0, nids[1], nids[2]));
  show_name("replace_prefix", 102, names.replace_prefix(nids[1], 0, nids[2]));
  names_state("made");
  name_pairs("cmp", nids, nn);
  // a table that grows several times, with collisions on the way
  for (u32 i = 0; i < 1200; i++) {
    const u32 id = names.num(nids[i % 7], 1000 + i);
    if (i % 100 == 0) show_name("many", i, id);
  }
  for (u32 i = 0; i < 1200; i += 37) show_name("many again", i, names.num(nids[i % 7], 1000 + i));
  names_state("grown");
  names.reset();
  names_state("reset");
  for (u32 i = 0; i < NW; i++) show_name("after reset", i, names.str(0, words[i]));
  names_state("after reset");
  // private names alone fill the list beyond the table
  for (u32 i = 0; i < 1500; i++) names.priv("p");
  for (u32 i = 0; i < 40; i++) names.num(0, i);
  names_state("privs");
}

static void names_export(bool indexed) {
  G.nnames = NEXPORT;
  G.names = export_names;
  names.reset();
  nn = 0;
  for (u32 i = 0; i < NEXPORT; i++) nids[nn++] = i;
  for (u32 i = 0; i < NEXPORT; i++) show_name("export ent", i, i);
  u32 k = 0;
  for (u32 pre = 0; pre < 6; pre++)
    for (u32 w = 0; w < NW; w += 3) show_name("export str", k++, names.str(pre, words[w]));
  show_name("export str u", 0, names.str(0, "u"));
  show_name("export str u", 1, names.str(1, "w"));
  show_name("export num u", 0, names.num(0, 5));
  show_name("export num u", 1, names.num(1, 7));
  show_name("export num u", 2, names.num(5, 0xFFFFFFFFFFFFFFFFull));
  show_name("export num u", 3, names.num(2, 7));
  k = 0;
  for (u32 pre = 0; pre < 8; pre++)
    for (u32 like = 1; like < NEXPORT; like++) show_name("export with_prefix", k++, names.with_prefix(pre, like));
  for (u32 i = 0; i < names.loc.n; i += 5) nids[nn++] = NEXPORT + i;
  // under local names
  for (u32 like = 1; like < NEXPORT; like++) {
    const u32 id = names.with_prefix(NEXPORT + 1, like);
    show_name("local with_prefix", like, id);
    nids[nn++] = id;
  }
  for (u32 like = 1; like < NEXPORT; like++) show_name("local with_prefix again", like, names.with_prefix(NEXPORT + 1, like));
  for (u32 i = 0; i < 8; i++) {
    const u32 id = names.with_prefix(0, nids[nn - 1 - i]);
    show_name("back with_prefix", i, id);
  }
  nids[nn++] = names.priv("q");
  nids[nn++] = names.priv("q");
  for (u32 i = 0; i < NEXPORT; i++) show_name("export append_after", i, names.append_after(i, "_x"));
  for (u32 i = 0; i < 20; i++) {
    const u32 a = below(NEXPORT);
    const u32 b = below(NEXPORT);
    const u32 c = names.concat(a, b);
    show_name("export concat", i, c);
    const u32 d = below(NEXPORT);
    show_name("export replace_prefix", i, names.replace_prefix(c, a, d));
  }
  names_state(indexed ? "indexed" : "export");
  name_pairs("export cmp", nids, nn);
}

static const char* attempted_why;
template <class F> static void declines(const char* tag, F&& f) {
  g_decline_msg[0] = 0;
  attempted_why = attempt(g_escape, f);
  printf("declines %s %u %s\n", tag, attempted_why ? 1u : 0u, attempted_why ? g_decline_msg : "-");
}

static void names_limits() {
  G.nnames = 0;
  names.reset();
  declines("name too long", [&] { names.str(0, (const u8*)"x", (size_t)0x40000000); });
  G.nnames = 0x3FFFFFFE;
  declines("too many names priv", [&] { names.priv("p"); });
  declines("too many names add", [&] { names.str(0x3FFFFFFF, "p"); });
  G.nnames = 0x3FFFFFFD;
  declines("last name", [&] { line1("last", names.priv("p")); });
  declines("one too many", [&] { names.priv("p"); });
  G.nnames = 0;
  names.reset();
}

// ---------------------------------------------------------------------------
// Levels.

static u64 levels_digest() {
  u64 h = hash2(L.v.n, L.tab.n);
  h = hash2(h, L.mask);
  for (u32 i = 0; i < L.v.n; i++) {
    const LEnt& e = L.v[i];
    h = hash2(h, hash3(e.kind, e.a, e.b));
    h = hash2(h, e.info);
  }
  for (u32 i = 0; i < L.tab.n; i++) h = hash2(h, L.tab[i]);
  return h;
}
static u64 caches_digest() {
  u64 h = hash2(L.norm.n, L.sub_gen.n);
  for (u32 i = 0; i < L.norm.n; i++) h = hash2(h, L.norm[i]);
  for (u32 i = 0; i < L.sub_gen.n; i++) {
    h = hash2(h, L.sub_gen[i]);
    if (L.sub_gen[i]) h = hash2(h, L.sub_val[i]);
  }
  for (u32 i = 0; i < 256; i++) h = hash2(h, hash2(L.answers[i].a, L.answers[i].b));
  return h;
}
static void levels_state(const char* tag) {
  const u64 a = levels_digest();
  const u64 b = caches_digest();
  printf("levels %s %u %u %u %llu %llu\n", tag, L.v.n, L.tab.n, L.gen, (ull)a, (ull)b);
}

static void describe(const char* tag, u64 i, Lv l) {
  const u32 kind = L.kind(l);
  const u32 hp = L.has_param(l) ? 1 : 0;
  const u32 depth = L.depth(l);
  const u32 ex = L.is_explicit(l) ? 1 : 0;
  const u32 nz = L.is_not_zero(l) ? 1 : 0;
  const u32 tz = L.normalizes_to_zero(l) ? 1 : 0;
  const Lv base = L.base(l);
  const u64 off = L.offset(l);
  printf("%s %llu %u %u %u %u %u %u %u %u %llu\n", tag, (ull)i, l, kind, hp, depth, ex, nz, tz, base, (ull)off);
}

static const u32 NP = 6;
static u32 pname[NP];   // name ids of the parameters
static Lv P[NP];
static Lv S[400];
static u32 ns = 0;

static void params() {
  G.nnames = 0;
  names.reset();
  // the order of the names is not that of their ids
  pname[0] = names.str(0, "w");
  pname[1] = names.str(0, "u");
  pname[2] = names.str(0, "v");
  pname[3] = names.str(pname[1], "a");
  pname[4] = names.num(0, 3);
  pname[5] = names.priv("u");
  for (u32 i = 0; i < NP; i++) P[i] = L.param(pname[i]);
  for (u32 i = 0; i < NP; i++) line3("param", i, pname[i], P[i]);
}

static void add(Lv l) { S[ns++] = l; }

static void make_set() {
  ns = 0;
  const Lv z = L.zero, one = L.one;
  const Lv u = P[1], v = P[2], w = P[0];
  const Lv su = L.succ(u), sv = L.succ(v);
  const Lv two = L.succ(one);
  add(z); add(one); add(two); add(u); add(v); add(w); add(su); add(L.succ(su));
  add(P[3]); add(P[4]); add(P[5]);
  add(L.mk(L_MAX, u, v));
  add(L.mk(L_MAX, v, u));
  add(L.mk(L_MAX, u, L.mk(L_MAX, v, w)));
  add(L.mk(L_MAX, L.mk(L_MAX, w, u), v));
  add(L.mk(L_IMAX, u, v));
  add(L.mk(L_IMAX, v, u));
  add(L.mk(L_IMAX, u, u));
  add(L.mk(L_IMAX, u, L.mk(L_MAX, v, w)));
  { const Lv a = L.mk(L_IMAX, u, v); const Lv b = L.mk(L_IMAX, u, w); add(L.mk(L_MAX, a, b)); }
  add(L.mk(L_IMAX, u, L.mk(L_IMAX, v, w)));
  { const Lv a = L.mk(L_IMAX, u, w); const Lv b = L.mk(L_IMAX, v, w); add(L.mk(L_MAX, a, b)); }
  add(L.mk(L_IMAX, L.mk(L_IMAX, u, v), w));
  add(L.mk(L_MAX, one, L.mk(L_IMAX, one, u)));
  add(L.mk(L_MAX, one, u));
  add(L.mk(L_IMAX, su, u));
  add(L.mk(L_IMAX, u, sv));
  add(L.mk(L_MAX, u, sv));
  add(L.succ(L.mk(L_MAX, u, v)));
  add(L.mk(L_MAX, su, sv));
  add(L.mk(L_MAX, u, su));
  add(L.mk(L_MAX, z, u));
  add(L.mk(L_MAX, u, u));
  add(L.mk(L_MAX, two, L.mk(L_MAX, one, z)));
  add(L.mk(L_MAX, two, su));
  add(L.mk(L_MAX, one, L.succ(su)));
  add(L.mk(L_MAX, L.succ(two), su));
  add(L.succ(L.mk(L_IMAX, u, v)));
  add(L.mk(L_IMAX, z, u));
  add(L.mk(L_IMAX, one, u));
  add(L.mk(L_IMAX, u, z));
  add(L.mk(L_IMAX, u, one));
  add(L.succ(L.succ(L.mk(L_IMAX, su, L.mk(L_MAX, v, one)))));
  add(L.mk(L_MAX, L.mk(L_IMAX, u, v), v));
  add(L.mk(L_MAX, v, L.mk(L_IMAX, u, v)));
  add(L.mk(L_IMAX, L.mk(L_MAX, u, v), v));
  add(L.mk(L_IMAX, w, L.mk(L_IMAX, u, v)));
  add(L.mk(L_MAX, P[3], L.mk(L_MAX, P[4], P[5])));
  add(L.mk(L_MAX, L.mk(L_IMAX, v, u), L.mk(L_IMAX, u, v)));
  add(L.mk(L_MAX, u, L.mk(L_IMAX, u, v)));
}

// Some level of the pool, not too deep.
static Lv pick(const std::vector<Lv>& pool) {
  const u32 i = below((u32)pool.size());
  const Lv l = pool[i];
  return L.depth(l) <= 5 ? l : pool[i % 8];
}

static Lv random_level(std::vector<Lv>& pool) {
  const u32 op = below(9);
  const Lv a = pick(pool);
  const Lv b = pick(pool);
  Lv r;
  switch (op) {
    case 0: r = L.succ(a); break;
    case 1: case 2: r = L.mk(L_MAX, a, b); break;
    case 3: case 4: r = L.mk(L_IMAX, a, b); break;
    case 5: r = L.mk_max(a, b); break;
    case 6: r = L.mk_imax(a, b); break;
    case 7: r = L.add_offset(a, rnd() % 3); break;
    default: r = P[below(NP)]; break;
  }
  pool.push_back(r);
  return r;
}

static std::vector<Lv> fresh_pool(u32 np) {
  std::vector<Lv> pool;
  pool.push_back(L.zero);
  pool.push_back(L.one);
  for (u32 i = 0; i < np; i++) pool.push_back(P[i]);
  while (pool.size() < 8) pool.push_back(P[0]);
  return pool;
}

static void constructors() {
  for (u32 i = 0; i < ns; i++) describe("level", i, S[i]);
  for (u32 i = 0; i < ns; i++) {
    u64 h = 0, g = 0;
    for (u32 j = 0; j < ns; j++) {
      const Lv a = L.mk_max(S[i], S[j]);
      h = hash2(h, a);
      const Lv b = L.mk_imax(S[i], S[j]);
      g = hash2(g, b);
      if (i < 12 && j < 12) line3("mk_max mk_imax", i * 100 + j, a, b);
    }
    line3("smart", i, h, g);
  }
  for (u32 i = 0; i < ns; i++) {
    const Lv a = L.add_offset(S[i], 0);
    const Lv b = L.add_offset(S[i], 5);
    const u64 o = L.offset(b);
    line3("add_offset", i, a, hash2(b, o));
  }
  for (u32 i = 0; i < ns; i++) {
    const Lv a = L.mk(L.v[S[i]].kind, L.v[S[i]].a, L.v[S[i]].b);
    line2("mk again", i, a);
  }
  levels_state("constructors");
}

static void canon_dump(const char* tag, u32 i, const Canon& c) {
  u64 h = c.m.size();
  for (const CEntry& e : c.m) {
    h = hash2(h, e.path.size());
    for (u32 x : e.path) h = hash2(h, x);
    h = hash2(h, e.node.cst);
    h = hash2(h, e.node.vars.size());
    for (const CVar& x : e.node.vars) {
      h = hash2(h, x.var);
      h = hash2(h, x.off);
    }
  }
  line3(tag, i, c.m.size(), h);
}

static void pairs() {
  for (u32 i = 0; i < ns; i++) {
    const Lv a = L.normalize(S[i]);
    const Lv b = L.normalize(S[i]);
    const Lv c = L.normalize(a);
    printf("normalize %u %u %u %u %u\n", i, S[i], a, b, c);
    describe("normal", i, a);
  }
  levels_state("normalize");
  std::vector<Canon*> cs;
  for (u32 i = 0; i < ns; i++) {
    Canon* c = new Canon(L);
    c->normalize(S[i]);
    canon_dump("canon", i, *c);
    cs.push_back(c);
    Canon d(L);
    const Lv a = L.normalize(S[i]);
    d.normalize(a);
    canon_dump("canon normal", i, d);
  }
  for (u32 i = 0; i < ns; i++) {
    u64 eq = 0, le = 0;
    for (u32 j = 0; j < ns; j++) {
      const bool a = cs[i]->equals(*cs[j]);
      const bool b = cs[i]->le(*cs[j]);
      eq = hash2(eq, a);
      le = hash2(le, b);
    }
    line3("canon equals le", i, eq, le);
  }
  for (Canon* c : cs) delete c;
  for (u32 i = 0; i < ns; i++) {
    for (u32 j = 0; j < ns; j++) {
      const u32 e = L.is_equiv(S[i], S[j]) ? 1 : 0;
      const u32 g = L.geq(S[i], S[j]) ? 1 : 0;
      const u32 go = L.geq_go(S[i], S[j]) ? 1 : 0;
      const u32 lt = L.norm_lt(S[i], 0, S[j], 0) ? 1 : 0;
      const u32 lt1 = L.norm_lt(S[i], 1, S[j], 0) ? 1 : 0;
      printf("pair %u %u %u %u %u %u %u\n", i, j, e, g, go, lt, lt1);
    }
  }
  levels_state("pairs");
  // asked again: the answers at hand
  u64 acc = 0;
  for (u32 i = 0; i < ns; i++)
    for (u32 j = 0; j < ns; j++) {
      const bool e = L.is_equiv(S[i], S[j]);
      acc = hash2(acc, e);
      const bool f = L.is_equiv(S[i], S[j]);
      acc = hash2(acc, f);
    }
  line1("pairs again", acc);
  levels_state("pairs again");
}

static const u32 NSUB = 8;

static void substitute() {
  static u32 ps[8];
  static Lv vals[8];
  for (u32 s = 0; s < NSUB; s++) {
    u32 n = 0;
    switch (s) {
      case 0: n = 0; break;
      case 1: ps[0] = pname[1]; vals[0] = L.zero; n = 1; break;
      case 2: ps[0] = pname[1]; vals[0] = P[2]; ps[1] = pname[2]; vals[1] = P[1]; n = 2; break;
      case 3: ps[0] = pname[1]; vals[0] = L.one; ps[1] = pname[1]; vals[1] = L.zero; n = 2; break;
      case 4: ps[0] = pname[2]; vals[0] = L.zero; ps[1] = pname[0]; vals[1] = L.succ(P[1]); n = 2; break;
      case 5: for (u32 i = 0; i < NP; i++) { ps[i] = pname[i]; vals[i] = L.zero; } n = NP; break;
      case 6: for (u32 i = 0; i < NP; i++) { ps[i] = pname[i]; vals[i] = L.add_offset(P[(i + 1) % NP], i % 3); } n = NP; break;
      default:
        ps[0] = pname[1]; vals[0] = L.mk(L_MAX, P[2], P[0]);
        ps[1] = pname[2]; vals[1] = L.mk(L_IMAX, P[0], P[1]);
        n = 2;
        break;
    }
    L.begin_subst(ps, vals, n);
    for (u32 i = 0; i < ns; i++) {
      const Lv a = L.subst(S[i]);
      const Lv b = L.subst(S[i]);
      const Lv c = L.instantiate(S[i], ps, vals, n);
      printf("subst %u %u %u %u %u\n", s, i, a, b, c);
    }
    levels_state("subst");
  }
  // levels made after the substitution began
  L.begin_subst(ps, vals, 2);
  for (u32 i = 0; i < 20; i++) {
    const Lv a = L.add_offset(S[11 + i], 7);
    const Lv b = L.subst(a);
    line3("subst late", i, a, b);
  }
  // the generation comes round
  L.gen = 0xFFFFFFFEu;
  for (u32 k = 0; k < 4; k++) {
    L.begin_subst(ps, vals, k & 1 ? 2 : 0);
    u64 acc = 0;
    for (u32 i = 0; i < ns; i++) acc = hash2(acc, L.subst(S[i]));
    line3("gen", k, L.gen, acc);
  }
  levels_state("gen");
  static u32 some[8];
  for (u32 s = 0; s < 5; s++) {
    u32 n = 0;
    switch (s) {
      case 0: n = 0; break;
      case 1: some[0] = pname[1]; n = 1; break;
      case 2: some[0] = pname[1]; some[1] = pname[2]; n = 2; break;
      case 3: some[0] = pname[2]; some[1] = pname[0]; some[2] = pname[1]; n = 3; break;
      default: for (u32 i = 0; i < NP; i++) some[i] = pname[i]; n = NP; break;
    }
    for (u32 i = 0; i < ns; i++) line3("undef_param", s, i, L.undef_param(S[i], some, n));
  }
}

static void random_round(u32 round, u32 np, u32 count) {
  std::vector<Lv> pool = fresh_pool(np);
  u64 made = 0;
  for (u32 i = 0; i < count; i++) made = hash2(made, random_level(pool));
  line3("random made", round, L.v.n, made);
  std::vector<Lv> some;
  for (u32 i = 0; i < 40; i++) some.push_back(pool[pool.size() - 1 - i * (count / 48)]);
  u64 nh = 0;
  for (u32 i = 0; i < 40; i++) nh = hash2(nh, L.normalize(some[i]));
  line2("random normal", round, nh);
  for (u32 i = 0; i < 40; i++) {
    u64 e = 0, g = 0;
    u32 ne = 0, ng = 0;
    for (u32 j = 0; j < 40; j++) {
      const bool a = L.is_equiv(some[i], some[j]);
      const bool b = L.geq(some[i], some[j]);
      e = hash2(e, a);
      g = hash2(g, b);
      ne += a;
      ng += b;
    }
    printf("random row %u %u %u %u %llu %llu\n", round, i, ne, ng, (ull)e, (ull)g);
  }
  levels_state("random");
}

// Levels of max and param only and many of them, so that equal ones written
// differently turn up.
static void max_args_test() {
  static const u32 sizes[] = {2, 3, 8, 14, 15, 16, 17, 18, 31, 64, 200};
  std::vector<u32> extra;
  std::vector<Lv> ep;
  for (u32 i = 0; i < 40; i++) {
    const u32 id = names.num(pname[1], (i * 17) % 41);
    ep.push_back(L.param(id));
  }
  for (u32 k = 0; k < 11; k++) {
    const u32 size = sizes[k];
    for (u32 variant = 0; variant < 4; variant++) {
      Lv t = L.zero;
      for (u32 i = 0; i < size; i++) {
        const u32 what = below(8);
        const u32 p = below(variant < 2 ? 40 : 4);
        const u64 off = rnd() % 4;
        Lv x;
        if (what == 0) x = L.add_offset(L.zero, off);
        else if (what == 1) {
          const u32 q = below(40);
          x = L.add_offset(L.mk(L_IMAX, ep[p], ep[q]), off);
        } else x = L.add_offset(ep[p], off);
        t = i == 0 ? x : (variant & 1 ? L.mk(L_MAX, x, t) : L.mk(L_MAX, t, x));
      }
      const u32 top = (u32)(rnd() % 3);
      t = L.add_offset(t, top);
      describe("big max", k * 10 + variant, t);
      Vec<Lv> out;
      L.max_args(t, false, out);
      u64 h = out.n;
      for (u32 i = 0; i < out.n; i++) h = hash2(h, out[i]);
      line3("max_args", k * 10 + variant, out.n, h);
      out.clear();
      L.max_args(t, true, out);
      u64 h2 = out.n;
      for (u32 i = 0; i < out.n; i++) h2 = hash2(h2, out[i]);
      line3("max_args true", k * 10 + variant, out.n, h2);
      const Lv n = L.normalize(t);
      describe("big normal", k * 10 + variant, n);
      const Lv n2 = L.normalize_core(n);
      line3("big normal again", k * 10 + variant, n2, L.normalize(n));
      const u32 e = L.is_equiv(t, n) ? 1 : 0;
      const u32 g = L.geq(t, n) ? 1 : 0;
      const u32 g2 = L.geq(n, t) ? 1 : 0;
      printf("big equiv %u %u %u %u\n", k * 10 + variant, e, g, g2);
      Canon c(L);
      c.normalize(t);
      canon_dump("big canon", k * 10 + variant, c);
    }
  }
  levels_state("max_args");
}

static void nested_imax() {
  Lv left = P[0], right = P[1];
  for (u32 i = 0; i < 24; i++) {
    const Lv p = P[i % NP];
    const Lv q = P[(i + 2) % NP];
    left = L.mk(L_IMAX, p, left);
    right = L.mk(L_IMAX, L.mk(L_IMAX, q, right), p);
    if (i % 3 == 0) left = L.succ(left);
    const Lv a = L.normalize(left);
    const Lv b = L.normalize(right);
    printf("nested %u %u %u %u %u\n", i, left, right, a, b);
    const u32 e = L.is_equiv(left, right) ? 1 : 0;
    const u32 g = L.geq(left, right) ? 1 : 0;
    const u32 h = L.geq(right, left) ? 1 : 0;
    printf("nested rel %u %u %u %u\n", i, e, g, h);
    Canon c(L), d(L);
    c.normalize(left);
    canon_dump("nested canon left", i, c);
    d.normalize(right);
    canon_dump("nested canon right", i, d);
  }
  levels_state("nested");
}

static void deep() {
  const u32 n = 50000;
  const Lv a = L.add_offset(L.zero, n);
  const Lv b = L.add_offset(P[1], n);
  describe("deep", 0, a);
  describe("deep", 1, b);
  const Lv c = L.mk_max(a, b);
  describe("deep", 2, c);
  const Lv d = L.mk_max(b, L.add_offset(P[1], 7));
  line1("deep same base", d);
  const Lv e = L.mk_max(a, L.add_offset(L.zero, 9));
  line1("deep explicit", e);
  line1("deep norm", L.normalize(c));
  const u32 g1 = L.geq(b, a) ? 1 : 0;
  const u32 g2 = L.geq(a, b) ? 1 : 0;
  const u32 g3 = L.geq(c, a) ? 1 : 0;
  const u32 eq = L.is_equiv(c, L.mk(L_MAX, b, a)) ? 1 : 0;
  printf("deep rel %u %u %u %u\n", g1, g2, g3, eq);
  static u32 ps[1];
  static Lv vals[1];
  ps[0] = pname[1];
  vals[0] = L.one;
  const Lv s = L.instantiate(L.add_offset(P[1], 3000), ps, vals, 1);
  describe("deep", 3, s);
  line1("deep undef", L.undef_param(b, ps, 0));
  // a long chain of max over distinct parameters
  Lv chain = L.zero, chain2 = L.zero;
  std::vector<Lv> xs;
  for (u32 i = 0; i < 300; i++) xs.push_back(L.param(names.num(pname[2], i)));
  for (u32 i = 0; i < 300; i++) chain = L.mk(L_MAX, chain, xs[i]);
  for (u32 i = 0; i < 300; i++) chain2 = L.mk(L_MAX, xs[299 - i], chain2);
  describe("chain", 0, chain);
  describe("chain", 1, chain2);
  const Lv n1 = L.normalize(chain);
  const Lv n2 = L.normalize(chain2);
  line3("chain norm", 0, n1, n2);
  const u32 q = L.is_equiv(chain, chain2) ? 1 : 0;
  const u32 r = L.geq(chain, chain2) ? 1 : 0;
  printf("chain rel %u %u\n", q, r);
  L.begin_subst(ps, vals, 0);
  line1("chain subst", L.subst(chain));
  line1("chain undef", L.undef_param(chain, ps, 0));
  levels_state("deep");
}

static void limits() {
  const Lv x = L.add_offset(P[0], 1);
  const u32 info = L.v[x].info;
  L.v[x].info = (16777215u << 8) | 1;
  declines("level too deep", [&] { L.succ(x); });
  declines("level too deep max", [&] { L.mk(L_MAX, x, x); });
  L.v[x].info = (16777214u << 8) | 1;
  declines("deepest", [&] { line1("deepest", L.depth(L.mk(L_IMAX, x, L.zero))); });
  L.v[x].info = info;
  const u32 vn = L.v.n;
  L.v.n = 0x3FFFFFF0u;
  declines("too many universe levels", [&] { L.succ(x); });
  L.v.n = vn;
  levels_state("limits");
}

static const u32 NG = 3000;
static LevelEnt glev[NG];

static void imports() {
  static const LevelEnt first[] = {
    {L_ZERO, 0, 0}, {L_PARAM, 1, 0}, {L_PARAM, 2, 0}, {L_SUCC, 0, 0}, {L_SUCC, 1, 0},
    {L_MAX, 4, 2}, {L_IMAX, 5, 1}, {L_MAX, 3, 3}, {L_IMAX, 1, 0}, {L_ZERO, 7, 7},
    {L_PARAM, 3, 9}, {L_SUCC, 0, 5}, {7, 2, 0},
  };
  for (u32 i = 0; i < 13; i++) glev[i] = first[i];
  for (u32 i = 13; i < NG; i++) {
    const u32 what = below(6);
    const u32 a = i < 2000 ? below(i) : i - 1;
    const u32 b = below(i < 40 ? i : 40);
    switch (what) {
      case 0: case 1: glev[i] = LevelEnt{L_SUCC, a, 0}; break;
      case 2: glev[i] = LevelEnt{L_MAX, a, b}; break;
      case 3: glev[i] = LevelEnt{L_IMAX, a, b}; break;
      case 4: glev[i] = LevelEnt{L_PARAM, 1 + below(5), 0}; break;
      default: glev[i] = LevelEnt{L_ZERO, 0, 0}; break;
    }
  }
}

static void import_test(u32 nlevels) {
  G.levels = glev;
  G.nlevels = nlevels;
  L.init(&names);
  levels_state("init");
  for (u32 i = 0; i < 13; i++) {
    const Lv a = L.import(i);
    const Lv b = L.import(i);
    line3("import", i, a, b);
  }
  for (u32 i = 0; i < 60; i++) {
    const u32 g = below(NG);
    const Lv a = L.import(g);
    line3("import random", i, g, a);
  }
  line1("import last", L.import(NG - 1));
  u64 acc = 0;
  for (u32 i = 0; i < NG; i++) acc = hash2(acc, L.import(i));
  line1("import all", acc);
  u64 t = L.imp_touched.n;
  for (u32 i = 0; i < L.imp_touched.n; i++) t = hash2(t, L.imp_touched[i]);
  line2("touched", L.imp_touched.n, t);
  levels_state("imported");
  L.reset();
  line2("touched after reset", L.imp_touched.n, L.imp[NG - 1]);
  levels_state("reset");
  for (u32 i = 13; i > 0; i--) line2("import after reset", i - 1, L.import(i - 1));
  levels_state("imported again");
}

static void small_functions() {
  for (u32 k = 0; k < 7; k++) line2("ctor_rank", k, ctor_rank(k));
  static const char* s = "abcdefghij";
  line2("name_hash", 0, name_hash(3, (NK_NUM << 30), (const u8*)s, 77));
  line2("name_hash", 1, name_hash(3, 10 | (NK_STR << 30), (const u8*)s, 77));
  line2("name_hash", 2, name_hash(9, 5 | (NK_BIGNUM << 30), (const u8*)s, 0));
  line2("name_hash", 3, name_hash(0, 0, (const u8*)s, 0));
}

int main(int argc, char** argv) {
  if (argc == 2 && !strcmp(argv[1], "--pairs")) {
    names.arena = &arena;
    L.init(&names);
    params();
    make_set();
    for (u32 i = 0; i < ns; ++i) line2("normalize", i, L.normalize(S[i]));
    for (u32 i = 0; i < ns; ++i) {
      for (u32 j = 0; j < ns; ++j) {
        const Lv a = S[i], b = S[j];
        const bool e = L.is_equiv(a, b);
        const bool g = L.geq(a, b);
        const bool lt = L.norm_lt(a, 0, b, 0);
        const Lv mx = L.mk_max(a, b);
        const Lv im = L.mk_imax(a, b);
        printf("pair %u %u %d %d %d %u %u\n", i, j, e, g, lt, mx, im);
      }
    }
    substitute();
    return 0;
  }
  export_init();
  names.arena = &arena;
  small_functions();
  names_local();
  names_export(false);
  // with an index, the names of the export are found
  static u64 index[64];
  G.name_index = index;
  G.name_index_mask = 63;
  G.nnames = NEXPORT;
  G.names = export_names;
  for (u32 i = 1; i < NEXPORT; i++)
    if (name_kind(export_names[i]) != NK_BIGNUM) name_index_insert(i);
  names_export(true);
  G.name_index = nullptr;
  names_limits();

  G.levels = glev;
  imports();
  import_test(NG);
  import_test(300000);
  line3("zero one", 0, L.zero, L.one);
  params();
  levels_state("params");
  make_set();
  constructors();
  pairs();
  substitute();
  random_round(0, 1, 400);
  random_round(1, 2, 600);
  random_round(2, 3, 800);
  random_round(3, 6, 3000);
  max_args_test();
  nested_imax();
  deep();
  limits();
  // once more from the start: the same ids
  L.reset();
  levels_state("last reset");
  params();
  make_set();
  for (u32 i = 0; i < ns; i++) line2("again", i, L.normalize(S[i]));
  levels_state("last");
  return 0;
}
