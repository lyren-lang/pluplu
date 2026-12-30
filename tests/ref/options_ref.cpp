// The same getenv, strtoull and sscanf conversions as the release build.
#include <cstdio>
#include <cstdlib>
#include <cstring>

static void flag(const char* name, bool fallback) {
  const char* s = getenv(name);
  printf("%d\n", s ? *s != '0' : fallback);
}
static void number(const char* name) {
  const char* s = getenv(name);
  printf("%llu\n", s ? strtoull(s, nullptr, 10) : 42ull);
}
static void fields(const char* name, int width) {
  const char* s = getenv(name);
  unsigned long long v[6]{};
  int n = 0;
  if (s && width == 64) n = sscanf(s, "%llu,%llu,%llu", v,v+1,v+2);
  if (s && width != 64) {
    unsigned x[6]{};
    n = sscanf(s, "%u,%u,%u,%u,%u,%u", x,x+1,x+2,x+3,x+4,x+5);
    if (n > width) n = width;
    for (int i=0; i<n; ++i) v[i]=x[i];
  }
  printf("%d\n", n > 0 ? n : 0);
  for (int i=0; i<n; ++i) printf("%llu\n", v[i]);
}
int main() {
  flag("PLU_FAST", true);
  flag("PLU_BOTH", false);
  printf("%d\n", getenv("PLU_TRACE") != nullptr);
  const char* r = getenv("PLU_READER");
  printf("%d\n", r && !strcmp(r,"general"));
  printf("%d\n", getenv("PLU_POOL") != nullptr);
  printf("%d\n", getenv("PLU_SEARCH") != nullptr);
  const char* p = getenv("PLU_PARTS");
  printf("%d\n%d\n", p != nullptr, p && *p == '1');
  const char* c = getenv("PLU_COLD");
  printf("%d\n%d\n%d\n", c != nullptr, c && *c > '1', c && *c == '2');
  flag("PLU_COLD", true);
  number("PLU_STEPS");
  number("PLU_CHUNK");
  number("PLU_PIECE");
  number("PLU_LARGE");
  number("PLU_VALUE_CAP");
  fields("PLU_PB",64);
  fields("PLU_VALUES",3);
  fields("PLU_EVC",6);
  fields("PLU_FEED",2);
}
