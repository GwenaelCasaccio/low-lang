// cpu-lang (std.json) contre simdjson : étage 1, document entier (DOM), lecture selon un schéma
// (On-Demand). Cycles par 64 octets de texte, le meilleur de plusieurs passes, sur un cœur épinglé.
//
//   harness CPU ATOM stage1|dom|schema FICHIER...
//   harness CPUS ATOM lines FICHIER...
//
// CPU : le cœur où tourner ; ATOM : 1 si c'est un E-core (les compteurs y ont un autre type PMU).
// Chaque mesure vérifie d'abord que les deux côtés lisent la même chose ; sinon la ligne le dit.
// lines : JSON Lines, un thread par cœur de la liste CPUS (0,2,4,6) contre parse_many de simdjson
// (un thread) ; le texte est fait des "statuses" du fichier (sinon du fichier entier), un par ligne,
// répétés jusqu'à 32 Mo. Des Go/s, en temps réel.
#include "simdjson.h"
#include <linux/perf_event.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <sched.h>
#include <time.h>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <sstream>
#include <string>
#include <vector>

struct R { uint64_t tag, v; };
struct Doc { uint64_t *tape; uint8_t *text; uint32_t *marks; uint64_t room, len; };
extern "C" R json_index(const uint8_t *, uint64_t, uint32_t *);
extern "C" R bench_build(Doc *, const uint8_t *, uint64_t, uint64_t);
extern "C" bool schema_setup(uint64_t);
extern "C" uint64_t tweets(const uint8_t *, uint64_t, void *, uint64_t);
extern "C" uint64_t performances(const uint8_t *, uint64_t, void *, uint64_t);
extern "C" uint64_t tweets_sum(void *, uint64_t);
extern "C" uint64_t performances_sum(void *, uint64_t);
extern "C" uint64_t tweet_size();
extern "C" uint64_t performance_size();
extern "C" bool lines_setup(uint64_t);
extern "C" uint64_t lines(const uint8_t *, uint64_t, uint64_t, uint64_t *);

using namespace simdjson;

static int counter(uint32_t type, uint64_t config) {
  perf_event_attr a{};
  a.size = sizeof a; a.type = type; a.config = config; a.exclude_kernel = 1; a.exclude_hv = 1;
  return int(syscall(SYS_perf_event_open, &a, 0, -1, -1, 0));
}
static int fd_cycles = -1, fd_instr = -1;
static uint64_t now_ns() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC_RAW, &t);
  return uint64_t(t.tv_sec) * 1000000000ull + uint64_t(t.tv_nsec);
}
// le meilleur (cycles, instructions) de reps passes de f ; sans compteurs (perf fermé, comme sur les
// runners de GitHub) : des nanosecondes, et 0 instruction
static std::pair<double, double> best(int reps, const std::function<void()> &f) {
  double c = 1e300, n = 0;
  for (int i = 0; i < reps; i++) {
    uint64_t a0 = 0, a1 = 0, b0 = 0, b1 = 0;
    if (fd_cycles < 0) a0 = now_ns();
    else if (read(fd_cycles, &a0, 8) != 8 || read(fd_instr, &a1, 8) != 8) exit(2);
    f();
    if (fd_cycles < 0) b0 = now_ns();
    else if (read(fd_cycles, &b0, 8) != 8 || read(fd_instr, &b1, 8) != 8) exit(2);
    if (double(b0 - a0) < c) { c = double(b0 - a0); n = double(b1 - a1); }
  }
  return {c, n};
}

static uint64_t fold(uint64_t h, uint64_t w) { return (h ^ w) * 1099511628211ull; }
static uint64_t fold_text(uint64_t h, std::string_view t) {
  h = fold(h, t.size());
  for (unsigned char b : t) h = fold(h, b);
  return h;
}

// ce que lit le schéma des tweets, du côté de simdjson
struct STweet { std::string_view created_at, text, screen_name; uint64_t id, reply, user_id, retweets, favorites; };
static bool sj_tweets(ondemand::parser &p, padded_string &s, std::vector<STweet> &out) {
  out.clear();
  auto doc = p.iterate(s);
  for (ondemand::object t : doc["statuses"]) {
    STweet x;
    x.created_at = t["created_at"].get_string();
    x.id = t["id"].get_uint64();
    x.text = t["text"].get_string();
    auto r = t["in_reply_to_status_id"];
    x.reply = r.is_null() ? 0 : uint64_t(r.get_uint64());
    ondemand::object u = t["user"];
    x.user_id = u["id"].get_uint64();
    x.screen_name = u["screen_name"].get_string();
    x.retweets = t["retweet_count"].get_uint64();
    x.favorites = t["favorite_count"].get_uint64();
    out.push_back(x);
  }
  return true;
}
static uint64_t sum_tweets(const std::vector<STweet> &v) {
  uint64_t h = 14695981039346656037ull;
  for (auto &x : v) {
    h = fold_text(h, x.created_at); h = fold(h, x.id); h = fold_text(h, x.text); h = fold(h, x.reply);
    h = fold(h, x.user_id); h = fold_text(h, x.screen_name); h = fold(h, x.retweets); h = fold(h, x.favorites);
  }
  return h;
}
struct SPerf { uint64_t event, id, start; std::string_view venue; };
static bool sj_perfs(ondemand::parser &p, padded_string &s, std::vector<SPerf> &out) {
  out.clear();
  auto doc = p.iterate(s);
  for (ondemand::object x : doc["performances"]) {
    SPerf y;
    y.event = x["eventId"].get_uint64();
    y.id = x["id"].get_uint64();
    y.start = x["start"].get_uint64();
    y.venue = x["venueCode"].get_string();
    out.push_back(y);
  }
  return true;
}
static uint64_t sum_perfs(const std::vector<SPerf> &v) {
  uint64_t h = 14695981039346656037ull;
  for (auto &y : v) { h = fold(h, y.event); h = fold(h, y.id); h = fold(h, y.start); h = fold_text(h, y.venue); }
  return h;
}

