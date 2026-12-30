// What pluplu's sha256.cpp gives for the operations of src/test/sha256_test.lyr.
#include "sha256.h"
#include <cstdio>

static void show(const char* name, Sha256& s) {
  u8 out[32];
  s.finish(out);
  printf("%s ", name);
  for (int i = 0; i < 32; i++) printf("%02x", out[i]);
  printf("\n");
}

int main() {
  { Sha256 s; show("empty", s); }
  { Sha256 s; s.add("abc", 3); show("abc", s); }
  {
    Sha256 s;
    u8 buf[1000];
    for (u32 i = 0; i < 1000; i++) buf[i] = (u8)(i * 7 + 3);
    s.add(buf, 1000);
    show("thousand", s);
    s.reset();
    size_t at = 0;
    for (u32 k = 1; at < 1000; k = k * 3 + 1) {
      size_t n = k % 150;
      if (n > 1000 - at) n = 1000 - at;
      s.add(buf + at, n);
      at += n;
    }
    show("pieces", s);
  }
  {
    Sha256 s;
    for (u32 i = 0; i < 55; i++) s.add_u8((u8)i);
    show("55", s);
    s.reset();
    for (u32 i = 0; i < 56; i++) s.add_u8((u8)i);
    show("56", s);
    s.reset();
    for (u32 i = 0; i < 64; i++) s.add_u8((u8)i);
    show("64", s);
  }
  {
    Sha256 s;
    s.add_u32(0xdeadbeef);
    s.add_u64(0x0123456789abcdefull);
    s.add_u8(7);
    for (u32 i = 0; i < 100; i++) s.add_u64((u64)i * 0x9e3779b97f4a7c15ull);
    show("numbers", s);
  }
  return 0;
}
