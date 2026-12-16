// bench/containers.cl en C++ : mêmes noms, mêmes signatures.
#include <algorithm>
#include <bitset>
#include <cstdint>
#include <deque>
#include <functional>
#include <queue>
#include <vector>

using Queue = std::priority_queue<uint64_t, std::vector<uint64_t>, std::greater<uint64_t>>;
using Bits = std::bitset<262144>;

static uint64_t mix(uint64_t i) {  // splitmix64
    uint64_t z = (i + 1) * 11400714819323198485u;
    z = (z ^ (z >> 30)) * 13787848793156543929u;
    z = (z ^ (z >> 27)) * 10723151780598845931u;
    return z ^ (z >> 31);
}

static Bits bits[2];

static Bits &filled() {
    static bool ready;
    if (!ready) {
        ready = true;
        for (uint64_t i = 0; i < 16384; i++) {
            uint64_t r = mix(i);
            bits[0].set(r & 262143);
            bits[1].set((r >> 18) & 262143);
        }
    }
    return bits[0];
}

extern "C" {

uint64_t deque_fifo(uint64_t n) {
    static std::deque<uint64_t> d;
    if (d.empty())
        for (uint64_t k = 0; k < 1000; k++) d.push_back(k);
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) {
        d.push_back(i);
        s += d.front();
        d.pop_front();
    }
    return s;
}

uint64_t deque_grow(uint64_t n) {
    std::deque<uint64_t> d;
    for (uint64_t i = 0; i < n; i++) {
        d.push_back(i);
        d.push_front(i);
    }
    uint64_t s = 0;
    while (!d.empty()) {
        s = (s ^ d.back()) + 1;
        d.pop_back();
    }
    return s;
}

uint64_t queue_churn(uint64_t n) {
    static Queue q;
    if (q.empty())
        for (uint64_t k = 0; k < 4096; k++) q.push(mix(k) >> 44);
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) {
        uint64_t first = q.top();
        q.pop();
        s += first;
        q.push(first + (mix(i) >> 44));
    }
    return s;
}

uint64_t queue_sort(uint64_t n) {
    std::vector<uint64_t> room;
    room.reserve(n);
    Queue q(std::greater<uint64_t>(), std::move(room));
    for (uint64_t i = 0; i < n; i++) q.push(mix(i));
    uint64_t s = 0;
    while (!q.empty()) {
        s = (s ^ q.top()) + 1;
        q.pop();
    }
    return s;
}

uint64_t queue_build(uint64_t *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) a[i] = mix(i);
    std::make_heap(a, a + n, std::greater<uint64_t>());
    return a[0];
}

uint64_t bits_count(uint64_t) { return filled().count(); }

uint64_t bits_xor(uint64_t) {
    Bits &b = filled();
    b ^= bits[1];
    __asm__ volatile("" : : "r"(&b) : "memory");  // deux passages, pas un : gcc les annulerait
    b ^= bits[1];
    __asm__ volatile("" : : "r"(&b) : "memory");
    return reinterpret_cast<const uint64_t *>(&b)[7];
}

uint64_t bits_each(uint64_t) {
    const Bits &b = filled();
    uint64_t s = 0;
    for (size_t i = b._Find_first(); i < b.size(); i = b._Find_next(i)) s = (s ^ i) + 1;
    return s;
}

}