// JSON Lines : chaque fichier en lignes (ses "statuses", sinon lui-même, minifiés), sur les cœurs cpus
static int run_lines(const std::vector<int> &cpus, int argc, char **argv) {
  if (!lines_setup(1ull << 32)) return 1;
  printf("| fichier | threads | cpu-lang Go/s | simdjson parse_many Go/s | rapport |\n|---|---:|---:|---:|---:|\n");
  for (int k = 4; k < argc; k++) {
    std::ifstream f(argv[k], std::ios::binary); std::stringstream b; b << f.rdbuf(); std::string whole = b.str();
    dom::parser one; dom::element root; if (one.parse(whole).get(root)) return 1;
    std::string unit;
    dom::array statuses;
    if (!root["statuses"].get(statuses)) for (dom::element e : statuses) { unit += minify(e); unit += '\n'; }
    else { unit = minify(root); unit += '\n'; }
    std::string text; while (text.size() < (32u << 20)) text += unit;
    padded_string ps(text);
    const uint8_t *q = (const uint8_t *)text.data(); size_t n = text.size();
    uint64_t words = 0, count = lines(q, n, cpus.size(), &words);
    size_t batch = std::max<size_t>(1u << 20, 2 * unit.size());       // un document tient dans un lot
    dom::parser pa; dom::document_stream stream; if (pa.parse_many(ps, batch).get(stream)) return 1;
    uint64_t theirs_count = 0, theirs_words = 0;
    for (auto d : stream) { if (d.error()) return 1; theirs_count++; theirs_words += pa.doc.tape[0] & 0xFFFFFFFFFFFFFFull; }
    bool same = count == theirs_count && words == theirs_words;
    auto wall = [&](const std::function<void()> &g) {
      uint64_t lo = ~0ull;
      for (int i = 0; i < 20; i++) { uint64_t a = now_ns(); g(); uint64_t z = now_ns(); lo = std::min(lo, z - a); }
      return double(n) / double(lo);                      // octets par ns : Go/s
    };
    double mine = wall([&] { uint64_t w; lines(q, n, cpus.size(), &w); });
    double theirs = wall([&] { dom::document_stream s2; if (!pa.parse_many(ps, batch).get(s2)) for (auto d : s2) (void)d; });
    const char *name = strrchr(argv[k], '/'); name = name ? name + 1 : argv[k];
    printf("| %s (%zu docs) | %zu | %.2f | %.2f | %.2f%s |\n", name, size_t(count), cpus.size(), mine, theirs,
           theirs / mine, same ? "" : " (DIFFÉRENT)");
    fflush(stdout);
  }
  return 0;
}

int main(int argc, char **argv) {
  if (argc < 5) { fprintf(stderr, "harness CPU ATOM stage1|dom|schema FICHIER... ; harness CPUS ATOM lines FICHIER...\n"); return 1; }
  std::string mode = argv[3];
  if (mode == "lines") {
    std::vector<int> cpus; cpu_set_t all; CPU_ZERO(&all);
    for (char *c = strtok(argv[1], ","); c; c = strtok(nullptr, ",")) { cpus.push_back(atoi(c)); CPU_SET(cpus.back(), &all); }
    sched_setaffinity(0, sizeof all, &all);
    return run_lines(cpus, argc, argv);
  }
  int cpu = atoi(argv[1]); bool atom = atoi(argv[2]);
  cpu_set_t set; CPU_ZERO(&set); CPU_SET(cpu, &set); sched_setaffinity(0, sizeof set, &set);
  // un processeur hybride a un PMU par sorte de cœur (cpu_core, cpu_atom) : son numéro dans les bits hauts
  uint64_t pmu = 0;
  if (FILE *pf = fopen(atom ? "/sys/devices/cpu_atom/type" : "/sys/devices/cpu_core/type", "r")) {
    unsigned type = 0;
    if (fscanf(pf, "%u", &type) == 1) pmu = uint64_t(type) << 32;
    fclose(pf);
  }
  fd_cycles = counter(0, pmu | 0); fd_instr = counter(0, pmu | 1);
  if (fd_cycles < 0) { fd_cycles = counter(0, 0); fd_instr = counter(0, 1); }
  const char *unit = "c";
  if (fd_cycles < 0) { fprintf(stderr, "compteurs fermés : des nanosecondes\n"); unit = "ns"; }
  if (!schema_setup(1ull << 32)) return 1;
  printf("| fichier | cpu-lang %s/64 o | instr/64 o | simdjson %s/64 o | instr/64 o | rapport |\n|---|---:|---:|---:|---:|---:|\n", unit, unit);
  double logs = 0; int files = 0;
  for (int k = 4; k < argc; k++) {
    std::ifstream f(argv[k], std::ios::binary); std::stringstream b; b << f.rdbuf(); std::string text = b.str();
    padded_string ps(text);
    const uint8_t *q = (const uint8_t *)text.data(); size_t n = text.size();
    int reps = int(std::min<size_t>(300, std::max<size_t>(5, 30000000 / std::max<size_t>(n, 1))));
    Doc d{}; d.room = n + 64;
    d.tape = (uint64_t *)malloc(8 * (d.room + 8)); d.text = (uint8_t *)malloc(2 * d.room + 320); d.marks = (uint32_t *)malloc(4 * (d.room + 16));
    std::pair<double, double> mine, theirs; bool same = true;
    if (mode == "stage1") {
      std::unique_ptr<internal::dom_parser_implementation> imp;
      if (get_active_implementation()->create_dom_parser_implementation(n, 1024, imp)) return 1;
      R r = json_index(q, n, d.marks);
      auto e = imp->stage1((const uint8_t *)ps.data(), n, stage1_mode::regular);
      same = !r.tag && !e && r.v == imp->n_structural_indexes && !memcmp(d.marks, imp->structural_indexes.get(), 4 * r.v);
      mine = best(reps, [&] { json_index(q, n, d.marks); });
      theirs = best(reps, [&] { auto e2 = imp->stage1((const uint8_t *)ps.data(), n, stage1_mode::regular); (void)e2; });
    } else if (mode == "dom") {
      dom::parser pa; if (pa.allocate(n)) return 1;
      R r = json_index(q, n, d.marks); if (!r.tag) r = bench_build(&d, q, n, r.v);
      auto e = pa.parse(ps).error();
      same = !r.tag && !e && d.len == (pa.doc.tape[0] & 0xFFFFFFFFFFFFFFull) && !memcmp(d.tape, pa.doc.tape.get(), 8 * d.len);
      mine = best(reps, [&] { R x = json_index(q, n, d.marks); if (!x.tag) bench_build(&d, q, n, x.v); });
      theirs = best(reps, [&] { (void)pa.parse(ps).error(); });
    } else if (mode == "schema") {
      ondemand::parser op; if (op.allocate(n)) return 1;
      bool tw = strstr(argv[k], "twitter") != nullptr;
      size_t size = tw ? tweet_size() : performance_size(), cap = n / 16 + 16;
      std::vector<uint8_t> out(size * cap);
      uint64_t got = tw ? tweets(q, n, out.data(), cap) : performances(q, n, out.data(), cap);
      if (got >> 63) { printf("| %s | erreur %llu | | | | |\n", argv[k], (unsigned long long)(got & 255)); continue; }
      uint64_t a = tw ? tweets_sum(out.data(), got) : performances_sum(out.data(), got), z;
      std::vector<STweet> st; std::vector<SPerf> sp;
      if (tw) { sj_tweets(op, ps, st); z = sum_tweets(st); same = st.size() == got; }
      else { sj_perfs(op, ps, sp); z = sum_perfs(sp); same = sp.size() == got; }
      same = same && a == z;
      mine = best(reps, [&] { if (tw) tweets(q, n, out.data(), cap); else performances(q, n, out.data(), cap); });
      theirs = best(reps, [&] { if (tw) sj_tweets(op, ps, st); else sj_perfs(op, ps, sp); });
    } else { fprintf(stderr, "mode : stage1, dom ou schema\n"); return 1; }
    double per = double(n) / 64;
    const char *name = strrchr(argv[k], '/'); name = name ? name + 1 : argv[k];
    printf("| %s | %.1f | %.0f | %.1f | %.0f | %.2f%s |\n", name, mine.first / per, mine.second / per, theirs.first / per,
           theirs.second / per, mine.first / theirs.first, same ? "" : " (DIFFÉRENT)");
    logs += std::log(mine.first / theirs.first); files++;
    free(d.tape); free(d.text); free(d.marks); fflush(stdout);
  }
  if (files > 1) printf("| moyenne géométrique | | | | | %.2f |\n", std::exp(logs / files));
  return 0;
}
